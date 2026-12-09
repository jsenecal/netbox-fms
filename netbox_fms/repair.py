"""Cable repair: cutting a fiber cable at a splice closure."""

from dcim.models import Cable, CableTermination, Device, FrontPort, RearPort
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404

from .assignment import authorize_route_change
from .bulk import BATCH_SIZE, SpliceSpec, announce, create_splices
from .models import ClosureCableEntry, FiberCable, FiberStrand, SplicePlan, SplicePlanEntry, TubeAssignment
from .services import _provision_device_ports, mapped_front_ports, protecting_assignments, terminated_rear_ports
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


@transaction.atomic
def split_cable(fiber_cable, closure, *, a_side_rear_ports=None, b_side_rear_ports=None):
    """Cut ``fiber_cable`` at ``closure``, keeping the original record as the A-side piece.

    The original Cable and FiberCable keep their A end and move their B end
    to the closure, so everything hanging off the record (faults, circuit
    history) stays with it. A new Cable and FiberCable run from the closure
    to the old B-end device and adopt its existing ports strand by strand,
    so the splices there are untouched; that device's gland entry and tube
    assignments move to the new piece. Cable lengths are cleared on both
    pieces (neither is known any more); the original keeps its start mark
    and the new piece takes its end mark.

    ``a_side_rear_ports`` / ``b_side_rear_ports`` are existing closure
    RearPorts for the original's new B end and the new piece's A end; when
    omitted, splice ports are provisioned at the closure for both.

    Returns the new B-side FiberCable.
    """
    check_split(fiber_cable, closure, a_side_rear_ports=a_side_rear_ports, b_side_rear_ports=b_side_rear_ports)

    cable = fiber_cable.cable
    far_device = cable_ends(fiber_cable)[1]
    far_rear_ports = terminated_rear_ports(cable, far_device)
    # The strands' own links, not the rear port mappings, say which port each strand lands on.
    far_front_ports = dict(fiber_cable.fiber_strands.values_list("position", "front_port_b"))
    end_mark = fiber_cable.end_mark

    with fms_portmapping_bypass():
        cable.snapshot()
        cable.b_terminations = _closure_end(fiber_cable, closure, "front_port_b", a_side_rear_ports)
        cable.length = None
        cable.full_clean()
        cable.save()
        fiber_cable.snapshot()
        fiber_cable.end_mark = None
        fiber_cable.save()

        new_cable = Cable(**{field: getattr(cable, field) for field in COPIED_CABLE_FIELDS})
        new_cable.save()
        new_fc = FiberCable.objects.create(
            cable=new_cable,
            fiber_cable_type=fiber_cable.fiber_cable_type,
            end_mark=end_mark,
            **{field: getattr(fiber_cable, field) for field in COPIED_FIBER_CABLE_FIELDS},
        )
        closure_rear_ports = _closure_end(new_fc, closure, "front_port_a", b_side_rear_ports)
        _link_strands(new_fc, "front_port_b", far_front_ports)
        new_cable.profile = cable.profile
        new_cable.a_terminations = closure_rear_ports
        new_cable.b_terminations = far_rear_ports
        new_cable.full_clean()
        new_cable.save()

    # The far device's ports are not moving, so plain updates (no tube assignment port sync) are enough.
    ClosureCableEntry.objects.filter(closure=far_device, fiber_cable=fiber_cable).update(fiber_cable=new_fc)
    new_tubes = dict(new_fc.buffer_tubes.values_list("position", "pk"))
    far_assignments = TubeAssignment.objects.filter(closure=far_device, buffer_tube__fiber_cable=fiber_cable)
    for pk, tube_position in far_assignments.values_list("pk", "buffer_tube__position"):
        TubeAssignment.objects.filter(pk=pk).update(buffer_tube_id=new_tubes[tube_position])
    for piece in (fiber_cable, new_fc):
        ClosureCableEntry.objects.get_or_create(closure=closure, fiber_cable=piece)
    return new_fc


def splice_through(closure, left, right):
    """Splice ``left`` straight through to ``right`` at ``closure``: strand p to strand p.

    ``left`` ends at the closure (its strands' B-end ports) and ``right``
    starts there (its strands' A-end ports). Returns the new jumper Cables.
    """
    left_ports = dict(left.fiber_strands.values_list("position", "front_port_b"))
    right_ports = right.fiber_strands.order_by("position").values_list("position", "front_port_a")
    return create_splices(closure, [SpliceSpec(left_ports[position], port) for position, port in right_ports])


@transaction.atomic
def insert_slack_loop_into_closure(slack_loop, closure, a_side_rear_ports, b_side_rear_ports, express_strand_positions):
    """Cut a slack loop's cable at ``closure`` and queue the splices that join the halves.

    The cable is split with :func:`split_cable`: the original records stay
    as the A-side half and a new cable and FiberCable carry the B side.
    The slack loop is consumed. Returns
    ``(cable_a, cable_b, fc_a, fc_b, plan)``.
    """
    fiber_cable = slack_loop.fiber_cable
    # Circuits riding the cable are re-routed over the two halves and the new splices.
    riding = {
        assignment.circuit
        for assignment in protecting_assignments(
            "fiber_strand", fiber_cable.fiber_strands.values_list("pk", flat=True)
        ).select_related("circuit")
    }

    new_fc = split_cable(fiber_cable, closure, a_side_rear_ports=a_side_rear_ports, b_side_rear_ports=b_side_rear_ports)

    plan, _ = SplicePlan.objects.get_or_create(closure=closure, defaults={"name": f"Plan for {closure.name}"})
    # The authorization lets the next analysis of each riding circuit accept the new hops. The source is
    # the splice plan that joins the two halves; it outlives the slack loop deleted below.
    for circuit in riding:
        authorize_route_change(circuit, plan)

    a_front_ports = list(
        FrontPort.objects.filter(mappings__rear_port__in=a_side_rear_ports).order_by("mappings__rear_port_position")
    )
    b_front_ports = list(
        FrontPort.objects.filter(mappings__rear_port__in=b_side_rear_ports).order_by("mappings__rear_port_position")
    )
    tray = a_front_ports[0].module if a_front_ports and a_front_ports[0].module else None
    SplicePlanEntry.objects.bulk_create(
        SplicePlanEntry(
            plan=plan,
            tray=fp_a.module or tray,
            fiber_a=fp_a,
            fiber_b=fp_b,
            is_express=position in express_strand_positions,
        )
        for position, (fp_a, fp_b) in enumerate(zip(a_front_ports, b_front_ports, strict=False), start=1)
    )

    slack_loop.delete()
    return fiber_cable.cable, new_fc.cable, fiber_cable, new_fc, plan
