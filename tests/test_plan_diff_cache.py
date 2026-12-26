"""When a splice plan's cached diff is recomputed, and what filling it leaves behind."""

from core.models import ObjectChange
from dcim.models import Cable
from django.test import TestCase
from django.urls import reverse

from netbox_fms.bulk import TubeSpec, assign_tubes
from netbox_fms.models import (
    ClosureCableEntry,
    FiberCable,
    FiberCableType,
    SplicePlan,
    SplicePlanEntry,
)
from netbox_fms.services import get_or_recompute_diff
from tests.conftest import (
    changes_logged,
    connect_front_ports,
    land_strands,
    make_closure,
    make_closure_with_tray,
    make_front_port,
    make_tray_module,
    make_tray_type,
    superuser_client,
)


class PlanDiffCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.rig = make_closure_with_tray("PDC", port_count=3)
        cls.closure, cls.tray = cls.rig.closure, cls.rig.tray
        cls.fp1, cls.fp2, cls.fp3 = cls.rig.ports
        cls.plan = SplicePlan.objects.create(closure=cls.closure, name="PDC plan")

    def shown_diff(self, plan=None):
        """The diff a new request shows, leaving the cache filled."""
        return get_or_recompute_diff(SplicePlan.objects.get(pk=(plan or self.plan).pk))

    def shown_adds(self, plan=None):
        return self.shown_diff(plan).get(self.tray.pk, {}).get("add", [])

    def entry(self, plan=None):
        return SplicePlanEntry.objects.create(
            plan=plan or self.plan, tray=self.tray, fiber_a=self.fp1, fiber_b=self.fp2
        )


class TestEntryWrites(PlanDiffCase):
    """Issue #270: entries written outside the visual editor."""

    def test_created_edited_and_deleted_entries_show_at_once(self):
        assert self.shown_adds() == []
        entry = self.entry()
        assert self.shown_adds() == [[self.fp1.pk, self.fp2.pk]]
        entry.fiber_b = self.fp3
        entry.save()
        assert self.shown_adds() == [[self.fp1.pk, self.fp3.pk]]
        entry.delete()
        assert self.shown_adds() == []

    def test_an_entry_moved_to_another_plan_refreshes_both(self):
        other = SplicePlan.objects.create(closure=self.closure, name="PDC other")
        entry = self.entry()
        assert self.shown_adds() and not self.shown_adds(other)
        entry.plan = other
        entry.save()
        assert self.shown_adds(other) and not self.shown_adds()


class TestPlantWrites(PlanDiffCase):
    def test_a_new_cable_shows_once_its_ends_are_plugged_in(self):
        """A branch replay saves the Cable first and its terminations after it, with no further Cable save."""
        self.shown_diff()
        connect_front_ports(self.fp1, self.fp2)
        assert self.shown_diff()[self.tray.pk]["remove"] == [[self.fp1.pk, self.fp2.pk]]

    def test_a_splice_between_two_ports_outside_any_tray_shows(self):
        loose = [make_front_port(self.closure, f"PDC-Loose{n}") for n in (1, 2)]
        self.shown_diff()
        cable = Cable(a_terminations=loose[:1], b_terminations=loose[1:])
        cable.save()
        assert self.shown_diff() == {0: {"add": [], "remove": [[p.pk for p in loose]], "unchanged": []}}
        Cable.objects.filter(pk=cable.pk).delete()
        assert self.shown_diff() == {}

    def test_a_port_moved_to_another_tray_moves_its_splice(self):
        other = make_tray_module(self.closure, self.tray.module_type, "Bay 2")
        self.entry()
        assert set(self.shown_diff()) == {self.tray.pk}
        self.fp2.module = other
        self.fp2.save()
        assert set(self.shown_diff()) == {self.tray.pk, other.pk}

    def test_a_quiet_tube_assignment_refreshes_the_plans(self):
        tray = make_tray_module(self.closure, make_tray_type(self.rig.mfr, "PDC Splice Tray"), "Bay 2")
        fct = FiberCableType.objects.create(
            manufacturer=self.rig.mfr, model="PDC-2F", strand_count=2, construction="tight_buffer"
        )
        cable = FiberCable.objects.create(cable=Cable.objects.create(), fiber_cable_type=fct)
        ClosureCableEntry.objects.create(closure=self.closure, fiber_cable=cable)
        tube = cable.buffer_tubes.create(name="T1", position=1)
        cable.fiber_strands.update(buffer_tube=tube)
        land_strands(cable, [self.fp1, self.fp2])
        self.shown_diff()
        assign_tubes(self.closure, [TubeSpec(tube.pk, tray.pk)], notify=False)
        self.plan.refresh_from_db()
        assert self.plan.diff_stale is True


class TestPlanWrites(PlanDiffCase):
    def test_a_plan_moved_to_another_closure_is_diffed_against_it(self):
        self.entry()
        assert self.shown_adds()
        plan = SplicePlan.objects.get(pk=self.plan.pk)
        plan.closure = make_closure("PDC2").closure
        plan.save()
        assert self.shown_diff() == {}


class TestChangeLog(PlanDiffCase):
    """Issue #277: the cache is derived data and stays out of the change log."""

    def test_viewing_a_plan_fills_the_cache_without_a_change_log_entry(self):
        self.entry()
        client = superuser_client("pdc-viewer")
        before = ObjectChange.objects.count()
        response = client.get(reverse("plugins:netbox_fms:spliceplan", args=[self.plan.pk]))
        assert response.status_code == 200
        self.plan.refresh_from_db()
        assert self.plan.diff_stale is False and self.plan.cached_diff
        assert ObjectChange.objects.count() == before

    def test_a_logged_change_carries_no_cache(self):
        self.shown_diff()
        plan = SplicePlan.objects.get(pk=self.plan.pk)
        plan.snapshot()
        plan.name = "PDC renamed"
        change = plan.to_objectchange("update")
        for data in (change.prechange_data, change.postchange_data):
            assert data["closure"] == self.closure.pk
            assert not {"cached_diff", "diff_stale"} & set(data)

    def test_marking_a_plan_stale_logs_only_the_entry(self):
        self.shown_diff()
        assert changes_logged(self.entry) == {("spliceplanentry", "create"): 1}
