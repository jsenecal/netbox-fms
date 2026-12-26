import logging

from netbox.plugins import PluginConfig

__version__ = "0.8.0"

logger = logging.getLogger(__name__)


class NetBoxFMSConfig(PluginConfig):
    name = "netbox_fms"
    verbose_name = "Fiber Management System"
    description = "Fiber cable management, splice planning, and loss budgeting for NetBox"
    version = __version__
    author = "Jonathan Senecal"
    author_email = "contact@jonathansenecal.com"
    base_url = "fms"
    min_version = "4.7.0"
    graphql_schema = "graphql.schema.schema"
    default_settings = {
        # Fixed batching window: the first plant change schedules the analysis
        # this many seconds out; later changes inside the window ride along.
        "path_analysis_window_seconds": 30,
        # Cadence of the full reconcile that repairs whatever bypassed signals.
        "path_reconcile_interval_minutes": 1440,
        # Re-route search bound as a share of the route's spans, rounded up.
        "reroute_window_ratio": 0.2,
        # Inactive service user the analysis jobs log their changes as when the
        # job has no user of its own (created on first use).
        "analysis_username": "netbox-fms",
    }

    def ready(self):
        super().ready()
        from netbox_fms.monkey_patches import patch_cable_profiles

        patch_cable_profiles()
        from .signals import connect_signals

        connect_signals()

        from .branching_compat import connect_replay_signals

        connect_replay_signals()

        from django.db.models.signals import post_migrate
        from netbox.jobs import system_job
        from netbox.plugins import get_plugin_config

        from .jobs import PathReconcileJob, seed_via_cables_after_migrate

        # Registered here rather than with the decorator because the interval is a plugin setting.
        # rqworker reads the registry after every ready(), so this runtime registration is picked up.
        system_job(interval=int(get_plugin_config("netbox_fms", "path_reconcile_interval_minutes")))(PathReconcileJob)
        post_migrate.connect(seed_via_cables_after_migrate, sender=self, dispatch_uid="fms_seed_via_cables")

        from utilities.counters import connect_counters

        from .models import FiberCableType

        connect_counters(FiberCableType)

        self._check_port_templates()
        self._register_map_layers()
        logger.info("%s plugin loaded", self.name)

    @staticmethod
    def _check_port_templates():
        """Report malformed port name and label templates set in PLUGINS_CONFIG, at startup.

        Plugin-wide templates never see a form or serializer, so without this
        they would first surface as a render failure on some unrelated cable
        save. Logs and returns -- it must never raise. A bad plugin setting
        has to be reported, not turned into a failure to boot NetBox; the
        per-render ``NamingError`` guards leave the affected labels unchanged
        and name the affected ports by the pk grammar meanwhile.
        """
        from . import naming

        for setting_key, message in naming.validate_plugin_config():
            logger.error(
                "Invalid netbox_fms port template in PLUGINS_CONFIG setting '%s': %s "
                "Labels for this target are left unchanged and names fall back to the pk grammar "
                "until it is fixed.",
                setting_key,
                message,
            )

    @staticmethod
    def _register_map_layers():
        """Register FMS map layers with netbox-pathways if installed."""
        try:
            from netbox_pathways.registry import LayerDetail, LayerStyle, register_map_layer
        except ImportError:
            return

        from dcim.models import Device
        from django.db.models import Exists, OuterRef

        from .models import ClosureCableEntry, FiberFault, SlackLoop, SplicePlan

        # Ordered fallback: an object pins on the Structure that is its Location,
        # and degrades to the site centroid when it has no location (or the
        # location has no structure) instead of dropping off the map.
        point_geometry = ("location", "site")
        closure_fields = ["name", "site", "location", "role", "status"]
        closure_layer = {
            "geometry_type": "Point",
            "source": "reference",
            "geometry_field": point_geometry,
            "feature_fields": closure_fields,
            "popover_fields": ["name", "role", "location"],
            "detail": LayerDetail(url_template="/dcim/devices/{id}/", fields=closure_fields, label_field="name"),
        }
        closure_related = ("site", "location", "role")

        def closures(request):
            """Devices acting as a closure: they hold a splice plan or a cable entry."""
            on_closure = {"closure": OuterRef("pk")}
            return (
                Device.objects.filter(
                    Exists(SplicePlan.objects.filter(**on_closure))
                    | Exists(ClosureCableEntry.objects.filter(**on_closure))
                )
                .select_related(*closure_related)
                .restrict(request.user, "view")
            )

        register_map_layer(
            name="fms_splice_closures",
            label="Splice Closures",
            queryset=closures,
            style=LayerStyle(color="#4caf50", icon="mdi-lan-connect"),
            group="Fiber Management",
            sort_order=10,
            **closure_layer,
        )

        slack_loop_fields = ["name", "site", "location", "fiber_cable", "loop_length", "storage_method"]
        register_map_layer(
            name="fms_slack_loops",
            label="Slack Loops",
            geometry_type="Point",
            source="reference",
            queryset=lambda r: SlackLoop.objects.select_related(
                "site", "location", "fiber_cable__cable", "fiber_cable__fiber_cable_type__manufacturer"
            ).restrict(r.user, "view"),
            geometry_field=point_geometry,
            feature_fields=slack_loop_fields,
            popover_fields=["name", "location"],
            style=LayerStyle(color="#ff9800", icon="mdi-rotate-right"),
            detail=LayerDetail(
                url_template="/plugins/fms/slack-loops/{id}/",
                fields=slack_loop_fields,
                label_field="name",
            ),
            group="Fiber Management",
            sort_order=30,
        )

        fault_detail = LayerDetail(
            url_template="/plugins/fms/faults/{id}/",
            fields=["name", "fiber_cable", "located_at_status"],
            label_field="name",
        )
        for sort_order, (located_at_status, dash) in enumerate((("confirmed", None), ("estimated", "6 6")), start=10):
            register_map_layer(
                name=f"fms_fault_segments_{located_at_status}",
                label=f"Fault Segments ({located_at_status.capitalize()})",
                geometry_type="LineString",
                source="url",
                url=f"/plugins/fms/faults/map-segments/?located_at_status={located_at_status}",
                popover_fields=["name", "fiber_cable", "located_at_status"],
                style=LayerStyle(color="#f44336", weight=5, dash=dash),
                detail=fault_detail,
                group="Fiber Faults",
                sort_order=sort_order,
            )

        register_map_layer(
            name="fms_fault_closures",
            label="Faulted Closures",
            queryset=lambda r: (
                Device.objects.filter(pk__in=FiberFault.objects.open().restrict(r.user, "view").values("located_at"))
                .select_related(*closure_related)
                .restrict(r.user, "view")
            ),
            style=LayerStyle(color="#f44336", icon="mdi-alert-octagon"),
            group="Fiber Faults",
            sort_order=20,
            **closure_layer,
        )


config = NetBoxFMSConfig
