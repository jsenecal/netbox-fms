"""Inserting a slack loop into a splice closure: the cut, its live splices and what follows the halves (#221)."""

from decimal import Decimal

from dcim.models import Cable, CablePath, CableTermination, FrontPort, Interface, RearPort, Site
from dcim.utils import object_to_path_node
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from netbox_fms.choices import FiberCircuitStatusChoices, FiberFaultLocatedAtStatusChoices, SplicePlanStatusChoices
from netbox_fms.forms import InsertSlackLoopForm
from netbox_fms.models import (
    ClosureCableEntry,
    FiberCable,
    FiberCircuit,
    FiberFault,
    PathAnalysisQueue,
    RouteChangeAuthorization,
    SlackLoop,
    SplicePlan,
    SplicePlanEntry,
)
from netbox_fms.repair import insert_slack_loop_into_closure
from netbox_fms.repair_place import NOTE_DISTANCE_LOST, Cut, move_fault
from tests.conftest import (
    REPAIR_GRANTS,
    analyzed_path,
    assign_strand_path,
    connect_front_ports,
    create_fault_with_location,
    make_closure,
    make_front_port,
    make_mapped_rear_ports,
    make_strand_path,
    make_tray_module,
    make_tray_type,
    make_x_to_y_cable,
    ui_client_with,
)


class InsertionWorld:
    """An X-to-Y cable (marks 100-900, 800 m) with a slack loop at 300-330 and a closure to cut it into."""

    PREFIX = None

    @classmethod
    def setUpTestData(cls):
        cls.pair = make_x_to_y_cable(cls, cls.PREFIX)
        cls.closure = make_closure(f"{cls.PREFIX}C").closure
        cls.site = Site.objects.create(name=f"{cls.PREFIX}-Loop-Site", slug=f"{cls.PREFIX.lower()}-loop-site")
        cls.loop = SlackLoop.objects.create(fiber_cable=cls.fc, site=cls.site, start_mark=300, end_mark=330)

    @classmethod
    def add_tray_ports(cls):
        """Closure rear ports for both halves, their front ports on one splice tray."""
        cls.a_rps, _ = make_mapped_rear_ports(cls.closure, ["SA1", "SA2"], "{rp}-{i}", positions=6)
        cls.b_rps, _ = make_mapped_rear_ports(cls.closure, ["SB1", "SB2"], "{rp}-{i}", positions=6)
        cls.tray = make_tray_module(cls.closure, make_tray_type(cls.pair.mfr, f"{cls.PREFIX} Tray"), "Bay 1")
        FrontPort.objects.filter(device=cls.closure).update(module=cls.tray)

    def insert(self, **kwargs):
        result = insert_slack_loop_into_closure(self.loop, self.closure, self.a_rps, self.b_rps, **kwargs)
        self.fc.refresh_from_db()
        self.fc.cable.refresh_from_db()
        return result


class TestInsertSlackLoop(InsertionWorld, TestCase):
    PREFIX = "SLI"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.add_tray_ports()

    def test_the_loop_is_the_cut_and_the_original_is_the_a_half(self):
        cable_pk, y_rear_ports = self.fc.cable_id, set(self.fc.cable.b_terminations)
        result = self.insert()
        tail = result.fiber_cable_b
        assert (result.fiber_cable_a.pk, self.fc.cable_id) == (self.fc.pk, cable_pk)
        assert set(self.fc.cable.b_terminations) == set(self.a_rps)
        assert (set(tail.cable.a_terminations), set(tail.cable.b_terminations)) == (set(self.b_rps), y_rear_ports)
        assert (self.fc.start_mark, self.fc.end_mark, self.fc.cable.length) == (100, 300, 200)
        assert (tail.start_mark, tail.end_mark, tail.cable.length) == (330, 900, 570)
        assert not SlackLoop.objects.filter(pk=self.loop.pk).exists()
        assert set(ClosureCableEntry.objects.filter(closure=self.closure).values_list("fiber_cable", flat=True)) == {
            self.fc.pk,
            tail.pk,
        }

    def test_splices_are_live_and_netbox_traces_through_them(self):
        ends = []
        for device, field in ((self.x, "front_port_a"), (self.y, "front_port_b")):
            interface = Interface.objects.create(device=device, name="SLI-xe0", type="10gbase-x-sfpp")
            Cable(
                a_terminations=[interface], b_terminations=[getattr(self.fc.fiber_strands.get(position=1), field)]
            ).save()
            ends.append(interface)
        self.insert()
        ends[0].refresh_from_db()
        path = CablePath.objects.get(pk=ends[0]._path_id)
        assert path.is_complete
        assert path.destinations == [ends[1]]
        closure_ports = FrontPort.objects.filter(device=self.closure)
        assert sum(object_to_path_node(port) in path._nodes for port in closure_ports) == 2
        assert closure_ports.filter(cable__isnull=False).count() == 24

    def test_a_new_archived_plan_records_the_joints_and_flags_express(self):
        earlier = SplicePlan.objects.create(
            closure=self.closure, name="Earlier work", status=SplicePlanStatusChoices.ARCHIVED
        )
        result = self.insert(express_strand_positions={7})
        assert result.plan != earlier
        assert (result.plan.status, result.unrecorded) == (SplicePlanStatusChoices.ARCHIVED, 0)
        left = dict(result.fiber_cable_a.fiber_strands.values_list("position", "front_port_b"))
        right = dict(result.fiber_cable_b.fiber_strands.values_list("position", "front_port_a"))
        entries = SplicePlanEntry.objects.filter(plan=result.plan)
        assert {(e.fiber_a_id, e.fiber_b_id) for e in entries} == {(left[p], right[p]) for p in range(1, 13)}
        assert [e.fiber_a_id for e in entries if e.is_express] == [left[7]]
        assert {e.tray_id for e in entries} == {self.tray.pk}
        assert not earlier.entries.exists()

    def test_every_refusal_arrives_at_once_and_nothing_is_written(self):
        SplicePlan.objects.create(closure=self.closure, name="In progress")
        SlackLoop.objects.filter(pk=self.loop.pk).update(end_mark=950)
        self.loop.refresh_from_db()
        cables = Cable.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            self.insert()
        messages = " ".join(ctx.exception.messages)
        assert "active splice plan" in messages
        assert "outside the cable's marks" in messages
        assert Cable.objects.count() == cables
        assert SlackLoop.objects.filter(pk=self.loop.pk).exists()

    def test_other_loops_follow_the_half_they_lie_on(self):
        before = SlackLoop.objects.create(fiber_cable=self.fc, site=self.site, start_mark=150, end_mark=160)
        after = SlackLoop.objects.create(fiber_cable=self.fc, site=self.site, start_mark=500, end_mark=520)
        tail = self.insert().fiber_cable_b
        before.refresh_from_db()
        after.refresh_from_db()
        assert before.fiber_cable == self.fc
        assert (after.fiber_cable, after.start_mark, after.end_mark) == (tail, 500, 520)

    def test_open_faults_follow_the_half_they_lie_on(self):
        strands = self.fc.fiber_strands.filter(position__in=(2, 7))
        near = create_fault_with_location(fiber_cable=self.fc, distance_from_a=Decimal(100))
        # An OTDR-estimated fault 430 m out, on two strands: 200 m into the B half.
        far = create_fault_with_location(
            fiber_cable=self.fc,
            otdr_origin=self.x,
            otdr_distance=Decimal(430),
            otdr_strand=strands[0],
            distance_from_a=Decimal(430),
            located_at_status=FiberFaultLocatedAtStatusChoices.ESTIMATED,
        )
        far.strands.set(strands)
        at_y = create_fault_with_location(fiber_cable=self.fc, located_at=self.y)
        unlocated = FiberFault.objects.create(fiber_cable=self.fc)
        resolved = create_fault_with_location(fiber_cable=self.fc, distance_from_a=Decimal(600), status="resolved")

        tail = self.insert().fiber_cable_b

        on_cable = dict(FiberFault.objects.values_list("pk", "fiber_cable"))
        assert [on_cable[f.pk] for f in (near, unlocated, resolved)] == [self.fc.pk] * 3
        assert [on_cable[f.pk] for f in (far, at_y)] == [tail.pk] * 2
        far.refresh_from_db()
        # Re-based, and not re-estimated: the OTDR evidence is untouched and still names the shot strand.
        assert (far.distance_from_a, far.located_at_status) == (200, FiberFaultLocatedAtStatusChoices.ESTIMATED)
        assert (far.otdr_strand, far.otdr_distance, far.otdr_origin) == (strands[0], 430, self.x)
        assert set(far.strands.all()) == set(tail.fiber_strands.filter(position__in=(2, 7)))

        # A distance that cannot be re-based (the cut is known by its mark only) is dropped with a note.
        move_fault(near, tail, Cut(mark=Decimal(330)))
        near.refresh_from_db()
        assert (near.fiber_cable, near.distance_from_a, near.estimate_note) == (tail, None, NOTE_DISTANCE_LOST)

    def test_riding_circuits_are_authorized_by_the_plan(self):
        circuit = FiberCircuit.objects.create(name="SLI-C", strand_count=1, status=FiberCircuitStatusChoices.ACTIVE)
        assign_strand_path(circuit, make_strand_path(self.fc.fiber_strands.get(position=1)))
        plan = self.insert().plan
        authorization = RouteChangeAuthorization.objects.get(circuit=circuit)
        assert authorization.source_type == ContentType.objects.get_for_model(SplicePlan)
        assert authorization.source_id == plan.pk

    def test_a_protected_jumper_on_the_riding_route_is_left_in_place(self):
        """#241 protects the jumpers of an assigned route; the cut adopts the far ports, so it deletes none."""
        strand = self.fc.fiber_strands.get(position=1)
        jumper = connect_front_ports(strand.front_port_b, make_front_port(self.y, "SLI-JUMP"))
        circuit = FiberCircuit.objects.create(name="SLI-J", strand_count=1, status=FiberCircuitStatusChoices.ACTIVE)
        path = analyzed_path(strand)
        assign_strand_path(circuit, path)
        assert path.via_cables.filter(cable=jumper).exists()
        ends = set(CableTermination.objects.filter(cable=jumper).values_list("termination_id", flat=True))
        self.insert()
        assert set(CableTermination.objects.filter(cable=jumper).values_list("termination_id", flat=True)) == ends
        assert RouteChangeAuthorization.objects.filter(circuit=circuit).exists()

    def test_the_whole_insertion_queues_each_device_once(self):
        """#226: thousands of saves, one queue row per device, all with the repair reason."""
        with self.captureOnCommitCallbacks(execute=True):
            self.insert()
        rows = sorted(PathAnalysisQueue.objects.values_list("device_id", "reason"))
        assert rows == sorted((device.pk, "repair") for device in (self.x, self.closure, self.y))


class TestInsertSlackLoopProvisioned(InsertionWorld, TestCase):
    """Without given rear ports the closure gets fresh splice ports for both halves."""

    PREFIX = "SLP"

    def insert(self):
        return insert_slack_loop_into_closure(self.loop, self.closure)

    def test_fresh_ports_are_routed_to_trays_so_the_plan_can_record_them(self):
        tray = make_tray_module(self.closure, make_tray_type(self.pair.mfr, "SLP Tray"), "Bay 1")
        result = self.insert()
        assert result.unrecorded == 0
        assert set(result.plan.entries.values_list("tray", flat=True)) == {tray.pk}
        assert result.plan.entries.count() == 12

    def test_splices_outside_any_tray_are_live_but_counted_as_unrecorded(self):
        result = self.insert()
        assert (result.unrecorded, result.plan.entries.count()) == (12, 0)
        spliced = CableTermination.objects.filter(_device=self.closure, termination_type__model="frontport")
        assert spliced.count() == 24


class TestSlackLoopInsertView(InsertionWorld, TestCase):
    PREFIX = "SLV"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.add_tray_ports()
        cls.url = reverse("plugins:netbox_fms:slackloop_insert", kwargs={"pk": cls.loop.pk})
        cls.data = {
            "closure": cls.closure.pk,
            "a_side_rear_ports": [rp.pk for rp in cls.a_rps],
            "b_side_rear_ports": [rp.pk for rp in cls.b_rps],
            "express_strand_positions": "7",
        }

    def client_for(self, username):
        from dcim.models import Device

        grants = [
            *REPAIR_GRANTS,
            (RearPort, ["view"], None),
            (SlackLoop, ["view", "delete"], None),
            (Device, ["view", "change"], None),
            (SplicePlan, ["view"], None),
        ]
        return ui_client_with(username, grants)

    def test_post_inserts_and_lands_on_the_archived_plan(self):
        response = self.client_for("slv-ok").post(self.url, self.data)
        plan = SplicePlan.objects.get(closure=self.closure)
        assert response.status_code == 302
        assert response.url == plan.get_absolute_url()
        assert plan.entries.filter(is_express=True).count() == 1

    def test_post_shows_a_refusal_and_changes_nothing(self):
        SplicePlan.objects.create(closure=self.closure, name="In progress")
        response = self.client_for("slv-refused").post(self.url, self.data)
        assert response.status_code == 200
        assert "active splice plan" in " ".join(response.context["form"].non_field_errors())
        assert SlackLoop.objects.filter(pk=self.loop.pk).exists()


class TestSlackLoopInsertPermissions(TestCase):
    # Repair grants plus what the insertion form looks up (closure rear ports).
    FULL_GRANTS = [*REPAIR_GRANTS, (RearPort, ["view"], None)]

    @classmethod
    def setUpTestData(cls):
        make_x_to_y_cable(cls, "SLPM")
        site = Site.objects.create(name="SLPM-Loop-Site", slug="slpm-loop-site")
        cls.loop = SlackLoop.objects.create(fiber_cable=cls.fc, site=site, start_mark=300, end_mark=330)
        cls.url = reverse("plugins:netbox_fms:slackloop_insert", kwargs={"pk": cls.loop.pk})

    def test_slack_loop_insert_requires_repair_permissions(self):
        client = ui_client_with(
            "slpm-nocable", [(FiberCable, ["view", "change", "add"], None), (SlackLoop, ["view"], None)]
        )
        assert client.get(self.url).status_code == 403
        assert client.post(self.url, {}).status_code == 403

    def test_slack_loop_insert_requires_delete_on_the_slack_loop(self):
        client = ui_client_with("slpm-nodelete", [*self.FULL_GRANTS, (SlackLoop, ["view"], None)])
        assert client.get(self.url).status_code == 403
        assert client.post(self.url, {}).status_code == 403
        assert SlackLoop.objects.filter(pk=self.loop.pk).exists()

    def grants(self):
        return [*self.FULL_GRANTS, (SlackLoop, ["view", "delete"], None)]

    def test_slack_loop_insert_page_names_the_cable(self):
        response = ui_client_with("slpm-page", self.grants()).get(self.url)
        assert isinstance(response.context["form"], InsertSlackLoopForm)
        assert str(self.fc).encode() in response.content

    def test_slack_loop_insert_rejects_a_closure_the_user_may_not_change(self):
        cables = Cable.objects.count()
        response = ui_client_with("slpm-closure", self.grants()).post(self.url, {"closure": self.x.pk})
        assert response.status_code == 200
        assert "closure" in response.context["form"].errors
        assert SlackLoop.objects.filter(pk=self.loop.pk).exists()
        assert Cable.objects.count() == cables
