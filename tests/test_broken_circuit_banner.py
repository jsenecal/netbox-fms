"""A broken circuit is announced on the plant along its route (issue #223)."""

from dcim.models import Cable, Device
from django.contrib.auth import get_user_model
from django.test import TestCase

from netbox_fms.choices import AssignmentBrokenReasonChoices, FiberCircuitStatusChoices
from netbox_fms.models import FiberCable, FiberCableType, FiberCircuit, FiberCircuitPath, hops_to_json
from netbox_fms.services import broken_circuits_on
from netbox_fms.tables import FiberCircuitPathTable
from netbox_fms.template_content import BrokenCircuitAlert
from tests.conftest import (
    assign_strand_path,
    land_strands,
    make_cable_between,
    make_closure_pair,
    make_front_port,
    make_provider_circuit,
    make_strand_path,
    render_extension,
    user_with,
)

HOPS_CHANGED = AssignmentBrokenReasonChoices.HOPS_CHANGED


def make_circuit(name):
    return FiberCircuit.objects.create(name=name, status=FiberCircuitStatusChoices.ACTIVE, strand_count=1)


class BrokenCircuitRig(TestCase):
    """Two strands of one fiber cable from dev_a to dev_b, a patch cord on to dev_c, and a path over each strand.

    ``path`` runs strand 1 and the patch cord and ends on a port of dev_end;
    ``other_path`` runs strand 2 alone. dev_off touches nothing.
    """

    @classmethod
    def setUpTestData(cls):
        pair = make_closure_pair("BCB")
        cls.dev_a, cls.dev_b = pair.dev_a, pair.dev_b
        cls.dev_c, cls.dev_end, cls.dev_off = (
            Device.objects.create(name=f"BCB-{name}", site=pair.site, device_type=pair.device_type, role=pair.role)
            for name in ("C", "End", "Off")
        )
        fct = FiberCableType.objects.create(
            manufacturer=pair.mfr, model="BCB-2", strand_count=2, construction="tight_buffer"
        )
        cls.fiber_cable = FiberCable.objects.create(cable=Cable.objects.create(), fiber_cable_type=fct)
        cls.strand, cls.other_strand = land_strands(
            cls.fiber_cable, [make_front_port(cls.dev_a, f"BCB-A{n}") for n in (1, 2)]
        )
        land_strands(cls.fiber_cable, [make_front_port(cls.dev_b, f"BCB-B{n}") for n in (1, 2)], fk="front_port_b")
        cls.patch = make_cable_between("BCB-Patch", cls.dev_b, cls.dev_c)
        cls.path = make_strand_path(cls.strand, cls.patch, end_b=make_front_port(cls.dev_end, "BCB-End"))
        cls.other_path = make_strand_path(cls.other_strand)
        cls.circuit = make_circuit("BCB-Circuit")
        cls.admin = get_user_model().objects.create_superuser("bcb-admin")

    def names_on(self, obj, user=None):
        return [circuit.name for circuit in broken_circuits_on(obj, user or self.admin)]


class TestBrokenCircuitsOnCurrentHops(BrokenCircuitRig):
    def test_broken_circuit_is_reported_on_every_object_of_its_path(self):
        assign_strand_path(self.circuit, self.path, is_broken=True, broken_reason=HOPS_CHANGED)
        on_path = {
            "strand": self.strand,
            "fiber cable": self.fiber_cable,
            "cable of the fiber cable": self.fiber_cable.cable,
            "plain cable": self.patch,
            "strand landing a": self.dev_a,
            "strand landing b": self.dev_b,
            "plain cable termination": self.dev_c,
            "end port": self.dev_end,
        }
        assert {label: self.names_on(obj) for label, obj in on_path.items()} == dict.fromkeys(on_path, ["BCB-Circuit"])

    def test_objects_off_the_path_report_nothing(self):
        assign_strand_path(self.circuit, self.path, is_broken=True, broken_reason=HOPS_CHANGED)
        assert self.names_on(self.other_strand) == []
        assert self.names_on(self.dev_off) == []

    def test_healthy_inactive_and_decommissioned_circuits_are_not_reported(self):
        assignment = assign_strand_path(self.circuit, self.path)
        for obj in (self.strand, self.fiber_cable, self.dev_a):
            with self.assertNumQueries(1):  # every device and cable page pays this
                assert self.names_on(obj) == []  # healthy
        FiberCircuitPath.objects.filter(pk=assignment.pk).update(is_broken=True, active=False)
        assert self.names_on(self.strand) == []  # inactive
        FiberCircuitPath.objects.filter(pk=assignment.pk).update(active=True)
        FiberCircuit.objects.filter(pk=self.circuit.pk).update(status=FiberCircuitStatusChoices.DECOMMISSIONED)
        assert self.names_on(self.strand) == []  # decommissioned

    def test_circuit_is_named_once(self):
        assign_strand_path(self.circuit, self.path, is_broken=True, broken_reason=HOPS_CHANGED)
        assign_strand_path(self.circuit, self.other_path, is_broken=True, broken_reason=HOPS_CHANGED)
        assert self.names_on(self.fiber_cable) == ["BCB-Circuit"]
        assert self.names_on(self.dev_a) == ["BCB-Circuit"]

    def test_only_circuits_the_user_may_view_are_named(self):
        assign_strand_path(self.circuit, self.path, is_broken=True, broken_reason=HOPS_CHANGED)
        # Created second but sorts first: circuits come by name, not in creation order.
        assign_strand_path(make_circuit("BCB-Alpha"), self.other_path, is_broken=True, broken_reason=HOPS_CHANGED)
        assert self.names_on(self.fiber_cable) == ["BCB-Alpha", "BCB-Circuit"]
        one = user_with("bcb-one", [(FiberCircuit, ["view"], {"name": "BCB-Circuit"})])
        assert self.names_on(self.fiber_cable, one) == ["BCB-Circuit"]
        assert self.names_on(self.fiber_cable, user_with("bcb-none", [])) == []


class TestBrokenCircuitsOnAssignedRoute(BrokenCircuitRig):
    """The plant a broken path dropped is where the cut is, so the assigned route counts too."""

    def test_plant_that_dropped_out_of_the_path_still_reports_the_circuit(self):
        # Assigned over strand 1 and the patch cord; the path now runs strand 2 only.
        assign_strand_path(
            self.circuit,
            self.other_path,
            assigned_hops=hops_to_json([("strand", self.strand.pk), ("cable", self.patch.pk)]),
            is_broken=True,
            broken_reason=HOPS_CHANGED,
        )
        dropped = [self.strand, self.patch, self.dev_b, self.dev_c]
        assert [self.names_on(obj) for obj in dropped] == [["BCB-Circuit"]] * len(dropped)
        assert self.names_on(self.other_strand) == ["BCB-Circuit"]  # the current hop

    def test_lost_path_reports_the_circuit_on_its_assigned_plant(self):
        lost = make_strand_path()
        assign_strand_path(
            self.circuit,
            lost,
            assigned_hops=hops_to_json([("strand", self.strand.pk), ("cable", self.patch.pk)]),
            is_broken=True,
            broken_reason=AssignmentBrokenReasonChoices.PATH_LOST,
        )
        assigned = [self.strand, self.fiber_cable, self.fiber_cable.cable, self.patch, self.dev_a, self.dev_c]
        assert [self.names_on(obj) for obj in assigned] == [["BCB-Circuit"]] * len(assigned)
        assert self.names_on(self.other_strand) == []

    def test_provider_circuit_hop_on_the_route_is_skipped(self):
        # A leased span has no page that carries the banner; the plant on either side of it still does.
        leased = make_strand_path(self.strand, make_provider_circuit("BCB").circuit, self.patch)
        assign_strand_path(self.circuit, leased, is_broken=True, broken_reason=HOPS_CHANGED)
        on_route = [self.strand, self.dev_a, self.dev_b, self.patch, self.dev_c]
        assert [self.names_on(obj) for obj in on_route] == [["BCB-Circuit"]] * len(on_route)


class TestBrokenCircuitAlert(BrokenCircuitRig):
    def alert_for(self, obj):
        return render_extension(BrokenCircuitAlert, obj, hook="alerts", user=self.admin)

    def test_alert_names_and_links_the_broken_circuit(self):
        assign_strand_path(self.circuit, self.path, is_broken=True, broken_reason=HOPS_CHANGED)
        html = self.alert_for(self.fiber_cable)
        assert "BCB-Circuit" in html
        assert self.circuit.get_absolute_url() in html

    def test_no_alert_without_a_broken_circuit(self):
        assign_strand_path(self.circuit, self.path)
        assert self.alert_for(self.fiber_cable) == ""


class TestAssignmentTableBadge(BrokenCircuitRig):
    def test_broken_assignment_shows_the_badge_with_its_reason(self):
        assignment = assign_strand_path(self.circuit, self.path, is_broken=True, broken_reason=HOPS_CHANGED)
        table = FiberCircuitPathTable([assignment])
        cell = table.rows[0].get_cell("is_broken")
        assert "fms-badge" in cell
        assert "Broken" in cell
        assert assignment.get_broken_reason_display() in cell
