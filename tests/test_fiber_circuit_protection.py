from unittest.mock import patch

from dcim.models import Cable, Device, FrontPort, Interface, PortMapping, RearPort
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import ProtectedError
from django.test import TestCase

from netbox_fms.choices import FiberCircuitStatusChoices, SplicePlanStatusChoices
from netbox_fms.models import (
    FiberCable,
    FiberCableType,
    FiberCircuit,
    FiberStrandPath,
    FiberStrandPathHop,
    FiberStrandPathViaCable,
    SplicePlan,
    SplicePlanEntry,
)
from netbox_fms.services import (
    PlanNotApplicable,
    apply_diff,
    create_closure_cable,
    protecting_assignments,
    protecting_circuits_by_front_port,
)
from netbox_fms.signals import fms_protection_bypass
from tests.conftest import (
    analyzed_path,
    assign_strand_path,
    connect_front_ports,
    make_authed_client,
    make_closure_pair,
    make_infra,
    make_patched_route,
    make_provider_circuit,
    make_strand_path,
    make_tray_module,
    make_tray_type,
)


class TestProviderCircuitProjection(TestCase):
    """provider_circuits mirrors the provider-circuit hops of active assignments (issue #135)."""

    @classmethod
    def setUpTestData(cls):
        span = make_provider_circuit("Proj")
        cls.span = span
        _site, mfr, _dt, _role = make_infra("Proj")
        fct = FiberCableType.objects.create(manufacturer=mfr, model="PJ-1", strand_count=1, construction="tight_buffer")
        fc = FiberCable.objects.create(cable=Cable.objects.create(), fiber_cable_type=fct)
        cls.path = make_strand_path(
            fc.fiber_strands.get(), Cable.objects.create(), span.circuit, Cable.objects.create()
        )
        cls.fc = FiberCircuit.objects.create(name="Proj-FC", status=FiberCircuitStatusChoices.ACTIVE, strand_count=1)

    def test_sync_populates_from_the_hops(self):
        assign_strand_path(self.fc, self.path)
        self.fc.sync_provider_circuits()
        assert list(self.fc.provider_circuits.all()) == [self.span.circuit]

    def test_decommission_empties_and_reactivation_repopulates(self):
        assign_strand_path(self.fc, self.path)
        self.fc.status = FiberCircuitStatusChoices.DECOMMISSIONED
        self.fc.save()
        assert self.fc.provider_circuits.count() == 0
        self.fc.status = FiberCircuitStatusChoices.ACTIVE
        self.fc.save()
        assert list(self.fc.provider_circuits.all()) == [self.span.circuit]

    def test_unassigning_resyncs_the_projection(self):
        assignment = assign_strand_path(self.fc, self.path)
        self.fc.sync_provider_circuits()
        assignment.delete()
        assert self.fc.provider_circuits.count() == 0


class TestProtectionLookups(TestCase):
    """Every reference type the protecting endpoint accepts resolves to the assignment that carries it.

    Rear ports and splice entries are not stored hops; they protect through
    the front ports the assigned strands land on.
    """

    @classmethod
    def setUpTestData(cls):
        pair = make_closure_pair("PL")
        fct = FiberCableType.objects.create(
            manufacturer=pair.mfr, model="PL-2", strand_count=2, construction="tight_buffer"
        )
        fc, _ = create_closure_cable(device_a=pair.dev_a, device_b=pair.dev_b, fiber_cable_type=fct)
        cls.s1, cls.s2 = list(fc.fiber_strands.order_by("position"))
        plan = SplicePlan.objects.create(closure=pair.dev_b, name="PL plan", status=SplicePlanStatusChoices.ARCHIVED)
        tray = make_tray_module(pair.dev_b, make_tray_type(pair.mfr, "PL Tray"), "Bay 1")
        cls.entry = SplicePlanEntry.objects.create(
            plan=plan, tray=tray, fiber_a=cls.s1.front_port_b, fiber_b=cls.s2.front_port_b
        )
        cls.rear_port = PortMapping.objects.get(front_port=cls.s1.front_port_a).rear_port
        cls.circuit = FiberCircuit.objects.create(name="PL-C", status=FiberCircuitStatusChoices.ACTIVE, strand_count=1)
        cls.assignment = assign_strand_path(cls.circuit, make_strand_path(cls.s1, end_a=cls.s1.front_port_a))
        gone = FiberCircuit.objects.create(
            name="PL-gone", status=FiberCircuitStatusChoices.DECOMMISSIONED, strand_count=1
        )
        assign_strand_path(gone, make_strand_path(cls.s2), active=False)

    def test_each_reference_type_resolves_through_the_assignment(self):
        for reference, ref_id in (
            ("fiber_strand", self.s1.pk),
            ("cable", self.s1.fiber_cable.cable_id),
            ("front_port", self.s1.front_port_b_id),
            ("rear_port", self.rear_port.pk),
            ("splice_entry", self.entry.pk),
        ):
            found = list(protecting_assignments(reference, [ref_id]))
            assert found == [self.assignment], reference

    def test_inactive_and_decommissioned_assignments_protect_nothing(self):
        assert list(protecting_assignments("fiber_strand", [self.s2.pk])) == []
        assert protecting_circuits_by_front_port([self.s2.front_port_a_id, self.s2.front_port_b_id]) == {}
        assert protecting_circuits_by_front_port([]) == {}

    def test_applying_a_plan_over_protected_fibers_is_refused(self):
        client = make_authed_client("pl-apply")
        resp = client.post(f"/api/plugins/fms/splice-plans/{self.entry.plan_id}/apply/", format="json")
        assert resp.status_code == 409, resp.content
        assert "PL-C" in resp.json()["error"]

    def test_front_port_lookup_names_the_circuit_and_honours_the_user(self):
        by_port = protecting_circuits_by_front_port([self.s1.front_port_a_id, self.s1.front_port_b_id])
        assert by_port == {self.s1.front_port_a_id: self.circuit, self.s1.front_port_b_id: self.circuit}
        nobody = get_user_model().objects.create_user(username="pl-nobody", password="x")  # noqa: S106
        assert protecting_circuits_by_front_port([self.s1.front_port_a_id], user=nobody) == {}


class TestAssignmentProtection(TestCase):
    """pre_delete guards replace the FiberCircuitNode PROTECT foreign keys.

    Every expected refusal runs in its own atomic block: a ProtectedError
    raised inside the collector marks the surrounding test transaction
    for rollback.
    """

    @classmethod
    def setUpTestData(cls):
        pair = make_closure_pair("PRT")
        cls.dev_a, cls.dev_b = pair.dev_a, pair.dev_b
        fct = FiberCableType.objects.create(
            manufacturer=pair.mfr, model="PRT-2", strand_count=2, construction="tight_buffer"
        )
        cls.fc, _ = create_closure_cable(device_a=cls.dev_a, device_b=cls.dev_b, fiber_cable_type=fct)
        cls.s1, cls.s2 = list(cls.fc.fiber_strands.order_by("position"))
        cls.span = make_provider_circuit("PRT")
        cls.plain = Cable.objects.create()
        cls.circuit = FiberCircuit.objects.create(name="PRT-C", strand_count=2, status=FiberCircuitStatusChoices.ACTIVE)
        cls.assigned = make_strand_path(cls.s1, cls.plain, cls.span.circuit, end_a=cls.s1.front_port_a)
        assign_strand_path(cls.circuit, cls.assigned)
        cls.unassigned = make_strand_path(cls.s2, end_a=cls.s2.front_port_a)

    def test_each_protected_model_raises(self):
        for obj in (self.s1, self.plain, self.span.circuit, self.s1.front_port_a, self.s1.front_port_b):
            with self.subTest(obj=obj), transaction.atomic(), self.assertRaises(ProtectedError):
                obj.delete()

    def test_the_cable_of_an_assigned_strand_is_protected_through_its_strands(self):
        with transaction.atomic(), self.assertRaises(ProtectedError):
            self.fc.cable.delete()

    def test_an_unassigned_path_does_not_block_and_cascades(self):
        self.s2.delete()
        assert not FiberStrandPathHop.objects.filter(path=self.unassigned).exists()

    def test_inactive_assignments_do_not_protect(self):
        self.circuit.status = FiberCircuitStatusChoices.DECOMMISSIONED
        self.circuit.save()
        self.plain.delete()

    def test_device_delete_cascading_into_an_assigned_port_is_refused(self):
        """The closure holding an end port of a live circuit cannot be deleted."""
        with transaction.atomic(), self.assertRaises(ProtectedError):
            self.dev_a.delete()
        assert FiberCircuit.objects.filter(pk=self.circuit.pk).exists()

    def test_device_whose_ports_sit_only_on_unassigned_paths_deletes(self):
        self.circuit.paths.all().delete()
        self.dev_b.delete()
        assert not Device.objects.filter(pk=self.dev_b.pk).exists()
        # The far landing is gone with the device; the path row and its strand hop survive for the next analysis.
        assert FiberStrandPath.objects.filter(pk=self.assigned.pk).exists()
        assert FiberStrandPathHop.objects.filter(path=self.assigned, strand=self.s1).exists()

    def test_bypass_lets_plugin_code_delete_protected_plant(self):
        with fms_protection_bypass():
            self.plain.delete()
        assert not Cable.objects.filter(pk=self.plain.pk).exists()


class TestViaCableProtection(TestCase):
    """An assignment protects the patch cords and jumpers on its route and the ports behind them (#241).

    The plant is the issue's: a strand, then a patch cord onto a far panel, then a plain trunk.
    """

    @classmethod
    def setUpTestData(cls):
        cls.rig = make_patched_route("VIA")
        iface = Interface.objects.create(device=cls.rig.dev_d, name="eth0", type="1000base-t")
        cls.equipment_cord = Cable.objects.create(a_terminations=[cls.rig.d1], b_terminations=[iface])
        cls.path = analyzed_path(cls.rig.strand)
        cls.circuit = FiberCircuit.objects.create(name="VIA-C", strand_count=1, status=FiberCircuitStatusChoices.ACTIVE)
        cls.assignment = assign_strand_path(cls.circuit, cls.path)

    def refused(self, obj):
        with transaction.atomic(), self.assertRaises(ProtectedError) as raised:
            obj.delete()
        return raised.exception

    def off_hop_references(self):
        """The objects of the route that no hop and no path end names."""
        return (("front_port", self.rig.b1.pk), ("rear_port", self.rig.br.pk), ("cable", self.rig.patch.pk))

    def test_the_patch_cord_and_the_far_panel_ports_resolve_to_the_assignment(self):
        for reference, pk in self.off_hop_references():
            assert list(protecting_assignments(reference, [pk])) == [self.assignment], reference
        assert protecting_circuits_by_front_port([self.rig.b1.pk]) == {self.rig.b1.pk: self.circuit}

    def test_deleting_the_patch_cord_or_the_far_panel_port_is_refused(self):
        self.refused(self.rig.patch)
        self.refused(self.rig.b1)
        assert Cable.objects.filter(pk=self.rig.patch.pk).exists()
        assert FrontPort.objects.filter(pk=self.rig.b1.pk).exists()

    def test_deleting_the_rear_port_behind_a_route_port_is_refused_and_named(self):
        """The mapping guard covers the rear port: its delete cascades into the mapping of a route port."""
        for origin in (self.rig.br, RearPort.objects.filter(pk=self.rig.br.pk)):
            error = self.refused(origin)
            assert error.args[0].startswith(f"Cannot delete rear port {self.rig.br.name} on {self.rig.dev_b.name}:")
            assert error.protected_objects == {self.assignment}

    def test_a_refused_front_port_is_named_with_its_device(self):
        error = self.refused(self.rig.b1)
        assert error.args[0].startswith(f"Cannot delete front port {self.rig.b1.name} on {self.rig.dev_b.name}:")

    def test_a_refused_port_mapping_is_named_as_a_mapping(self):
        error = self.refused(PortMapping.objects.get(front_port=self.rig.b1))
        assert error.args[0].startswith(
            f"Cannot delete the port mapping of front port {self.rig.b1.name} on {self.rig.dev_b.name}:"
        )

    def test_the_equipment_cord_on_a_terminated_end_deletes(self):
        assert self.path.end_b_port_id == self.rig.d1.pk
        self.equipment_cord.delete()
        assert not Cable.objects.filter(pk=self.equipment_cord.pk).exists()

    def test_an_inactive_assignment_protects_none_of_them(self):
        self.assignment.active = False
        self.assignment.save()
        for reference, pk in self.off_hop_references():
            assert not protecting_assignments(reference, [pk]).exists(), reference
        self.rig.patch.delete()

    def test_a_plan_splicing_over_the_patched_port_is_not_applicable(self):
        """The cable in the way of an addition is checked like a removal: the patch cord is no splice of the closure."""
        closure = self.rig.dev_a
        tray = make_tray_module(closure, make_tray_type(closure.device_type.manufacturer, "VIA Tray"), "Bay 9")
        spare = FrontPort.objects.create(device=closure, module=tray, name="VIA-spare", type="splice")
        plan = SplicePlan.objects.create(closure=closure, name="VIA plan", status=SplicePlanStatusChoices.APPROVED)
        SplicePlanEntry.objects.create(plan=plan, tray=tray, fiber_a=self.rig.a1, fiber_b=spare)
        with self.assertRaises(PlanNotApplicable):
            apply_diff(plan)
        assert Cable.objects.filter(pk=self.rig.patch.pk).exists()

    def test_bypass_deletes_the_via_cable_and_its_row(self):
        with fms_protection_bypass():
            self.rig.patch.delete()
        assert not FiberStrandPathViaCable.objects.filter(path=self.path).exists()


class TestSpliceJumperProtection(TestCase):
    """The jumper between two strand landings in a closure is protected, and no plan apply removes it (#241)."""

    @classmethod
    def setUpTestData(cls):
        pair = make_closure_pair("VJ")
        far = make_closure_pair("VJ2").dev_b
        cls.closure = pair.dev_b
        fct = FiberCableType.objects.create(
            manufacturer=pair.mfr, model="VJ-1", strand_count=1, construction="tight_buffer"
        )
        fc_in, _ = create_closure_cable(device_a=pair.dev_a, device_b=cls.closure, fiber_cable_type=fct)
        fc_out, _ = create_closure_cable(device_a=cls.closure, device_b=far, fiber_cable_type=fct)
        cls.s_in, cls.s_out = fc_in.fiber_strands.get(), fc_out.fiber_strands.get()
        cls.jumper = connect_front_ports(cls.s_in.front_port_b, cls.s_out.front_port_a)
        cls.circuit = FiberCircuit.objects.create(name="VJ-C", strand_count=1, status=FiberCircuitStatusChoices.ACTIVE)
        cls.assignment = assign_strand_path(cls.circuit, analyzed_path(cls.s_in))
        # The plan holds no entry, so it asks for the removal of every live splice of the closure.
        cls.plan = SplicePlan.objects.create(
            closure=cls.closure, name="VJ empty plan", status=SplicePlanStatusChoices.APPROVED
        )

    def test_deleting_the_jumper_is_refused(self):
        assert list(protecting_assignments("cable", [self.jumper.pk])) == [self.assignment]
        with transaction.atomic(), self.assertRaises(ProtectedError):
            self.jumper.delete()

    def test_a_plan_that_drops_the_jumper_by_omission_is_not_applicable(self):
        with self.assertRaises(PlanNotApplicable) as raised:
            apply_diff(self.plan)
        assert "VJ-C" in " ".join(raised.exception.messages)
        assert Cable.objects.filter(pk=self.jumper.pk).exists()
        self.plan.refresh_from_db()
        assert self.plan.status == SplicePlanStatusChoices.APPROVED

    def test_the_apply_action_answers_409(self):
        client = make_authed_client("vj-apply")
        resp = client.post(f"/api/plugins/fms/splice-plans/{self.plan.pk}/apply/", format="json")
        assert resp.status_code == 409, resp.content
        assert "VJ-C" in resp.json()["error"]
        assert Cable.objects.filter(pk=self.jumper.pk).exists()

    def test_the_apply_action_answers_409_when_a_delete_guard_refuses(self):
        """The backstop behind the cable check: a guard refusing mid-apply is a conflict, not a server error."""
        client = make_authed_client("vj-guard")
        refusal = ProtectedError("Cannot delete cable 1: it carries active fiber circuit assignment(s).", set())
        with patch("netbox_fms.api.views.apply_diff", side_effect=refusal):
            resp = client.post(f"/api/plugins/fms/splice-plans/{self.plan.pk}/apply/", format="json")
        assert resp.status_code == 409, resp.content
        assert resp.json() == {"error": refusal.args[0]}

    def test_the_jumper_of_an_inactive_assignment_is_removed_by_the_plan(self):
        self.assignment.active = False
        self.assignment.save()
        assert apply_diff(self.plan) == {"added": 0, "removed": 1}
        assert not Cable.objects.filter(pk=self.jumper.pk).exists()
