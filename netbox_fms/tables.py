import django_tables2 as tables
from django.template.loader import render_to_string
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from netbox.tables import NetBoxTable, columns

from .models import (
    BufferTube,
    BufferTubeTemplate,
    CableElement,
    CableElementTemplate,
    ClosureCableEntry,
    FiberAttenuationSpec,
    FiberCable,
    FiberCableType,
    FiberCircuit,
    FiberCircuitPath,
    FiberFault,
    FiberStrand,
    FiberStrandPath,
    PathAnalysisQueue,
    PathAnomaly,
    Ribbon,
    RibbonTemplate,
    SlackLoop,
    SplicePlan,
    SplicePlanEntry,
    SpliceProject,
    TrayProfile,
    TubeAssignment,
)

# ---------------------------------------------------------------------------
# FiberCableType
# ---------------------------------------------------------------------------


class FiberCableTypeTable(NetBoxTable):
    """Table for displaying FiberCableType objects."""

    pk = columns.ToggleColumn()
    model = tables.Column(linkify=True, verbose_name=_("Model"))
    manufacturer = tables.Column(linkify=True, verbose_name=_("Manufacturer"))
    construction = tables.Column(verbose_name=_("Construction"))
    color_scheme = columns.ChoiceFieldColumn(verbose_name=_("Color Scheme"))
    strand_count = tables.Column(verbose_name=_("Strands"))
    jacket_color = columns.ColorColumn(verbose_name=_("Jacket Color"))
    sheath_material = tables.Column(verbose_name=_("Sheath"))
    is_armored = columns.BooleanColumn(verbose_name=_("Armored"))
    deployment = tables.Column(verbose_name=_("Deployment"))
    fire_rating = tables.Column(verbose_name=_("Fire Rating"))
    outer_diameter = tables.Column(verbose_name=_("Outer Diameter (mm)"))
    twist_factor_ratio = tables.Column(verbose_name=_("Twist Factor"))
    mark_unit = tables.Column(verbose_name=_("Mark Unit"))
    instance_count = columns.LinkedCountColumn(
        viewname="plugins:netbox_fms:fibercable_list",
        url_params={"fiber_cable_type_id": "pk"},
        verbose_name=_("Instances"),
    )
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = FiberCableType
        fields = (
            "pk",
            "id",
            "manufacturer",
            "model",
            "part_number",
            "construction",
            "color_scheme",
            "strand_count",
            "outer_diameter",
            "twist_factor_ratio",
            "mark_unit",
            "sheath_material",
            "jacket_color",
            "is_armored",
            "armor_type",
            "deployment",
            "fire_rating",
            "instance_count",
            "actions",
        )
        default_columns = (
            "pk",
            "manufacturer",
            "model",
            "construction",
            "strand_count",
            "deployment",
            "instance_count",
            "actions",
        )


# ---------------------------------------------------------------------------
# FiberAttenuationSpec
# ---------------------------------------------------------------------------


class FiberAttenuationSpecTable(NetBoxTable):
    """Table for displaying FiberAttenuationSpec rows."""

    pk = columns.ToggleColumn()
    fiber_cable_type = tables.Column(linkify=True, verbose_name=_("Cable Type"))
    wavelength_nm = tables.Column(linkify=True, verbose_name=_("Wavelength (nm)"))
    max_loss_db_per_km = tables.Column(verbose_name=_("Max Loss (dB/km)"))
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = FiberAttenuationSpec
        fields = ("pk", "id", "fiber_cable_type", "wavelength_nm", "max_loss_db_per_km", "actions")
        default_columns = ("fiber_cable_type", "wavelength_nm", "max_loss_db_per_km", "actions")


# ---------------------------------------------------------------------------
# BufferTubeTemplate / CableElementTemplate
# ---------------------------------------------------------------------------


class BufferTubeTemplateTable(NetBoxTable):
    """Table for displaying BufferTubeTemplate objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    fiber_cable_type = tables.Column(linkify=True, verbose_name=_("Cable Type"))
    position = tables.Column(verbose_name=_("Position"))
    color = columns.ColorColumn(verbose_name=_("Color"))
    marker_count = tables.Column(verbose_name=_("Markers"))
    marker_color = columns.ColorColumn(verbose_name=_("Marker Color"))
    marker_type = tables.Column(verbose_name=_("Marker Type"))
    fiber_count = tables.Column(verbose_name=_("Fiber Count"))
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = BufferTubeTemplate
        fields = (
            "pk",
            "id",
            "fiber_cable_type",
            "name",
            "position",
            "color",
            "marker_count",
            "marker_color",
            "marker_type",
            "fiber_count",
            "description",
            "actions",
        )
        default_columns = (
            "pk",
            "fiber_cable_type",
            "name",
            "position",
            "color",
            "marker_count",
            "fiber_count",
            "actions",
        )


class RibbonTemplateTable(NetBoxTable):
    """Table for displaying RibbonTemplate objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    fiber_cable_type = tables.Column(linkify=True, verbose_name=_("Cable Type"))
    buffer_tube_template = tables.Column(linkify=True, verbose_name=_("Buffer Tube"))
    position = tables.Column(verbose_name=_("Position"))
    color = columns.ColorColumn(verbose_name=_("Color"))
    marker_count = tables.Column(verbose_name=_("Markers"))
    marker_color = columns.ColorColumn(verbose_name=_("Marker Color"))
    marker_type = tables.Column(verbose_name=_("Marker Type"))
    fiber_count = tables.Column(verbose_name=_("Fiber Count"))
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = RibbonTemplate
        fields = (
            "pk",
            "id",
            "fiber_cable_type",
            "buffer_tube_template",
            "name",
            "position",
            "color",
            "marker_count",
            "marker_color",
            "marker_type",
            "fiber_count",
            "description",
            "actions",
        )
        default_columns = (
            "pk",
            "fiber_cable_type",
            "buffer_tube_template",
            "name",
            "position",
            "color",
            "marker_count",
            "fiber_count",
            "actions",
        )


class CableElementTemplateTable(NetBoxTable):
    """Table for displaying CableElementTemplate objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    fiber_cable_type = tables.Column(linkify=True, verbose_name=_("Cable Type"))
    element_type = tables.Column(verbose_name=_("Type"))
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = CableElementTemplate
        fields = ("pk", "id", "fiber_cable_type", "name", "element_type", "description", "actions")
        default_columns = ("pk", "fiber_cable_type", "name", "element_type", "actions")


# ---------------------------------------------------------------------------
# FiberCable (instance)
# ---------------------------------------------------------------------------


class FiberCableTable(NetBoxTable):
    """Table for displaying FiberCable objects."""

    pk = columns.ToggleColumn()
    cable = tables.Column(linkify=True, verbose_name=_("Cable"))
    fiber_cable_type = tables.Column(linkify=True, verbose_name=_("Type"))
    serial_number = tables.Column(verbose_name=_("Serial Number"))
    install_date = tables.DateColumn(verbose_name=_("Install Date"))
    installed_by = tables.Column(linkify=True, verbose_name=_("Installed by"))
    start_mark = tables.Column(verbose_name=_("Start mark"))
    end_mark = tables.Column(verbose_name=_("End mark"))
    strand_utilization = tables.Column(accessor="pk", orderable=False, verbose_name=_("Utilization"))
    actions = columns.ActionsColumn()

    def render_strand_utilization(self, record):
        total = record.fiber_strands.count()
        if not total:
            return "-"
        active = record.fiber_strands.filter(path_hops__path__assignments__active=True).distinct().count()
        return f"{active}/{total}"

    class Meta(NetBoxTable.Meta):
        model = FiberCable
        fields = (
            "pk",
            "id",
            "cable",
            "fiber_cable_type",
            "serial_number",
            "install_date",
            "installed_by",
            "start_mark",
            "end_mark",
            "strand_utilization",
            "actions",
        )
        default_columns = (
            "pk",
            "cable",
            "fiber_cable_type",
            "serial_number",
            "install_date",
            "strand_utilization",
            "actions",
        )


# ---------------------------------------------------------------------------
# Instance components (used in detail views)
# ---------------------------------------------------------------------------


class BufferTubeTable(NetBoxTable):
    """Table for displaying BufferTube objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    position = tables.Column(verbose_name=_("Position"))
    color = columns.ColorColumn(verbose_name=_("Color"))
    marker_count = tables.Column(verbose_name=_("Markers"))
    marker_color = columns.ColorColumn(verbose_name=_("Marker Color"))
    marker_type = tables.Column(verbose_name=_("Marker Type"))
    actions = columns.ActionsColumn(actions=())  # read-only: no edit/delete views

    class Meta(NetBoxTable.Meta):
        model = BufferTube
        fields = ("pk", "id", "name", "position", "color", "marker_count", "marker_color", "marker_type")
        default_columns = ("pk", "name", "position", "color", "marker_count")


class RibbonTable(NetBoxTable):
    """Table for displaying Ribbon objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    position = tables.Column(verbose_name=_("Position"))
    color = columns.ColorColumn(verbose_name=_("Color"))
    marker_count = tables.Column(verbose_name=_("Markers"))
    marker_color = columns.ColorColumn(verbose_name=_("Marker Color"))
    marker_type = tables.Column(verbose_name=_("Marker Type"))
    buffer_tube = tables.Column(linkify=True, verbose_name=_("Buffer Tube"))
    actions = columns.ActionsColumn(actions=())  # read-only: no edit/delete views

    class Meta(NetBoxTable.Meta):
        model = Ribbon
        fields = ("pk", "id", "name", "position", "color", "marker_count", "marker_color", "marker_type", "buffer_tube")
        default_columns = ("pk", "name", "position", "color", "marker_count", "buffer_tube")


class FiberStrandTable(NetBoxTable):
    """Table for displaying FiberStrand objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    position = tables.Column(verbose_name=_("Position"))
    color = columns.ColorColumn(verbose_name=_("Color"))
    marker_count = tables.Column(verbose_name=_("Markers"))
    marker_color = columns.ColorColumn(verbose_name=_("Marker Color"))
    marker_type = tables.Column(verbose_name=_("Marker Type"))
    buffer_tube = tables.Column(linkify=True, verbose_name=_("Buffer Tube"))
    ribbon = tables.Column(linkify=True, verbose_name=_("Ribbon"))
    front_port_a = tables.Column(linkify=True, verbose_name=_("Front Port A"))
    front_port_b = tables.Column(linkify=True, verbose_name=_("Front Port B"))
    actions = columns.ActionsColumn(actions=())  # read-only: no edit/delete views

    class Meta(NetBoxTable.Meta):
        model = FiberStrand
        fields = (
            "pk",
            "id",
            "name",
            "position",
            "color",
            "marker_count",
            "marker_color",
            "marker_type",
            "buffer_tube",
            "ribbon",
            "front_port_a",
            "front_port_b",
        )
        default_columns = (
            "pk",
            "name",
            "position",
            "color",
            "marker_count",
            "buffer_tube",
            "ribbon",
            "front_port_a",
            "front_port_b",
        )


class CableElementTable(NetBoxTable):
    """Table for displaying CableElement objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    element_type = tables.Column(verbose_name=_("Type"))
    actions = columns.ActionsColumn(actions=())  # read-only: no edit/delete views

    class Meta(NetBoxTable.Meta):
        model = CableElement
        fields = ("pk", "id", "name", "element_type")
        default_columns = ("pk", "name", "element_type")


# ---------------------------------------------------------------------------
# Splice planning
# ---------------------------------------------------------------------------


class SpliceProjectTable(NetBoxTable):
    """Table for displaying SpliceProject objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    description = tables.Column(verbose_name=_("Description"))
    plan_count = columns.LinkedCountColumn(
        viewname="plugins:netbox_fms:spliceplan_list",
        url_params={"project_id": "pk"},
        verbose_name=_("Plans"),
    )
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = SpliceProject
        fields = ("pk", "id", "name", "description", "plan_count", "actions")
        default_columns = ("pk", "name", "plan_count", "actions")


class SplicePlanTable(NetBoxTable):
    """Table for displaying SplicePlan objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    project = tables.Column(linkify=True, verbose_name=_("Project"))
    closure = tables.Column(linkify=True, verbose_name=_("Closure"))
    status = tables.Column(verbose_name=_("Status"))
    submitted_by = tables.Column(verbose_name=_("Submitted By"), linkify=False)
    entry_count = columns.LinkedCountColumn(
        viewname="plugins:netbox_fms:spliceplanentry_list",
        url_params={"plan_id": "pk"},
        verbose_name=_("Entries"),
    )
    cable_count = tables.Column(verbose_name=_("Cables"), accessor="cable_count", orderable=False)
    tray_count = tables.Column(verbose_name=_("Trays"), accessor="tray_count", orderable=False)
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = SplicePlan
        fields = (
            "pk",
            "id",
            "name",
            "project",
            "closure",
            "status",
            "submitted_by",
            "cable_count",
            "tray_count",
            "entry_count",
            "description",
            "actions",
        )
        default_columns = (
            "pk",
            "name",
            "project",
            "closure",
            "status",
            "submitted_by",
            "cable_count",
            "tray_count",
            "entry_count",
            "actions",
        )


class SplicePlanEntryTable(NetBoxTable):
    """Table for displaying SplicePlanEntry objects."""

    pk = columns.ToggleColumn()
    plan = tables.Column(linkify=True, verbose_name=_("Plan"))
    tray = tables.Column(linkify=True, verbose_name=_("Tray"))
    fiber_a = tables.Column(linkify=True, verbose_name=_("Fiber A"))
    fiber_b = tables.Column(linkify=True, verbose_name=_("Fiber B"))
    is_express = columns.BooleanColumn(verbose_name=_("Express"))
    change_note = tables.Column(verbose_name=_("Change Note"))
    actions = columns.ActionsColumn()

    @staticmethod
    def _strand_display(front_port):
        """Return FiberStrand display name for a FrontPort, falling back to FrontPort name."""
        for side in ("a", "b"):
            strand = getattr(front_port, f"fiber_strands_{side}", FiberStrand.objects.none()).first()
            if strand:
                return str(strand)
        return str(front_port)

    def render_fiber_a(self, value):
        return self._strand_display(value)

    def render_fiber_b(self, value):
        return self._strand_display(value)

    class Meta(NetBoxTable.Meta):
        model = SplicePlanEntry
        fields = ("pk", "id", "plan", "tray", "fiber_a", "fiber_b", "is_express", "change_note", "notes", "actions")
        default_columns = ("pk", "plan", "tray", "fiber_a", "fiber_b", "is_express", "change_note", "actions")


class ClosureCableEntryTable(NetBoxTable):
    """Table for displaying ClosureCableEntry objects."""

    pk = columns.ToggleColumn()
    closure = tables.Column(linkify=True, verbose_name=_("Closure"))
    fiber_cable = tables.Column(linkify=True, verbose_name=_("Fiber Cable"))
    entrance_label = tables.Column(verbose_name=_("Entrance Label"))
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = ClosureCableEntry
        fields = ("pk", "id", "closure", "fiber_cable", "entrance_label", "notes", "actions")
        default_columns = ("pk", "closure", "fiber_cable", "entrance_label", "actions")


# ---------------------------------------------------------------------------
# TrayProfile / TubeAssignment
# ---------------------------------------------------------------------------


class TrayProfileTable(NetBoxTable):
    """Table for displaying TrayProfile objects."""

    module_type = tables.Column(linkify=True)
    tray_role = tables.Column()

    class Meta(NetBoxTable.Meta):
        model = TrayProfile
        fields = ("pk", "id", "module_type", "tray_role", "splice_capacity", "tube_capacity", "description", "actions")
        default_columns = ("module_type", "tray_role", "splice_capacity", "tube_capacity", "description")


class TubeAssignmentTable(NetBoxTable):
    """Table for displaying TubeAssignment objects."""

    closure = tables.Column(linkify=True)
    tray = tables.Column(linkify=True)
    buffer_tube = tables.Column(linkify=True)
    position = tables.Column()
    tray_utilization = tables.Column(accessor="pk", orderable=False, verbose_name=_("Tray Utilization"))

    class Meta(NetBoxTable.Meta):
        model = TubeAssignment
        fields = ("pk", "id", "closure", "tray", "buffer_tube", "position", "tray_utilization", "actions")
        default_columns = ("closure", "tray", "buffer_tube", "position", "tray_utilization")

    def render_tray_utilization(self, record):
        from .services import tray_utilization

        # One utilization pass per closure, not per row: a closure's rows
        # share the same tray counts.
        cache = self.__dict__.setdefault("_tray_utilization_by_closure", {})
        if record.closure_id not in cache:
            cache[record.closure_id] = tray_utilization(record.closure)
        util = cache[record.closure_id].get(record.tray_id)
        if util is None:
            return "-"
        return mark_safe(render_to_string("netbox_fms/inc/tray_utilization.html", {"util": util}))  # noqa: S308


# ---------------------------------------------------------------------------
# Slack Loops
# ---------------------------------------------------------------------------


class SlackLoopTable(NetBoxTable):
    """Table for displaying SlackLoop objects."""

    pk = columns.ToggleColumn()
    fiber_cable = tables.Column(linkify=True, verbose_name=_("Fiber Cable"))
    site = tables.Column(linkify=True, verbose_name=_("Site"))
    location = tables.Column(linkify=True, verbose_name=_("Location"))
    start_mark = tables.Column(verbose_name=_("Start Mark"))
    end_mark = tables.Column(verbose_name=_("End Mark"))
    loop_length = tables.Column(accessor="loop_length", orderable=False, verbose_name=_("Loop Length"))
    mark_unit = tables.Column(accessor="mark_unit", orderable=False, verbose_name=_("Unit"))
    storage_method = tables.Column(verbose_name=_("Storage Method"))
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = SlackLoop
        fields = (
            "pk",
            "id",
            "fiber_cable",
            "site",
            "location",
            "start_mark",
            "end_mark",
            "loop_length",
            "mark_unit",
            "storage_method",
            "actions",
        )
        default_columns = (
            "pk",
            "fiber_cable",
            "site",
            "start_mark",
            "end_mark",
            "loop_length",
            "mark_unit",
            "actions",
        )


# ---------------------------------------------------------------------------
# Fiber Faults
# ---------------------------------------------------------------------------


class FiberFaultTable(NetBoxTable):
    """Table for displaying FiberFault objects.

    Needs the ``strand_count`` annotation (the view querysets add it) to tell whole-cable faults apart.
    """

    pk = columns.ToggleColumn()
    id = tables.Column(linkify=True, verbose_name=_("ID"))
    fiber_cable = tables.Column(linkify=True, verbose_name=_("Fiber Cable"))
    status = columns.ChoiceFieldColumn(verbose_name=_("Status"))
    strand_count = tables.Column(verbose_name=_("Strands"))
    reported_at = tables.DateTimeColumn(verbose_name=_("Reported at"))
    location_mark = tables.Column(verbose_name=_("Location mark"))
    description = tables.Column(verbose_name=_("Description"))
    actions = columns.ActionsColumn()

    def render_strand_count(self, value):
        return value or _("Whole cable")

    class Meta(NetBoxTable.Meta):
        model = FiberFault
        fields = (
            "pk",
            "id",
            "fiber_cable",
            "status",
            "strand_count",
            "reported_at",
            "location_mark",
            "description",
            "actions",
        )
        default_columns = (
            "pk",
            "id",
            "fiber_cable",
            "status",
            "strand_count",
            "reported_at",
            "location_mark",
            "description",
        )


# ---------------------------------------------------------------------------
# Fiber Circuits
# ---------------------------------------------------------------------------


class FiberCircuitTable(NetBoxTable):
    """Table for displaying FiberCircuit objects."""

    pk = columns.ToggleColumn()
    name = tables.Column(linkify=True, verbose_name=_("Name"))
    cid = tables.Column(verbose_name=_("Circuit ID"))
    status = tables.Column(verbose_name=_("Status"))
    strand_count = tables.Column(verbose_name=_("Strands"))
    tenant = tables.Column(linkify=True, verbose_name=_("Tenant"))
    path_count = tables.Column(verbose_name=_("Paths"), orderable=True)
    is_broken = columns.BooleanColumn(verbose_name=_("Broken"))
    actions = columns.ActionsColumn()

    class Meta(NetBoxTable.Meta):
        model = FiberCircuit
        fields = ("pk", "name", "cid", "status", "strand_count", "tenant", "path_count", "is_broken", "actions")
        default_columns = ("pk", "name", "cid", "status", "strand_count", "tenant", "is_broken", "actions")


class FiberCircuitPathTable(NetBoxTable):
    """Table of assignments."""

    circuit = tables.Column(linkify=True)
    position = tables.Column()
    strand_path = tables.Column(linkify=True, verbose_name=_("Fiber path"))
    completeness = tables.Column(accessor="strand_path.completeness", verbose_name=_("Completeness"))
    active = columns.BooleanColumn()
    is_broken = columns.TemplateColumn(
        template_code='{% include "netbox_fms/inc/assignment_status_badge.html" with assignment=record %}',
        verbose_name=_("Status"),
    )
    delivered_incomplete = columns.BooleanColumn(verbose_name=_("Incomplete allowed"))
    actions = columns.ActionsColumn(
        extra_buttons='<a href="{{ record.get_absolute_url }}#trace" class="btn btn-sm btn-outline-primary" '
        'title="Trace"><i class="mdi mdi-transit-connection-variant"></i></a> ',
    )

    class Meta(NetBoxTable.Meta):
        model = FiberCircuitPath
        fields = (
            "pk",
            "id",
            "circuit",
            "position",
            "strand_path",
            "completeness",
            "active",
            "is_broken",
            "delivered_incomplete",
            "actual_loss_db",
            "wavelength_nm",
        )
        default_columns = ("circuit", "position", "strand_path", "completeness", "is_broken")


class FiberStrandPathTable(NetBoxTable):
    """Read-only table of analyzed fiber paths.

    ``hop_count`` is annotated and ``visible_assignments`` prefetched (already
    restricted to what the user may view) by the list view.
    """

    id = tables.Column(linkify=True, verbose_name=_("ID"))
    end_a_port = tables.Column(linkify=True, verbose_name=_("End A"))
    end_b_port = tables.Column(linkify=True, verbose_name=_("End B"))
    completeness = columns.ChoiceFieldColumn()
    hop_count = tables.Column(verbose_name=_("Hops"))
    is_proposed = columns.BooleanColumn(verbose_name=_("Proposed"))
    is_defective = columns.BooleanColumn(verbose_name=_("Defective"))
    assigned_to = tables.Column(accessor="pk", orderable=False, verbose_name=_("Assigned to"))
    # The analysis job is the only writer: no edit or delete actions.
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = FiberStrandPath
        fields = (
            "pk",
            "id",
            "end_a_port",
            "end_b_port",
            "completeness",
            "hop_count",
            "route_key",
            "is_proposed",
            "is_defective",
            "assigned_to",
            "computed_at",
        )
        default_columns = ("id", "end_a_port", "end_b_port", "completeness", "hop_count", "assigned_to")

    def render_assigned_to(self, record):
        if not record.visible_assignments:
            return "-"
        circuit = record.visible_assignments[0].circuit
        return format_html('<a href="{}">{}</a>', circuit.get_absolute_url(), circuit)


class PathAnomalyTable(NetBoxTable):
    """Read-only table of plant shapes the analysis refused to trace."""

    kind = columns.ChoiceFieldColumn()
    strand = tables.Column(linkify=True)
    front_port = tables.Column(linkify=True)
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = PathAnomaly
        fields = ("pk", "id", "kind", "strand", "front_port", "detected_at")
        default_columns = ("kind", "strand", "front_port", "detected_at")


class PathAnalysisQueueTable(NetBoxTable):
    """Read-only table of devices waiting for the next analysis run."""

    device = tables.Column(linkify=True)
    reason = columns.ChoiceFieldColumn()
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = PathAnalysisQueue
        fields = ("pk", "id", "device", "reason", "created")
        default_columns = ("device", "reason", "created")
