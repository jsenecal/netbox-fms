from collections import OrderedDict

from dcim.models import CableTermination, Device, FrontPort, Module
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models
from django.db.models import Count, ProtectedError
from netbox.api.authentication import TokenPermissions
from netbox.api.viewsets import NetBoxModelViewSet
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as RestValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ReadOnlyModelViewSet

from ..assignment import (
    acknowledge_route_for,
    assign_paths_for,
    circuit_to_change,
    require_assign_permission,
    visible_paths,
)
from ..branching_compat import ReadsMainMixin, atomic, on_main
from ..choices import PathCompletenessChoices, SplicePlanStatusChoices
from ..fault_location import confirm_estimate, fault_to_change, reestimate
from ..filters import (
    BufferTubeFilterSet,
    BufferTubeTemplateFilterSet,
    CableElementFilterSet,
    CableElementTemplateFilterSet,
    ClosureCableEntryFilterSet,
    FiberAttenuationSpecFilterSet,
    FiberCableFilterSet,
    FiberCableTypeFilterSet,
    FiberCircuitFilterSet,
    FiberCircuitPathFilterSet,
    FiberFaultFilterSet,
    FiberStrandFilterSet,
    FiberStrandPathFilterSet,
    PathAnalysisQueueFilterSet,
    PathAnomalyFilterSet,
    RibbonFilterSet,
    RibbonTemplateFilterSet,
    SlackLoopFilterSet,
    SplicePlanEntryFilterSet,
    SplicePlanFilterSet,
    SpliceProjectFilterSet,
    TrayProfileFilterSet,
    TubeAssignmentFilterSet,
)
from ..models import (
    BufferTube,
    BufferTubeTemplate,
    CableElement,
    CableElementTemplate,
    ClosureCableEntry,
    FiberAttenuationSpec,
    FiberCable,
    FiberCableType,
    FiberCircuit,
    FiberCircuitPath,
    FiberFault,
    FiberStrand,
    FiberStrandPath,
    PathAnalysisQueue,
    PathAnomaly,
    Ribbon,
    RibbonTemplate,
    SlackLoop,
    SplicePlan,
    SplicePlanEntry,
    SpliceProject,
    TrayProfile,
    TubeAssignment,
)
from ..services import (
    ASSIGNMENT_REFERENCE_FIELDS,
    PlanNotApplicable,
    apply_diff,
    device_cable_ids,
    front_port_splice_pairs,
    get_or_recompute_diff,
    import_live_state,
    protecting_circuit_groups,
    protecting_circuits_by_front_port,
)
from ..trace_hops import build_hops, flat_entries
from .serializers import (
    AssignPathsSerializer,
    BufferTubeSerializer,
    BufferTubeTemplateSerializer,
    CableElementSerializer,
    CableElementTemplateSerializer,
    ClosureCableEntrySerializer,
    FiberAttenuationSpecSerializer,
    FiberCableSerializer,
    FiberCableTypeSerializer,
    FiberCircuitPathSerializer,
    FiberCircuitSerializer,
    FiberFaultSerializer,
    FiberStrandPathSerializer,
    FiberStrandSerializer,
    PathAnalysisQueueSerializer,
    PathAnomalySerializer,
    RibbonSerializer,
    RibbonTemplateSerializer,
    SlackLoopSerializer,
    SplicePlanEntrySerializer,
    SplicePlanSerializer,
    SpliceProjectSerializer,
    TrayProfileSerializer,
    TubeAssignmentSerializer,
)


class FiberCableTypeViewSet(NetBoxModelViewSet):
    """Manage fiber cable type blueprints."""

    queryset = FiberCableType.objects.prefetch_related("manufacturer", "tags").annotate(
        instance_count=Count("instances")
    )
    serializer_class = FiberCableTypeSerializer
    filterset_class = FiberCableTypeFilterSet


class FiberAttenuationSpecViewSet(NetBoxModelViewSet):
    """Manage per-wavelength attenuation specs."""

    queryset = FiberAttenuationSpec.objects.prefetch_related("fiber_cable_type", "tags")
    serializer_class = FiberAttenuationSpecSerializer
    filterset_class = FiberAttenuationSpecFilterSet


class BufferTubeTemplateViewSet(NetBoxModelViewSet):
    """Manage buffer tube templates for fiber cable types."""

    queryset = BufferTubeTemplate.objects.prefetch_related("fiber_cable_type", "tags")
    serializer_class = BufferTubeTemplateSerializer
    filterset_class = BufferTubeTemplateFilterSet


class CableElementTemplateViewSet(NetBoxModelViewSet):
    """Manage cable element templates (e.g., strength members, jackets)."""

    queryset = CableElementTemplate.objects.prefetch_related("fiber_cable_type", "tags")
    serializer_class = CableElementTemplateSerializer
    filterset_class = CableElementTemplateFilterSet


class RibbonTemplateViewSet(NetBoxModelViewSet):
    """Manage ribbon templates for fiber cable types."""

    queryset = RibbonTemplate.objects.prefetch_related("fiber_cable_type", "buffer_tube_template", "tags")
    serializer_class = RibbonTemplateSerializer
    filterset_class = RibbonTemplateFilterSet


class FiberCableViewSet(NetBoxModelViewSet):
    """Manage fiber cable instances linked to dcim cables."""

    queryset = FiberCable.objects.prefetch_related("cable", "fiber_cable_type", "tags")
    serializer_class = FiberCableSerializer
    filterset_class = FiberCableFilterSet


class BufferTubeViewSet(NetBoxModelViewSet):
    """Manage buffer tube instances within fiber cables."""

    queryset = BufferTube.objects.prefetch_related("fiber_cable", "tags")
    serializer_class = BufferTubeSerializer
    filterset_class = BufferTubeFilterSet


class RibbonViewSet(NetBoxModelViewSet):
    """Manage ribbon instances within fiber cables."""

    queryset = Ribbon.objects.prefetch_related("fiber_cable", "buffer_tube", "tags")
    serializer_class = RibbonSerializer
    filterset_class = RibbonFilterSet


class FiberStrandViewSet(NetBoxModelViewSet):
    """Manage individual fiber strand instances."""

    queryset = FiberStrand.objects.prefetch_related("fiber_cable", "buffer_tube", "ribbon", "tags")
    serializer_class = FiberStrandSerializer
    filterset_class = FiberStrandFilterSet


class CableElementViewSet(NetBoxModelViewSet):
    """Manage non-fiber cable elements (e.g., strength members)."""

    queryset = CableElement.objects.prefetch_related("fiber_cable", "tags")
    serializer_class = CableElementSerializer
    filterset_class = CableElementFilterSet


class SlackLoopViewSet(NetBoxModelViewSet):
    """Manage slack loop records for fiber cables."""

    queryset = SlackLoop.objects.prefetch_related("fiber_cable", "site", "location", "tags")
    serializer_class = SlackLoopSerializer
    filterset_class = SlackLoopFilterSet


class CircuitActionPermissions(TokenPermissions):
    """Detail actions edit the object: POST needs the change permission, not add."""

    perms_map = {**TokenPermissions.perms_map, "POST": TokenPermissions.perms_map["PUT"]}


class FiberFaultViewSet(NetBoxModelViewSet):
    """Manage fault records for fiber cables and strands."""

    queryset = FiberFault.objects.prefetch_related("fiber_cable", "strands", "tags")
    serializer_class = FiberFaultSerializer
    filterset_class = FiberFaultFilterSet

    def _location_action(self, request, pk, change):
        fault = fault_to_change(request.user, pk)
        if not change(fault):
            return Response(
                {"detail": "The fault's location status does not allow this."}, status=status.HTTP_409_CONFLICT
            )
        return Response(FiberFaultSerializer(fault, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="confirm-location", permission_classes=[CircuitActionPermissions])
    def confirm_location(self, request, pk=None):
        """Confirm the estimated location; 409 when there is no estimate."""
        return self._location_action(request, pk, confirm_estimate)

    @action(detail=True, methods=["post"], url_path="re-estimate", permission_classes=[CircuitActionPermissions])
    def re_estimate(self, request, pk=None):
        """Estimate the location again from the evidence and the current route; 409 while confirmed."""
        return self._location_action(request, pk, reestimate)


class SplicePlanEntryViewSet(NetBoxModelViewSet):
    """Manage individual splice plan entries mapping fiber-to-fiber connections."""

    queryset = SplicePlanEntry.objects.prefetch_related("plan", "tray", "fiber_a", "fiber_b", "tags")
    serializer_class = SplicePlanEntrySerializer
    filterset_class = SplicePlanEntryFilterSet


class SpliceProjectViewSet(NetBoxModelViewSet):
    """Manage splice projects that group splice plans."""

    queryset = SpliceProject.objects.prefetch_related("tags").annotate(plan_count=Count("plans"))
    serializer_class = SpliceProjectSerializer
    filterset_class = SpliceProjectFilterSet


class ClosureCableEntryViewSet(NetBoxModelViewSet):
    """Manage cable entry records for closures."""

    queryset = ClosureCableEntry.objects.prefetch_related("closure", "fiber_cable", "tags")
    serializer_class = ClosureCableEntrySerializer
    filterset_class = ClosureCableEntryFilterSet


class TrayProfileViewSet(NetBoxModelViewSet):
    """Manage tray profiles for splice closure module types."""

    queryset = TrayProfile.objects.select_related("module_type")
    serializer_class = TrayProfileSerializer
    filterset_class = TrayProfileFilterSet


class TubeAssignmentViewSet(NetBoxModelViewSet):
    """Manage tube-to-tray assignments within closures."""

    queryset = TubeAssignment.objects.select_related("closure", "tray", "buffer_tube")
    serializer_class = TubeAssignmentSerializer
    filterset_class = TubeAssignmentFilterSet


class SplicePlanViewSet(NetBoxModelViewSet):
    """Manage splice plans and their associated actions (import, apply, diff)."""

    queryset = SplicePlan.objects.prefetch_related("closure", "project", "tags").annotate(entry_count=Count("entries"))
    serializer_class = SplicePlanSerializer
    filterset_class = SplicePlanFilterSet

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.status in (SplicePlanStatusChoices.PENDING_APPROVAL, SplicePlanStatusChoices.APPROVED):
            if not request.user.has_perm("netbox_fms.approve_spliceplan"):
                return Response(
                    {"error": "Deleting non-draft/non-archived plans requires approve_spliceplan permission."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="import-from-device")
    def import_from_device(self, request, pk=None):
        """Import live splice state from the closure device into the plan."""
        plan = self.get_object()
        if not request.user.has_perm("netbox_fms.change_spliceplan"):
            return Response(
                {"detail": "You do not have permission to perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            return Response(import_live_state(plan))
        except (ValueError, ValidationError) as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"], url_path="apply")
    def apply_plan(self, request, pk=None):
        """Apply the splice plan diff to create/remove live cable terminations."""
        plan = self.get_object()
        if not request.user.has_perm("netbox_fms.change_spliceplan"):
            return Response(
                {"detail": "You do not have permission to perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not request.user.has_perm("netbox_fms.approve_spliceplan"):
            return Response(
                {"detail": "Applying a splice plan requires the approve_spliceplan permission."},
                status=status.HTTP_403_FORBIDDEN,
            )
        # Check for protected splices being modified
        protected = _get_protected_plan_ports(plan)
        if protected:
            names = ", ".join(sorted(set(protected.values())))
            return Response(
                {"error": f"Cannot apply: splices are protected by circuit(s): {names}"},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            result = apply_diff(plan)
            return Response(result)
        except PlanNotApplicable as e:
            return Response({"error": " ".join(e.messages)}, status=status.HTTP_409_CONFLICT)
        except ProtectedError as e:
            # A delete guard refused what the checks above let through; the apply rolled back.
            return Response({"error": e.args[0]}, status=status.HTTP_409_CONFLICT)
        except (ValueError, ValidationError) as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["get"], url_path="diff")
    def get_diff(self, request, pk=None):
        """Return the computed diff between the plan and live splice state."""
        plan = self.get_object()
        if not request.user.has_perm("netbox_fms.view_spliceplan"):
            return Response(
                {"detail": "You do not have permission to perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        diff = get_or_recompute_diff(plan)
        return Response(diff)

    @action(detail=True, methods=["post"], url_path="bulk-update")
    def bulk_update_entries(self, request, pk=None):
        """Add and remove splice plan entries in a single atomic operation."""
        plan = self.get_object()
        if not request.user.has_perm("netbox_fms.change_spliceplan"):
            return Response(
                {"detail": "You do not have permission to perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not plan.is_editable:
            return Response(
                {"error": f"Plan is '{plan.get_status_display()}' — only draft plans can be edited."},
                status=status.HTTP_403_FORBIDDEN,
            )
        # Optimistic locking: check plan version hasn't changed since editor loaded
        client_version = request.data.get("plan_version")
        if client_version and plan.last_updated:
            if plan.last_updated.isoformat() != client_version:
                return Response(
                    {"error": "This plan was modified by another user. Please reload the editor and try again."},
                    status=status.HTTP_409_CONFLICT,
                )

        # Require changelog message
        changelog_msg = request.META.get("HTTP_X_CHANGELOG_MESSAGE", "").strip()
        if not changelog_msg:
            return Response(
                {"error": "A changelog message is required. Describe what you changed and why."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        adds = request.data.get("add", [])
        removes = request.data.get("remove", [])

        # Validate payload structure
        for label, items in [("add", adds), ("remove", removes)]:
            if not isinstance(items, list):
                return Response(
                    {"error": f"'{label}' must be a list"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            for i, item in enumerate(items):
                if not isinstance(item, dict) or "fiber_a" not in item or "fiber_b" not in item:
                    return Response(
                        {"error": f"'{label}[{i}]' must have 'fiber_a' and 'fiber_b' keys"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        # Check protection on both removes AND adds (re-splicing a protected fiber)
        all_port_ids = set()
        for item in removes:
            all_port_ids.add(item["fiber_a"])
            all_port_ids.add(item["fiber_b"])
        for item in adds:
            all_port_ids.add(item["fiber_a"])
            all_port_ids.add(item["fiber_b"])

        if all_port_ids:
            protected_names = {c.name for c in protecting_circuits_by_front_port(all_port_ids).values()}
            if protected_names:
                names = ", ".join(sorted(protected_names))
                return Response(
                    {"error": f"Cannot modify protected splices (circuit(s): {names})"},
                    status=status.HTTP_409_CONFLICT,
                )

        # Validate FrontPorts exist before starting the transaction
        if all_port_ids:
            existing_ids = set(FrontPort.objects.filter(pk__in=all_port_ids).values_list("pk", flat=True))
            missing = all_port_ids - existing_ids
            if missing:
                return Response(
                    {"error": f"FrontPort(s) not found: {sorted(missing)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Fiber exclusivity check: ensure no fibers are claimed by other plans
        active_statuses = [
            SplicePlanStatusChoices.DRAFT,
            SplicePlanStatusChoices.PENDING_APPROVAL,
            SplicePlanStatusChoices.APPROVED,
        ]
        other_plan_ids = list(
            SplicePlan.objects.filter(
                closure_id=plan.closure_id,
                status__in=active_statuses,
            )
            .exclude(pk=plan.pk)
            .values_list("pk", flat=True)
        )

        if other_plan_ids and adds:
            add_port_ids = set()
            for item in adds:
                add_port_ids.add(item["fiber_a"])
                add_port_ids.add(item["fiber_b"])

            claimed = (
                SplicePlanEntry.objects.filter(
                    plan_id__in=other_plan_ids,
                )
                .filter(models.Q(fiber_a_id__in=add_port_ids) | models.Q(fiber_b_id__in=add_port_ids))
                .select_related("plan")
                .first()
            )

            if claimed:
                return Response(
                    {"error": f"Fiber exclusivity conflict: a fiber is already claimed by plan '{claimed.plan.name}'."},
                    status=status.HTTP_409_CONFLICT,
                )

        try:
            with atomic():
                # Process removes
                for item in removes:
                    fa_id, fb_id = item["fiber_a"], item["fiber_b"]
                    SplicePlanEntry.objects.filter(
                        plan=plan,
                    ).filter(
                        models.Q(fiber_a_id=fa_id, fiber_b_id=fb_id) | models.Q(fiber_a_id=fb_id, fiber_b_id=fa_id)
                    ).delete()

                # Process adds — remove any conflicting entries first (re-splice case)
                for item in adds:
                    fa_id, fb_id = item["fiber_a"], item["fiber_b"]
                    # Clear any existing entries that use either fiber to avoid unique constraint violations
                    SplicePlanEntry.objects.filter(plan=plan).filter(
                        models.Q(fiber_a_id=fa_id)
                        | models.Q(fiber_b_id=fa_id)
                        | models.Q(fiber_a_id=fb_id)
                        | models.Q(fiber_b_id=fb_id)
                    ).delete()
                    fa = FrontPort.objects.get(pk=fa_id)
                    tray = fa.module
                    if tray is None:
                        return Response(
                            {"error": f"FrontPort {fa_id} has no module (tray). Assign it to a tray first."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    SplicePlanEntry.objects.create(
                        plan=plan,
                        tray=tray,
                        fiber_a_id=fa_id,
                        fiber_b_id=fb_id,
                        is_express=bool(item.get("is_express", False)),
                        change_note=changelog_msg,
                    )

                plan.diff_stale = True
                plan._changelog_message = changelog_msg
                plan.save()  # full save to bump last_updated for optimistic locking

        except IntegrityError as e:
            return Response(
                {"error": f"Database constraint violation: {e}"},
                status=status.HTTP_409_CONFLICT,
            )
        except (FrontPort.DoesNotExist, ValueError) as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        plan.refresh_from_db()
        entries = SplicePlanEntry.objects.filter(plan=plan)
        return Response(
            {
                "entries": [
                    {
                        "id": e.pk,
                        "fiber_a": e.fiber_a_id,
                        "fiber_b": e.fiber_b_id,
                        "tray": e.tray_id,
                        "is_express": e.is_express,
                    }
                    for e in entries
                ],
                "plan_version": plan.last_updated.isoformat() if plan.last_updated else None,
            }
        )

    @action(detail=False, methods=["post"], url_path="quick-add")
    def quick_add(self, request):
        """Create a new splice plan without requiring a full form submission."""
        if not request.user.has_perm("netbox_fms.add_spliceplan"):
            return Response(
                {"detail": "You do not have permission to perform this action."},
                status=status.HTTP_403_FORBIDDEN,
            )
        data = request.data
        if hasattr(data, "dict"):
            # The splice editor modal submits its quick-add form as form data.
            # Nested serializers treat an HTML payload as a set of prefixed
            # keys and ignore a scalar "closure=<pk>", so flatten the payload
            # into a plain mapping the serializer reads the same way as JSON.
            data = data.dict()
        serializer = SplicePlanSerializer(data=data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------
# Fiber Circuit API views
# ---------------------------------------------------------------------------


class FiberCircuitViewSet(NetBoxModelViewSet):
    """Manage fiber circuits and their paths."""

    queryset = FiberCircuit.objects.prefetch_related("paths", "provider_circuits", "tags")
    serializer_class = FiberCircuitSerializer
    filterset_class = FiberCircuitFilterSet

    @action(detail=True, methods=["post"], permission_classes=[CircuitActionPermissions])
    def assign(self, request, pk=None):
        """Assign analyzed fiber paths to this circuit, in the given order."""
        circuit = circuit_to_change(request.user, pk)
        body = AssignPathsSerializer(data=request.data)
        require_assign_permission(request.user)
        try:
            body.is_valid(raise_exception=True)
            paths = visible_paths(request.user, body.validated_data["strand_paths"])
            assignments = assign_paths_for(
                request.user, circuit, paths, allow_incomplete=body.validated_data["allow_incomplete"]
            )
        except ValidationError as exc:
            return Response({"strand_paths": exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        data = FiberCircuitPathSerializer(assignments, many=True, context={"request": request}).data
        return Response(data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="acknowledge-route", permission_classes=[CircuitActionPermissions])
    def acknowledge_route(self, request, pk=None):
        """Accept the current hops of this circuit's broken assignments."""
        circuit = circuit_to_change(request.user, pk)
        acknowledged = acknowledge_route_for(request.user, circuit)
        circuit.refresh_from_db()
        return Response({"acknowledged": acknowledged, "is_broken": circuit.is_broken})


class FiberCircuitPathViewSet(NetBoxModelViewSet):
    """Assignments of analyzed fiber paths to circuits.

    Assignments are created only through the circuit's ``assign`` action,
    so this endpoint allows no POST; deleting one unassigns the path.
    """

    queryset = FiberCircuitPath.objects.select_related("circuit", "strand_path").prefetch_related(
        "strand_path__hops", "tags"
    )
    serializer_class = FiberCircuitPathSerializer
    filterset_class = FiberCircuitPathFilterSet
    http_method_names = ["get", "patch", "put", "delete", "head", "options"]

    @action(detail=True, methods=["get"], url_path="trace")
    def trace(self, request, pk=None):
        """Return the hop-by-hop trace of the assigned path in main, read from end A."""
        assignment = self.get_object()
        with on_main():
            # Not assignment.strand_path: read through a branch's assignment, it would follow its hops in the branch.
            strand_path = FiberStrandPath.objects.get(pk=assignment.strand_path_id)
            hops = build_hops(flat_entries(strand_path))
        calculated = assignment.get_calculated_loss_db()
        return Response(
            {
                "circuit_id": assignment.circuit_id,
                "circuit_name": assignment.circuit.name,
                "circuit_url": assignment.circuit.get_absolute_url(),
                "path_position": assignment.position,
                # The trace-view bundle keys its "Complete" marker on this flag.
                "is_complete": strand_path.completeness == PathCompletenessChoices.TERMINATED_TERMINATED,
                "completeness": strand_path.completeness,
                "is_broken": assignment.is_broken,
                "total_calculated_loss_db": str(calculated) if calculated is not None else None,
                "total_actual_loss_db": str(assignment.actual_loss_db) if assignment.actual_loss_db else None,
                "wavelength_nm": assignment.wavelength_nm,
                "hops": hops,
            }
        )


class ProtectingQueryPermissions(TokenPermissions):
    """Permissions for the protecting endpoint, where POST is a read.

    POST carries a query body, not a write, so it requires the same view
    permission as GET (never add) and stays usable with read-only API
    tokens, which TokenPermissions would otherwise reject on an unsafe
    method.
    """

    perms_map = {**TokenPermissions.perms_map, "POST": TokenPermissions.perms_map["GET"]}

    def _verify_write_permission(self, request):
        return True


class RestrictedReadOnlyViewSet(ReadOnlyModelViewSet):
    """Read-only access to an internal model, restricted to what the user may view."""

    def get_queryset(self):
        return super().get_queryset().restrict(self.request.user, "view")


class FiberStrandPathViewSet(ReadsMainMixin, RestrictedReadOnlyViewSet):
    """Analyzed fiber paths, derived by the path analysis."""

    queryset = FiberStrandPath.objects.select_related("end_a_port", "end_b_port").prefetch_related("hops")
    serializer_class = FiberStrandPathSerializer
    filterset_class = FiberStrandPathFilterSet


class PathAnomalyViewSet(ReadsMainMixin, RestrictedReadOnlyViewSet):
    """Plant shapes the analysis refused to trace."""

    queryset = PathAnomaly.objects.select_related("strand", "front_port")
    serializer_class = PathAnomalySerializer
    filterset_class = PathAnomalyFilterSet


class PathAnalysisQueueViewSet(ReadsMainMixin, RestrictedReadOnlyViewSet):
    """Devices waiting for path analysis."""

    queryset = PathAnalysisQueue.objects.select_related("device")
    serializer_class = PathAnalysisQueueSerializer
    filterset_class = PathAnalysisQueueFilterSet


class FiberCircuitProtectingAPIView(APIView):
    """Return circuits protecting the given objects.

    GET answers small ad-hoc lookups with a flat circuit list; POST is the
    bulk maintenance-impact interface, returning the deduplicated circuits
    together with a per-input-reference breakdown. Inside a branch both go
    by the assignments of that branch, as the protection itself does.
    """

    queryset = FiberCircuit.objects.all()
    permission_classes = [ProtectingQueryPermissions]

    def get(self, request):
        """Return a flat list of circuits protecting the referenced objects."""
        references = self._parse_query_params(request.query_params)
        circuit_ids, _ = protecting_circuit_groups(references, request.user)
        return Response(self._serialize_circuits(request, circuit_ids))

    def post(self, request):
        """Return deduplicated circuits grouped by each input reference."""
        references = self._parse_body(request.data)
        circuit_ids, groups = protecting_circuit_groups(references, request.user)
        by_reference = {
            param: {str(ref_id): sorted(matched) for ref_id, matched in ref_groups.items()}
            for param, ref_groups in groups.items()
        }
        return Response({"results": self._serialize_circuits(request, circuit_ids), "by_reference": by_reference})

    def _serialize_circuits(self, request, circuit_ids):
        circuits = FiberCircuit.objects.restrict(request.user, "view").filter(pk__in=circuit_ids)
        return FiberCircuitSerializer(circuits, many=True, context={"request": request}).data

    def _parse_query_params(self, query_params):
        """Return {param: [ids]} from repeated and/or comma-separated GET params."""
        references = {}
        for param in ASSIGNMENT_REFERENCE_FIELDS:
            values = [v for value in query_params.getlist(param) for v in value.split(",") if v.strip()]
            if values:
                references[param] = self._coerce_ids(param, values)
        return references

    def _parse_body(self, data):
        """Return {param: [ids]} from a POST body of reference ID lists."""
        if not isinstance(data, dict):
            raise RestValidationError("Expected a JSON object mapping reference types to ID lists.")
        unknown = set(data) - set(ASSIGNMENT_REFERENCE_FIELDS)
        if unknown:
            raise RestValidationError(
                f"Unknown reference type(s): {', '.join(sorted(unknown))}. "
                f"Supported: {', '.join(ASSIGNMENT_REFERENCE_FIELDS)}."
            )
        references = {}
        for param, values in data.items():
            if not isinstance(values, list):
                raise RestValidationError(f"Value for {param} must be a list of IDs.")
            references[param] = self._coerce_ids(param, values)
        return references

    @staticmethod
    def _coerce_ids(param, values):
        try:
            return [int(v) for v in values]
        except (TypeError, ValueError):
            raise RestValidationError(f"Invalid {param} ID: expected integers.") from None


# ---------------------------------------------------------------------------
# Fiber claims API view
# ---------------------------------------------------------------------------


class FiberClaimsAPIView(APIView):
    """Return fibers claimed by non-archived plans on the same closure, optionally excluding one plan."""

    permission_classes = [IsAuthenticated]

    def get(self, request, device_id):
        """Return fiber claims for all non-archived plans on the given closure device."""
        qs = (
            SplicePlanEntry.objects.restrict(request.user, "view")
            .filter(plan__closure_id=device_id)
            .exclude(plan__status=SplicePlanStatusChoices.ARCHIVED)
            .select_related("plan__project")
        )

        exclude_plan = request.query_params.get("exclude_plan")
        if exclude_plan:
            qs = qs.exclude(plan_id=exclude_plan)

        result = []
        for entry in qs:
            result.append(
                {
                    "fiber_a": entry.fiber_a_id,
                    "fiber_b": entry.fiber_b_id,
                    "plan_id": entry.plan_id,
                    "plan_name": entry.plan.name,
                    "project_name": entry.plan.project.name if entry.plan.project else None,
                    "status": entry.plan.status,
                }
            )
        return Response(result)


# ---------------------------------------------------------------------------
# Splice toolkit API views
# ---------------------------------------------------------------------------


def _get_protected_plan_ports(plan):
    """Return dict of {front_port_id: circuit_name} for ports in the plan that are protected."""
    fp_ids = set()
    for entry in plan.entries.all():
        fp_ids.add(entry.fiber_a_id)
        fp_ids.add(entry.fiber_b_id)
    if not fp_ids:
        return {}
    return {fp_id: circuit.name for fp_id, circuit in protecting_circuits_by_front_port(fp_ids).items()}


class ClosureStrandsAPIView(APIView):
    """Return strands grouped by cable/tube for a closure device."""

    permission_classes = [IsAuthenticated]

    def get(self, request, device_id):
        """Return strands grouped by cable and tube for the given closure device."""
        # Every queryset whose rows reach the response is restricted to the
        # requesting user's object permissions; ID-only structural lookups
        # (front ports, cable terminations) stay unrestricted since they
        # only ever key into restricted data.
        user = request.user

        # Build tube assignment lookup: buffer_tube_id -> {tray_id, tray_name}
        tube_assignment_lookup = {}
        for ta in TubeAssignment.objects.restrict(user, "view").filter(closure_id=device_id).select_related("tray"):
            tube_assignment_lookup[ta.buffer_tube_id] = {
                "tray_id": ta.tray_id,
                "tray_name": str(ta.tray),
                "tray_url": ta.get_absolute_url(),
            }

        # Find all FiberCables whose dcim.Cable terminates at this device
        # Get all cables connected to this device
        cable_ids = device_cable_ids(device_id)

        fiber_cables = (
            FiberCable.objects.restrict(user, "view")
            .filter(cable_id__in=cable_ids)
            .select_related("cable", "fiber_cable_type")
        )

        # Build far-end device lookup: cable_id -> (device_name, device_url)
        far_end_lookup = {}
        all_terms = CableTermination.objects.filter(cable_id__in=cable_ids).select_related("cable")
        for term in all_terms:
            if term._device_id and term._device_id != device_id:
                try:
                    far_dev = Device.objects.restrict(user, "view").get(pk=term._device_id)
                    far_end_lookup[term.cable_id] = {
                        "id": far_dev.pk,
                        "name": str(far_dev),
                        "url": far_dev.get_absolute_url(),
                    }
                except Device.DoesNotExist:
                    pass

        # --- A) Build LIVE splice lookup (front_port_id → front_port_id) ---
        # Keyed on ALL of the closure's front ports, not only tray-mounted
        # ones: a strand's closure-side port sits at device level while its
        # buffer tube is unassigned (and returns there when an assignment is
        # deleted), and splices on such ports must still render.
        device_front_port_ids = set(
            FrontPort.objects.filter(
                device_id=device_id,
            ).values_list("pk", flat=True)
        )
        live_lookup = {}  # front_port_id -> front_port_id
        for a_id, b_id in front_port_splice_pairs(device_front_port_ids):
            live_lookup[a_id] = b_id
            live_lookup[b_id] = a_id

        # --- B) Build PLAN splice lookup (optional, when plan_id param provided) ---
        # Only include entries where both ports are on this device.
        plan_lookup = {}
        plan_id = request.query_params.get("plan_id")
        if plan_id:
            plan_entries = (
                SplicePlanEntry.objects.restrict(user, "view")
                .filter(plan_id=plan_id)
                .values_list("id", "fiber_a_id", "fiber_b_id", "is_express")
            )
            for entry_id, fa_id, fb_id, is_express in plan_entries:
                if fa_id in device_front_port_ids and fb_id in device_front_port_ids:
                    plan_lookup[fa_id] = (entry_id, fb_id, is_express)
                    plan_lookup[fb_id] = (entry_id, fa_id, is_express)

        # Materialize each cable's viewable strands once; the lookups below and
        # the cable groups all consume this same restricted set.
        strands_by_cable = {
            fc.pk: list(
                fc.fiber_strands.restrict(user, "view").select_related("buffer_tube", "ribbon").order_by("position")
            )
            for fc in fiber_cables
        }

        # --- C) Build front_port_id → strand_id reverse mapping ---
        fp_to_strand = {}
        for strands in strands_by_cable.values():
            for s in strands:
                if s.front_port_a_id:
                    fp_to_strand[s.front_port_a_id] = s.pk
                if s.front_port_b_id:
                    fp_to_strand[s.front_port_b_id] = s.pk
        all_tray_fp_ids = set(fp_to_strand)

        # --- D) Build protection lookup: front_port_id → circuit name ---
        # A front port is protected when an active assignment's path touches it.
        protection_lookup = {}  # front_port_id -> (circuit_name, circuit_url)
        for fp_id, circuit in protecting_circuits_by_front_port(all_tray_fp_ids, user=user).items():
            protection_lookup[fp_id] = (circuit.name, circuit.get_absolute_url())

        cable_groups = []
        for fc in fiber_cables:
            strands = strands_by_cable[fc.pk]

            # Group strands by tube
            tubes_dict = OrderedDict()
            loose = []
            for s in strands:
                # Use the front_port that belongs to this closure
                if s.front_port_a_id and s.front_port_a_id in device_front_port_ids:
                    local_fp_id = s.front_port_a_id
                elif s.front_port_b_id and s.front_port_b_id in device_front_port_ids:
                    local_fp_id = s.front_port_b_id
                else:
                    local_fp_id = s.front_port_a_id or s.front_port_b_id
                live_fp = live_lookup.get(local_fp_id)
                live_strand = fp_to_strand.get(live_fp) if live_fp else None
                plan_info = plan_lookup.get(local_fp_id, (None, None, False))
                plan_strand = fp_to_strand.get(plan_info[1]) if plan_info[1] else None
                circuit_info = protection_lookup.get(local_fp_id)
                circuit_name = circuit_info[0] if circuit_info else None
                circuit_url = circuit_info[1] if circuit_info else None
                strand_data = {
                    "id": s.pk,
                    "name": s.name,
                    "position": s.position,
                    "color": s.color,
                    "tube_color": s.buffer_tube.color if s.buffer_tube else None,
                    "tube_name": s.buffer_tube.name if s.buffer_tube else None,
                    "ribbon_name": s.ribbon.name if s.ribbon else None,
                    "ribbon_color": s.ribbon.color if s.ribbon else None,
                    "front_port_a_id": local_fp_id,
                    "live_spliced_to": live_strand,
                    "plan_entry_id": plan_info[0],
                    "plan_spliced_to": plan_strand,
                    "plan_is_express": bool(plan_info[2]),
                    "protected": circuit_name is not None,
                    "circuit_name": circuit_name,
                    "circuit_url": circuit_url,
                }
                if s.buffer_tube:
                    tube_id = s.buffer_tube.pk
                    if tube_id not in tubes_dict:
                        tubes_dict[tube_id] = {
                            "id": s.buffer_tube.pk,
                            "name": s.buffer_tube.name,
                            "color": s.buffer_tube.color,
                            "marker_count": s.buffer_tube.marker_count,
                            "marker_color": s.buffer_tube.marker_color,
                            "marker_type": s.buffer_tube.marker_type,
                            "strand_count": 0,
                            "strands": [],
                            "tray_assignment": tube_assignment_lookup.get(s.buffer_tube.pk),
                        }
                    tubes_dict[tube_id]["strand_count"] += 1
                    tubes_dict[tube_id]["strands"].append(strand_data)
                else:
                    loose.append(strand_data)

            far_end = far_end_lookup.get(fc.cable_id)
            cable_groups.append(
                {
                    "fiber_cable_id": fc.pk,
                    "cable_label": str(fc.cable) if fc.cable else f"FiberCable-{fc.pk}",
                    "cable_url": fc.get_absolute_url(),
                    "fiber_type": fc.cable.get_type_display() if fc.cable else None,
                    "strand_count": fc.fiber_cable_type.strand_count,
                    "far_device_name": far_end["name"] if far_end else None,
                    "far_device_url": far_end["url"] if far_end else None,
                    "tubes": list(tubes_dict.values()),
                    "loose_strands": loose,
                }
            )

        # Build trays list
        trays = []
        for m in Module.objects.restrict(user, "view").filter(device_id=device_id).select_related("module_type"):
            profile = getattr(m.module_type, "tray_profile", None)
            if profile:
                trays.append(
                    {
                        "id": m.pk,
                        "name": str(m),
                        "role": profile.tray_role,
                        "capacity": profile.splice_capacity,
                    }
                )

        # Include plan version for optimistic locking
        plan_version = None
        if plan_id:
            plan_obj = SplicePlan.objects.restrict(user, "view").filter(pk=plan_id).first()
            if plan_obj and plan_obj.last_updated:
                plan_version = plan_obj.last_updated.isoformat()

        return Response({"cables": cable_groups, "trays": trays, "plan_version": plan_version})
