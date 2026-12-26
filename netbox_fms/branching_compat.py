"""Optional bridge to netbox-branching.

netbox-branching is a companion plugin: fms works without it. While a branch
is active its router sends reads and writes of change-logged models to the
branch's own database connection, and everything else (the path analysis
tables among them) stays on the default one. Code that cares goes through
this module, which imports ``netbox_branching`` inside its functions, never at
module level.
"""

from contextlib import contextmanager
from contextvars import ContextVar

from django.apps import apps
from django.db import DEFAULT_DB_ALIAS, router, transaction
from django.db.models import Q

__all__ = (
    "ReadsMainMixin",
    "atomic",
    "branch_is_active",
    "branch_touches_plant",
    "connect_replay_signals",
    "on_main",
    "paths_awaited_by_branches",
    "replaying",
)

# The NetBox models the path analysis reads, by app; every model of this plugin counts as well.
PLANT_MODELS = {
    "dcim": ("cable", "cabletermination", "device", "frontport", "portmapping", "rearport"),
    "circuits": ("circuit", "circuittermination"),
}

# The pk of the branch whose sync, merge or revert was started last in this context, if any.
_replayed_branch: ContextVar[int | None] = ContextVar("fms_replayed_branch", default=None)


def branch_is_active():
    """Whether the current request or job works in a branch rather than in main."""
    if not apps.is_installed("netbox_branching"):
        return False
    from netbox_branching.contextvars import active_branch

    return active_branch.get() is not None


@contextmanager
def atomic():
    """A transaction over every database a plant change writes to; use it instead of ``transaction.atomic``.

    Outside a branch that is the default database alone. Inside one it is the
    branch's connection, which ``transaction.atomic`` would leave in
    autocommit (nothing rolls back and row locks are refused), nested in a
    transaction on the default database, which still takes the writes of
    models that are not branched. Works as a decorator too; the databases are
    chosen on every call.
    """
    from .models import FiberCable

    with transaction.atomic(using=DEFAULT_DB_ALIAS):
        alias = router.db_for_write(FiberCable)
        if alias == DEFAULT_DB_ALIAS:
            yield
        else:
            with transaction.atomic(using=alias):
                yield


def replaying():
    """Whether netbox-branching is replaying a branch's changes: a sync, a merge or a revert.

    What is replayed was allowed when somebody first did it, so rules that
    judge a user's action do not apply again.

    The started signal alone does not prove a replay is running: an
    operation that fails, or finds nothing to do, sends no finished signal.
    The branch's stored status settles it, for that is reset either way.
    """
    branch_id = _replayed_branch.get()
    if branch_id is None:
        return False
    from netbox_branching.choices import BranchStatusChoices
    from netbox_branching.models import Branch

    running = (BranchStatusChoices.SYNCING, BranchStatusChoices.MERGING, BranchStatusChoices.REVERTING)
    if Branch.objects.filter(pk=branch_id, status__in=running).exists():
        return True
    _replayed_branch.set(None)
    return False


def _replay_started(sender, branch, **kwargs):
    _replayed_branch.set(branch.pk)


def _replay_finished(sender, **kwargs):
    _replayed_branch.set(None)


@contextmanager
def on_main():
    """Read main even while a branch is active, for whatever describes main only."""
    if not branch_is_active():
        yield
        return
    from netbox_branching.utilities import deactivate_branch

    with deactivate_branch():
        yield


class ReadsMainMixin:
    """A view (or viewset) that answers from main whichever branch is active: path analysis exists only there."""

    def dispatch(self, request, *args, **kwargs):
        with on_main():
            return super().dispatch(request, *args, **kwargs)


def paths_awaited_by_branches(path_ids):
    """Of these fiber paths, the ones an assignment made in a branch still to be merged refers to."""
    if not apps.is_installed("netbox_branching"):
        return set()
    from core.choices import ObjectChangeActionChoices
    from netbox_branching.choices import BranchStatusChoices
    from netbox_branching.models import ChangeDiff

    return set(
        ChangeDiff.objects.filter(
            object_type__app_label="netbox_fms",
            object_type__model="fibercircuitpath",
            action=ObjectChangeActionChoices.ACTION_CREATE,
            modified__strand_path__in=list(path_ids),
        )
        .exclude(branch__status__in=(BranchStatusChoices.MERGED, BranchStatusChoices.ARCHIVED))
        .values_list("modified__strand_path", flat=True)
    )


def branch_touches_plant(branch):
    """Whether the branch changed anything the path analysis reads."""
    from netbox_branching.models import ChangeDiff

    touched = Q(object_type__app_label="netbox_fms")
    for app_label, models in PLANT_MODELS.items():
        touched |= Q(object_type__app_label=app_label, object_type__model__in=models)
    return ChangeDiff.objects.filter(touched, branch=branch).exists()


def _refresh_plan_diffs(sender, **kwargs):
    """Flag every splice plan for a fresh diff: older change records carry a cached one, and a replay writes it back."""
    from .models import SplicePlan

    SplicePlan.objects.update(diff_stale=True)


def connect_replay_signals():
    """Follow netbox-branching's syncs, merges and reverts, when it is installed. Called from AppConfig.ready()."""
    if not apps.is_installed("netbox_branching"):
        return
    from netbox_branching import signals

    from .jobs import reconcile_after_replay

    for operation in ("sync", "merge", "revert"):
        started, finished = getattr(signals, f"pre_{operation}"), getattr(signals, f"post_{operation}")
        started.connect(_replay_started, dispatch_uid=f"fms_{operation}_started")
        finished.connect(_replay_finished, dispatch_uid=f"fms_{operation}_finished")
    for signal in (signals.post_merge, signals.post_revert):
        signal.connect(_refresh_plan_diffs, dispatch_uid="fms_refresh_plan_diffs")
        signal.connect(reconcile_after_replay, dispatch_uid="fms_reconcile_after_replay")
