"""Background jobs of the fiber path analysis."""

import logging
import time
import uuid
from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.db import DEFAULT_DB_ALIAS
from django.http import QueryDict
from django.utils.datastructures import MultiValueDict
from netbox.jobs import JobRunner
from netbox.plugins import get_plugin_config
from utilities.request import NetBoxFakeRequest, apply_request_processors

from .branching_compat import atomic, branch_touches_plant
from .models import FiberCircuitPath, PathAnalysisQueue
from .path_analysis import analyze_devices, run_reconcile, try_analysis_lock
from .path_queue import schedule_analysis

logger = logging.getLogger(__name__)


def analysis_user():
    """The inactive service user the analysis writes change-log entries as when no job user exists."""
    User = get_user_model()  # noqa: N806
    username = get_plugin_config("netbox_fms", "analysis_username")
    user, created = User.objects.get_or_create(username=username, defaults={"is_active": False})
    if created:
        user.set_unusable_password()
        user.save()
    return user


@contextmanager
def analysis_request(user=None):
    """Run the analysis as a NetBox request so its writes are change-logged and fire event rules.

    NetBox's change logging bails out when no current request is set, and a
    worker has none; the breaking of an assignment and the circuit's
    ``is_broken`` flip are exactly the changes event rules are meant to see.
    Writes are attributed to ``user`` (the job's) or to the service user.
    """
    request = NetBoxFakeRequest(
        {
            "id": uuid.uuid4(),
            "user": user or analysis_user(),
            "method": "",
            "path": "",
            "path_info": "",
            "META": {},
            "COOKIES": {},
            "GET": QueryDict(),
            "POST": QueryDict(),
            "FILES": MultiValueDict(),
        }
    )
    with apply_request_processors(request):
        yield request


class PathReconcileJob(JobRunner):
    """Rebuild every stored fiber path from the plant; the safety net under the change queue."""

    class Meta:
        name = "Fiber path reconcile"

    def run(self, *args, **kwargs):
        with analysis_request(self.job.user), atomic():
            if not try_analysis_lock():
                self.logger.warning("Another fiber path analysis holds the lock; skipping this reconcile")
                return
            stats = run_reconcile()
        self.logger.info("Reconciled fiber paths: %s", stats.summary())


class PathAnalysisJob(JobRunner):
    """Re-analyze the fiber paths through the devices queued since the last run.

    One transaction under the analysis lock: snapshot the queue, analyze the
    distinct devices, delete exactly the snapshot rows. Rows inserted while
    it runs survive for their own scheduled run; an exception rolls
    everything back so the next run retries.
    """

    class Meta:
        name = "Fiber path analysis"

    def run(self, *args, **kwargs):
        started = time.monotonic()
        with analysis_request(self.job.user), atomic():
            if not try_analysis_lock():
                self.logger.info("Another fiber path analysis holds the lock; rescheduling one window later")
                schedule_analysis()
                return
            rows = list(PathAnalysisQueue.objects.values_list("pk", "device_id"))
            if not rows:
                self.logger.info("Queue empty; nothing to analyze")
                return
            stats = analyze_devices({device_id for _pk, device_id in rows})
            PathAnalysisQueue.objects.filter(pk__in=[pk for pk, _device_id in rows]).delete()
        self.logger.info("Analyzed %d queue rows in %.1fs: %s", len(rows), time.monotonic() - started, stats.summary())


VIA_CABLE_INDEX_MIGRATION = ("netbox_fms", "0043_fiberstrandpathviacable")


def seed_via_cables_after_migrate(sender, using=DEFAULT_DB_ALIAS, plan=None, **kwargs):
    """Enqueue one reconcile after the migrate that creates the via-cable index, when assignments exist.

    The migration that adds the index only creates its table; path analysis
    fills it. Until it has run, the patch cords and jumpers on assigned
    routes are unprotected while the assignments look healthy, so the fill
    is not left to the next scheduled reconcile. An assignment of any state
    counts: an inactive one can be activated without a new analysis.

    Only the migrate whose plan applies that migration enqueues. Checking for
    an empty index instead would enqueue on every later migrate of a plant
    whose routes have no patch cord or jumper, where the index stays empty.

    This is best effort. A worker that was left running during ``migrate``
    takes the job with the previous version of the plugin loaded and fills
    nothing; the upgrade note therefore asks for ``reconcile_fiber_paths``
    after the services are restarted.

    A failure to enqueue (no Redis during ``migrate``) is logged, never
    raised: it must not fail the migration.
    """
    if using != DEFAULT_DB_ALIAS:
        return
    applied = {(m.app_label, m.name) for m, backwards in plan or () if not backwards}
    if VIA_CABLE_INDEX_MIGRATION not in applied or not FiberCircuitPath.objects.exists():
        return
    _enqueue_reconcile(
        "Could not enqueue the fiber path reconcile that fills the via-cable index; patch cords and "
        "splice jumpers on assigned routes stay unprotected until it runs. Run "
        "'manage.py reconcile_fiber_paths' to fill it now."
    )


def reconcile_after_replay(sender, branch, **kwargs):
    """Enqueue one reconcile after a branch that touched the plant was merged into main or reverted.

    The replayed changes queue their devices like any other change, but an
    assignment made in the branch is a snapshot of the path as it was then;
    when main changed the path since, only the reconcile notices.
    """
    if branch_touches_plant(branch):
        _enqueue_reconcile(
            "Could not enqueue the fiber path reconcile after the replay of a branch. Run "
            "'manage.py reconcile_fiber_paths' to check the circuits it assigned."
        )


def _enqueue_reconcile(warning):
    """Best effort: a failure (no Redis, say) is logged with ``warning`` and never fails what already happened."""
    try:
        PathReconcileJob.enqueue()
    except Exception:
        logger.warning(warning, exc_info=True)
