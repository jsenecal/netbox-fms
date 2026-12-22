from unittest.mock import patch

from dcim.models import Device
from django.contrib.gis.db.models import LineStringField
from django.core.exceptions import FieldDoesNotExist
from django.test import TestCase
from netbox_pathways.models import Pathway

from netbox_fms.pathways_compat import cable_segment, pathway_geometry_field
from tests.conftest import make_cable_between, make_infra, make_route


class TestPathwaysCompat(TestCase):
    @classmethod
    def setUpTestData(cls):
        site, _mfr, dt, role = make_infra("PwCompat")
        device = Device.objects.create(name="PwCompat-1", site=site, device_type=dt, role=role)
        cls.cable = make_cable_between("PwC", device, device)

    def test_cable_segment_with_pathway(self):
        segment = make_route(self.cable, [100.0])[0]

        self.assertEqual(cable_segment(segment.pk).pathway.pk, segment.pathway_id)

    def test_absent_pathways_returns_none(self):
        segment = make_route(self.cable, [100.0])[0]
        with patch("netbox_fms.pathways_compat.pathways_installed", return_value=False):
            self.assertIsNone(cable_segment(segment.pk))

    def test_pathway_geometry_field_names_the_installed_line_field(self):
        self.assertIsInstance(Pathway._meta.get_field(pathway_geometry_field()), LineStringField)

    def test_pathway_geometry_field_on_either_side_of_the_rename(self):
        for get_field, expected in ((lambda name: None, "geometry"), (FieldDoesNotExist, "path")):
            with self.subTest(expected=expected), patch.object(Pathway._meta, "get_field", side_effect=get_field):
                self.assertEqual(pathway_geometry_field(), expected)
