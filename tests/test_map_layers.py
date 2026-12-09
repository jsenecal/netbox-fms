"""Tests for the closure and slack-loop layers on the netbox-pathways map (#100)."""

from types import SimpleNamespace

from dcim.models import Cable, Device, Location
from django.contrib.gis.geos import Point
from django.test import TestCase
from netbox_pathways.geo import to_leaflet
from netbox_pathways.models import SiteGeometry, Structure
from netbox_pathways.registry import registry

from netbox_fms.choices import ConstructionChoices
from netbox_fms.models import ClosureCableEntry, FiberCable, FiberCableType, SlackLoop, SplicePlan
from tests.conftest import make_infra, superuser_client, user_with

GEO_URL = "/api/plugins/pathways/geo/external/{}/"


class TestMapLayers(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site, mfr, dt, role = make_infra("MapLayers")
        cls.location = Location.objects.create(name="MapLayers HH-1", slug="maplayers-hh-1", site=cls.site)
        cls.structure = Structure.objects.create(
            name="MapLayers HH-1", site=cls.site, location=cls.location, geometry=Point(500, 0, srid=3348)
        )
        cls.site_geometry = SiteGeometry.objects.create(site=cls.site, geometry=Point(0, 0, srid=3348))

        def device(name, **fields):
            return Device.objects.create(name=f"MapLayers-{name}", site=cls.site, device_type=dt, role=role, **fields)

        fct = FiberCableType.objects.create(
            manufacturer=mfr,
            model="MapLayers-TB-4",
            construction=ConstructionChoices.TIGHT_BUFFER,
            strand_count=4,
            mark_unit="m",
        )
        cls.fiber_cables = [
            FiberCable.objects.create(cable=Cable.objects.create(label=f"ML{index}"), fiber_cable_type=fct)
            for index in range(2)
        ]

        cls.planned = device("Planned")
        SplicePlan.objects.create(closure=cls.planned, name="MapLayers plan", status="draft")
        cls.entered = device("Entered", location=cls.location)
        for fiber_cable in cls.fiber_cables:
            ClosureCableEntry.objects.create(closure=cls.entered, fiber_cable=fiber_cable)
        cls.both = device("Both")
        SplicePlan.objects.create(closure=cls.both, name="MapLayers plan both", status="draft")
        ClosureCableEntry.objects.create(closure=cls.both, fiber_cable=cls.fiber_cables[0])
        cls.bare = device("Bare")

        cls.located_loop = SlackLoop.objects.create(
            fiber_cable=cls.fiber_cables[0], site=cls.site, location=cls.location, start_mark=100, end_mark=130
        )
        cls.site_loop = SlackLoop.objects.create(
            fiber_cable=cls.fiber_cables[1], site=cls.site, start_mark=200, end_mark=215
        )

    def _features(self, layer_name):
        body = superuser_client(f"maplayers-{layer_name}").get(GEO_URL.format(layer_name)).json()
        return {feature["properties"]["id"]: feature for feature in body["features"]}

    def _assert_at(self, feature, geometry):
        expected = to_leaflet(geometry)
        lon, lat = feature["geometry"]["coordinates"]
        self.assertAlmostEqual(lon, expected.x, places=6)
        self.assertAlmostEqual(lat, expected.y, places=6)

    def test_point_layers_resolve_location_before_site(self):
        for name in ("fms_splice_closures", "fms_slack_loops", "fms_fault_closures"):
            self.assertEqual(registry.get(name).geometry_field, ("location", "site"), name)

    def test_closure_layer_lists_closures_with_a_plan_or_a_cable_entry(self):
        """#100: a closure with cable entries but no splice plan yet is still a closure."""
        admin = user_with("maplayers-admin", [(Device, ["view"], None)])
        closures = registry.get("fms_splice_closures").queryset(SimpleNamespace(user=admin))
        self.assertEqual(
            sorted(closures.values_list("pk", flat=True)), sorted([self.planned.pk, self.entered.pk, self.both.pk])
        )

    def test_closure_layer_honours_device_permissions(self):
        scoped = user_with("maplayers-scoped", [(Device, ["view"], {"pk": self.planned.pk})])
        closures = registry.get("fms_splice_closures").queryset(SimpleNamespace(user=scoped))
        self.assertEqual(list(closures), [self.planned])

    def test_closure_pins_on_its_location_structure_else_the_site(self):
        features = self._features("fms_splice_closures")
        self._assert_at(features[self.entered.pk], self.structure.geometry)
        self._assert_at(features[self.planned.pk], self.site_geometry.geometry)
        self.assertEqual(features[self.entered.pk]["properties"]["location"], str(self.location))

    def test_slack_loop_pins_on_its_location_structure_else_the_site(self):
        features = self._features("fms_slack_loops")
        self._assert_at(features[self.located_loop.pk], self.structure.geometry)
        self._assert_at(features[self.site_loop.pk], self.site_geometry.geometry)

    def test_slack_loop_feature_carries_every_declared_field(self):
        """#100: the layer labelled loops by a "name" the model did not have, so popups were blank."""
        layer = registry.get("fms_slack_loops")
        properties = self._features("fms_slack_loops")[self.located_loop.pk]["properties"]
        self.located_loop.refresh_from_db()
        self.assertEqual(properties["name"], str(self.located_loop))
        declared = {*layer.popover_fields, *layer.detail.fields, layer.detail.label_field}
        self.assertEqual({field for field in declared if properties.get(field) is None}, set())
