import xml.etree.ElementTree as ET

from dcim.models import (
    Cable,
    Device,
    DeviceRole,
    DeviceType,
    Manufacturer,
    Module,
    ModuleBay,
    ModuleType,
    Site,
)
from django.test import TestCase

from netbox_fms.export import generate_drawio
from netbox_fms.models import FiberCable, FiberCableType, SplicePlan, SplicePlanEntry
from tests.conftest import connect_front_ports, land_strands, make_closure_with_tray, make_front_port, make_tray_module


class TestDrawioExport(TestCase):
    @classmethod
    def setUpTestData(cls):
        site = Site.objects.create(name="Exp Site", slug="exp-site")
        mfr = Manufacturer.objects.create(name="Exp Mfr", slug="exp-mfr")
        dt = DeviceType.objects.create(manufacturer=mfr, model="Closure", slug="exp-closure")
        role = DeviceRole.objects.create(name="Exp Role", slug="exp-role")
        cls.closure = Device.objects.create(name="C-Exp", site=site, device_type=dt, role=role)

        mt = ModuleType.objects.create(manufacturer=mfr, model="Tray")
        bay = ModuleBay.objects.create(device=cls.closure, name="Bay 1")
        cls.tray = Module.objects.create(device=cls.closure, module_bay=bay, module_type=mt)

        cls.fp1 = make_front_port(device=cls.closure, module=cls.tray, name="F1")
        cls.fp2 = make_front_port(device=cls.closure, module=cls.tray, name="F2")

    def test_generates_valid_xml(self):
        plan = SplicePlan.objects.create(closure=self.closure, name="Export Plan")
        SplicePlanEntry.objects.create(plan=plan, tray=self.tray, fiber_a=self.fp1, fiber_b=self.fp2)
        xml = generate_drawio(plan)
        assert xml.startswith(("<?xml", "<mxfile"))
        assert "mxGraphModel" in xml

    def test_empty_plan_generates_xml(self):
        plan = SplicePlan.objects.create(closure=self.closure, name="Empty Export Plan")
        xml = generate_drawio(plan)
        assert "mxGraphModel" in xml

    def test_contains_fiber_names(self):
        plan = SplicePlan.objects.create(closure=self.closure, name="Name Plan")
        SplicePlanEntry.objects.create(plan=plan, tray=self.tray, fiber_a=self.fp1, fiber_b=self.fp2)
        xml = generate_drawio(plan)
        assert "F1" in xml
        assert "F2" in xml

    def test_diff_annotations(self):
        """Entries to add should be annotated green in the export."""
        plan = SplicePlan.objects.create(closure=self.closure, name="Diff Plan")
        SplicePlanEntry.objects.create(plan=plan, tray=self.tray, fiber_a=self.fp1, fiber_b=self.fp2)
        xml = generate_drawio(plan)
        assert "#00CC00" in xml or "green" in xml.lower() or "strokeColor=#00" in xml

    def test_unassigned_bucket_gets_its_own_page(self):
        """Splices on device-level ports render on an "Unassigned tubes" page (issue #164)."""
        loose = make_front_port(self.closure, "F-Loose")
        plan = SplicePlan.objects.create(closure=self.closure, name="Unassigned Plan")
        SplicePlanEntry.objects.create(plan=plan, tray=self.tray, fiber_a=self.fp1, fiber_b=loose)
        xml = generate_drawio(plan)
        assert "Unassigned tubes" in xml
        assert "F-Loose" in xml


class TestDrawioSheet(TestCase):
    """Issue #271: the sheet has to open in draw.io with the splices drawn."""

    @classmethod
    def setUpTestData(cls):
        cls.rig = make_closure_with_tray("DIO", port_count=5)
        cls.closure, cls.tray = cls.rig.closure, cls.rig.tray
        cls.other_tray = make_tray_module(cls.closure, cls.tray.module_type, "Bay 2")
        cls.far = make_front_port(cls.closure, "DIO-Far", module=cls.other_tray)
        cls.plan = SplicePlan.objects.create(closure=cls.closure, name="DIO plan")

    def splice(self, port_a, port_b):
        SplicePlanEntry.objects.create(plan=self.plan, tray=port_a.module, fiber_a=port_a, fiber_b=port_b)

    def pages(self, plan=None):
        """{page name: its cells by id}, checked against what draw.io needs to draw a file."""
        mxfile = ET.fromstring(generate_drawio(plan or self.plan))  # noqa: S314 -- our own output
        assert mxfile.tag == "mxfile"
        pages = {}
        for diagram in mxfile.iterfind("diagram"):
            cells = diagram.findall("mxGraphModel/root/mxCell")
            by_id = {cell.get("id"): cell for cell in cells}
            assert len(by_id) == len(cells)
            assert by_id["0"].get("parent") is None and by_id["1"].get("parent") == "0"
            for cell in cells[2:]:
                assert cell.get("parent") == "1"
                geometry = cell.find("mxGeometry")
                assert geometry is not None and geometry.get("as") == "geometry"
                if cell.get("edge"):
                    assert geometry.get("relative") == "1"
                    assert {cell.get("source"), cell.get("target")} <= set(by_id)
                else:
                    assert cell.get("vertex") == "1"
                    assert {"x", "y", "width", "height"} <= set(geometry.keys())
            pages[diagram.get("name")] = by_id
        return pages

    def page(self, tray):
        return self.pages()[f"Tray: {tray}"]

    @staticmethod
    def edges(cells):
        return [
            (cells[c.get("source")], cells[c.get("target")], c.get("style")) for c in cells.values() if c.get("edge")
        ]

    @staticmethod
    def position(cell):
        geometry = cell.find("mxGeometry")
        return int(geometry.get("x")), int(geometry.get("y"))

    def test_splices_run_straight_between_two_columns(self):
        p1, p2, p3, p4, p5 = self.rig.ports
        self.splice(p1, p4)
        self.splice(p3, p2)
        cells = self.page(self.tray)
        edges = self.edges(cells)
        assert {frozenset((a.get("value"), b.get("value"))) for a, b, _style in edges} == {
            frozenset((p1.name, p4.name)),
            frozenset((p2.name, p3.name)),
        }
        for a, b, _style in edges:
            (xa, ya), (xb, yb) = self.position(a), self.position(b)
            assert ya == yb and xa != xb
        ports = [c for c in cells.values() if c.get("value", "").startswith("DIO-F")]
        assert len(ports) == 5
        assert len({self.position(c) for c in ports}) == 5

    def test_a_resplice_keeps_both_partners_across_from_the_fiber(self):
        p1, p2, p3, *_rest = self.rig.ports
        connect_front_ports(p1, p2)
        self.splice(p1, p3)
        cells = self.page(self.tray)
        x = {c.get("value"): self.position(c)[0] for c in cells.values() if c.get("vertex")}
        assert x[p2.name] == x[p3.name] != x[p1.name]
        assert len(self.edges(cells)) == 2

    def test_a_splice_between_two_trays_is_on_both_pages(self):
        near = self.rig.ports[0]
        self.splice(near, self.far)
        for tray, own, foreign in ((self.tray, near, self.far), (self.other_tray, self.far, near)):
            ((a, b, _style),) = self.edges(self.page(tray))
            assert a.get("value") == own.name
            assert b.get("value") == f"{foreign.name} ({foreign.module})"

    def test_both_ends_of_a_cable_carry_the_strand_color(self):
        fct = FiberCableType.objects.create(
            manufacturer=self.rig.mfr, model="DIO-2F", strand_count=2, construction="tight_buffer"
        )
        cable = FiberCable.objects.create(cable=Cable.objects.create(), fiber_cable_type=fct)
        land_strands(cable, self.rig.ports[:2])
        land_strands(cable, self.rig.ports[2:4], fk="front_port_b")
        styles = {c.get("value"): c.get("style") for c in self.page(self.tray).values()}
        colors = list(cable.fiber_strands.order_by("position").values_list("color", flat=True))
        for port, color in zip(self.rig.ports[:4], colors * 2, strict=True):
            assert f"fillColor=#{color}" in styles[port.name]

    def test_a_strand_without_a_color_is_drawn_like_a_port_without_a_strand(self):
        fct = FiberCableType.objects.create(
            manufacturer=self.rig.mfr, model="DIO-1F", strand_count=1, construction="tight_buffer"
        )
        cable = FiberCable.objects.create(cable=Cable.objects.create(), fiber_cable_type=fct)
        land_strands(cable, self.rig.ports[:1])
        cable.fiber_strands.update(color="")
        styles = {c.get("value"): c.get("style") for c in self.page(self.tray).values()}
        assert styles[self.rig.ports[0].name] == styles[self.rig.ports[1].name]

    def test_a_closure_without_trays_gives_an_empty_page(self):
        bare = SplicePlan.objects.create(
            closure=Device.objects.create(
                name="DIO-Bare", site=self.rig.site, device_type=self.rig.device_type, role=self.rig.role
            ),
            name="DIO bare",
        )
        assert list(self.pages(bare)) == ["DIO bare"]
