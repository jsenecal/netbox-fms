"""Signal handlers for splice plan diff cache invalidation and PortMapping protection."""

import contextvars
import logging

from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete, pre_save

from . import naming

logger = logging.getLogger(__name__)

_fms_bypass = contextvars.ContextVar("fms_bypass", default=False)


class fms_portmapping_bypass:  # noqa: N801
    """Context manager to bypass PortMapping protection in FMS plugin code."""

    def __enter__(self):
        self._token = _fms_bypass.set(True)
        return self

    def __exit__(self, *args):
        _fms_bypass.reset(self._token)


_protection_bypass = contextvars.ContextVar("fms_protection_bypass", default=False)


class fms_protection_bypass:  # noqa: N801
    """Let plugin code delete plant an active assignment runs over, after authorizing the route change."""

    def __enter__(self):
        self._token = _protection_bypass.set(True)
        return self

    def __exit__(self, *args):
        _protection_bypass.reset(self._token)


def _front_port_is_fms_managed(front_port_id):
    """Return True if a FiberStrand landed on the front port, or a
    non-archived splice plan splices it.

    The strand FK is the authoritative record of FMS provisioning and
    adoption, so protection follows the individual port pair rather than
    the whole device: a housing may legitimately mix FMS-managed cables
    with port pairs FMS has no stake in. Strand-less ports (pigtails)
    are covered while a live plan references them, and released when
    every referencing plan is archived.
    """
    from .models import FiberStrand, SplicePlanEntry

    if front_port_id is None:
        return False
    if FiberStrand.objects.landed_on([front_port_id]).exists():
        return True
    return SplicePlanEntry.objects.referencing(front_port_id).live().exists()


def _rear_port_is_fms_managed(rear_port_id):
    """Return True if any mapping on the rear port serves an FMS strand.

    Free positions of such a rear port stay FMS territory. A rear port
    that merely terminates a FiberCable-carrying cable does not qualify:
    the far end of a single-end-managed trunk belongs to the user.
    """
    from dcim.models import PortMapping

    from .models import FiberStrand

    if rear_port_id is None:
        return False
    sibling_fp_ids = PortMapping.objects.filter(rear_port_id=rear_port_id).values("front_port_id")
    return FiberStrand.objects.landed_on(sibling_fp_ids).exists()


def _is_fms_managed_mapping(front_port_id, rear_port_id):
    """Return True if FMS owns the port pair."""
    return _front_port_is_fms_managed(front_port_id) or _rear_port_is_fms_managed(rear_port_id)


def _block_external_portmapping_change(instance):
    """Raise unless the change runs under the FMS bypass or the port pair is unmanaged.

    On updates the previously stored pair is checked as well, so an FMS
    mapping cannot be freed by repointing it at unmanaged ports.
    """
    if _fms_bypass.get():
        return
    pairs = {(instance.front_port_id, instance.rear_port_id)}
    if instance.pk:
        from dcim.models import PortMapping

        old = PortMapping.objects.filter(pk=instance.pk).values_list("front_port_id", "rear_port_id").first()
        if old:
            pairs.add(old)
    for front_port_id, rear_port_id in pairs:
        if _is_fms_managed_mapping(front_port_id, rear_port_id):
            raise ValidationError("This PortMapping is FMS-managed and can only be modified through the FMS plugin.")


def _portmapping_pre_save(sender, instance, **kwargs):
    """Block external changes to FMS-managed PortMappings."""
    _block_external_portmapping_change(instance)


def _deletion_origin_model(origin):
    """The model a deletion cascade started at.

    ``origin`` is the model instance or queryset ``delete()`` was called on,
    passed along by Django with every cascaded deletion signal.
    """
    from django.db.models import QuerySet

    return origin.model if isinstance(origin, QuerySet) else type(origin)


def _deletion_originates_from(origin, model):
    """Return True when a deletion cascade started at an instance or queryset of ``model``."""
    return issubclass(_deletion_origin_model(origin), model)


def _portmapping_pre_delete(sender, instance, origin=None, **kwargs):
    """Block external deletion of FMS-managed PortMappings.

    Deleting the device itself is allowed: removing a closure legitimately
    cascades through its PortMappings (a PortMapping only ever references
    ports of its own device, so a Device-originated cascade cannot reach
    another device's mappings). Any other origin -- the mapping itself, or
    a port being deleted out from under it -- stays blocked.
    """
    from dcim.models import Device

    if _deletion_originates_from(origin, Device):
        return
    # The mapping cascades from either of its ports, and this receiver fires before the port's own:
    # refuse on the assignment first so the caller learns which circuits hold the port. A rear port
    # has no guard of its own; deleting one behind a route port is refused here.
    _refuse_if_assigned("front_port", instance.front_port_id, lambda: _mapping_delete_subject(instance, origin))
    _block_external_portmapping_change(instance)


def _mapping_delete_subject(mapping, origin):
    """Name what a refused mapping delete started from: its rear port, its front port or the mapping itself."""
    from dcim.models import PortMapping, RearPort

    origin_model = _deletion_origin_model(origin)
    if issubclass(origin_model, RearPort):
        return f"rear port {mapping.rear_port} on {mapping.rear_port.device}"
    front_port = f"front port {mapping.front_port} on {mapping.front_port.device}"
    return f"the port mapping of {front_port}" if issubclass(origin_model, PortMapping) else front_port


def mark_plans_stale(closure_ids):
    """Flag the splice plans of these closures for a fresh diff."""
    from .models import SplicePlan

    if closure_ids:
        SplicePlan.objects.filter(closure_id__in=closure_ids).mark_stale()


def _splice_plan_entry_pre_save(sender, instance, **kwargs):
    """Flag the plan an entry is moved away from; the one it lands on follows from the save."""
    from .models import SplicePlan

    if instance.pk:
        stored = sender.objects.filter(pk=instance.pk).exclude(plan_id=instance.plan_id)
        SplicePlan.objects.filter(pk__in=stored.values("plan_id")).mark_stale()


def _splice_plan_entry_changed(sender, instance, **kwargs):
    """Flag the entry's plan for a fresh diff, whichever way the entry was written."""
    from .models import SplicePlan

    SplicePlan.objects.filter(pk=instance.plan_id).mark_stale()


def _front_port_post_save(sender, instance, created, **kwargs):
    """Flag the closure's plans: a diff groups splices by the tray their ports sit on.

    A new port takes no part in a splice yet.
    """
    if not created:
        mark_plans_stale([instance.device_id])


def _cable_strand_ports(fc):
    """Discover a FiberCable's provisioned ports, without touching CableTerminations.

    Walks FiberCable -> FiberStrand -> FrontPort -> PortMapping (the rear
    ports hang off the mappings), avoiding dependency on CableTerminations
    which may be rebuilt during Cable.save(). Shared by the label-rerender
    path and the name planner (convert_port_names) so they cannot drift
    apart on which ports count as FMS-provisioned.

    Returns ``(strand_by_fp_id, pms)``: the strand backing each FrontPort id
    (with buffer_tube and ribbon preloaded), and the PortMapping list (with
    both ports and their devices preloaded).
    """
    from dcim.models import PortMapping

    strand_by_fp_id = {}
    for strand in fc.fiber_strands.select_related("buffer_tube", "ribbon"):
        for fp_id in (strand.front_port_a_id, strand.front_port_b_id):
            if fp_id is not None:
                strand_by_fp_id[fp_id] = strand

    if not strand_by_fp_id:
        return strand_by_fp_id, []

    pms = list(
        PortMapping.objects.filter(front_port_id__in=strand_by_fp_id).select_related(
            "front_port__device__device_type",
            "front_port__module__module_type__tray_profile",
            "rear_port__device",
        )
    )
    return strand_by_fp_id, pms


def _rear_port_strand_groups(strand_by_fp_id, pms):
    """Yield ``(rear_port, strands)`` once per rear port, in mapping order.

    The shared consumption of :func:`_cable_strand_ports` output for
    per-rear-port decisions -- naming (services.plan_port_names) and
    labeling (label re-render) must group the same way or drift.
    """
    strands_by_rp = {}
    order = []
    for pm in pms:
        if pm.rear_port_id not in strands_by_rp:
            strands_by_rp[pm.rear_port_id] = []
            order.append(pm.rear_port)
        strands_by_rp[pm.rear_port_id].append(strand_by_fp_id[pm.front_port_id])
    for rp in order:
        yield rp, strands_by_rp[rp.pk]


def _render_cable_port_labels(fc):
    """Propose fresh labels for every FMS-provisioned port of a FiberCable.

    Returns ``{port: label}`` covering the strand FrontPorts and, through
    their PortMappings, the RearPorts on both ends. A target whose template
    is opted out (``naming.render`` returns None) contributes nothing, so
    the stored labels stay untouched. Raises :class:`naming.NamingError` on
    a broken template -- callers decide how to degrade.
    """
    compiled = naming.compile_labels()
    if not any(compiled.values()):
        return {}

    strand_by_fp_id, pms = _cable_strand_ports(fc)
    if not pms:
        return {}

    fct = fc.fiber_cable_type
    cable = fc.cable
    end_by_device_id = {}

    def _end(device):
        # _determine_cable_end runs queries; a cable rarely spans more than
        # two devices, so memoize per device.
        if device.pk not in end_by_device_id:
            from .services import _determine_cable_end

            end_by_device_id[device.pk] = _determine_cable_end(cable, device)
        return end_by_device_id[device.pk]

    def _ctx(device, tube=None, strand=None, ribbon=None, tray_assignment=None):
        return naming.port_context(
            cable=cable,
            cable_type=fct,
            device=device,
            end=_end(device),
            color_scheme=fct.color_scheme,
            tube=tube,
            strand=strand,
            ribbon=ribbon,
            tray_assignment=tray_assignment,
        )

    # (closure_id, buffer_tube_id) -> TubeAssignment, feeding the front-only
    # tray tokens; one query for the whole cable
    from .models import TubeAssignment
    from .services import rear_group_context

    tube_ids = {s.buffer_tube_id for s in strand_by_fp_id.values() if s.buffer_tube_id}
    device_ids = {pm.front_port.device_id for pm in pms}
    assignment_by_key = {
        (ta.closure_id, ta.buffer_tube_id): ta
        for ta in TubeAssignment.objects.filter(buffer_tube_id__in=tube_ids, closure_id__in=device_ids).select_related(
            "tray"
        )
    }

    proposed = {}
    for pm in pms:
        strand = strand_by_fp_id[pm.front_port_id]
        fp = pm.front_port
        label = naming.render(
            naming.FRONT_PORT_LABEL,
            compiled,
            _ctx(
                fp.device,
                strand=strand,
                tray_assignment=assignment_by_key.get((fp.device_id, strand.buffer_tube_id)),
            ),
        )
        if label is not None:
            proposed[fp] = label

    for rp, rp_strands in _rear_port_strand_groups(strand_by_fp_id, pms):
        label = naming.render(naming.REAR_PORT_LABEL, compiled, rear_group_context(_ctx, rp_strands, device=rp.device))
        if label is not None:
            proposed[rp] = label
    return proposed


def _stage_label_changes(proposed):
    """Assign changed labels onto the ports; return ``[(port, old_label)]``."""
    staged = []
    for port, label in proposed.items():
        if port.label != label:
            staged.append((port, port.label))
            port.label = label
    return staged


def _write_label_changes(staged):
    """Persist staged label changes, and index the new labels.

    A bulk update fires no post_save, so the search cache would keep the
    labels the ports had before; it is refreshed here, one model at a time.
    """
    from netbox.search.backends import search_backend

    from .services import bulk_update_port_field

    for group in bulk_update_port_field([port for port, _old_label in staged], "label").values():
        search_backend.cache(group)


def _relabel_ports_for_cable(cable):
    """Re-render port labels after a cable save (e.g. a relabel).

    The label defaults embed the cable's display label, so a rename of the
    cable must flow into the labels of its provisioned ports. A broken
    template degrades to leaving every label alone.
    """
    from .models import FiberCable

    try:
        fc = FiberCable.objects.select_related("cable", "fiber_cable_type").get(cable=cable)
    except FiberCable.DoesNotExist:
        return

    try:
        staged = _stage_label_changes(_render_cable_port_labels(fc))
    except naming.NamingError as exc:
        logger.warning("Port label re-render skipped for cable %s: %s", cable.pk, exc)
        return
    if staged:
        _write_label_changes(staged)


def _enqueue_cable(cable, reason):
    """Queue a cable's devices; a splice jumper is a splice change on its one closure."""
    from .choices import PathAnalysisReasonChoices
    from .models import cable_device_ids
    from .path_queue import enqueue_devices
    from .services import is_intra_closure_jumper

    if is_intra_closure_jumper(cable):
        reason = PathAnalysisReasonChoices.SPLICE_CHANGED
    enqueue_devices(cable_device_ids(cable.pk), reason)


def _cable_post_save(sender, instance, **kwargs):
    """Re-render port labels and queue the cable's ends for analysis.

    Port NAMES are deliberately not touched: they are write-once pk-based
    identifiers, so nothing about a cable save can require a rename. Only
    the labels -- the mutable display layer -- follow the cable.
    """
    from .choices import PathAnalysisReasonChoices

    _relabel_ports_for_cable(instance)
    _enqueue_cable(instance, PathAnalysisReasonChoices.CABLE_CHANGED)


def _cable_pre_delete(sender, instance, **kwargs):
    """Queue the ends while the terminations still exist."""
    from .choices import PathAnalysisReasonChoices

    _enqueue_cable(instance, PathAnalysisReasonChoices.CABLE_DELETED)


def _cable_termination_changed(sender, instance, **kwargs):
    """Refresh the plan diffs of the device a termination lands on and queue it (circuit terminations carry none).

    The terminations, not the cable, decide which ports are spliced: a new
    cable is saved before any of them exist.
    """
    from .choices import PathAnalysisReasonChoices
    from .path_queue import enqueue_devices

    if instance._device_id:
        mark_plans_stale([instance._device_id])
    enqueue_devices([instance._device_id], PathAnalysisReasonChoices.CABLE_CHANGED)


def _portmapping_changed(sender, instance, **kwargs):
    """Queue the device whose front-to-rear mapping changed."""
    from .choices import PathAnalysisReasonChoices
    from .path_queue import enqueue_devices

    enqueue_devices([instance.device_id], PathAnalysisReasonChoices.PORT_MAPPING_CHANGED)


def _fibercable_post_save(sender, instance, **kwargs):
    """Re-render port labels and queue the cable's ends when a FiberCable is linked or changed."""
    from .choices import PathAnalysisReasonChoices
    from .models import cable_device_ids
    from .path_queue import enqueue_devices

    if instance.cable_id:
        _relabel_ports_for_cable(instance.cable)
        enqueue_devices(cable_device_ids(instance.cable_id), PathAnalysisReasonChoices.CABLE_CHANGED)


def _fibercable_post_delete(sender, instance, **kwargs):
    """Queue the ends of the cable that stays behind without its fiber record."""
    from .choices import PathAnalysisReasonChoices
    from .models import cable_device_ids
    from .path_queue import enqueue_devices

    enqueue_devices(cable_device_ids(instance.cable_id), PathAnalysisReasonChoices.CABLE_CHANGED)


def _fiberfault_changed(sender, instance, **kwargs):
    """Queue the ends of a faulted cable so defective flags and broken circuits follow the fault.

    Serves the fault's save and delete and its strand set. The strand set is
    reached from either side (``fault.strands`` or ``strand.faults``); a
    strand always belongs to its fault's cable, so ``instance`` names the same
    cable either way. A cascade from the cable may have removed the FiberCable
    by now, in which case there is nothing left to look up.
    """
    from .choices import PathAnalysisReasonChoices
    from .models import FiberCable, cable_device_ids
    from .path_queue import enqueue_devices

    if kwargs.get("action", "post_add") not in ("post_add", "post_remove", "post_clear"):
        return
    cable_id = FiberCable.objects.filter(pk=instance.fiber_cable_id).values_list("cable_id", flat=True).first()
    enqueue_devices(cable_device_ids(cable_id), PathAnalysisReasonChoices.FAULT_CHANGED)


def _fiberstrand_post_save(sender, instance, **kwargs):
    """Queue the devices a strand's front ports sit on."""
    from dcim.models import FrontPort

    from .choices import PathAnalysisReasonChoices
    from .path_queue import enqueue_devices

    port_ids = [pk for pk in (instance.front_port_a_id, instance.front_port_b_id) if pk is not None]
    devices = FrontPort.objects.filter(pk__in=port_ids).values_list("device_id", flat=True)
    enqueue_devices(devices, PathAnalysisReasonChoices.STRAND_CHANGED)


def _closure_cable_entry_post_save(sender, instance, **kwargs):
    """Queue the closure when a cable entry is added or changed."""
    from .choices import PathAnalysisReasonChoices
    from .path_queue import enqueue_devices

    enqueue_devices([instance.closure_id], PathAnalysisReasonChoices.CLOSURE_ENTRY_CHANGED)


def _closure_cable_entry_post_delete(sender, instance, **kwargs):
    """Clean up TubeAssignments and queue the closure when a ClosureCableEntry is deleted."""
    from .choices import PathAnalysisReasonChoices
    from .models import TubeAssignment
    from .path_queue import enqueue_devices

    TubeAssignment.objects.filter(
        closure_id=instance.closure_id,
        buffer_tube__fiber_cable_id=instance.fiber_cable_id,
    ).delete()
    enqueue_devices([instance.closure_id], PathAnalysisReasonChoices.CLOSURE_ENTRY_CHANGED)


def _tube_assignment_pre_save(sender, instance, **kwargs):
    """Release the previously synced ports when an assignment is re-pointed."""
    if not instance.pk:
        return
    old = sender.objects.filter(pk=instance.pk).values("closure_id", "tray_id", "buffer_tube_id").first()
    if old is None:
        return
    new = (instance.closure_id, instance.tray_id, instance.buffer_tube_id)
    if (old["closure_id"], old["tray_id"], old["buffer_tube_id"]) != new:
        from .services import clear_tube_assignment_ports

        clear_tube_assignment_ports(old["closure_id"], old["tray_id"], old["buffer_tube_id"])


def _relabel_for_tube_assignment(assignment):
    """Re-render the tube's cable labels when a template uses a tray token.

    Skipped entirely for tray-free templates (the defaults): an assignment
    change cannot alter such labels, and cable saves already cover every
    other trigger.
    """
    from django.core.exceptions import ObjectDoesNotExist

    try:
        fc = assignment.buffer_tube.fiber_cable
    except ObjectDoesNotExist:
        # Cascading delete: the tube is going away with its cable.
        return
    relabel_tray_labels([fc])


def relabel_tray_labels(fiber_cables):
    """Re-render the port labels of these fiber cables, once each, when a template uses a tray token."""
    if not naming.labels_use_tray():
        return
    for cable in {fc.cable for fc in fiber_cables if fc.cable_id}:
        _relabel_ports_for_cable(cable)


def _tube_assignment_post_save(sender, instance, **kwargs):
    """Place the tube's closure-side front ports on the assigned tray."""
    from .services import sync_tube_assignment_ports

    sync_tube_assignment_ports(instance)
    _relabel_for_tube_assignment(instance)


def _tube_assignment_post_delete(sender, instance, **kwargs):
    """Return the tube's front ports to device level."""
    from .services import clear_tube_assignment_ports

    clear_tube_assignment_ports(instance.closure_id, instance.tray_id, instance.buffer_tube_id)
    _relabel_for_tube_assignment(instance)


def _fiber_circuit_path_post_delete(sender, instance, origin=None, **kwargs):
    """Resync what the owning circuit derives from its assignments: the broken flag and the provider circuits.

    Unassigning is the only way out for an assignment whose path was lost, so
    the flag has to follow it here; the analysis never sees the circuit again
    once its last assignment is gone. Nothing is synced when the circuit is
    the one being deleted: saving a row on its way out would log and notify a
    change nobody can act on.
    """
    from .models import FiberCircuit
    from .path_analysis import sync_circuit_broken

    if _deletion_originates_from(origin, FiberCircuit):
        return
    circuit = FiberCircuit.objects.filter(pk=instance.circuit_id).first()
    if circuit is not None:
        sync_circuit_broken(circuit)
        circuit.sync_provider_circuits()


def _refuse_if_assigned(reference, pk, subject):
    """Raise ProtectedError when an active assignment runs over the referenced object.

    One indexed query; every active assignment counts regardless of user.
    ``subject`` names the object in the message; pass a callable when
    naming it costs queries, so only a refusal pays for them.
    """
    if _protection_bypass.get():
        return
    from .services import protecting_assignments

    protecting = protecting_assignments(reference, [pk])
    if protecting.exists():
        if callable(subject):
            subject = subject()
        raise ProtectedError(
            f"Cannot delete {subject}: it carries active fiber circuit assignment(s).",
            set(protecting.select_related("circuit")),
        )


def _protect_assigned(reference):
    """Build a pre_delete receiver refusing to delete plant that an active assignment runs over.

    ``reference`` names the lookups in services.ASSIGNMENT_REFERENCE_LOOKUPS.
    """

    def receiver(sender, instance, **kwargs):
        _refuse_if_assigned(reference, instance.pk, instance)

    return receiver


_protect_strand = _protect_assigned("fiber_strand")
_protect_cable = _protect_assigned("cable")
_protect_provider_circuit = _protect_assigned("provider_circuit")
_protect_front_port = _protect_assigned("front_port")


def connect_signals():
    """Connect cable and device signals. Called from AppConfig.ready()."""
    from dcim.models import Cable

    post_save.connect(_cable_post_save, sender=Cable, dispatch_uid="fms_cable_post_save")
    pre_delete.connect(_cable_pre_delete, sender=Cable, dispatch_uid="fms_cable_pre_delete")

    from .models import FiberCable

    post_save.connect(_fibercable_post_save, sender=FiberCable, dispatch_uid="fms_fibercable_post_save")
    post_delete.connect(_fibercable_post_delete, sender=FiberCable, dispatch_uid="fms_fibercable_post_delete")

    from dcim.models import CableTermination

    post_save.connect(
        _cable_termination_changed, sender=CableTermination, dispatch_uid="fms_cable_termination_post_save"
    )
    post_delete.connect(
        _cable_termination_changed, sender=CableTermination, dispatch_uid="fms_cable_termination_post_delete"
    )

    from dcim.models import PortMapping

    pre_save.connect(_portmapping_pre_save, sender=PortMapping, dispatch_uid="fms_portmapping_pre_save")
    pre_delete.connect(_portmapping_pre_delete, sender=PortMapping, dispatch_uid="fms_portmapping_pre_delete")
    post_save.connect(_portmapping_changed, sender=PortMapping, dispatch_uid="fms_portmapping_post_save")
    post_delete.connect(_portmapping_changed, sender=PortMapping, dispatch_uid="fms_portmapping_post_delete")

    from .models import ClosureCableEntry

    post_save.connect(
        _closure_cable_entry_post_save,
        sender=ClosureCableEntry,
        dispatch_uid="fms_closure_cable_entry_post_save",
    )
    post_delete.connect(
        _closure_cable_entry_post_delete,
        sender=ClosureCableEntry,
        dispatch_uid="fms_closure_cable_entry_post_delete",
    )

    from .models import TubeAssignment

    pre_save.connect(_tube_assignment_pre_save, sender=TubeAssignment, dispatch_uid="fms_tube_assignment_pre_save")
    post_save.connect(_tube_assignment_post_save, sender=TubeAssignment, dispatch_uid="fms_tube_assignment_post_save")
    post_delete.connect(
        _tube_assignment_post_delete, sender=TubeAssignment, dispatch_uid="fms_tube_assignment_post_delete"
    )

    from circuits.models import Circuit
    from dcim.models import FrontPort

    from .models import FiberStrand

    pre_delete.connect(_protect_strand, sender=FiberStrand, dispatch_uid="fms_protect_strand")
    post_save.connect(_fiberstrand_post_save, sender=FiberStrand, dispatch_uid="fms_fiberstrand_post_save")
    pre_delete.connect(_protect_cable, sender=Cable, dispatch_uid="fms_protect_cable")
    pre_delete.connect(_protect_provider_circuit, sender=Circuit, dispatch_uid="fms_protect_provider_circuit")
    pre_delete.connect(_protect_front_port, sender=FrontPort, dispatch_uid="fms_protect_front_port")

    post_save.connect(_front_port_post_save, sender=FrontPort, dispatch_uid="fms_front_port_post_save")

    from .models import SplicePlanEntry

    pre_save.connect(_splice_plan_entry_pre_save, sender=SplicePlanEntry, dispatch_uid="fms_splice_plan_entry_pre_save")
    post_save.connect(
        _splice_plan_entry_changed, sender=SplicePlanEntry, dispatch_uid="fms_splice_plan_entry_post_save"
    )
    post_delete.connect(
        _splice_plan_entry_changed, sender=SplicePlanEntry, dispatch_uid="fms_splice_plan_entry_post_delete"
    )

    from .models import FiberCircuitPath

    post_delete.connect(
        _fiber_circuit_path_post_delete,
        sender=FiberCircuitPath,
        dispatch_uid="fms_fiber_circuit_path_post_delete",
    )

    from .models import FiberFault

    post_save.connect(_fiberfault_changed, sender=FiberFault, dispatch_uid="fms_fiberfault_post_save")
    post_delete.connect(_fiberfault_changed, sender=FiberFault, dispatch_uid="fms_fiberfault_post_delete")
    m2m_changed.connect(
        _fiberfault_changed, sender=FiberFault.strands.through, dispatch_uid="fms_fiberfault_strands_changed"
    )
