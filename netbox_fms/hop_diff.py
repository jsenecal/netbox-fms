"""What changed under a broken assignment: its assigned hops against the path's current hops."""

from __future__ import annotations

from difflib import SequenceMatcher
from itertools import zip_longest
from typing import NamedTuple

from circuits.models import Circuit
from dcim.models import Cable
from django.db.models import prefetch_related_objects
from django.utils.translation import gettext_lazy as _

from .assignment import acknowledgeable_assignments
from .choices import AssignmentBrokenReasonChoices
from .models import FiberStrand, refs_from_json

UNCHANGED, ADDED, REMOVED, CHANGED = "unchanged", "added", "removed", "changed"

# Hop reference type -> (label, queryset the reference resolves through).
HOP_KINDS = {
    "strand": (_("Strand"), FiberStrand.objects.select_related("fiber_cable__cable")),
    "cable": (_("Cable"), Cable.objects.all()),
    "provider_circuit": (_("Provider circuit"), Circuit.objects.all()),
}


class HopChange(NamedTuple):
    """One row of a hop diff; a side is None where the hop exists only on the other."""

    status: str
    assigned: tuple | None
    current: tuple | None


def diff_hops(assigned, current):
    """Line the assigned ``(type, id)`` hops up with the current ones, in route order.

    A hop on both sides is unchanged, one only in ``current`` added, one only
    in ``assigned`` removed. Where a stretch was replaced, old and new hops
    pair up position by position as changed; the longer side spills over as
    removed or added.
    """
    rows = []
    for tag, a_start, a_end, c_start, c_end in SequenceMatcher(None, assigned, current, autojunk=False).get_opcodes():
        for old, new in zip_longest(assigned[a_start:a_end], current[c_start:c_end]):
            if tag == "equal":
                status = UNCHANGED
            elif old is None:
                status = ADDED
            elif new is None:
                status = REMOVED
            else:
                status = CHANGED
            rows.append(HopChange(status, old, new))
    return rows


def visible_by_pk(user, queryset, ids):
    """The objects with these ids that the user may view, keyed by pk."""
    return queryset.restrict(user, "view").in_bulk({pk for pk in ids if pk is not None})


def _resolve(user, refs):
    """A display cell per hop reference: the object when viewable, else hidden, or deleted when it is gone.

    A snapshot outlives the plant it names: a strand, cable or provider
    circuit removed since the assignment leaves an id that resolves to nothing.
    """
    cells = {}
    for kind, (label, queryset) in HOP_KINDS.items():
        ids = {ref_id for ref_kind, ref_id in refs if ref_kind == kind}
        visible = visible_by_pk(user, queryset, ids)
        unseen = ids - visible.keys()
        existing = set(queryset.filter(pk__in=unseen).values_list("pk", flat=True)) if unseen else set()
        for ref_id in ids:
            cells[kind, ref_id] = {
                "kind": kind,
                "label": label,
                "id": ref_id,
                "object": visible.get(ref_id),
                "hidden": ref_id in existing,
                "deleted": ref_id in unseen - existing,
            }
    return cells


def broken_assignment_diffs(user, circuit, assignments):
    """The hop diff of each active broken assignment among these assignments of ``circuit``, in the order given.

    Every hop is resolved through the user's view permission. ``blocker``
    says why acknowledging the route will not clear an assignment (the path
    crosses a fault, or has no hops left to accept); None when it will.
    """
    broken = [assignment for assignment in assignments if assignment.active and assignment.is_broken]
    if not broken:
        return []
    prefetch_related_objects(broken, "strand_path__hops")
    changes = {a.pk: diff_hops(refs_from_json(a.assigned_hops), a.strand_path.hop_refs()) for a in broken}
    cells = _resolve(
        user, {ref for rows in changes.values() for row in rows for ref in (row.assigned, row.current) if ref}
    )
    acknowledgeable = set(acknowledgeable_assignments(circuit).values_list("pk", flat=True))
    diffs = []
    for assignment in broken:
        rows = changes[assignment.pk]
        if assignment.pk in acknowledgeable:
            blocker = None
        elif assignment.strand_path.is_defective:
            blocker = AssignmentBrokenReasonChoices.FAULTED
        else:
            blocker = AssignmentBrokenReasonChoices.PATH_LOST
        diffs.append(
            {
                "assignment": assignment,
                "rows": [
                    {"status": row.status, "assigned": cells.get(row.assigned), "current": cells.get(row.current)}
                    for row in rows
                ],
                "has_changes": any(row.status != UNCHANGED for row in rows),
                "blocker": blocker,
            }
        )
    return diffs
