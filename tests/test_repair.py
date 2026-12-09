"""The plant primitives that cut a fiber cable at a closure, and the repair permission gate (netbox_fms.repair)."""

from decimal import Decimal

from dcim.models import CableTermination, FrontPort, RearPort
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.test import TestCase

from netbox_fms.models import (
    ClosureCableEntry,
    FiberCable,
    FiberFault,
    FiberStrand,
    TubeAssignment,
)
from netbox_fms.repair import check_split, fiber_cable_to_repair, reterminate_end, split_cable
from netbox_fms.repair_place import Cut
from tests.conftest import (
    REPAIR_GRANTS,
    connect_front_ports,
    make_closure,
    make_front_port,
    make_mapped_rear_ports,
    make_tray_module,
    make_tray_type,
    make_x_to_y_cable,
    user_with,
)


def _end_rear_ports(cable, end):
    return {t.termination for t in CableTermination.objects.filter(cable=cable, cable_end=end)}


class SplitCableTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        pair = make_x_to_y_cable(cls, "SPLT")
        cls.closure = make_closure("SPLTC").closure
        cls.jumper_port = make_front_port(cls.y, "SPLT-JUMP")
        cls.jumper = connect_front_ports(cls.fc.fiber_strands.get(position=1).front_port_b, cls.jumper_port)
        tray = make_tray_module(cls.y, make_tray_type(pair.mfr, "SPLT Tray"), "Bay 1")
        cls.assignment = TubeAssignment.objects.create(
            closure=cls.y, tray=tray, buffer_tube=cls.fc.buffer_tubes.get(position=2), position=1
        )

    def setUp(self):
        self.y_ports = dict(self.fc.fiber_strands.values_list("position", "front_port_b"))
        self.x_ports = dict(self.fc.fiber_strands.values_list("position", "front_port_a"))
        self.y_rear_ports = _end_rear_ports(self.fc.cable, "B")

    def split(self, **kwargs):
        new_fc = split_cable(self.fc, self.closure, **kwargs)
        self.fc.refresh_from_db()
        self.fc.cable.refresh_from_db()
        return new_fc

    def test_old_record_keeps_a_end_and_moves_b_end_to_closure(self):
        cable_pk, fc_pk = self.fc.cable.pk, self.fc.pk
        self.split()
        assert (self.fc.cable.pk, self.fc.pk) == (cable_pk, fc_pk)
        assert {rp.device for rp in _end_rear_ports(self.fc.cable, "A")} == {self.x}
        assert {rp.device for rp in _end_rear_ports(self.fc.cable, "B")} == {self.closure}
        for strand in self.fc.fiber_strands.select_related("front_port_b"):
            assert strand.front_port_a_id == self.x_ports[strand.position]
            assert strand.front_port_b.device == self.closure

    def test_new_piece_adopts_y_ports(self):
        new_fc = self.split()
        assert {rp.device for rp in _end_rear_ports(new_fc.cable, "A")} == {self.closure}
        assert _end_rear_ports(new_fc.cable, "B") == self.y_rear_ports
        new_strands = {s.position: s for s in new_fc.fiber_strands.select_related("front_port_a")}
        assert {p: s.front_port_b_id for p, s in new_strands.items()} == self.y_ports
        assert all(s.front_port_a.device == self.closure for s in new_strands.values())
        jumper_ends = set(CableTermination.objects.filter(cable=self.jumper).values_list("termination_id", flat=True))
        assert jumper_ends == {self.y_ports[1], self.jumper_port.pk}

    def test_adopts_y_ports_across_tubes_by_global_position(self):
        new_fc = self.split()
        strand_7 = new_fc.fiber_strands.get(position=7)
        assert strand_7.buffer_tube.position == 2
        assert strand_7.front_port_b_id == self.y_ports[7]

    def test_moves_y_gland_and_tube_assignment(self):
        ClosureCableEntry.objects.filter(closure=self.y).update(entrance_label="G4", notes="north wall")
        tray_ports = set(FrontPort.objects.filter(module=self.assignment.tray).values_list("pk", flat=True))
        new_fc = self.split()
        entry = ClosureCableEntry.objects.get(closure=self.y)
        assert (entry.fiber_cable, entry.entrance_label, entry.notes) == (new_fc, "G4", "north wall")
        self.assignment.refresh_from_db()
        assert self.assignment.buffer_tube == new_fc.buffer_tubes.get(position=2)
        assert tray_ports == {self.y_ports[p] for p in range(7, 13)}
        assert set(FrontPort.objects.filter(module=self.assignment.tray).values_list("pk", flat=True)) == tray_ports
        assert set(ClosureCableEntry.objects.filter(closure=self.closure).values_list("fiber_cable", flat=True)) == {
            self.fc.pk,
            new_fc.pk,
        }

    def test_metadata_and_marks_split(self):
        new_fc = self.split()
        assert (new_fc.serial_number, self.fc.serial_number) == ("S1", "S1")
        assert (new_fc.cable.length, self.fc.cable.length) == (None, None)
        assert (new_fc.cable.type, new_fc.cable.label) == ("smf-os2", "SPLT")
        assert (self.fc.start_mark, self.fc.end_mark) == (Decimal(100), None)
        assert (new_fc.start_mark, new_fc.end_mark) == (None, Decimal(900))

    def test_cut_positions_give_the_pieces_their_marks_and_lengths(self):
        new_fc = self.split(
            cut=Cut(mark=Decimal(300), distance_m=Decimal(200)), resume=Cut(mark=Decimal(330), distance_m=Decimal(230))
        )
        assert (self.fc.start_mark, self.fc.end_mark, self.fc.cable.length) == (100, 300, 200)
        assert (new_fc.start_mark, new_fc.end_mark, new_fc.cable.length) == (330, 900, 570)
        assert (self.fc.cable.length_unit, new_fc.cable.length_unit) == ("m", "m")

    def test_port_names_are_write_once(self):
        """Adopted ports keep the names they were created with; the new piece's own ports are named for it."""
        y_names = dict(FrontPort.objects.filter(device=self.y).values_list("pk", "name"))
        new_fc = self.split()
        assert dict(FrontPort.objects.filter(device=self.y).values_list("pk", "name")) == y_names
        old_at_closure = set(self.fc.fiber_strands.values_list("front_port_b__name", flat=True))
        new_at_closure = set(new_fc.fiber_strands.values_list("front_port_a__name", flat=True))
        assert all(str(self.fc.cable.pk) in name for name in old_at_closure)
        assert all(str(new_fc.cable.pk) in name for name in new_at_closure)
        assert not old_at_closure & new_at_closure

    def test_reterminate_end_a_frees_the_a_end_ports(self):
        x_rear_ports = _end_rear_ports(self.fc.cable, "A")
        freed = reterminate_end(self.fc, "A", self.closure)
        assert (freed.device, set(freed.rear_ports), freed.front_port_ids) == (self.x, x_rear_ports, self.x_ports)
        assert {rp.device for rp in _end_rear_ports(self.fc.cable, "A")} == {self.closure}
        assert _end_rear_ports(self.fc.cable, "B") == self.y_rear_ports
        for strand in self.fc.fiber_strands.select_related("front_port_a"):
            assert strand.front_port_a.device == self.closure
            assert strand.front_port_b_id == self.y_ports[strand.position]

    def test_faults_stay_on_old_record(self):
        fault = FiberFault.objects.create(fiber_cable=self.fc)
        self.split()
        fault.refresh_from_db()
        assert fault.fiber_cable_id == self.fc.pk

    def test_refuses_unlinked_strand(self):
        strand = self.fc.fiber_strands.get(position=3)
        FiberStrand.objects.filter(pk=strand.pk).update(front_port_b=None)
        with self.assertRaises(ValidationError) as ctx:
            split_cable(self.fc, self.closure)
        assert any(strand.name in message for message in ctx.exception.messages)
        assert _end_rear_ports(self.fc.cable, "B") == self.y_rear_ports

    def test_refuses_bad_closure(self):
        for closure in (self.x, self.y, self.closure.site):
            with self.subTest(closure=closure), self.assertRaises(ValidationError):
                split_cable(self.fc, closure)
        self.split()
        with self.assertRaises(ValidationError) as ctx:
            split_cable(self.fc, self.closure)
        assert any("already terminates" in message for message in ctx.exception.messages)

    def test_refuses_cable_not_on_device_rear_ports(self):
        jumper_fc = FiberCable.objects.create(cable=self.jumper, fiber_cable_type=self.fc.fiber_cable_type)
        with self.assertRaises(ValidationError) as ctx:
            check_split(jumper_fc, self.closure)
        assert any("rear ports" in message for message in ctx.exception.messages)

    def test_given_rear_ports_are_adopted(self):
        a_rps, a_fps = make_mapped_rear_ports(self.closure, ["GA1", "GA2"], "{rp}-{i}", positions=6)
        b_rps, b_fps = make_mapped_rear_ports(self.closure, ["GB1", "GB2"], "{rp}-{i}", positions=6)
        short_rps, _ = make_mapped_rear_ports(self.closure, ["GS1"], "{rp}-{i}", positions=6)
        foreign_rps, _ = make_mapped_rear_ports(self.x, ["GX1", "GX2"], "{rp}-{i}", positions=6)
        for a_side in (short_rps, foreign_rps):
            with self.subTest(a_side=a_side), self.assertRaises(ValidationError):
                split_cable(self.fc, self.closure, a_side_rear_ports=a_side, b_side_rear_ports=b_rps)
        new_fc = self.split(a_side_rear_ports=a_rps, b_side_rear_ports=b_rps)
        old_b = list(self.fc.fiber_strands.order_by("position").values_list("front_port_b", flat=True))
        new_a = list(new_fc.fiber_strands.order_by("position").values_list("front_port_a", flat=True))
        assert old_b == [fp.pk for fp in a_fps]
        assert new_a == [fp.pk for fp in b_fps]
        assert _end_rear_ports(self.fc.cable, "B") == set(a_rps)
        assert _end_rear_ports(new_fc.cable, "A") == set(b_rps)
        assert not RearPort.objects.filter(device=self.closure).exclude(name__startswith="G").exists()

    def test_refuses_given_rear_ports_with_position_gap(self):
        b_rps, _ = make_mapped_rear_ports(self.closure, ["GB1", "GB2"], "{rp}-{i}", positions=6)
        gap_rps, _ = make_mapped_rear_ports(self.closure, ["GG1", "GG2"], "{rp}-{i}", positions=6)
        # 12 mapped front ports in all, but at global positions 1-6 and 9-14.
        RearPort.objects.filter(pk__in=[rp.pk for rp in gap_rps]).update(positions=8)
        gap_rps = list(RearPort.objects.filter(pk__in=[rp.pk for rp in gap_rps]).order_by("name"))
        with self.assertRaises(ValidationError) as ctx:
            split_cable(self.fc, self.closure, a_side_rear_ports=gap_rps, b_side_rear_ports=b_rps)
        assert any("1-12" in message for message in ctx.exception.messages)
        assert _end_rear_ports(self.fc.cable, "B") == self.y_rear_ports

    def test_given_rear_port_failures_arrive_together(self):
        foreign_rps, _ = make_mapped_rear_ports(self.x, ["GX1", "GX2"], "{rp}-{i}", positions=6)
        short_rps, _ = make_mapped_rear_ports(self.closure, ["GS1"], "{rp}-{i}", positions=6)
        with self.assertRaises(ValidationError) as ctx:
            split_cable(self.fc, self.closure, a_side_rear_ports=foreign_rps, b_side_rear_ports=short_rps)
        messages = ctx.exception.messages
        assert any(message.startswith("Every A-side rear port") for message in messages)
        assert any(message.startswith("The B-side rear ports") for message in messages)


class RepairPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_x_to_y_cable(cls, "RPRM")

    def test_each_grant_is_required(self):
        """Dropping any one grant, the splice plan approval included, denies the repair."""
        for index, (model, _actions, _constraints) in enumerate(REPAIR_GRANTS[1:], start=1):
            grants = [grant for i, grant in enumerate(REPAIR_GRANTS) if i != index]
            with self.subTest(missing=model.__name__), self.assertRaises(PermissionDenied):
                fiber_cable_to_repair(user_with(f"rprm-no-{index}", grants), self.fc.pk)

    def test_requires_change_on_this_cable(self):
        grants = [(FiberCable, ["view", "add"], None), (FiberCable, ["change"], {"pk": 0}), *REPAIR_GRANTS[1:]]
        with self.assertRaises(PermissionDenied):
            fiber_cable_to_repair(user_with("rprm-constrained", grants), self.fc.pk)

    def test_hides_unviewable_cable(self):
        grants = [(FiberCable, ["view", "change", "add"], {"pk": 0}), *REPAIR_GRANTS[1:]]
        with self.assertRaises(Http404):
            fiber_cable_to_repair(user_with("rprm-hidden", grants), self.fc.pk)

    def test_allows_full_grant(self):
        assert fiber_cable_to_repair(user_with("rprm-full", REPAIR_GRANTS), self.fc.pk) == self.fc
