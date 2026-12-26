"""Working in a netbox-branching branch: writes, rollback, merge and revert compared between main and the branch."""

import uuid
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from core.signals import clear_signal_history
from dcim.models import Cable, CableTermination, Device, FrontPort, PortMapping, RearPort, Site
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connections
from django.db.models import ProtectedError
from django.test import RequestFactory, TestCase, TransactionTestCase
from netbox.context_managers import event_tracking
from packaging.version import Version

if not apps.is_installed("netbox_branching"):
    pytest.skip("netbox-branching is not installed", allow_module_level=True)

from netbox_branching.models import Branch
from netbox_branching.signals import post_merge, post_revert, pre_merge
from netbox_branching.utilities import activate_branch, supports_branching

from netbox_fms.assignment import assign_paths, find_assignable_path_groups
from netbox_fms.branching_compat import replaying
from netbox_fms.jobs import PathAnalysisJob, PathReconcileJob
from netbox_fms.models import (
    BufferTube,
    CableElement,
    CableElementTemplate,
    ClosureCableEntry,
    FiberCable,
    FiberCircuit,
    FiberCircuitPath,
    FiberStrand,
    FiberStrandPath,
    FiberStrandPathHop,
    FiberStrandPathViaCable,
    PathAnalysisQueue,
    PathAnomaly,
    RouteChangeAuthorization,
    SlackLoop,
    SplicePlan,
    SplicePlanEntry,
    TubeAssignment,
)
from netbox_fms.path_analysis import run_reconcile
from netbox_fms.repair import insert_slack_loop_into_closure, split_cable
from netbox_fms.services import (
    broken_circuits_on,
    create_closure_cable,
    import_live_state,
    link_cable_topology,
    protecting_assignments,
)
from netbox_fms.signals import fms_protection_bypass
from tests.conftest import (
    analyzed_path,
    assign_strand_path,
    connect_tube_cable,
    make_closure,
    make_mapped_rear_ports,
    make_patched_route,
    make_tray_module,
    make_tray_type,
    make_x_to_y_cable,
)

# Branch provisioning copies single tables; a plugin still using multi-table inheritance breaks it for everyone.
UNBRANCHABLE = sorted(m._meta.label for m in apps.get_models() if m._meta.parents and supports_branching(m))


@pytest.mark.skipif(bool(UNBRANCHABLE), reason=f"branches cannot be provisioned with {', '.join(UNBRANCHABLE)}")
class BranchTestCase(TransactionTestCase):
    """A provisioned branch over whatever ``build_main`` committed.

    Provisioning copies tables on its own connection, so the data must be
    committed; that makes these tests slow, so each one covers a lot.
    """

    def build_main(self):
        raise NotImplementedError

    def setUp(self):
        self.user = get_user_model().objects.create_superuser("branch-user", password="x")
        self.build_main()
        self.branch = Branch(name="Work")
        self.branch.save(provision=False)
        self.branch.provision(self.user)
        self.branch.refresh_from_db()
        self.addCleanup(self._drop_branch)

    def _drop_branch(self):
        self.branch.deprovision()
        connections[self.branch.connection_name].close()

    @contextmanager
    def request(self):
        """One change-logged request."""
        request = RequestFactory().get("/")
        request.id, request.user = uuid.uuid4(), self.user
        try:
            with event_tracking(request):
                yield request
        finally:
            # As when a request ends; else an object whose delete was refused is not logged when deleted later.
            clear_signal_history(sender=None)

    @contextmanager
    def in_branch(self):
        """One change-logged request with the branch active."""
        with activate_branch(self.branch), self.request():
            yield

    def merge(self):
        self.branch.merge(self.user)


# Columns that legitimately differ after a merge: timestamps, counters and caches each database keeps for itself.
OWN_COLUMNS = {"created", "last_updated", "cached_diff", "diff_stale", "_path", "_path_id"}
PLANT = (
    Cable,
    CableTermination,
    RearPort,
    FrontPort,
    PortMapping,
    FiberCable,
    BufferTube,
    FiberStrand,
    CableElement,
    ClosureCableEntry,
    TubeAssignment,
    SlackLoop,
    SplicePlan,
    SplicePlanEntry,
)


def here(obj):
    """The same object read from the active branch: the change log follows the database an instance came from."""
    return type(obj).objects.get(pk=obj.pk)


def plant_rows():
    """Every stored plant row by model and pk."""

    def columns(obj):
        return {f.attname: getattr(obj, f.attname) for f in obj._meta.concrete_fields if f.attname not in OWN_COLUMNS}

    return {(model.__name__, obj.pk): columns(obj) for model in PLANT for obj in model.objects.all()}


def differences(main, branch):
    """``{row: (main columns, branch columns)}`` limited to the columns that differ."""
    found = {}
    for key in main.keys() | branch.keys():
        in_main, in_branch = main.get(key), branch.get(key)
        if in_main is None or in_branch is None:
            found[key] = (in_main and "present", in_branch and "present")
        elif in_main != in_branch:
            changed = [name for name in in_main if in_main[name] != in_branch[name]]
            found[key] = ({n: in_main[n] for n in changed}, {n: in_branch[n] for n in changed})
    return found


class TestTransactionsInABranch(BranchTestCase):
    def build_main(self):
        make_x_to_y_cable(self, "BTX")
        self.strand = self.fc.fiber_strands.get(position=1)
        self.path = analyzed_path(self.strand)
        self.circuit = FiberCircuit.objects.create(name="BTX circuit", strand_count=1)

    def test_paths_can_be_assigned_and_a_failed_link_leaves_nothing_behind(self):
        """Row locks need a transaction on the branch's connection, and so does undoing a failure (#274)."""
        with self.in_branch():
            (assignment,) = assign_paths(here(self.circuit), [self.path], allow_incomplete=True)
            assert FiberCircuitPath.objects.filter(pk=assignment.pk).exists()
        assert not FiberCircuitPath.objects.exists()

        with self.in_branch():
            cable = Cable.objects.create(label="new")
            ports = RearPort.objects.count()
            with (
                patch("netbox_fms.services.PortMapping.objects.bulk_create", side_effect=RuntimeError("boom")),
                pytest.raises(RuntimeError),
            ):
                link_cable_topology(cable, self.fc.fiber_cable_type, self.x)
            assert RearPort.objects.count() == ports
            assert not FiberStrand.objects.filter(fiber_cable__cable=cable).exists()


class TestPlantWorkReachesMain(BranchTestCase):
    """A merge replays the change log, so work the log misses never reaches main (#275)."""

    def build_main(self):
        pair = make_x_to_y_cable(self, "BMG")
        CableElementTemplate.objects.create(
            fiber_cable_type=self.fc.fiber_cable_type, name="Rip", element_type="ripcord"
        )
        self.closure = make_closure("BMGC").closure
        self.other = make_closure("BMGO").closure
        tray_type = make_tray_type(pair.mfr, "BMG Tray")
        self.tray = make_tray_module(self.closure, tray_type, "Bay 1")
        # The far device keeps tray assignments and a gland entry the split hands to the new piece.
        far_tray = make_tray_module(self.y, tray_type, "Bay 1")
        for tube in self.fc.buffer_tubes.all():
            TubeAssignment.objects.create(closure=self.y, tray=far_tray, buffer_tube=tube)
        site = Site.objects.create(name="BMG Loop", slug="bmg-loop")
        self.loop = SlackLoop.objects.create(fiber_cable=self.fc, site=site, start_mark=300, end_mark=330)
        # A cable already in place, terminated against strand order at the far end, that no FiberCable describes yet.
        near, self.near_ports = make_mapped_rear_ports(self.x, ["N1", "N2"], "{rp}-{i}", positions=6)
        far, self.far_ports = make_mapped_rear_ports(self.y, ["P1", "P2"], "{rp}-{i}", positions=6)
        self.bare = Cable.objects.create(label="bare")
        connect_tube_cable(self.bare, zip(near, reversed(far), strict=True))

    def work(self):
        """What a planner does in a branch, one request per step."""
        cable_type = self.fc.fiber_cable_type
        with self.in_branch():
            new, _ = create_closure_cable(device_a=self.x, device_b=self.closure, fiber_cable_type=cable_type)
        with self.in_branch():
            link_cable_topology(here(self.bare), cable_type, self.x, port_mapping=self.numbered(self.near_ports))
        with self.in_branch():
            link_cable_topology(here(self.bare), None, self.y, port_mapping=self.numbered(self.far_ports))
        with self.in_branch():
            insert_slack_loop_into_closure(here(self.loop), here(self.closure))
        with self.in_branch():
            split_cable(here(new), here(self.other))
        with self.in_branch():
            import_live_state(SplicePlan.objects.create(closure=self.closure, name="As built"))
        with self.in_branch():
            cable = here(new.cable)
            cable.snapshot()
            cable.label = "renamed"
            cable.save()

    @staticmethod
    def numbered(ports):
        return {position: port.pk for position, port in enumerate(ports, start=1)}

    def test_merging_gives_main_what_the_branch_had(self):
        before = plant_rows()
        self.work()
        assert plant_rows() == before
        with activate_branch(self.branch):
            built = plant_rows()
        assert FiberStrand.objects.count() == 12
        self.merge()
        assert FiberStrand.objects.count() == 60
        assert not differences(plant_rows(), built)


class TestReplaying(TestCase):
    def test_only_a_running_replay_counts(self):
        """A merge that fails or finds nothing to do never says it ended (#276)."""
        branch = Branch(name="Idle")
        branch.save(provision=False)

        def status(value):
            Branch.objects.filter(pk=branch.pk).update(status=value)

        assert not replaying()
        pre_merge.send(sender=Branch, branch=branch, user=None)
        status("merging")
        assert replaying()
        status("ready")
        assert not replaying()
        # The stale start is forgotten, not merely ignored.
        status("merging")
        assert not replaying()
        pre_merge.send(sender=Branch, branch=branch, user=None)
        post_merge.send(sender=Branch, branch=branch, user=None)
        assert not replaying()


class TestGuardsLetReplayThrough(BranchTestCase):
    """The delete and port-mapping guards judge a user's action, not its replay (#276)."""

    def build_main(self):
        make_x_to_y_cable(self, "BRP")
        fct = self.fc.fiber_cable_type
        self.gone_in_main, self.gone_in_branch = make_closure("BRPM").closure, make_closure("BRPB").closure
        for closure in (self.gone_in_main, self.gone_in_branch):
            create_closure_cable(device_a=self.x, device_b=closure, fiber_cable_type=fct)
        self.cut_into = make_closure("BRPC").closure
        site = Site.objects.create(name="BRP Loop", slug="brp-loop")
        self.loop = SlackLoop.objects.create(fiber_cable=self.fc, site=site, start_mark=300, end_mark=330)
        self.riding = FiberCircuit.objects.create(name="BRP riding", strand_count=1)
        assign_strand_path(self.riding, analyzed_path(self.fc.fiber_strands.first()))
        self.route = make_patched_route("BRPV")
        self.cut_off = FiberCircuit.objects.create(name="BRP cut off", strand_count=1)
        assign_strand_path(self.cut_off, analyzed_path(self.route.strand))

    def test_sync_and_merge_replay_what_the_guards_refuse_a_user(self):
        devices, authorizations = Device.objects, RouteChangeAuthorization.objects
        with self.request():
            here(self.gone_in_main).delete()
        with activate_branch(self.branch):
            assert devices.filter(pk=self.gone_in_main.pk).exists()
        self.branch.sync(self.user)
        with activate_branch(self.branch):
            assert not devices.filter(pk=self.gone_in_main.pk).exists()

        cable_id = self.route.fiber_cable.cable_id
        with self.in_branch():
            here(self.gone_in_branch).delete()
        with self.in_branch(), fms_protection_bypass():
            Cable.objects.get(pk=cable_id).delete()
        with self.in_branch():
            insert_slack_loop_into_closure(here(self.loop), here(self.cut_into))
            assert authorizations.filter(circuit=self.riding).exists()
        assert not authorizations.exists()

        self.branch.refresh_from_db()
        self.merge()
        assert not devices.filter(pk=self.gone_in_branch.pk).exists()
        assert not Cable.objects.filter(pk=cable_id).exists()
        assert authorizations.get().circuit == self.riding

        # The guards are back for whoever deletes next.
        with pytest.raises(ProtectedError):
            here(self.route.patch).delete()

    @pytest.mark.skipif(
        Version(settings.RELEASE.version) < Version("4.7.6"),
        reason="NetBox before 4.7.6 logs a new cable in a way netbox-branching cannot revert, with or without fms",
    )
    def test_a_revert_takes_back_a_cable(self):
        before = plant_rows()
        with self.in_branch():
            create_closure_cable(device_a=self.x, device_b=self.gone_in_main, fiber_cable_type=self.fc.fiber_cable_type)
        self.merge()
        assert differences(plant_rows(), before)
        self.branch.revert(self.user)
        assert not differences(plant_rows(), before)

    def test_a_revert_walks_a_plan_backwards(self):
        before = plant_rows()
        with self.in_branch():
            plan = SplicePlan.objects.create(closure=self.cut_into, name="BRP plan")
        with self.in_branch():
            plan = here(plan)
            plan.snapshot()
            plan.status = "archived"
            plan.save()
        self.merge()
        assert differences(plant_rows(), before)
        self.branch.revert(self.user)
        assert not differences(plant_rows(), before)


class TestPathAnalysisStaysInMain(BranchTestCase):
    """The analysis describes main: a branch neither writes it nor is judged by it (#273)."""

    ANALYSIS = (FiberStrandPath, FiberStrandPathHop, FiberStrandPathViaCable, PathAnomaly, PathAnalysisQueue)

    def build_main(self):
        self.route = make_patched_route("BPA")
        make_x_to_y_cable(self, "BPX")
        self.path = analyzed_path(self.route.strand)
        self.free = FiberStrandPath.objects.get(hops__strand=self.fc.fiber_strands.get(position=1))
        self.circuit = FiberCircuit.objects.create(name="BPA circuit", strand_count=1, status="active")
        self.assignment = assign_strand_path(self.circuit, self.path)
        self.waiting = FiberCircuit.objects.create(name="BPA waiting", strand_count=12, status="active")
        PathAnomaly.objects.create(kind="loop", strand=self.fc.fiber_strands.get(position=2))
        PathAnalysisQueue.objects.all().delete()
        PathAnalysisQueue.objects.create(device=self.y, reason="cable_changed")

    def analysis(self):
        return {model.__name__: list(model.objects.order_by("pk").values()) for model in self.ANALYSIS}

    def test_work_in_a_branch_reaches_the_analysis_only_with_the_merge(self):
        before = self.analysis()
        PathAnalysisJob.enqueue.reset_mock()
        with self.in_branch(), fms_protection_bypass():
            here(self.route.patch).delete()
            here(self.route.dev_d).delete()
        with self.in_branch():
            here(self.fc.cable).delete()
        with self.in_branch():
            new = Device.objects.create(
                name="BPA new", site=self.x.site, device_type=self.x.device_type, role=self.x.role
            )
            create_closure_cable(
                device_a=here(self.route.dev_x), device_b=new, fiber_cable_type=self.fc.fiber_cable_type
            )
        assert self.analysis() == before
        PathAnalysisJob.enqueue.assert_not_called()
        assert protecting_assignments("cable", [self.route.patch.pk]).exists()

        self.merge()
        PathReconcileJob.enqueue.assert_called_once_with()
        assert {row["device_id"] for row in self.analysis()["PathAnalysisQueue"]} > {self.y.pk, new.pk}
        run_reconcile()
        self.assignment.refresh_from_db()
        assert (self.assignment.is_broken, self.assignment.broken_reason) == (True, "hops_changed")

    def test_a_branch_refuses_to_delete_plant_in_service(self):
        """The branch's own assignments decide, over the routes main knows (#276)."""
        for plant in (self.route.patch, self.route.strand, self.route.dev_d):
            with self.subTest(plant=plant), pytest.raises(ProtectedError), self.in_branch():
                here(plant).delete()
        with self.in_branch():
            here(self.assignment).delete()
        with self.in_branch():
            here(self.route.patch).delete()
        with pytest.raises(ProtectedError):
            here(self.route.patch).delete()

        self.merge()
        assert not Cable.objects.filter(pk=self.route.patch.pk).exists()
        assert not FiberCircuitPath.objects.filter(pk=self.assignment.pk).exists()

    def test_broken_circuits_are_reported_for_main_only(self):
        FiberCircuitPath.objects.filter(pk=self.assignment.pk).update(is_broken=True)
        assert broken_circuits_on(self.route.strand, self.user) == [self.circuit]
        with activate_branch(self.branch):
            assert broken_circuits_on(here(self.route.strand), self.user) == []

    def test_a_branch_shows_and_picks_from_mains_paths(self):
        with self.in_branch(), fms_protection_bypass():
            here(self.fc.fiber_strands.get(position=2)).delete()
            here(self.route.strand).delete()
            (waiting,) = assign_paths(here(self.waiting), [self.free], allow_incomplete=True)
        with self.in_branch():
            here(self.assignment).delete()
            with pytest.raises(ValidationError, match="deleted in this branch"):
                assign_paths(here(self.circuit), [self.path], allow_incomplete=True)
        with activate_branch(self.branch):
            offered = {
                path.pk
                for group in find_assignable_path_groups(1, circuit_status="active", allow_incomplete=True)
                for path in group.paths
            }
        gone = FiberStrandPath.objects.get(hops__strand=self.fc.fiber_strands.get(position=2))
        assert offered
        assert offered.isdisjoint({self.free.pk, gone.pk, self.path.pk})

        self.client.force_login(self.user)
        in_branch = {"_branch": self.branch.schema_id}
        for path in (
            f"/plugins/fms/fiber-paths/{self.path.pk}/",
            "/plugins/fms/fiber-paths/",
            "/plugins/fms/path-anomalies/",
            "/plugins/fms/path-analysis-queue/",
        ):
            response = self.client.get(path, in_branch)
            assert response.status_code == 200, path
            assert "describes main" in response.content.decode(), path
        trace, anomalies, protecting = (
            self.client.get(f"/api/plugins/fms/{path}/", {**in_branch, **query}).json()
            for path, query in (
                (f"fiber-circuit-paths/{waiting.pk}/trace", {}),
                ("path-anomalies", {}),
                ("fiber-circuits/protecting", {"cable": self.route.patch.pk}),
            )
        )
        assert trace["hops"]
        assert anomalies["count"] == 1
        # The branch released the circuit's path, so there its plant is free.
        assert protecting == []
        query = {"cable": self.route.patch.pk, "_branch": ""}
        protecting = self.client.get("/api/plugins/fms/fiber-circuits/protecting/", query).json()
        assert [circuit["id"] for circuit in protecting] == [self.circuit.pk]

    def test_a_path_assigned_in_a_branch_outlives_its_plant_in_main(self):
        with self.in_branch():
            assign_paths(here(self.waiting), [self.free], allow_incomplete=True)
        with self.request():
            here(self.fc.cable).delete()
        run_reconcile()
        self.merge()
        run_reconcile()
        assignment = FiberCircuitPath.objects.get(circuit=self.waiting)
        assert (assignment.strand_path_id, assignment.broken_reason) == (self.free.pk, "path_lost")


class TestPlanDiffsAfterReplay(TestCase):
    def test_a_merge_and_a_revert_flag_every_plan(self):
        """Older change records still carry a cached diff, so replaying one can write a wrong cache as fresh (#277)."""
        plan = SplicePlan.objects.create(closure=make_closure("BPD").closure, name="BPD plan")
        branch = Branch(name="BPD")
        branch.save(provision=False)
        for signal in (post_merge, post_revert):
            SplicePlan.objects.filter(pk=plan.pk).update(cached_diff={}, diff_stale=False)
            signal.send(sender=Branch, branch=branch, user=None)
            plan.refresh_from_db()
            assert plan.diff_stale
