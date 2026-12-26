"""Plant written in bulk is still change-logged: netbox-branching merges and reverts by replaying the log (#275)."""

import uuid

from core.models import ObjectChange
from dcim.models import Cable, FrontPort, RearPort
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from netbox.context_managers import event_tracking

from netbox_fms.bulk import write_port_field
from netbox_fms.choices import FiberCircuitStatusChoices
from netbox_fms.models import BufferTubeTemplate, CableElementTemplate, FiberCableType, FiberCircuit, SplicePlan
from netbox_fms.repair import split_cable
from netbox_fms.services import apply_diff, create_closure_cable, link_cable_topology
from tests.conftest import (
    assign_strand_path,
    changes_logged,
    connect_tube_cable,
    is_indexed,
    make_closure,
    make_closure_pair,
    make_mapped_rear_ports,
    make_strand_path,
    superuser_client,
)


class TestBulkWritesAreLogged(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pair = make_closure_pair("CHL")
        cls.fct = FiberCableType.objects.create(
            manufacturer=cls.pair.mfr, model="CHL-LT12", strand_count=12, construction="loose_tube"
        )
        for i in (1, 2):
            BufferTubeTemplate.objects.create(fiber_cable_type=cls.fct, name=f"T{i}", position=i, fiber_count=6)
        CableElementTemplate.objects.create(fiber_cable_type=cls.fct, name="Rip", element_type="ripcord")

    def logged(self, fn):
        """(model, action, prechange, postchange) of every change fn makes in one request."""
        request = RequestFactory().get("/")
        request.id = uuid.uuid4()
        request.user = get_user_model().objects.create_user(username=str(request.id))
        with event_tracking(request):
            fn()
        return [
            (change.changed_object_type.model, change.action, change.prechange_data, change.postchange_data)
            for change in ObjectChange.objects.filter(request_id=request.id).order_by("pk")
        ]

    def create(self, **kwargs):
        return create_closure_cable(
            device_a=self.pair.dev_a, device_b=self.pair.dev_b, fiber_cable_type=self.fct, **kwargs
        )[0]

    def test_a_new_fiber_cable_logs_its_components_unless_quiet(self):
        loud = changes_logged(self.create)
        assert (loud["fiberstrand", "create"], loud["cableelement", "create"]) == (12, 1)
        quiet = changes_logged(lambda: self.create(notify=False))
        assert not {"fiberstrand", "cableelement"} & {model for model, _action in quiet}
        assert quiet["fibercable", "create"] == 1

    def test_linking_an_existing_cable_logs_what_each_row_was_before(self):
        near, ports = make_mapped_rear_ports(self.pair.dev_a, ["N1", "N2"], "{rp}-{i}", positions=6)
        far, _ = make_mapped_rear_ports(self.pair.dev_b, ["P1", "P2"], "{rp}-{i}", positions=6)
        cable = Cable.objects.create(label="bare")
        # Connectors run against strand order on the near end, so linking swaps them.
        connect_tube_cable(cable, zip(reversed(near), far, strict=True))
        mapping = {position: port.pk for position, port in enumerate(ports, start=1)}

        changes = self.logged(
            lambda: link_cable_topology(Cable.objects.get(pk=cable.pk), self.fct, self.pair.dev_a, port_mapping=mapping)
        )

        def updates(model, field):
            return [(b[field], a[field]) for m, action, b, a in changes if (m, action) == (model, "update")]

        assert updates("cable", "profile") == [("", self.fct.get_cable_profile())]
        assert sorted(updates("fiberstrand", "front_port_a")) == sorted((None, port.pk) for port in ports)
        # Two rows swap a unique number, so each is cleared before either is set.
        renumbered = updates("cabletermination", "connector")
        assert sorted(renumbered[:2]) == [(1, None), (2, None)]
        assert renumbered[2:] == [(None, 1), (None, 2)]

    def test_a_rename_is_logged_per_port_and_indexed(self):
        self.create()
        front = FrontPort.objects.filter(device=self.pair.dev_a).first()
        rear = RearPort.objects.filter(device=self.pair.dev_a).first()
        old = (front.name, rear.name)
        # NetBox indexes once the transaction commits.
        with self.captureOnCommitCallbacks(execute=True):
            changes = self.logged(lambda: write_port_field([(front, "CHL-front"), (rear, "CHL-rear")], "name"))
        assert [(b["name"], a["name"]) for _model, _action, b, a in changes] == [
            (old[0], "CHL-front"),
            (old[1], "CHL-rear"),
        ]
        assert is_indexed(front, "CHL-front")

    def test_decommissioning_logs_the_released_assignments(self):
        circuit = FiberCircuit.objects.create(name="CHL circuit", strand_count=1)
        assign_strand_path(circuit, make_strand_path(self.create().fiber_strands.first()))
        circuit.status = FiberCircuitStatusChoices.DECOMMISSIONED
        changes = self.logged(circuit.save)
        assert [(b["active"], a["active"]) for model, _action, b, a in changes if model == "fibercircuitpath"] == [
            (True, False)
        ]

    def updates_without_prechange(self, fn):
        changes = self.logged(fn)
        assert any(action == "update" for _model, action, _before, _after in changes)
        return [model for model, action, before, _after in changes if action == "update" and not before]

    def test_every_update_of_a_cable_logs_what_it_was_before(self):
        """Reverting a branch writes that state back, and an empty one cannot be restored."""
        # NetBox before 4.7.6 logs one such update itself for every new cable.
        from_netbox = [
            model
            for model, action, before, _after in self.logged(lambda: Cable.objects.create(label="plain"))
            if action == "update" and not before
        ]
        assert self.updates_without_prechange(self.create) == from_netbox
        fiber_cable, closure = self.create(), make_closure("CHLC").closure
        assert self.updates_without_prechange(lambda: split_cable(fiber_cable, closure)) == from_netbox

    def test_every_update_of_a_plan_logs_what_it_was_before(self):
        plan = SplicePlan.objects.create(closure=self.pair.dev_a, name="CHL plan", status="approved")
        assert self.updates_without_prechange(lambda: apply_diff(plan)) == []

        plan = SplicePlan.objects.create(closure=self.pair.dev_a, name="CHL draft")
        client = superuser_client("chl-planner")
        client.post(f"/plugins/fms/splice-plans/{plan.pk}/transition/", {"action": "submit"})
        change = ObjectChange.objects.get(changed_object_type__model="spliceplan", changed_object_id=plan.pk)
        assert (change.prechange_data or {}).get("status") == "draft"
