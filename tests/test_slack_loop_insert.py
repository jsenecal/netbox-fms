"""Tests for the Insert into Splice Closure workflow (slack loop insertion)."""

from decimal import Decimal

import pytest
from dcim.models import (
    Cable,
    Device,
    DeviceRole,
    DeviceType,
    FrontPort,
    Manufacturer,
    Module,
    ModuleBay,
    ModuleType,
    PortMapping,
    RearPort,
    Site,
)
from django.test import TestCase
from django.urls import reverse

from netbox_fms.forms import InsertSlackLoopForm
from netbox_fms.models import (
    ClosureCableEntry,
    FiberCable,
    FiberCableType,
    SlackLoop,
    SplicePlanEntry,
)
from tests.conftest import REPAIR_GRANTS, land_strands, make_x_to_y_cable, ui_client_with


@pytest.mark.django_db
class TestInsertSlackLoopIntoClosure:
    """Test insert_slack_loop_into_closure service function."""

    @pytest.fixture(autouse=True)
    def setup_infrastructure(self):
        """Create shared infrastructure: sites, devices, closure with ports."""
        self.site_a = Site.objects.create(name="INS-Site-A", slug="ins-site-a")
        self.site_b = Site.objects.create(name="INS-Site-B", slug="ins-site-b")
        self.site_mid = Site.objects.create(name="INS-Site-Mid", slug="ins-site-mid")

        mfr = Manufacturer.objects.create(name="INS-Mfr", slug="ins-mfr")

        # Device types
        dt_endpoint = DeviceType.objects.create(manufacturer=mfr, model="INS-Endpoint", slug="ins-endpoint")
        dt_closure = DeviceType.objects.create(manufacturer=mfr, model="INS-Closure", slug="ins-closure")
        role = DeviceRole.objects.create(name="INS-Role", slug="ins-role")

        # Endpoint devices with RearPorts
        self.dev_a = Device.objects.create(name="INS-Dev-A", site=self.site_a, device_type=dt_endpoint, role=role)
        self.dev_b = Device.objects.create(name="INS-Dev-B", site=self.site_b, device_type=dt_endpoint, role=role)

        self.rp_a = RearPort.objects.create(device=self.dev_a, name="INS-RP-A", type="lc", positions=1)
        self.rp_b = RearPort.objects.create(device=self.dev_b, name="INS-RP-B", type="lc", positions=1)
        self.fp_a = FrontPort.objects.create(device=self.dev_a, name="INS-FP-A", type="lc")
        self.fp_b = FrontPort.objects.create(device=self.dev_b, name="INS-FP-B", type="lc")

        # Closure device with RearPorts, FrontPorts, PortMappings, Module (tray)
        self.closure = Device.objects.create(
            name="INS-Closure-1", site=self.site_mid, device_type=dt_closure, role=role
        )

        # Module (tray) on closure
        mt = ModuleType.objects.create(manufacturer=mfr, model="INS-Tray")
        mb = ModuleBay.objects.create(device=self.closure, name="INS-Bay-1")
        self.tray = Module.objects.create(device=self.closure, module_bay=mb, module_type=mt)

        # A-side rear port + front port on closure
        self.closure_rp_a = RearPort.objects.create(
            device=self.closure, name="INS-Closure-RP-A", type="lc", positions=1
        )
        self.closure_fp_a = FrontPort.objects.create(
            device=self.closure, module=self.tray, name="INS-Closure-FP-A", type="lc"
        )
        PortMapping.objects.create(
            device=self.closure,
            front_port=self.closure_fp_a,
            rear_port=self.closure_rp_a,
            front_port_position=1,
            rear_port_position=1,
        )

        # B-side rear port + front port on closure
        self.closure_rp_b = RearPort.objects.create(
            device=self.closure, name="INS-Closure-RP-B", type="lc", positions=1
        )
        self.closure_fp_b = FrontPort.objects.create(
            device=self.closure, module=self.tray, name="INS-Closure-FP-B", type="lc"
        )
        PortMapping.objects.create(
            device=self.closure,
            front_port=self.closure_fp_b,
            rear_port=self.closure_rp_b,
            front_port_position=1,
            rear_port_position=1,
        )

        # FiberCableType (1-strand tight_buffer)
        self.fct = FiberCableType.objects.create(
            manufacturer=mfr,
            model="INS-FCT",
            construction="tight_buffer",
            strand_count=1,
            mark_unit="m",
        )

    def _make_cable_and_loop(self):
        """Create a fresh Cable, FiberCable, and SlackLoop for each test."""
        cable = Cable(
            a_terminations=[self.rp_a],
            b_terminations=[self.rp_b],
            type="smf-os2",
            status="connected",
        )
        cable.save()

        fc = FiberCable.objects.create(cable=cable, fiber_cable_type=self.fct)
        # split_cable adopts the far end's ports, so the strands must be linked at both ends.
        land_strands(fc, [self.fp_a], rear_port=self.rp_a, fk="front_port_a")
        land_strands(fc, [self.fp_b], rear_port=self.rp_b, fk="front_port_b")
        sl = SlackLoop.objects.create(
            fiber_cable=fc,
            site=self.site_mid,
            start_mark=Decimal("100.00"),
            end_mark=Decimal("120.00"),
        )
        return cable, fc, sl

    def _do_insert(self, sl, express=None):
        """Call the service function with standard parameters."""
        from netbox_fms.repair import insert_slack_loop_into_closure

        return insert_slack_loop_into_closure(
            slack_loop=sl,
            closure=self.closure,
            a_side_rear_ports=[self.closure_rp_a],
            b_side_rear_ports=[self.closure_rp_b],
            express_strand_positions=express or set(),
        )

    def test_insert_keeps_original_as_a_half(self):
        old_cable, fc, sl = self._make_cable_and_loop()
        old_cable_pk, old_fc_pk = old_cable.pk, fc.pk

        cable_a, cable_b, fc_a, fc_b, plan = self._do_insert(sl)

        assert cable_a.pk == old_cable_pk
        assert fc_a.pk == old_fc_pk
        assert cable_b.pk != old_cable_pk
        assert fc_b.cable == cable_b
        assert fc_b.fiber_cable_type == self.fct
        assert set(cable_a.b_terminations) == {self.closure_rp_a}
        assert set(cable_b.a_terminations) == {self.closure_rp_b}
        assert set(cable_b.b_terminations) == {self.rp_b}

    def test_insert_keeps_faults(self):
        from netbox_fms.models import FiberFault

        old_cable, fc, sl = self._make_cable_and_loop()
        fault = FiberFault.objects.create(fiber_cable=fc)

        self._do_insert(sl)

        assert FiberFault.objects.filter(pk=fault.pk, fiber_cable=fc).exists()

    def test_insert_creates_splice_plan_entries(self):
        old_cable, fc, sl = self._make_cable_and_loop()

        cable_a, cable_b, fc_a, fc_b, plan = self._do_insert(sl)

        assert plan.closure == self.closure
        entries = SplicePlanEntry.objects.filter(plan=plan)
        assert entries.count() == 1
        entry = entries.first()
        assert entry.fiber_a == self.closure_fp_a
        assert entry.fiber_b == self.closure_fp_b

    def test_insert_express_strands(self):
        old_cable, fc, sl = self._make_cable_and_loop()

        cable_a, cable_b, fc_a, fc_b, plan = self._do_insert(sl, express={1})

        entries = SplicePlanEntry.objects.filter(plan=plan)
        assert entries.count() == 1
        entry = entries.first()
        assert entry.is_express is True

    def test_insert_creates_closure_cable_entries(self):
        old_cable, fc, sl = self._make_cable_and_loop()

        cable_a, cable_b, fc_a, fc_b, plan = self._do_insert(sl)

        cce = ClosureCableEntry.objects.filter(closure=self.closure)
        assert cce.count() == 2
        fc_ids = set(cce.values_list("fiber_cable_id", flat=True))
        assert fc_ids == {fc_a.pk, fc_b.pk}

    def test_insert_deletes_slack_loop(self):
        old_cable, fc, sl = self._make_cable_and_loop()
        sl_pk = sl.pk

        self._do_insert(sl)

        assert not SlackLoop.objects.filter(pk=sl_pk).exists()

    def test_insertion_authorizes_riding_circuits_instead_of_being_blocked(self):
        """Circuits assigned over the cut cable are authorized, not refused.

        The authorization is effective only when the assigned path also
        crosses other cables; a path made of the cut cable alone becomes
        path_lost and needs acknowledging.
        """
        from django.contrib.contenttypes.models import ContentType

        from netbox_fms.choices import FiberCircuitStatusChoices
        from netbox_fms.models import FiberCircuit, RouteChangeAuthorization, SplicePlan
        from tests.conftest import assign_strand_path, make_strand_path

        cable, fc, sl = self._make_cable_and_loop()
        circuit = FiberCircuit.objects.create(name="INS-C", strand_count=1, status=FiberCircuitStatusChoices.ACTIVE)
        assign_strand_path(circuit, make_strand_path(fc.fiber_strands.get()))

        _cable_a, _cable_b, _fc_a, _fc_b, plan = self._do_insert(sl)

        authorization = RouteChangeAuthorization.objects.get(circuit=circuit)
        assert authorization.source_type == ContentType.objects.get_for_model(SplicePlan)
        assert authorization.source_id == plan.pk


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
