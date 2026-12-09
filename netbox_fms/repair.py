"""Cable repair: the plant primitives that cut a fiber cable at a splice closure.

``reterminate_end`` moves one end of a cable to a closure and
``tail_piece`` builds the new cable that takes over the freed end;
``split_cable`` is the two together. ``splice_through`` joins two pieces
with live splices and ``record_joints`` files them in an archived splice
plan. Where the things hanging off the cable go is ``repair_place``'s
business. Slack-loop insertion is the first operation built on them.
"""

from dataclasses import dataclass

from dcim.choices import CableLengthUnitChoices
from dcim.models import Cable, CableTermination, Device, RearPort
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404

from .assignment import authorize_route_change
from .bulk import BATCH_SIZE, SpliceSpec, announce, create_splices
from .choices import PathAnalysisReasonChoices, SplicePlanStatusChoices
from .models import ClosureCableEntry, FiberCable, FiberStrand, SplicePlan, SplicePlanEntry, TubeAssignment
from .path_queue import collecting
from .repair_place import (
    Cuts,
    cut_position,
    device_nodes,
    length_after,
    move_route_tail,
    redistribute_to_tail,
    route_cut,
)
from .services import (
    _provision_device_ports,
    auto_assign_tubes,
    mapped_front_ports,
    protecting_assignments,
    terminated_rear_ports,
)
from .signals import fms_portmapping_bypass

# FiberCable fields the new piece of a split cable inherits from the original.
COPIED_FIBER_CABLE_FIELDS = ("serial_number", "install_date", "installed_by", "notes")
# Cable fields the new piece of a split cable inherits from the original.
COPIED_CABLE_FIELDS = ("type", "status", "label", "color")

# Permissions a cable repair needs besides change on the FiberCable. It creates cables, ports and a
# FiberCable, and it makes splices live without a splice plan review, which is what approving a plan allows.
REPAIR_PERMISSIONS = (
    "dcim.add_cable",
    "dcim.add_rearport",
    "dcim.add_frontport",
    "netbox_fms.add_fibercable",
    "netbox_fms.approve_spliceplan",
)


def repair_closures(user):
    """The devices the user may cut a cable in through: ports and cables are created on them, so they must be changeable."""
    return Device.objects.restrict(user, "change")


def fiber_cable_to_repair(user, pk):
    """The FiberCable, if the user may see it (404) and repair it (403)."""
    fiber_cable = get_object_or_404(FiberCable.objects.restrict(user, "view"), pk=pk)
    if not user.has_perm("netbox_fms.change_fibercable", fiber_cable) or not user.has_perms(REPAIR_PERMISSIONS):
        raise PermissionDenied(
            "Repairing a cable requires change_fibercable and " + ", ".join(REPAIR_PERMISSIONS) + "."
        )
    return fiber_cable


def cable_ends(fiber_cable):
    """Return the (A, B) devices of a FiberCable's cable.

    Each end must terminate on RearPorts of exactly one device: the repair
    operations re-terminate and adopt rear ports, nothing else.
    """
    rp_ct = ContentType.objects.get_for_model(RearPort)
    ends = []
    for end in ("A", "B"):
        landings = set(
            CableTermination.objects.filter(cable_id=fiber_cable.cable_id, cable_end=end).values_list(
                "termination_type", "_device"
            )
        )
        if len(landings) != 1 or next(iter(landings))[0] != rp_ct.pk:
            raise ValidationError(f"The {end} end of cable {fiber_cable.cable} is not on the rear ports of one device.")
        ends.append(Device.objects.get(pk=landings.pop()[1]))
    return tuple(ends)


def check_split(fiber_cable, closure, *, a_side_rear_ports=None, b_side_rear_ports=None):
    """Refuse a split of ``fiber_cable`` at ``closure`` that could not be carried out.

    Every failure, including those of any given closure RearPorts (see
    :func:`split_cable`), is collected into one ValidationError, so the
    operator sees the whole list at once.
    """
    errors = []
    ends = None
    try:
        ends = cable_ends(fiber_cable)
    except ValidationError as exc:
        errors.extend(exc.messages)
    if not isinstance(closure, Device):
        errors.append(f"{closure} is not a device; a cable can only be split at a closure device.")
    elif ends is not None:
        for end, device in zip("AB", ends, strict=True):
            if device.pk == closure.pk:
                errors.append(f"{closure} already terminates the {end} end of cable {fiber_cable.cable}.")
    unlinked = fiber_cable.fiber_strands.filter(Q(front_port_a__isnull=True) | Q(front_port_b__isnull=True))
    errors.extend(
        f"Strand {strand.name} is not linked to a front port at both ends." for strand in unlinked.order_by("position")
    )
    for side, rear_ports in (("A-side", a_side_rear_ports), ("B-side", b_side_rear_ports)):
        if rear_ports is not None:
            errors.extend(_given_rear_port_errors(fiber_cable, closure, side, rear_ports))
    if errors:
        raise ValidationError(errors)


def _given_rear_port_errors(fiber_cable, closure, side, rear_ports):
    """Why closure RearPorts cannot take one end of the split cable: off the closure, or not one port per strand.

    The mapped global positions must be exactly 1..strand_count: a count
    alone would let a gap in one RearPort's mappings leave strands with no
    port to link to.
    """
    errors = []
    if any(rp.device_id != closure.pk for rp in rear_ports):
        errors.append(f"Every {side} rear port must be on {closure}.")
    strand_count = fiber_cable.fiber_cable_type.strand_count
    # Positions are offset by each RearPort's size, so covering 1..N with N positions in all is an exact match.
    mapped = set(mapped_front_ports(rear_ports))
    total = sum(rp.positions for rp in rear_ports)
    if total != strand_count or not mapped >= set(range(1, strand_count + 1)):
        errors.append(
            f"The {side} rear ports must map exactly strand positions 1-{strand_count}; "
            f"they map {len(mapped)} of {total} positions."
        )
    return errors


def _link_strands(fiber_cable, fk_field, front_port_ids):
    """Point each strand's ``fk_field`` at the FrontPort id of its position."""
    strands = list(fiber_cable.fiber_strands.order_by("position"))
    for strand in strands:
        setattr(strand, f"{fk_field}_id", front_port_ids[strand.position])
    FiberStrand.objects.bulk_update(strands, [fk_field], batch_size=BATCH_SIZE)
    announce(FiberStrand, strands, created=False)


def _closure_end(fiber_cable, closure, fk_field, rear_ports):
    """Link one end of ``fiber_cable`` to ports at the closure; return the RearPorts to terminate on.

    Given RearPorts are adopted by global strand position; without them,
    fresh splice ports are provisioned.
    """
    if rear_ports is None:
        provisioned = _provision_device_ports(fiber_cable, closure, "splice", fk_field, [], notify=True)
        return [rp for _container, rp, _count in provisioned]
    _link_strands(fiber_cable, fk_field, {pos: fp.pk for pos, fp in mapped_front_ports(rear_ports).items()})
    return list(rear_ports)


def _length_unit(cable):
    """The unit a piece of ``cable`` is measured in: the cable's own, or meters when it had no length."""
    return cable.length_unit or CableLengthUnitChoices.UNIT_METER


def _terminate(cable, end, rear_ports):
    setattr(cable, f"{end.lower()}_terminations", rear_ports)
    cable.full_clean()
    cable.save()


@dataclass(frozen=True)
class FreedEnd:
    """The ports a cable end left behind when it moved: the device, its RearPorts, and FrontPort id by strand position."""

    device: Device
    rear_ports: list
    front_port_ids: dict


def reterminate_end(fiber_cable, end, closure, *, rear_ports=None, length=None, **marks):
    """Move the ``end`` ("A" or "B") of ``fiber_cable`` to ``closure``; return the :class:`FreedEnd` it left.

    The strands are linked to ``rear_ports`` of the closure (fresh splice
    ports when omitted) and the Cable is re-terminated on them. The same
    saves set the Cable's ``length`` in its own unit (None clears it: the
    old length no longer holds) and any FiberCable ``marks`` given (``start_mark``,
    ``end_mark``). Nothing on the old end's device changes.
    """
    cable = fiber_cable.cable
    fk_field = f"front_port_{end.lower()}"
    old_device = cable_ends(fiber_cable)["AB".index(end)]
    freed = FreedEnd(
        device=old_device,
        rear_ports=terminated_rear_ports(cable, old_device),
        # The strands' own links, not the rear port mappings, say which port each strand lands on.
        front_port_ids=dict(fiber_cable.fiber_strands.values_list("position", fk_field)),
    )
    with fms_portmapping_bypass():
        cable.snapshot()
        cable.length, cable.length_unit = length, _length_unit(cable)
        _terminate(cable, end, _closure_end(fiber_cable, closure, fk_field, rear_ports))
    if marks:
        fiber_cable.snapshot()
        for name, value in marks.items():
            setattr(fiber_cable, name, value)
        fiber_cable.save()
    return freed


def tail_piece(fiber_cable, closure, far, *, rear_ports=None, length=None, **marks):
    """A new Cable and FiberCable of ``fiber_cable``'s type from ``closure`` to the :class:`FreedEnd` ``far``.

    The new piece adopts the freed ports strand by strand, so whatever is
    spliced or patched to them is untouched, and takes over that device's
    gland entry and tube assignments. At the closure it lands on
    ``rear_ports`` (fresh splice ports when omitted). It copies the
    original's metadata; ``length`` is in the original's unit.
    """
    cable = fiber_cable.cable
    with fms_portmapping_bypass():
        new_cable = Cable(
            length=length,
            length_unit=_length_unit(cable),
            **{field: getattr(cable, field) for field in COPIED_CABLE_FIELDS},
        )
        new_cable.save()
        new_fc = FiberCable.objects.create(
            cable=new_cable,
            fiber_cable_type=fiber_cable.fiber_cable_type,
            **{field: getattr(fiber_cable, field) for field in COPIED_FIBER_CABLE_FIELDS},
            **marks,
        )
        closure_rear_ports = _closure_end(new_fc, closure, "front_port_a", rear_ports)
        _link_strands(new_fc, "front_port_b", far.front_port_ids)
        new_cable.profile = cable.profile
        new_cable.a_terminations = closure_rear_ports
        _terminate(new_cable, "B", far.rear_ports)

    # The far device's ports are not moving, so plain updates (no tube assignment port sync) are enough.
    ClosureCableEntry.objects.filter(closure=far.device, fiber_cable=fiber_cable).update(fiber_cable=new_fc)
    new_tubes = dict(new_fc.buffer_tubes.values_list("position", "pk"))
    far_assignments = TubeAssignment.objects.filter(closure=far.device, buffer_tube__fiber_cable=fiber_cable)
    for pk, tube_position in far_assignments.values_list("pk", "buffer_tube__position"):
        TubeAssignment.objects.filter(pk=pk).update(buffer_tube_id=new_tubes[tube_position])
    return new_fc


@transaction.atomic
def split_cable(fiber_cable, closure, *, cut=None, resume=None, a_side_rear_ports=None, b_side_rear_ports=None):
    """Cut ``fiber_cable`` at ``closure``, keeping the original record as the A-side piece.

    The original Cable and FiberCable keep their A end and move their B end
    to the closure, so everything hanging off the record (circuit history,
    change log) stays with it. A new Cable and FiberCable run from the
    closure to the old B-end device (see :func:`tail_piece`).

    ``cut`` is the :class:`~netbox_fms.repair_place.Cut` where the original
    now ends and ``resume`` the one where the new piece begins (the same
    place unless cable was taken out between them). They give the pieces
    their marks and lengths; without them the original keeps its start
    mark, the new piece takes the end mark, and both lengths are cleared.

    ``a_side_rear_ports`` / ``b_side_rear_ports`` are existing closure
    RearPorts for the original's new B end and the new piece's A end; when
    omitted, splice ports are provisioned at the closure for both.

    Returns the new B-side FiberCable.
    """
    check_split(fiber_cable, closure, a_side_rear_ports=a_side_rear_ports, b_side_rear_ports=b_side_rear_ports)
    resume = resume or cut
    tail_extent = {
        "length": length_after(fiber_cable, resume) if resume else None,
        "start_mark": resume.mark if resume else None,
        "end_mark": fiber_cable.end_mark,
    }
    far = reterminate_end(
        fiber_cable,
        "B",
        closure,
        rear_ports=a_side_rear_ports,
        length=cut.length_before(_length_unit(fiber_cable.cable)) if cut else None,
        end_mark=cut.mark if cut else None,
    )
    new_fc = tail_piece(fiber_cable, closure, far, rear_ports=b_side_rear_ports, **tail_extent)
    for piece in (fiber_cable, new_fc):
        ClosureCableEntry.objects.get_or_create(closure=closure, fiber_cable=piece)
    return new_fc


def through_pairs(left, right):
    """The ports joining ``left`` to ``right`` strand p to strand p, as ``(position, left_port, right_port)``.

    ``left`` ends at a closure (its strands' B-end FrontPorts) and ``right``
    starts there (its strands' A-end FrontPorts); the strands' own links,
    not the rear port mappings, say which port each strand lands on. A
    position only one of the two cables has is left out.
    """
    left_ports = {strand.position: strand.front_port_b for strand in left.fiber_strands.select_related("front_port_b")}
    right_strands = right.fiber_strands.select_related("front_port_a").order_by("position")
    return [
        (strand.position, left_ports[strand.position], strand.front_port_a)
        for strand in right_strands
        if strand.position in left_ports
    ]


def splice_through(closure, left, right):
    """Splice ``left`` straight through to ``right`` at ``closure`` with live splices; return the joined pairs."""
    pairs = through_pairs(left, right)
    create_splices(closure, [SpliceSpec(left_port.pk, right_port.pk) for _, left_port, right_port in pairs])
    return pairs


def active_plan_errors(closure):
    """Why live splices cannot be added at ``closure``: a splice plan there is still in play.

    The new splices would contradict the plan's picture of the closure, and
    applying it later would remove them.
    """
    if SplicePlan.objects.filter(closure=closure).exclude(status=SplicePlanStatusChoices.ARCHIVED).exists():
        return [f"Closure {closure} has an active splice plan; import the live state into it or archive it first."]
    return []


def record_joints(closure, name, pairs, express_positions=()):
    """File live splices in a new archived splice plan; return ``(plan, unrecorded)``.

    ``pairs`` is what :func:`through_pairs` returns. An entry needs a tray,
    the one its first port is on, so a pair leads with whichever port is
    tray-mounted; a pair with both ports at device level cannot be recorded
    and is counted in ``unrecorded``. The plan is always a new one: it is
    the record of this work, and being archived it takes no part in apply.
    """
    plan = SplicePlan.objects.create(closure=closure, name=name[:100], status=SplicePlanStatusChoices.ARCHIVED)
    entries = []
    for position, left_port, right_port in pairs:
        fiber_a, fiber_b = (left_port, right_port) if left_port.module_id else (right_port, left_port)
        if fiber_a.module_id:
            entries.append(
                SplicePlanEntry(
                    plan=plan,
                    tray_id=fiber_a.module_id,
                    fiber_a=fiber_a,
                    fiber_b=fiber_b,
                    is_express=position in express_positions,
                )
            )
    SplicePlanEntry.objects.bulk_create(entries, batch_size=BATCH_SIZE)
    return plan, len(pairs) - len(entries)


@dataclass(frozen=True)
class SlackLoopInsertion:
    """What inserting a slack loop into a closure left: the two halves, the archived plan, and the splices not in it."""

    fiber_cable_a: FiberCable
    fiber_cable_b: FiberCable
    plan: SplicePlan
    unrecorded: int


def _check_insertion(slack_loop, closure, a_side_rear_ports, b_side_rear_ports, route_choice):
    """Refuse an insertion before anything is written, listing every failure; return its cuts and route cut."""
    fiber_cable = slack_loop.fiber_cable
    errors, found = [], []
    checks = (
        lambda: check_split(
            fiber_cable, closure, a_side_rear_ports=a_side_rear_ports, b_side_rear_ports=b_side_rear_ports
        ),
        lambda: Cuts(
            a=cut_position(fiber_cable, mark=slack_loop.start_mark),
            b=cut_position(fiber_cable, mark=slack_loop.end_mark),
        ),
        lambda: isinstance(closure, Device) and route_cut(fiber_cable.cable_id, device_nodes(closure), route_choice),
    )
    for check in checks:
        try:
            found.append(check())
        except ValidationError as exc:
            errors.extend(exc.messages)
    if isinstance(closure, Device):
        errors.extend(active_plan_errors(closure))
    if errors:
        raise ValidationError(errors)
    return found[1], found[2]


@transaction.atomic
def insert_slack_loop_into_closure(
    slack_loop, closure, a_side_rear_ports=None, b_side_rear_ports=None, express_strand_positions=(), route_choice=""
):
    """Cut a slack loop's cable at ``closure`` and splice the halves straight through, live.

    The loop is the cut: the original records stay as the A-side half and
    end at the loop's start mark, and a new cable and FiberCable carry the
    B side from its end mark (see :func:`split_cable`). The cable's other
    slack loops, its open faults and its route segments follow the half
    they lie on; ``route_choice`` places the closure on the route when its
    location does not (see :func:`~netbox_fms.repair_place.route_cut`).

    Every strand is spliced to its counterpart with a live splice, and an
    archived splice plan records the joints, flagging
    ``express_strand_positions``. Ports provisioned here are first routed
    to trays, since only a tray port can be recorded. Circuits riding the
    cable are authorized to follow the new hops. The slack loop is
    consumed, and the whole operation queues one path analysis.

    A closure with a splice plan that is not archived is refused.
    """
    fiber_cable = slack_loop.fiber_cable
    cuts, route = _check_insertion(slack_loop, closure, a_side_rear_ports, b_side_rear_ports, route_choice)
    # Circuits riding the cable are re-routed over the two halves and the new splices.
    riding = {
        assignment.circuit
        for assignment in protecting_assignments(
            "fiber_strand", fiber_cable.fiber_strands.values_list("pk", flat=True)
        ).select_related("circuit")
    }
    far_device = cable_ends(fiber_cable)[1]

    with collecting(PathAnalysisReasonChoices.REPAIR):
        new_fc = split_cable(
            fiber_cable,
            closure,
            cut=cuts.a,
            resume=cuts.b,
            a_side_rear_ports=a_side_rear_ports,
            b_side_rear_ports=b_side_rear_ports,
        )
        slack_loop.delete()
        redistribute_to_tail(fiber_cable, new_fc, cuts, far_device.pk)
        if route:
            move_route_tail(route, fiber_cable.cable_id, new_fc.cable_id)
        if a_side_rear_ports is None or b_side_rear_ports is None:
            auto_assign_tubes(closure)
        pairs = splice_through(closure, fiber_cable, new_fc)
        plan, unrecorded = record_joints(
            closure, f"Slack loop insertion: {fiber_cable.cable}", pairs, express_strand_positions
        )
        # The authorization lets the next analysis of each riding circuit accept the new hops. Its source
        # is the plan that records the joints; it outlives the slack loop.
        for circuit in riding:
            authorize_route_change(circuit, plan)
    return SlackLoopInsertion(fiber_cable, new_fc, plan, unrecorded)
