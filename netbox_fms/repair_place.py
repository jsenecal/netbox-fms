"""Where a cut falls on a fiber cable, and which piece each thing on the cable goes to.

A cut is known on up to two axes: the sheath mark and the meters from the
cable's A end. Slack loops live on the mark axis, fault distances on the
meter axis; one classifier places both against the cuts. Route segments
(netbox-pathways) follow the leg boundary the new closure sits at.

Nothing here knows how the plant is cut; ``repair`` does that and then
calls in here to move what hangs off the cable.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError

from . import pathways_compat
from .fault_location import (
    boundaries_touching,
    dcim_length_m,
    distance_mark,
    distance_past_cable,
    from_meters,
    location_nodes,
    mark_distance_m,
    mark_within_cable,
    route_legs,
)

A = "a"
SECTION = "section"
B = "b"
STRADDLES = "straddles"
UNKNOWN = "unknown"

NOTE_DISTANCE_LOST = "The cable was cut and the distance could not be carried over to this piece."


@dataclass(frozen=True)
class Cut:
    """One cut: its sheath mark and its distance in meters from the cable's A end, each None when unknown."""

    mark: Decimal | None = None
    distance_m: Decimal | None = None

    def length_before(self, unit):
        """The length of the piece from the A end to this cut, in ``unit``; None when the distance is unknown."""
        return None if self.distance_m is None else from_meters(self.distance_m, unit)


@dataclass(frozen=True)
class Cuts:
    """The cuts bounding a replaced stretch: ``a`` nearer the cable's A end, ``b`` nearer its B end."""

    a: Cut | None = None
    b: Cut | None = None


def length_after(fiber_cable, cut):
    """The length of the piece from ``cut`` to the B end, in the cable's unit; None when it cannot be known."""
    length = dcim_length_m(fiber_cable.cable)
    if length is None or cut.distance_m is None or cut.distance_m > length:
        return None
    return from_meters(length - cut.distance_m, fiber_cable.cable.length_unit)


def cut_position(fiber_cable, *, mark=None, distance_m=None):
    """The Cut at a sheath mark or at a distance from the A end, with the other axis derived when it can be.

    The conversion needs the cable's start mark and its type's mark unit.
    A position outside the cable is refused.
    """
    if (mark is None) == (distance_m is None):
        raise ValidationError("A cut is given as a sheath mark or as a distance from the A end, not both.")
    if mark is not None:
        if not mark_within_cable(fiber_cable, mark):
            raise ValidationError(
                f"Mark {mark} is outside the cable's marks ({fiber_cable.start_mark} to {fiber_cable.end_mark})."
            )
        return Cut(mark=mark, distance_m=mark_distance_m(fiber_cable, mark))
    if distance_m < 0 or distance_past_cable(fiber_cable, distance_m):
        raise ValidationError(f"A cut {distance_m} m from the A end is past the end of the cable.")
    return Cut(mark=distance_mark(fiber_cable, distance_m), distance_m=distance_m)


def classify(item_range, cuts, axis):
    """Which piece holds ``item_range``, a ``(low, high)`` pair on ``axis`` ("mark" or "distance_m").

    Returns ``a`` or ``b`` for the piece outside the cuts, ``section`` for
    the stretch between them (everything, when there is no cut on a side),
    ``straddles`` for a range a cut runs through, and ``unknown`` when the
    item or a cut has no value on this axis. A point equal to a cut is on
    the stretch; a range that only touches a cut is not. Two cuts whose
    marks fall from ``a`` to ``b`` are read as marks that count down.
    """
    low, high = item_range
    a_cut, b_cut = (None if cut is None else getattr(cut, axis) for cut in (cuts.a, cuts.b))
    if low is None or high is None or (cuts.a and a_cut is None) or (cuts.b and b_cut is None):
        return UNKNOWN
    if a_cut is not None and b_cut is not None and a_cut > b_cut:
        # Sheath marks that count down from the A end: mirror the axis so it rises from A to B.
        a_cut, b_cut, low, high = -a_cut, -b_cut, -low, -high
    low, high = min(low, high), max(low, high)
    is_range = low < high
    if a_cut is not None and (high < a_cut or (is_range and high == a_cut)):
        return A
    if b_cut is not None and (low > b_cut or (is_range and low == b_cut)):
        return B
    if (a_cut is None or low >= a_cut) and (b_cut is None or high <= b_cut):
        return SECTION
    return STRADDLES


def fault_side(fault, cuts, a_device_id, b_device_id):
    """The piece an open fault lies on: by its distance, else its mark, else the end device it sits at."""
    for value, axis in ((fault.distance_from_a, "distance_m"), (fault.location_mark, "mark")):
        side = classify((value, value), cuts, axis)
        if side != UNKNOWN:
            return side
    return {a_device_id: A, b_device_id: B}.get(fault.located_at_id, UNKNOWN)


def change_logged(obj, **fields):
    """Set fields on a change-logged object and save it."""
    obj.snapshot()
    for name, value in fields.items():
        setattr(obj, name, value)
    obj.save()


def move_fault(fault, piece, start):
    """Move a fault to ``piece``, which begins at the Cut ``start`` of the fault's present cable.

    The strands are re-mapped by position and the distance is re-based to
    the piece's A end. The mark stays (same sheath) and so does the OTDR
    evidence: no evidence field changes, so the save does not re-estimate
    and the re-based distance survives. A distance that cannot be re-based
    is dropped with a note.
    """
    positions = list(fault.strands.values_list("position", flat=True))
    fault.snapshot()
    fault.fiber_cable = piece
    if fault.distance_from_a is not None:
        if start.distance_m is not None and fault.distance_from_a >= start.distance_m:
            fault.distance_from_a -= start.distance_m
        else:
            fault.clear_located_at()
            fault.estimate_note = NOTE_DISTANCE_LOST
    fault.save()
    if positions:
        fault.strands.set(piece.fiber_strands.filter(position__in=positions))


def redistribute_to_tail(fiber_cable, tail, cuts, b_device_id):
    """After a cut, move to ``tail`` the slack loops and open faults that lie past ``cuts.b``.

    ``fiber_cable`` is the original record, now the piece before
    ``cuts.a``; ``tail`` begins at ``cuts.b`` and reaches the old B-end
    device. Whatever cannot be placed past the cut stays on the original.
    """
    for loop in fiber_cable.slack_loops.all():
        if classify((loop.start_mark, loop.end_mark), cuts, "mark") == B:
            change_logged(loop, fiber_cable=tail)
    for fault in fiber_cable.faults.open():
        if fault_side(fault, cuts, None, b_device_id) == B:
            move_fault(fault, tail, cuts.b)


@dataclass(frozen=True)
class RouteCut:
    """Where a cut divides a cable's route: the segments that go to the piece after it, in route order.

    ``copy_of`` is the segment the cut falls inside, if any: it stays with
    the piece before the cut and the piece after it gets a copy.
    """

    moved: tuple[int, ...] = ()
    copy_of: int | None = None


def device_nodes(device):
    """The pathways nodes a device sits at: its location chain and the structures those locations are."""
    from netbox_pathways.attachment import location_chain

    return location_nodes(location_chain(device.location))


def route_choices(cable_id):
    """The places a cut can divide the cable's route, as ``(value, label)`` form choices in route order."""
    if not pathways_compat.pathways_installed():
        return []
    choices = []
    legs = route_legs(cable_id)
    for index, leg in enumerate(legs):
        choices.append((f"boundary:{index}", f"Before segment {leg.sequence}"))
        choices.append((f"inside:{leg.segment_pk}", f"Inside segment {leg.sequence}"))
    if legs:
        choices.append((f"boundary:{len(legs)}", f"After segment {legs[-1].sequence}"))
    return choices


def route_cut(cable_id, nodes, choice=""):
    """Where a cut at the pathways ``nodes`` divides the cable's route, or None when there is no route.

    The cut sits at the one leg boundary the nodes touch. When they touch
    none (the closure is mid-pathway) or several (the route revisits the
    place), ``choice`` must say where: a value of :func:`route_choices`.
    A ValidationError asks for it otherwise.
    """
    if not pathways_compat.pathways_installed():
        return None
    legs = route_legs(cable_id)
    if not legs:
        return None
    segments = [leg.segment_pk for leg in legs]
    kind, _, value = choice.partition(":")
    if kind == "inside" and value.isdigit() and int(value) in segments:
        return RouteCut(moved=tuple(segments[segments.index(int(value)) + 1 :]), copy_of=int(value))
    if kind == "boundary" and value.isdigit() and int(value) <= len(legs):
        return RouteCut(moved=tuple(segments[int(value) :]))
    if choice:
        raise ValidationError(f"{choice} is not a place on this cable's route.")
    hits = boundaries_touching(legs, nodes)
    if len(hits) != 1:
        raise ValidationError(
            "The closure cannot be placed on the cable's route "
            f"(it touches {len(hits)} segment boundaries); choose where the route is cut."
        )
    return RouteCut(moved=tuple(segments[hits[0] :]))


def move_route_tail(cut, cable_id, tail_cable_id):
    """Hand the route segments past ``cut`` to the tail cable and renumber both routes from 1.

    Rows are moved, not re-created, so their lashing and comments ride
    along. A segment the cut falls inside is copied for the tail (same
    pathway and comments, no lashing).
    """
    from netbox_pathways.models import CableSegment

    segments = CableSegment.objects.in_bulk(cut.moved)
    copies = 0
    if cut.copy_of is not None:
        inside = CableSegment.objects.get(pk=cut.copy_of)
        copies = 1
        CableSegment.objects.create(
            cable_id=tail_cable_id, pathway_id=inside.pathway_id, comments=inside.comments, sequence=1
        )
    # The tail has no other segments, so the moved rows cannot collide on (cable, sequence).
    for sequence, pk in enumerate(cut.moved, start=copies + 1):
        change_logged(segments[pk], cable_id=tail_cable_id, sequence=sequence)
    for sequence, segment in enumerate(CableSegment.objects.route_of(cable_id), start=1):
        if segment.sequence != sequence:
            change_logged(segment, sequence=sequence)
