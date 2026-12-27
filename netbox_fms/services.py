"""Diff computation engine for splice plans and link topology services."""

import logging
from collections import Counter, defaultdict, namedtuple
from dataclasses import dataclass

from dcim.models import Cable, CableTermination, Device, FrontPort, Module, ModuleBay, PortMapping, RearPort
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from netbox.search.backends import search_backend
from utilities.counters import update_counter

from . import naming
from .branching_compat import atomic, branch_is_active
from .bulk import (
    BATCH_SIZE,
    SpliceSpec,
    TubeSpec,
    announce,
    assign_tubes,
    cached_lookups,
    cf_defaults,
    change_logged,
    closure_side_ports,
    create_splices,
    snapshot_all,
    write_port_field,
)
from .choices import (
    FiberCircuitStatusChoices,
    PathAnalysisReasonChoices,
    SplicePlanStatusChoices,
    TrayRoleChoices,
)
from .models import (
    BufferTube,
    ClosureCableEntry,
    FiberCable,
    FiberCircuit,
    FiberCircuitPath,
    FiberStrand,
    FiberStrandPathHop,
    SplicePlan,
    SplicePlanEntry,
    TubeAssignment,
    refs_from_json,
)
from .path_queue import enqueue_devices
from .signals import _cable_strand_ports, _rear_port_strand_groups, fms_portmapping_bypass

logger = logging.getLogger(__name__)

# Diff-state bucket for splice pairs not attributable to any tray: a front
# port sits at device level (module=None) while its buffer tube is not
# assigned to a tray. Module pks start at 1, so 0 can never collide with a
# real tray, and it survives get_or_recompute_diff()'s int/str cache
# round-trip like any tray id.
UNASSIGNED_TRAY_ID = 0


class PlanNotApplicable(ValidationError):  # noqa: N818
    """Raised when a splice plan cannot be applied: wrong status, or it would cut an assigned circuit."""


class NeedsMappingConfirmation(Exception):  # noqa: N818
    """Raised when existing ports are found and need user confirmation."""

    def __init__(self, proposed_mapping, warnings=None):
        self.proposed_mapping = proposed_mapping
        self.warnings = warnings or []
        super().__init__("Port mapping confirmation required")


def propose_port_mapping(strand_count, frontports_by_position):
    """Build a position-based mapping from strand positions to FrontPorts.

    Args:
        strand_count: int — number of strands in the FiberCableType
        frontports_by_position: dict {rear_port_position: FrontPort}

    Returns: dict {strand_position: frontport_id}
    """
    mapping = {}
    for pos in range(1, strand_count + 1):
        fp = frontports_by_position.get(pos)
        if fp:
            mapping[pos] = fp.pk
    return mapping


def _determine_cable_end(cable, device):
    """Return 'A', 'B', or 'AB' based on which terminations exist on device."""
    rp_ct = ContentType.objects.get_for_model(RearPort)
    device_rp_ids = set(RearPort.objects.filter(device=device).values_list("pk", flat=True))
    if not device_rp_ids:
        return "A"

    terms = CableTermination.objects.filter(
        cable=cable,
        termination_type=rp_ct,
        termination_id__in=device_rp_ids,
    ).values_list("cable_end", flat=True)
    ends = set(terms)
    if "A" in ends and "B" in ends:
        return "AB"
    if "B" in ends:
        return "B"
    return "A"


def _number_connectors_by_strand_order(fc, rear_port_ids):
    """Renumber a cable's rear port terminations in the order of the strands they carry.

    The trace pairs connector N on one cable end with connector N on the
    other, so both ends must number their rear ports the same way. Strand
    order is the one ordering both ends share: the rear port holding the
    lowest strand position gets connector 1, whatever the ports are named.
    Rear ports carrying no linked strand go last. Each end is numbered on
    its own, and the rows go through CableTermination.save() so the rear
    port's cached cable_connector/cable_positions follow.
    """
    rp_ct = ContentType.objects.get_for_model(RearPort)
    first_strand = {
        rp.pk: min(strand.position for strand in strands)
        for rp, strands in _rear_port_strand_groups(*_cable_strand_ports(fc))
    }

    terms = CableTermination.objects.filter(
        cable_id=fc.cable_id, termination_type=rp_ct, termination_id__in=rear_port_ids
    )
    # Not taken from the strand groups: a rear port with no linked strand is absent there but still numbered.
    positions_by_rp = dict(RearPort.objects.filter(pk__in=rear_port_ids).values_list("pk", "positions"))
    by_end = defaultdict(list)
    for term in terms:
        by_end[term.cable_end].append(term)

    for end_terms in by_end.values():
        end_terms.sort(key=lambda t: (t.termination_id not in first_strand, first_strand.get(t.termination_id, 0)))
        wanted = [
            (term, {"connector": connector, "positions": list(range(1, positions_by_rp[term.termination_id] + 1))})
            for connector, term in enumerate(end_terms, start=1)
        ]
        moving = [(term, fields) for term, fields in wanted if any(getattr(term, k) != v for k, v in fields.items())]
        # Clear first: renumbering in place would trip the unique (cable, end, connector) constraint, here and
        # again when a branch merge replays these saves one by one.
        for term, fields in moving:
            if term.connector not in (None, fields["connector"]):
                change_logged(term, connector=None, positions=None)
        for term, fields in moving:
            change_logged(term, **fields)


def is_intra_closure_jumper(cable):
    """Return True when every termination of a cable is a FrontPort on one device.

    Such a cable is a splice jumper -- the zero-length cable applying a
    splice plan creates between two tray front ports of a closure -- not
    outside-plant fiber topology, so it must never carry a FiberCable.
    """
    terms = list(CableTermination.objects.filter(cable=cable).values_list("termination_type_id", "_device_id"))
    if not terms:
        return False
    fp_ct_id = ContentType.objects.get_for_model(FrontPort).pk
    if any(ct_id != fp_ct_id for ct_id, _ in terms):
        return False
    return len({device_id for _, device_id in terms}) == 1


def fiber_cable_terminates_on(fiber_cable, device_id):
    """Return True when the fiber cable's dcim.Cable terminates on the device.

    The single definition of "this cable reaches this closure" shared by
    ClosureCableEntry validation and the gland-label view guard.
    """
    return fiber_cable.cable_id in device_cable_ids(device_id)


def fiber_cable_for(cable):
    """The cable's FiberCable with its type preloaded, or None."""
    return FiberCable.objects.filter(cable=cable).select_related("fiber_cable_type").first()


def device_cable_ids(device_id):
    """Return the ids of every dcim.Cable terminating on a device."""
    return set(
        CableTermination.objects.filter(_device_id=device_id)
        .exclude(cable__isnull=True)
        .values_list("cable_id", flat=True)
    )


def rear_port_cable_ids(device_id):
    """Return the ids of the cables terminating on a device's rear ports."""
    return set(
        CableTermination.objects.filter(
            termination_type=ContentType.objects.get_for_model(RearPort),
            termination_id__in=RearPort.objects.filter(device_id=device_id).values("pk"),
        ).values_list("cable_id", flat=True)
    )


def device_topology_cable_ids(device_id):
    """Return the ids of the cables forming a closure's fiber topology.

    A cable qualifies when it terminates on one of the device's rear ports,
    or when it already carries a FiberCable. Splice jumpers, which join two
    tray front ports of the same closure and never carry a FiberCable, are
    excluded.
    """
    cable_ids = device_cable_ids(device_id)
    if not cable_ids:
        return cable_ids

    rear_terminated = rear_port_cable_ids(device_id) & cable_ids
    linked = set(FiberCable.objects.filter(cable_id__in=cable_ids).values_list("cable_id", flat=True))
    return rear_terminated | linked


def _render_port_label(compiled, target, context):
    """Render one port label for a new port, degrading to "" if it fails.

    ``None`` from :func:`naming.render` means the operator opted the target
    out of label management; a new port then starts with a blank label, the
    same coercion applied on a render failure.
    """
    if compiled is None:
        return ""
    try:
        return naming.render(target, compiled, context) or ""
    except naming.NamingError as exc:
        logger.warning("Port label render failed; leaving the label blank: %s", exc)
        return ""


def _compile_label_templates():
    """Compile the label templates, degrading to None (no labels) if broken."""
    try:
        return naming.compile_labels()
    except naming.NamingError as exc:
        logger.warning("Port label templates are invalid; provisioning ports without labels: %s", exc)
        return None


def _port_context_builder(fc, device, end):
    """Closure building the template context for one cable end on one device."""
    fct = fc.fiber_cable_type

    def _ctx(tube=None, strand=None, ribbon=None):
        return naming.port_context(
            cable=fc.cable,
            cable_type=fct,
            device=device,
            end=end,
            color_scheme=fct.color_scheme,
            tube=tube,
            strand=strand,
            ribbon=ribbon,
        )

    return _ctx


def rear_group_context(ctx, strands, **extra):
    """Template context for the rear port covering a strand group.

    Only a container shared by EVERY strand renders: a legacy tube-grouped
    ribbon cable or an adopted whole-cable panel port spans several, and
    naming or labeling it after the first strand's would be a lie. The one
    place this rule lives; ``ctx`` is a :func:`_port_context_builder`-style
    callable and ``extra`` passes through to it.
    """
    return ctx(tube=shared_tube(strands), ribbon=shared_ribbon(strands), **extra)


# fronts: one name per strand of ``front_strands``; rears: one per group of
# ``rear_groups``; fallback: None when the names came from the configured
# templates or the grammar as configured, else the reason the whole device
# end was named by the pk grammar instead of its template.
GeneratedNames = namedtuple("GeneratedNames", "fronts rears fallback")


def generate_port_names(fc, device, end, front_strands, rear_groups, ordinals, *, exclude_fp_ids=(), exclude_rp_ids=()):
    """Names for the ports FMS creates (or converts) for one cable on one device.

    ``front_strands`` get a FrontPort each and ``rear_groups`` (strand
    lists) a RearPort each. Unset name templates mean the pk grammar. A
    configured template is rendered for every port first, then the set is
    pre-checked: each name must fit its dcim column, be unique among its
    kind, and be free on the device -- ``exclude_*`` are the cable's own
    ports, whose current names are not collisions when converting. Any
    failure, a broken template included, drops EVERY port of this device
    end to the grammar, so one cable end is never named by two schemes,
    and ``fallback`` carries the reason for the operator.
    """
    cable_id = fc.cable_id
    grammar = GeneratedNames(
        [naming.front_port_name(cable_id, strand.position) for strand in front_strands],
        [rear_name_for_group(cable_id, group, ordinals) for group in rear_groups],
        None,
    )
    try:
        compiled = naming.compile_names()
        if not any(compiled.values()):
            return grammar
        ctx = _port_context_builder(fc, device, end)
        fronts = [
            naming.render(naming.FRONT_PORT_NAME, compiled, ctx(strand=strand), truncate=False)
            for strand in front_strands
        ]
        rears = [
            naming.render(naming.REAR_PORT_NAME, compiled, rear_group_context(ctx, group), truncate=False)
            for group in rear_groups
        ]
        if compiled[naming.FRONT_PORT_NAME] is not None:
            _check_port_names(naming.FRONT_PORT_NAME, FrontPort, device, fronts, exclude_fp_ids)
        if compiled[naming.REAR_PORT_NAME] is not None:
            _check_port_names(naming.REAR_PORT_NAME, RearPort, device, rears, exclude_rp_ids)
    except naming.NamingError as exc:
        reason = f"Port name template fell back to pk-based names for cable {fc.cable} on {device}: {exc}"
        logger.warning(reason)
        return grammar._replace(fallback=reason)
    # An unset target renders None: that kind keeps the grammar.
    return GeneratedNames(
        [name if name is not None else grammar_name for name, grammar_name in zip(fronts, grammar.fronts, strict=True)],
        [name if name is not None else grammar_name for name, grammar_name in zip(rears, grammar.rears, strict=True)],
        None,
    )


def _name_collisions(model, device, names, exclude_ids):
    """Why a set of proposed port names could not be stored on a device as it stands.

    Returns ``(duplicates, holder)``: the names proposed more than once, and
    one existing port of ``model`` on ``device`` -- outside ``exclude_ids``,
    the ports being named -- that already carries a proposed name, or None.
    """
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    holder = model.objects.filter(device=device, name__in=names).exclude(pk__in=exclude_ids).first()
    return duplicates, holder


def _check_port_names(target, model, device, names, exclude_ids):
    """Refuse a rendered name set that the device could not store as it stands."""
    setting = naming.TARGETS[target].setting
    limit = naming.max_length(target)
    for name in names:
        if len(name) > limit:
            raise naming.NamingError(f"{setting}: rendered {name!r} is {len(name)} characters; the maximum is {limit}")
    duplicates, holder = _name_collisions(model, device, names, exclude_ids)
    if duplicates:
        raise naming.NamingError(f"{setting}: rendered duplicate name {duplicates[0]!r}")
    if holder is not None:
        raise naming.NamingError(f"{setting}: {holder.name!r} is already the name of another port on {device}")


def strand_port_groups(strands):
    """Group strands by their innermost physical container, in fiber order.

    The rear-port structure mirrors the cable's actual hierarchy: a strand
    belongs to its ribbon when it has one (the mass-fusion splice unit,
    even inside a tube), else its buffer tube, else the cable itself.
    Returns ``[(container, [strands])]`` where ``container`` is a Ribbon,
    a BufferTube, or None, ordered by first strand position.
    """
    groups = {}
    ordered = []
    for strand in strands:
        if strand.ribbon_id is not None:
            key, container = ("R", strand.ribbon_id), strand.ribbon
        elif strand.buffer_tube_id is not None:
            key, container = ("T", strand.buffer_tube_id), strand.buffer_tube
        else:
            key, container = ("N", None), None
        if key not in groups:
            groups[key] = (container, [])
            ordered.append(groups[key])
        groups[key][1].append(strand)
    return ordered


@cached_lookups()
def _provision_device_ports(fc, device, port_type, fk_field, warnings, notify=True):
    """Create greenfield ports on a device for every strand of a FiberCable.

    One RearPort per physical container -- buffer tube for loose-tube
    fibers, RIBBON for ribbon fibers (ribbon-in-tube and central-core
    alike), or a single RearPort for a containerless cable -- with one
    FrontPort per strand joined by PortMappings numbered within the
    container. Each strand's ``fk_field`` ("front_port_a"/"front_port_b")
    is pointed at its new FrontPort. Does NOT create CableTerminations --
    callers terminate the cable on the returned RearPorts themselves.

    Names are write-once, from :func:`generate_port_names` (configured
    templates, else the pk grammar); a template fallback is appended to
    ``warnings`` for the operator. Every port is also created with a
    rendered label, degrading to blank labels on a broken template rather
    than failing the provisioning.

    The ports, mappings and strand links of the cable end are written with
    four bulk statements. ``notify`` (see :mod:`netbox_fms.bulk`) then
    sends post_save for each of them, or, when False, only brings the
    device's port counters and the search cache up to date.

    Returns: list of (container_or_None, rear_port, fiber_count) tuples,
    in fiber order.
    """
    provisioned = []
    strands = list(fc.fiber_strands.select_related("buffer_tube", "ribbon").order_by("position"))
    compiled = _compile_label_templates()
    end = "A" if fk_field == "front_port_a" else "B"
    groups = strand_port_groups(strands)
    ordered_strands = [strand for _container, group_strands in groups for strand in group_strands]
    names = generate_port_names(
        fc,
        device,
        end,
        ordered_strands,
        [group_strands for _container, group_strands in groups],
        ribbon_ordinals(strands),
    )
    if names.fallback:
        warnings.append(names.fallback)
    front_names = iter(names.fronts)
    _ctx = _port_context_builder(fc, device, end)

    # ComponentModel.save() copies these from the device; a bulk insert has to.
    placement = {"_site_id": device.site_id, "_location_id": device.location_id, "_rack_id": device.rack_id}
    rear_defaults, front_defaults = cf_defaults(RearPort), cf_defaults(FrontPort)
    rears, fronts = [], []
    for (_container, group_strands), rear_name in zip(groups, names.rears, strict=True):
        rears.append(
            RearPort(
                device=device,
                name=rear_name,
                label=_render_port_label(compiled, naming.REAR_PORT_LABEL, rear_group_context(_ctx, group_strands)),
                type=port_type,
                positions=len(group_strands),
                custom_field_data=dict(rear_defaults),
                **placement,
            )
        )
        fronts.extend(
            FrontPort(
                device=device,
                name=next(front_names),
                label=_render_port_label(compiled, naming.FRONT_PORT_LABEL, _ctx(strand=strand)),
                type=port_type,
                custom_field_data=dict(front_defaults),
                **placement,
            )
            for strand in group_strands
        )
    RearPort.objects.bulk_create(rears, batch_size=BATCH_SIZE)
    FrontPort.objects.bulk_create(fronts, batch_size=BATCH_SIZE)

    mappings = []
    front_ports = iter(fronts)
    if notify:
        snapshot_all(FiberStrand, ordered_strands)
    for (container, group_strands), rp in zip(groups, rears, strict=True):
        for i, strand in enumerate(group_strands, start=1):
            fp = next(front_ports)
            mappings.append(
                PortMapping(device=device, front_port=fp, rear_port=rp, front_port_position=1, rear_port_position=i)
            )
            setattr(strand, fk_field, fp)
        provisioned.append((container, rp, len(group_strands)))
    PortMapping.objects.bulk_create(mappings, batch_size=BATCH_SIZE)
    FiberStrand.objects.bulk_update(ordered_strands, [fk_field], batch_size=BATCH_SIZE)

    if notify:
        announce(RearPort, rears)
        announce(FrontPort, fronts)
        announce(PortMapping, mappings)
        announce(FiberStrand, ordered_strands, created=False)
    else:
        update_counter(Device, device.pk, "rear_port_count", len(rears))
        update_counter(Device, device.pk, "front_port_count", len(fronts))
        search_backend.cache(rears, remove_existing=False)
        search_backend.cache(fronts, remove_existing=False)
        enqueue_devices([device.pk], PathAnalysisReasonChoices.BULK_OPERATION)

    return provisioned


def ribbon_ordinals(strands):
    """Cable-wide ribbon numbers, keyed by ribbon id, in fiber order.

    ``Ribbon.position`` restarts inside every tube, so it cannot name a
    ribbon uniquely across the cable. The absolute fiber positions can:
    walking the strands in position order and numbering each ribbon on
    first sight yields the physical count order (tube-major for
    ribbon-in-tube, template order for central-core).
    """
    ordinals = {}
    for strand in sorted(strands, key=lambda s: s.position):
        if strand.ribbon_id is not None and strand.ribbon_id not in ordinals:
            ordinals[strand.ribbon_id] = len(ordinals) + 1
    return ordinals


def shared_ribbon(strands):
    """Return the one ribbon every strand belongs to, else None.

    A rear port represents a ribbon only when every strand mapped to it
    belongs to that one ribbon; legacy tube-grouped ribbon cables span
    several ribbons per rear port and get no ribbon treatment.
    """
    ribbon_ids = {s.ribbon_id for s in strands}
    if len(ribbon_ids) == 1 and None not in ribbon_ids:
        return strands[0].ribbon
    return None


def shared_tube(strands):
    """Return the one buffer tube every strand belongs to, else None."""
    tube_ids = {s.buffer_tube_id for s in strands}
    if len(tube_ids) == 1 and None not in tube_ids:
        return strands[0].buffer_tube
    return None


def rear_name_for_group(cable_id, strands, ordinals):
    """Write-once rear port name for the container shared by a strand group.

    Ribbon wins over tube (it is the mass-fusion splice unit); strands
    spanning containers -- a legacy tube-grouped ribbon cable, or an
    adopted whole-cable panel port -- fall back to the bare cable pk.
    """
    ribbon = shared_ribbon(strands)
    if ribbon is not None:
        return naming.rear_port_name(cable_id, ribbon=ordinals[ribbon.pk])
    tube = shared_tube(strands)
    if tube is not None:
        return naming.rear_port_name(cable_id, tube=tube.position)
    return naming.rear_port_name(cable_id)


def is_splice_tray(module):
    """True when the module's type carries a splice-tray profile."""
    profile = getattr(module.module_type, "tray_profile", None)
    return profile is not None and profile.tray_role == TrayRoleChoices.SPLICE_TRAY


def _device_template_port_names(device):
    """Names the DeviceType's templates gave the device's own front ports.

    Device-level templates carry no ``{module}`` token, so resolving them
    is a plain string read, except for the device-aware ``{vc_position}``
    placeholder, which is why the device is passed along.
    """
    return {t.resolve_name(device=device) for t in device.device_type.frontporttemplates.all()}


def fms_owned_front_port_ids(pms):
    """Ids of the mapped FrontPorts that FMS created, judged by placement.

    FMS records that it touched a port (the strand FK) but not whether it
    created it, so adopted and provisioned ports look alike. Where the port
    sits tells them apart: tube assignment parks ports on splice trays
    only, so a port on one is ours; FMS creates ports at device level and
    leaves them there until a tray assignment moves them, so a device-level
    port is ours unless the DeviceType's templates account for its name;
    FMS never places a port on any other module, so such a port was
    instantiated from the ModuleType or moved there by hand.
    """
    owned = set()
    template_names_by_device_id = {}
    for pm in pms:
        fp = pm.front_port
        if fp.module_id is not None:
            if is_splice_tray(fp.module):
                owned.add(fp.pk)
            continue
        if fp.device_id not in template_names_by_device_id:
            template_names_by_device_id[fp.device_id] = _device_template_port_names(fp.device)
        if fp.name not in template_names_by_device_id[fp.device_id]:
            owned.add(fp.pk)
    return owned


def plan_port_names(fc):
    """Propose write-once names for the ports FMS created on a FiberCable.

    Only ports FMS owns (:func:`fms_owned_front_port_ids`) are renamed; a
    rear port follows its mapped front ports and is left alone as soon as
    one of them is foreign. Names come from :func:`generate_port_names`
    per device (configured templates, else the pk grammar) and are rebuilt
    within the EXISTING rear-port structure: each rear port is named for
    the one container (ribbon, else tube) shared by every strand mapped to
    it, falling back to the bare cable pk when its strands span containers
    (e.g. a legacy tube-grouped ribbon cable).

    Returns ``(renames, problems, warnings)``: ``renames`` is
    ``[(port, new_name)]`` limited to ports whose name actually changes,
    ``problems`` lists human-readable collision descriptions, and
    ``warnings`` the template fallbacks. Callers must not apply a plan that
    carries problems -- names are unique per device, so a partial rename
    would strand the cable between schemes.
    """
    strand_by_fp_id, pms = _cable_strand_ports(fc)
    ordinals = ribbon_ordinals(strand_by_fp_id.values())
    owned_fp_ids = fms_owned_front_port_ids(pms)
    foreign_rp_ids = {pm.rear_port_id for pm in pms if pm.front_port_id not in owned_fp_ids}

    # Names are unique per device, so the template pre-check runs per device:
    # device_id -> (device, [(front_port, strand)], [(rear_port, strands)])
    by_device = {}

    def _bucket(device):
        return by_device.setdefault(device.pk, (device, [], []))

    seen_fp_ids = set()
    for pm in pms:
        if pm.front_port_id in seen_fp_ids or pm.front_port_id not in owned_fp_ids:
            continue
        seen_fp_ids.add(pm.front_port_id)
        _bucket(pm.front_port.device)[1].append((pm.front_port, strand_by_fp_id[pm.front_port_id]))
    for rp, rp_strands in _rear_port_strand_groups(strand_by_fp_id, pms):
        if rp.pk not in foreign_rp_ids:
            _bucket(rp.device)[2].append((rp, rp_strands))

    proposed = {}  # port -> new name
    warnings = []
    for device, fronts, rears in by_device.values():
        names = generate_port_names(
            fc,
            device,
            _determine_cable_end(fc.cable, device),
            [strand for _fp, strand in fronts],
            [rp_strands for _rp, rp_strands in rears],
            ordinals,
            exclude_fp_ids=[fp.pk for fp, _strand in fronts],
            exclude_rp_ids=[rp.pk for rp, _strands in rears],
        )
        if names.fallback:
            warnings.append(names.fallback)
        proposed.update(zip([fp for fp, _strand in fronts], names.fronts, strict=True))
        proposed.update(zip([rp for rp, _strands in rears], names.rears, strict=True))

    renames = [(port, name) for port, name in proposed.items() if port.name != name]

    problems = []
    for model in (FrontPort, RearPort):
        planned = [(port, name) for port, name in renames if isinstance(port, model)]
        renamed_ids = {port.pk for port, _ in planned}
        current = {(port.device_id, port.name): port.pk for port, _ in planned}
        planned_by_device = {}  # device_id -> (device, [(port, name)])
        for port, name in planned:
            planned_by_device.setdefault(port.device_id, (port.device, []))[1].append((port, name))
        for device, device_planned in planned_by_device.values():
            names = [name for _port, name in device_planned]
            duplicates, holder = _name_collisions(model, device, names, renamed_ids)
            for name in duplicates:
                problems.append(f"{model.__name__} name {name!r} proposed for two ports on device {device}")
            # A proposed name matching the current name of a DIFFERENT port in
            # the plan is also refused: the end state would be consistent, but
            # the non-deferrable unique constraint can reject the swap mid-update.
            for port, name in device_planned:
                if current.get((device.pk, name), port.pk) != port.pk:
                    problems.append(f"{model.__name__} {name!r} is still held by another port being renamed")
            if holder is not None:
                problems.append(
                    f"{model.__name__} {holder.name!r} would collide with existing port {holder.pk} on {holder.device}"
                )

    return renames, problems, warnings


def apply_port_names(renames):
    """Persist a collision-free rename plan."""
    write_port_field(renames, "name")


def terminated_rear_ports(cable, device):
    """The RearPorts ``cable`` terminates on at ``device``, in strand order.

    Ordered by termination connector when set, falling back to natural name
    order for terminations without one.
    """
    terms = CableTermination.objects.filter(
        cable=cable,
        termination_type=ContentType.objects.get_for_model(RearPort),
        termination_id__in=RearPort.objects.filter(device=device).values("pk"),
    )
    connector_by_rp = dict(terms.values_list("termination_id", "connector"))
    rear_ports = list(RearPort.objects.filter(pk__in=connector_by_rp))
    rear_ports.sort(key=lambda rp: (connector_by_rp[rp.pk] is None, connector_by_rp[rp.pk] or 0))
    return rear_ports


def mapped_front_ports(rear_ports):
    """Global strand position -> FrontPort over RearPorts taken in sequence.

    Each RearPort maps its own positions 1..N, so positions are offset by
    the positions of the RearPorts before it.
    """
    fps_by_position = {}
    offset = 0
    for rp in rear_ports:
        for pm in PortMapping.objects.filter(rear_port=rp).select_related("front_port"):
            fps_by_position[offset + pm.rear_port_position] = pm.front_port
        offset += rp.positions
    return fps_by_position


def front_ports_by_position(cable, device):
    """Global strand position -> FrontPort for the RearPorts ``cable`` terminates on at ``device``.

    A cable may terminate on several RearPorts (one per tube/module); see
    :func:`terminated_rear_ports` for their order.
    """
    return mapped_front_ports(terminated_rear_ports(cable, device))


@atomic()
def link_cable_topology(cable, fiber_cable_type, device, port_type="splice", port_mapping=None, notify=True):
    """Link a cable's FiberCable strands to ports, adopting or creating them.

    Creates the FiberCable when the cable has none; a cable that already
    carries one (e.g. created through the FiberCable form, which links no
    strands) is linked in place -- pass ``fiber_cable_type=None`` then, the
    existing FiberCable fixes the type.

    Args:
        cable: dcim.Cable instance
        fiber_cable_type: FiberCableType instance, or None when the cable
            already carries a FiberCable
        device: dcim.Device where ports will be created/adopted
        port_type: port type string (default "splice")
        port_mapping: optional dict {strand_position: frontport_id} for adopt path

    Returns: (FiberCable, warnings_list)
    Raises: NeedsMappingConfirmation if existing ports found without port_mapping
    """
    warnings = []
    rp_ct = ContentType.objects.get_for_model(RearPort)

    existing_fc = fiber_cable_for(cable)
    if existing_fc is not None:
        if fiber_cable_type is not None and fiber_cable_type.pk != existing_fc.fiber_cable_type_id:
            raise ValueError(
                f"Cable already carries a FiberCable of type {existing_fc.fiber_cable_type}; "
                "pass fiber_cable_type=None to link its strands."
            )
        fiber_cable_type = existing_fc.fiber_cable_type
    elif fiber_cable_type is None:
        raise ValueError("fiber_cable_type is required when the cable has no FiberCable yet.")

    # Detect pre-existing RearPorts terminated by this cable on this device
    existing_term_rp_ids = set(
        CableTermination.objects.filter(
            cable=cable,
            termination_type=rp_ct,
        )
        .filter(termination_id__in=RearPort.objects.filter(device=device).values("pk"))
        .values_list("termination_id", flat=True)
    )

    if existing_term_rp_ids:
        # Adopt path: collect the FrontPorts mapped to these RearPorts.
        fps_by_position = front_ports_by_position(cable, device)

        if port_mapping is None:
            proposed = propose_port_mapping(fiber_cable_type.strand_count, fps_by_position)
            confirm_warnings = []
            if len(fps_by_position) != fiber_cable_type.strand_count:
                confirm_warnings.append(
                    f"Count mismatch: {fiber_cable_type.strand_count} strands "
                    f"but {len(fps_by_position)} existing ports."
                )
            raise NeedsMappingConfirmation(proposed, confirm_warnings)

    # Create the FiberCable (triggers _instantiate_components) unless the
    # cable already carries one, whose existing strands get linked instead
    fc = existing_fc or _create_fiber_cable(cable, fiber_cable_type, notify)

    profile_key = fiber_cable_type.get_cable_profile()
    if not profile_key:
        warnings.append("Profile not found in registry; cable profile not set.")
    elif cable.profile != profile_key:
        _set_cable_profile(cable, profile_key, notify)

    # Determine cable side
    cable_end = _determine_cable_end(cable, device)
    fk_field = "front_port_a" if cable_end in ("A", "AB") else "front_port_b"

    with fms_portmapping_bypass():
        if existing_term_rp_ids and port_mapping is not None:
            # Adopt path: link strands to existing FrontPorts
            for strand in fc.fiber_strands.all().order_by("position"):
                fp_id = port_mapping.get(strand.position)
                if fp_id:
                    strand.snapshot()
                    setattr(strand, fk_field, FrontPort.objects.get(pk=fp_id))
                    strand.save(update_fields=[fk_field])
            _number_connectors_by_strand_order(fc, existing_term_rp_ids)
        else:
            # Greenfield path: create ports, then terminate the cable on them.
            # connector/positions enable profile-based tracing: connectors are
            # numbered over the provisioned groups (tubes or ribbons) in fiber
            # order, matching the profile derived by get_cable_profile().
            for connector, (_container, rp, fiber_count) in enumerate(
                _provision_device_ports(fc, device, port_type, fk_field, warnings, notify), start=1
            ):
                CableTermination.objects.create(
                    cable=cable,
                    cable_end=cable_end if cable_end != "AB" else "A",
                    termination_type=rp_ct,
                    termination_id=rp.pk,
                    connector=connector,
                    positions=list(range(1, fiber_count + 1)),
                )

    return fc, warnings


def _set_cable_profile(cable, profile_key, notify):
    """Set the profile of an existing cable, keeping its terminations.

    A queryset update, because Cable.save() answers a new profile by dropping
    the terminations and numbering fresh ones. A branch merge does replay the
    change as such a save, and the branch's later edits of the old
    terminations would then find nothing in main. So inside a branch the
    terminations are taken off first and put back afterwards: main receives
    the profile while the cable is bare, and the same new terminations.
    """
    terminations = list(CableTermination.objects.filter(cable=cable)) if branch_is_active() else []
    for termination in terminations:
        termination.delete()
    if notify:
        snapshot_all(Cable, [cable])
    Cable.objects.filter(pk=cable.pk).update(profile=profile_key)
    cable.profile = profile_key
    if notify:
        announce(Cable, [cable], created=False)
    for old in terminations:
        CableTermination(
            cable=cable,
            cable_end=old.cable_end,
            termination_type=old.termination_type,
            termination_id=old.termination_id,
            connector=old.connector,
            positions=old.positions,
        ).save()
    if terminations:
        cable.update_dependent_objects()


def _create_fiber_cable(cable, fiber_cable_type, notify):
    """Create a cable's FiberCable; with ``notify=False`` its strands and elements are written unannounced."""
    fiber_cable = FiberCable(cable=cable, fiber_cable_type=fiber_cable_type)
    fiber_cable.announce_components = notify
    fiber_cable.save()
    return fiber_cable


@atomic()
def create_closure_cable(*, device_a, device_b, fiber_cable_type, port_type="splice", cable_attrs=None, notify=True):
    """Create a dcim.Cable + FiberCable between two closures, greenfield.

    Follows the create-then-terminate choreography: the Cable is created
    unterminated via the ORM (Cable.clean() only requires both-end
    terminations at creation through full_clean paths), the FiberCable is
    created (auto-instantiating tubes/strands), ports are provisioned on
    both devices, then a_terminations/b_terminations are assigned and the
    cable re-saved so Cable.save() builds CableTerminations with
    connector/positions for profile-based tracing. Registers the cable at
    both closures with blank ClosureCableEntries.

    ``notify=False`` provisions the ports of both ends without per-object
    post_save (see :mod:`netbox_fms.bulk`); the Cable, FiberCable and gland
    entries are saved normally either way.

    Returns: (FiberCable, warnings_list)
    """
    if device_a == device_b:
        raise ValueError("Cable ends must be different devices.")
    warnings = []
    cable = Cable(**(cable_attrs or {}))
    # Set from the start: a profile that changes on a terminated cable makes NetBox recreate its terminations.
    profile_key = fiber_cable_type.get_cable_profile()
    if profile_key:
        cable.profile = profile_key
    else:
        warnings.append("Profile not found in registry; cable profile not set.")
    cable.save()
    fc = _create_fiber_cable(cable, fiber_cable_type, notify)

    provisioned_a = _provision_device_ports(fc, device_a, port_type, "front_port_a", warnings, notify)
    provisioned_b = _provision_device_ports(fc, device_b, port_type, "front_port_b", warnings, notify)

    cable.snapshot()
    cable.a_terminations = [rp for _, rp, _ in provisioned_a]
    cable.b_terminations = [rp for _, rp, _ in provisioned_b]
    cable.full_clean()
    cable.save()

    ClosureCableEntry.objects.create(closure=device_a, fiber_cable=fc)
    ClosureCableEntry.objects.create(closure=device_b, fiber_cable=fc)
    return fc, warnings


def front_port_splice_pairs(front_port_ids):
    """Return (a_id, b_id) pairs of cables fully terminated inside a FrontPort id set.

    Each pair is a live splice jumper within the given scope. Callers choose
    the scope explicitly: get_live_state (feeding the diff/apply engine) and
    the closure-strands editor view both pass every front port of the
    closure, so splices on device-level ports (unassigned tubes) are seen
    by the engine and the editor alike.
    """
    fp_ct = ContentType.objects.get_for_model(FrontPort)
    terminations = CableTermination.objects.filter(
        termination_type=fp_ct,
        termination_id__in=front_port_ids,
    ).values_list("cable_id", "termination_id", "cable_end")

    cable_terms = {}
    for cable_id, term_id, cable_end in terminations:
        cable_terms.setdefault(cable_id, {})[cable_end] = term_id

    pairs = []
    for ends in cable_terms.values():
        if "A" not in ends or "B" not in ends:
            continue
        a_id, b_id = ends["A"], ends["B"]
        if a_id in front_port_ids and b_id in front_port_ids:
            pairs.append((a_id, b_id))
    return pairs


@dataclass
class TrayUtilization:
    """What one tray module holds, measured against its TrayProfile.

    Capacity is a count of splice positions, never a map of which position
    a splice sits in. A position joins one A-side and one B-side strand, so
    the tray can physically hold twice that many strands. Tube capacity is
    optional: None means the profile sets no limit.
    """

    tray: Module
    profile: object
    tubes: int = 0
    strands: int = 0
    splices: int = 0

    @property
    def splice_capacity(self):
        return self.profile.splice_capacity

    @property
    def tube_capacity(self):
        return self.profile.tube_capacity

    @property
    def strand_capacity(self):
        return 2 * self.profile.splice_capacity

    @property
    def remaining_strands(self):
        return self.strand_capacity - self.strands

    @property
    def remaining_tubes(self):
        if self.tube_capacity is None:
            return None
        return self.tube_capacity - self.tubes

    @property
    def over_tubes(self):
        return self.tube_capacity is not None and self.tubes > self.tube_capacity

    @property
    def over_strands(self):
        return self.strands > self.strand_capacity

    @property
    def over_splices(self):
        return self.splices > self.splice_capacity

    @property
    def over_capacity(self):
        return self.over_tubes or self.over_strands or self.over_splices

    def fits(self, tube_count, strand_count):
        """True if adding tube_count tubes carrying strand_count strands stays within capacity."""
        if self.remaining_tubes is not None and tube_count > self.remaining_tubes:
            return False
        return strand_count <= self.remaining_strands


def tray_utilization(closure):
    """Return {module_id: TrayUtilization} for every profiled module on the closure.

    Tubes and strands come from TubeAssignment rows; splices are the live
    splice pairs get_live_state attributes to the tray, so a splice whose
    other end sits on a device-level port still counts on the tray that
    holds it.
    """
    modules = Module.objects.filter(device=closure, module_type__tray_profile__isnull=False).select_related(
        "module_type__tray_profile"
    )
    result = {m.pk: TrayUtilization(tray=m, profile=m.module_type.tray_profile) for m in modules}
    if not result:
        return result

    per_tray = (
        TubeAssignment.objects.filter(closure=closure, tray_id__in=result)
        .values("tray_id")
        .annotate(tubes=Count("pk", distinct=True), strands=Count("buffer_tube__fiber_strands"))
    )
    for row in per_tray:
        result[row["tray_id"]].tubes = row["tubes"]
        result[row["tray_id"]].strands = row["strands"]

    for tray_id, pairs in get_live_state(closure).items():
        if tray_id in result:
            result[tray_id].splices = len(pairs)
    return result


@atomic()
def auto_assign_tubes(closure):
    """Assign every unassigned tube on the closure to a splice tray with room.

    Tubes at the same position across cables (T1 from Cable A and T1 from
    Cable B) are placed together on the first tray that can take the whole
    group, since they are the tubes most likely to be spliced to each
    other; trays fill in order rather than round-robin so a closure uses as
    few trays as its capacity allows. A group that fits nowhere is split
    tube by tube. Trays are never filled past their profile capacity; tubes
    that fit nowhere stay unassigned.
    """
    trays = sorted(
        (u for u in tray_utilization(closure).values() if is_splice_tray(u.tray)),
        key=lambda u: u.tray.pk,
    )
    if not trays:
        return

    assigned_tube_ids = TubeAssignment.objects.filter(closure=closure).values_list("buffer_tube_id", flat=True)
    cable_ids = ClosureCableEntry.objects.filter(closure=closure).values_list("fiber_cable_id", flat=True)
    unassigned = (
        BufferTube.objects.filter(fiber_cable_id__in=cable_ids)
        .exclude(pk__in=assigned_tube_ids)
        .annotate(strand_total=Count("fiber_strands"))
        .order_by("position", "fiber_cable__pk")
    )

    by_position = defaultdict(list)
    for tube in unassigned:
        by_position[tube.position].append(tube)

    placed = []

    def place(tray, tubes):
        placed.extend(TubeSpec(tube.pk, tray.tray.pk) for tube in tubes)
        tray.tubes += len(tubes)
        tray.strands += sum(t.strand_total for t in tubes)

    def first_fit(tubes):
        total = sum(t.strand_total for t in tubes)
        for tray in trays:
            if tray.fits(len(tubes), total):
                place(tray, tubes)
                return True
        return False

    for position in sorted(by_position):
        tubes = by_position[position]
        if not first_fit(tubes):
            for tube in tubes:
                first_fit([tube])
    assign_tubes(closure, placed)


def get_live_state(closure):
    """
    Read current FrontPort<->FrontPort connections on a closure's front ports.
    Returns: {tray_module_id: set((port_a_id, port_b_id), ...)}
    Pairs are normalized: (min_id, max_id). Every front port of the closure
    is considered; pairs touching a device-level port (unassigned tube) are
    grouped under UNASSIGNED_TRAY_ID for that end.
    """
    port_to_module = dict(FrontPort.objects.filter(device=closure).values_list("pk", "module_id"))
    frontport_ids = set(port_to_module.keys())

    if not frontport_ids:
        return {}

    state = {}
    for port_a_id, port_b_id in front_port_splice_pairs(frontport_ids):
        pair = (min(port_a_id, port_b_id), max(port_a_id, port_b_id))

        mod_a = port_to_module[port_a_id] or UNASSIGNED_TRAY_ID
        mod_b = port_to_module[port_b_id] or UNASSIGNED_TRAY_ID
        state.setdefault(mod_a, set()).add(pair)
        if mod_a != mod_b:
            state.setdefault(mod_b, set()).add(pair)

    return state


def get_desired_state(plan):
    """
    Read desired FrontPort<->FrontPort connections from a SplicePlan's entries.
    Returns: {tray_module_id: set((port_a_id, port_b_id), ...)}
    Only includes pairs where both ports belong to the closure device.
    Fiber A keeps the entry's recorded tray attribution while it is
    tray-mounted; a device-level port on either end books the pair under
    UNASSIGNED_TRAY_ID instead, mirroring get_live_state's bucketing.
    """
    closure = plan.closure
    local_fp_to_module = dict(FrontPort.objects.filter(device=closure).values_list("pk", "module_id"))

    entries = list(plan.entries.values_list("tray_id", "fiber_a_id", "fiber_b_id"))

    state = {}
    for tray_id, fa_id, fb_id in entries:
        # Skip pairs where either port is not on this closure device
        if fa_id not in local_fp_to_module or fb_id not in local_fp_to_module:
            continue

        pair = (min(fa_id, fb_id), max(fa_id, fb_id))
        fa_bucket = tray_id if local_fp_to_module[fa_id] is not None else UNASSIGNED_TRAY_ID
        state.setdefault(fa_bucket, set()).add(pair)

        fb_bucket = local_fp_to_module[fb_id] or UNASSIGNED_TRAY_ID
        if fb_bucket != fa_bucket:
            state.setdefault(fb_bucket, set()).add(pair)

    return state


def compute_diff(plan):
    """
    Compute the diff between desired and live state.
    Returns: {tray_module_id: {"add": list, "remove": list, "unchanged": list}}
    Keys are int tray IDs, plus UNASSIGNED_TRAY_ID for pairs touching
    device-level ports. Values are lists of [port_a_id, port_b_id] pairs.
    """
    live = get_live_state(plan.closure)
    desired = get_desired_state(plan)

    all_tray_ids = set(live.keys()) | set(desired.keys())

    diff = {}
    for tray_id in all_tray_ids:
        live_pairs = live.get(tray_id, set())
        desired_pairs = desired.get(tray_id, set())
        diff[tray_id] = {
            "add": [list(p) for p in (desired_pairs - live_pairs)],
            "remove": [list(p) for p in (live_pairs - desired_pairs)],
            "unchanged": [list(p) for p in (desired_pairs & live_pairs)],
        }

    return diff


def get_or_recompute_diff(plan):
    """
    Return cached diff if fresh, otherwise recompute and cache.
    Always returns dict with int tray_id keys.

    The cache is written around save(): plan pages fill it on a plain GET,
    and derived data must not put a change-log entry on the plan.
    """
    if not plan.diff_stale and plan.cached_diff is not None:
        return {int(k): v for k, v in plan.cached_diff.items()}

    diff = compute_diff(plan)

    # JSON requires string keys
    plan.cached_diff = {str(k): v for k, v in diff.items()}
    plan.diff_stale = False
    SplicePlan.objects.filter(pk=plan.pk).update(cached_diff=plan.cached_diff, diff_stale=False)

    return diff


def _claimed_front_port_ids(plan, port_ids):
    """Front port ids among ``port_ids`` claimed by other active plans on the closure.

    Fiber exclusivity lets only one non-archived plan reference a fiber, so a
    live-state import must leave those fibers to the plan that holds them
    instead of tripping SplicePlanEntry's validation.
    """
    if not port_ids:
        return set()
    active_statuses = (
        SplicePlanStatusChoices.DRAFT,
        SplicePlanStatusChoices.PENDING_APPROVAL,
        SplicePlanStatusChoices.APPROVED,
    )
    rows = (
        SplicePlanEntry.objects.filter(
            plan__closure_id=plan.closure_id,
            plan__status__in=active_statuses,
        )
        .exclude(plan_id=plan.pk)
        .filter(Q(fiber_a_id__in=port_ids) | Q(fiber_b_id__in=port_ids))
        .values_list("fiber_a_id", "fiber_b_id")
    )
    claimed = set()
    for fa_id, fb_id in rows:
        claimed.add(fa_id)
        claimed.add(fb_id)
    return claimed


@atomic()
def import_live_state(plan):
    """
    Bootstrap a plan from the closure's current live connections.
    Creates SplicePlanEntry rows for each existing FrontPort<->FrontPort pair.

    A pair is anchored on a tray-mounted port (fiber_a, whose module is the
    entry's tray); a pair whose ports both sit at device level (unassigned
    tubes) cannot become an entry -- SplicePlanEntry.tray is NOT NULL -- so
    it is skipped and counted instead of imported silently or crashing. Pairs
    touching a fiber already claimed by another active plan are likewise
    skipped and counted: fiber exclusivity reserves them for that plan.
    Pairs touching a fiber the plan's own entries already reference are
    skipped too, making a re-import a sync that only picks up live splices
    the plan does not know about yet.

    Returns {"imported": int, "skipped_unassigned": int, "skipped_claimed": int,
    "skipped_existing": int}.
    """
    live = get_live_state(plan.closure)

    # Collect unique pairs across all trays
    all_pairs = set()
    for pairs in live.values():
        all_pairs.update(pairs)

    # Build port -> module lookup
    port_ids = set()
    for pa, pb in all_pairs:
        port_ids.add(pa)
        port_ids.add(pb)
    port_to_module = dict(FrontPort.objects.filter(pk__in=port_ids).values_list("pk", "module_id"))
    claimed_ids = _claimed_front_port_ids(plan, port_ids)

    own_ids = set()
    if all_pairs:
        for fa_id, fb_id in plan.entries.values_list("fiber_a_id", "fiber_b_id"):
            own_ids.add(fa_id)
            own_ids.add(fb_id)

    entries = []
    skipped_unassigned = 0
    skipped_claimed = 0
    skipped_existing = 0
    for port_a_id, port_b_id in all_pairs:
        if port_a_id in own_ids or port_b_id in own_ids:
            skipped_existing += 1
            continue
        if port_a_id in claimed_ids or port_b_id in claimed_ids:
            skipped_claimed += 1
            continue
        if port_to_module.get(port_a_id) is None:
            # fiber_a must carry the tray; lead with the tray-mounted port
            port_a_id, port_b_id = port_b_id, port_a_id
        tray_id = port_to_module.get(port_a_id)
        if tray_id is None:
            skipped_unassigned += 1
            continue
        entries.append(
            SplicePlanEntry(
                plan=plan,
                tray_id=tray_id,
                fiber_a_id=port_a_id,
                fiber_b_id=port_b_id,
            )
        )

    for entry in entries:
        entry.full_clean()

    SplicePlanEntry.objects.bulk_create(entries)
    # Announcing the entries flags the stored plan for a fresh diff; the caller's instance has to follow.
    announce(SplicePlanEntry, entries)
    plan.diff_stale = True
    return {
        "imported": len(entries),
        "skipped_unassigned": skipped_unassigned,
        "skipped_claimed": skipped_claimed,
        "skipped_existing": skipped_existing,
    }


# The front ports an assignment touches: its path ends, the ports its
# strands land on and both ends of every front-to-front cable on the route
# (a patch cord onto another panel lands on a port no strand reaches).
# Rear ports and splice entries are not stored hops; they protect through
# these front ports, so the reference types the protecting endpoint
# accepted before the hop index keep working.
_ASSIGNED_FRONT_PORTS = (
    "strand_path__end_a_port",
    "strand_path__end_b_port",
    "strand_path__hops__strand__front_port_a",
    "strand_path__hops__strand__front_port_b",
    "strand_path__via_cables__front_port_a",
    "strand_path__via_cables__front_port_b",
)

# The reference types the protecting endpoint and the delete guards accept,
# each mapped to the lookups from an assignment to that object. A cable is
# crossed as a plain-cable hop, through a strand of its FiberCable, or as a
# patch cord or splice jumper between two front ports of the route. The
# cord from a path end onto an equipment interface is not on the route.
ASSIGNMENT_REFERENCE_LOOKUPS = {
    "cable": (
        "strand_path__hops__cable_id",
        "strand_path__hops__strand__fiber_cable__cable_id",
        "strand_path__via_cables__cable_id",
    ),
    "fiber_strand": ("strand_path__hops__strand_id",),
    "provider_circuit": ("strand_path__hops__provider_circuit_id",),
    "front_port": tuple(f"{port}_id" for port in _ASSIGNED_FRONT_PORTS),
    "rear_port": tuple(f"{port}__mappings__rear_port_id" for port in _ASSIGNED_FRONT_PORTS),
    "splice_entry": tuple(
        f"{port}__splice_entries_{side}__id" for port in _ASSIGNED_FRONT_PORTS for side in ("a", "b")
    ),
}
ASSIGNMENT_REFERENCE_FIELDS = tuple(ASSIGNMENT_REFERENCE_LOOKUPS)


def active_assignments(user=None):
    """Assignments that protect plant: active, on a circuit that is not decommissioned.

    Integrity checks leave ``user`` unset so every circuit counts; display
    contexts pass the user to restrict the rows to the circuits they may view.

    Inside a branch these are the branch's own assignments, over the paths as
    main knows them: releasing an assignment there frees its plant there.
    """
    queryset = FiberCircuitPath.objects.filter(active=True).exclude(
        circuit__status=FiberCircuitStatusChoices.DECOMMISSIONED
    )
    if user is not None:
        queryset = queryset.filter(circuit__in=FiberCircuit.objects.restrict(user, "view"))
    return queryset


def _broken_routes(user):
    """The plant under the broken assignments the user may view: ``{object id: circuit ids}`` per kind.

    Keyed by ``strand``, ``cable`` and ``end_device``. A route is the hops
    the assignment was made on together with the path's current hops: a
    broken path has usually dropped the very plant that was cut away, and a
    lost path has no hops left at all. Empty inside a branch: a circuit is
    found broken by the analysis, which describes main.
    """
    routes = {kind: defaultdict(set) for kind in ("strand", "cable", "end_device")}
    if branch_is_active():
        return routes
    circuit_of_path = {}
    rows = (
        active_assignments(user)
        .filter(is_broken=True)
        .values_list(
            "circuit_id",
            "strand_path_id",
            "assigned_hops",
            "strand_path__end_a_port__device_id",
            "strand_path__end_b_port__device_id",
        )
    )
    for circuit_id, path_id, assigned_hops, *end_devices in rows:
        circuit_of_path[path_id] = circuit_id
        refs = refs_from_json(assigned_hops) + [("end_device", device_id) for device_id in end_devices]
        for kind, ref_id in refs:
            if kind in routes and ref_id is not None:
                routes[kind][ref_id].add(circuit_id)
    if circuit_of_path:
        hops = FiberStrandPathHop.objects.filter(path_id__in=circuit_of_path)
        for path_id, *refs in hops.values_list("path_id", "strand_id", "cable_id"):
            for kind, ref_id in zip(("strand", "cable"), refs, strict=True):
                if ref_id is not None:
                    routes[kind][ref_id].add(circuit_of_path[path_id])
    return routes


def broken_circuits_on(obj, user):
    """The broken circuits the user may view whose route crosses ``obj``, by name.

    ``obj`` is a FiberStrand, a FiberCable, a dcim.Cable or a Device. A
    cable is crossed as a plain-cable hop or through a strand of its
    FiberCable; a device through a strand landing, a plain-cable termination
    or an end port of the path. Costs one query while nothing is broken.
    """
    routes = _broken_routes(user)
    strands = FiberStrand.objects.filter(pk__in=routes["strand"])
    if isinstance(obj, FiberStrand):
        crossed = {"strand": [obj.pk]}
    elif isinstance(obj, Device):
        on_device = Q(front_port_a__device=obj) | Q(front_port_b__device=obj)
        crossed = {
            "strand": strands.filter(on_device).values_list("pk", flat=True),
            "cable": CableTermination.objects.filter(cable_id__in=routes["cable"], _device=obj).values_list(
                "cable_id", flat=True
            ),
            "end_device": [obj.pk],
        }
    else:
        cable_id = obj.cable_id if isinstance(obj, FiberCable) else obj.pk
        crossed = {
            "strand": strands.filter(fiber_cable__cable_id=cable_id).values_list("pk", flat=True),
            "cable": [cable_id],
        }
    circuit_ids = set()
    for kind, ids in crossed.items():
        for ref_id in ids:
            circuit_ids |= routes[kind].get(ref_id, set())
    return list(FiberCircuit.objects.filter(pk__in=circuit_ids)) if circuit_ids else []


def protecting_assignments(reference, ids, user=None):
    """Active assignments whose path touches any of the referenced objects, in one indexed query.

    Each lookup is its own subquery: a single filter over all of them would
    join the hops and the via cables of a path against each other.
    """
    ids = list(ids)
    condition = Q()
    for lookup in ASSIGNMENT_REFERENCE_LOOKUPS[reference]:
        condition |= Q(pk__in=FiberCircuitPath.objects.filter(**{f"{lookup}__in": ids}).values("pk"))
    return active_assignments(user).filter(condition)


def _reference_rows(reference, ids, user):
    """``(referenced_id, circuit_id)`` pairs for every lookup of a reference type."""
    for lookup in ASSIGNMENT_REFERENCE_LOOKUPS[reference]:
        yield from active_assignments(user).filter(**{f"{lookup}__in": ids}).values_list(lookup, "circuit_id")


def protecting_circuits_by_front_port(front_port_ids, user=None):
    """{front_port_id: FiberCircuit} for the front ports an active assignment protects."""
    ids = list(set(front_port_ids))
    if not ids:
        return {}
    circuit_of = {}
    for fp_id, circuit_id in _reference_rows("front_port", ids, user):
        circuit_of.setdefault(fp_id, circuit_id)
    circuits = FiberCircuit.objects.in_bulk(set(circuit_of.values()))
    return {fp_id: circuits[circuit_id] for fp_id, circuit_id in circuit_of.items()}


def protecting_circuit_groups(references, user):
    """Map each input reference to the circuits whose assignments it carries.

    ``references`` maps reference types (ASSIGNMENT_REFERENCE_FIELDS) to
    lists of object ids. Returns ``(circuit_ids, groups)``: ``groups`` is
    ``{param: {ref_id: set of circuit ids}}`` covering every input id (an
    empty set marks a reference carrying no circuit), ``circuit_ids`` their
    union. Rows are restricted to the circuits the user may view.
    """
    circuit_ids, groups = set(), {}
    for param, ids in references.items():
        matched = {ref_id: set() for ref_id in ids}
        for ref_id, circuit_id in _reference_rows(param, ids, user):
            matched[ref_id].add(circuit_id)
            circuit_ids.add(circuit_id)
        groups[param] = matched
    return circuit_ids, groups


def apply_diff(plan):
    """
    Execute the full plan-vs-live diff: create cables for "add", delete
    cables for "remove". Only approved plans may be applied; the check
    lives here so every apply path honours the approval workflow. On
    success the plan is archived. Returns {"added": int, "removed": int}.

    Raises PlanNotApplicable, deleting nothing, when a cable the apply
    would delete carries an active fiber circuit assignment. Applying a
    plan never bypasses assignment protection.
    """
    if plan.status != SplicePlanStatusChoices.APPROVED:
        raise PlanNotApplicable(
            f"Cannot apply plan '{plan}': status is '{plan.status}' -- only approved plans can be applied."
        )

    diff = compute_diff(plan)

    fp_ct = ContentType.objects.get_for_model(FrontPort)

    # Deduplicate inter-platter pairs (same pair appears on both trays)
    all_adds = set()
    all_removes = set()
    for _tray_id, tray_diff in diff.items():
        for pair in tray_diff["add"]:
            all_adds.add(tuple(pair))
        for pair in tray_diff["remove"]:
            all_removes.add(tuple(pair))

    def cables_on(port_id):
        return set(
            CableTermination.objects.filter(termination_type=fp_ct, termination_id=port_id).values_list(
                "cable_id", flat=True
            )
        )

    with atomic():
        removed_ids = set()
        for port_a_id, port_b_id in all_removes:
            removed_ids |= cables_on(port_a_id) & cables_on(port_b_id)
        # Whatever else is cabled on a port about to be spliced is in the way (the re-splice case).
        add_port_ids = {p for pair in all_adds for p in pair}
        conflicting_ids = set(
            CableTermination.objects.filter(termination_type=fp_ct, termination_id__in=add_port_ids).values_list(
                "cable_id", flat=True
            )
        )
        doomed_ids = removed_ids | conflicting_ids
        # The callers only check the ports the plan names. A live splice the plan leaves out is
        # removed all the same, and a patch cord in the way of an addition is no splice of this
        # closure at all, so the cables themselves are checked before anything is deleted.
        circuit_names = sorted(set(protecting_assignments("cable", doomed_ids).values_list("circuit__name", flat=True)))
        if circuit_names:
            raise PlanNotApplicable(
                f"Cannot apply plan '{plan}': it would remove splices or patch cables carrying "
                f"active fiber circuit(s): {', '.join(circuit_names)}"
            )
        Cable.objects.filter(pk__in=doomed_ids).delete()
        removed = len(removed_ids)

        added = len(create_splices(plan.closure, [SpliceSpec(a, b) for a, b in sorted(all_adds)]))

        # Archive the applied plan so it becomes a read-only historical record
        plan.snapshot()
        plan.status = SplicePlanStatusChoices.ARCHIVED
        plan.cached_diff = None
        plan.diff_stale = True
        plan.save(update_fields=["status", "cached_diff", "diff_stale"])

    return {"added": added, "removed": removed}


@atomic()
def create_splice_closure(
    *,
    name,
    site,
    device_type,
    role,
    status,
    tray_module_type,
    tray_count,
    basket_module_type=None,
    basket_count=0,
    location=None,
    tenant=None,
):
    """Create a splice closure Device with tray (and optional basket) modules.

    The tenant is set on the Device before validation so that custom
    validators which make tenancy mandatory see it.

    All objects are full_clean()ed; any failure rolls back the entire closure.
    Returns the created Device.
    """
    device = Device(
        name=name,
        site=site,
        location=location,
        device_type=device_type,
        role=role,
        status=status,
        tenant=tenant,
    )
    device.full_clean()
    device.save()

    def _add_modules(prefix, module_type, count):
        for i in range(1, count + 1):
            bay = ModuleBay(device=device, name=f"{prefix} {i}")
            bay.full_clean()
            bay.save()
            module = Module(device=device, module_bay=bay, module_type=module_type)
            module.full_clean()
            module.save()

    _add_modules("Tray", tray_module_type, tray_count)
    if basket_module_type is not None:
        _add_modules("Basket", basket_module_type, basket_count)

    return device


def _tube_assignment_target_ports(closure_id, buffer_tube_id):
    """FrontPorts of the tube's strands that live on the closure device.

    Each strand contributes at most one port (front_port_a or front_port_b,
    whichever terminates on the closure); strands without a port there are
    skipped.
    """
    port_ids = closure_side_ports(closure_id, [buffer_tube_id])[buffer_tube_id]
    ports = FrontPort.objects.in_bulk(port_ids)
    return [ports[pk] for pk in port_ids if pk in ports]


def sync_tube_assignment_ports(assignment):
    """Place the tube's closure-side strand front ports on the assignment's tray.

    Overwrites unconditionally; conflict blocking happens at form/serializer
    validation. Saves ports individually so NetBox change logging records
    each move.

    Defence in depth behind TubeAssignment.clean(): a write path that skips
    validation must not park strand ports on a module that is not a splice
    tray, so such a sync is skipped with a warning instead.
    """
    if not is_splice_tray(assignment.tray):
        logger.warning(
            "Skipping port sync for tube assignment %s: module %s is not a splice tray.",
            assignment.pk,
            assignment.tray,
        )
        return
    for port in _tube_assignment_target_ports(assignment.closure_id, assignment.buffer_tube_id):
        if port.module_id != assignment.tray_id:
            port.snapshot()
            port.module_id = assignment.tray_id
            port.save()


def clear_tube_assignment_ports(closure_id, tray_id, buffer_tube_id):
    """Return the tube's closure-side ports to device level.

    Only touches ports still sitting on the given tray; ports moved
    elsewhere by hand are left alone. Takes ids so it can run from a
    post_delete signal.
    """
    for port in _tube_assignment_target_ports(closure_id, buffer_tube_id):
        if port.module_id == tray_id:
            port.snapshot()
            port.module_id = None
            port.save()
