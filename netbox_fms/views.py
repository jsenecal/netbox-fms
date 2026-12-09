import operator
import time
from functools import reduce

from circuits.models import Circuit
from dcim.choices import LinkStatusChoices
from dcim.models import Cable, CableTermination, Device, FrontPort, Module, RearPort
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import Case, Count, IntegerField, Prefetch, ProtectedError, Q, Value, When
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import View
from netbox.object_actions import AddObject, BulkDelete, BulkEdit, BulkExport, DeleteObject, EditObject
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from . import pathways_compat
from .assignment import (
    acknowledge_route_for,
    assign_paths_for,
    authorize_route_change,
    circuit_to_change,
    find_assignable_path_groups,
    require_assign_permission,
    viewable_groups,
    visible_paths,
)
from .choices import FiberCircuitStatusChoices, SplicePlanStatusChoices, TrayRoleChoices
from .export import generate_drawio
from .fault_location import confirm_estimate, fault_to_change, place_on_route, reestimate
from .fault_map import fault_segment_features, parse_bbox
from .filters import (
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
from .forms import (
    AssignFibersForm,
    AssignFibersSelectionForm,
    BufferTubeTemplateBulkEditForm,
    BufferTubeTemplateForm,
    CableElementTemplateBulkEditForm,
    CableElementTemplateForm,
    CircuitWizardStep1Form,
    ClosureCableEntryFilterForm,
    ClosureCableEntryForm,
    ClosureCableWizardStep1Form,
    ClosureCableWizardStep2Form,
    FiberAttenuationSpecBulkEditForm,
    FiberAttenuationSpecFilterForm,
    FiberAttenuationSpecForm,
    FiberAttenuationSpecImportForm,
    FiberCableBulkEditForm,
    FiberCableFilterForm,
    FiberCableForm,
    FiberCableImportForm,
    FiberCableTypeBulkEditForm,
    FiberCableTypeFilterForm,
    FiberCableTypeForm,
    FiberCableTypeImportForm,
    FiberCircuitBulkEditForm,
    FiberCircuitFilterForm,
    FiberCircuitForm,
    FiberCircuitImportForm,
    FiberCircuitPathFilterForm,
    FiberCircuitPathForm,
    FiberFaultBulkEditForm,
    FiberFaultFilterForm,
    FiberFaultForm,
    FiberFaultImportForm,
    FiberStrandPathFilterForm,
    InsertSlackLoopForm,
    LinkTopologyForm,
    PathAnalysisQueueFilterForm,
    PathAnomalyFilterForm,
    RibbonTemplateBulkEditForm,
    RibbonTemplateForm,
    SlackLoopBulkEditForm,
    SlackLoopFilterForm,
    SlackLoopForm,
    SlackLoopImportForm,
    SpliceClosureCreateForm,
    SplicePlanBulkEditForm,
    SplicePlanEntryFilterForm,
    SplicePlanEntryForm,
    SplicePlanFilterForm,
    SplicePlanForm,
    SplicePlanImportForm,
    SplicePlanQuickAddForm,
    SpliceProjectFilterForm,
    SpliceProjectForm,
    TrayProfileBulkEditForm,
    TrayProfileFilterForm,
    TrayProfileForm,
    TrayProfileImportForm,
    TubeAssignmentBulkEditForm,
    TubeAssignmentFilterForm,
    TubeAssignmentForm,
    TubeAssignmentImportForm,
    picker_kwargs,
)
from .hop_diff import broken_assignment_diffs, visible_by_pk
from .models import (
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
from .services import (
    ASSIGNMENT_REFERENCE_LOOKUPS,
    UNASSIGNED_TRAY_ID,
    NeedsMappingConfirmation,
    PlanNotApplicable,
    apply_diff,
    auto_assign_tubes,
    create_closure_cable,
    create_splice_closure,
    device_cable_ids,
    device_topology_cable_ids,
    fiber_cable_for,
    fiber_cable_terminates_on,
    get_or_recompute_diff,
    import_live_state,
    link_cable_topology,
    protecting_assignments,
    protecting_circuits_by_front_port,
    tray_utilization,
)
from .signals import fms_protection_bypass
from .tables import (
    BufferTubeTable,
    BufferTubeTemplateTable,
    CableElementTable,
    CableElementTemplateTable,
    ClosureCableEntryTable,
    FiberAttenuationSpecTable,
    FiberCableTable,
    FiberCableTypeTable,
    FiberCircuitPathTable,
    FiberCircuitTable,
    FiberFaultTable,
    FiberStrandPathTable,
    FiberStrandTable,
    PathAnalysisQueueTable,
    PathAnomalyTable,
    RibbonTable,
    RibbonTemplateTable,
    SlackLoopTable,
    SplicePlanEntryTable,
    SplicePlanTable,
    SpliceProjectTable,
    TrayProfileTable,
    TubeAssignmentTable,
)

# ---------------------------------------------------------------------------
# FiberCableType
# ---------------------------------------------------------------------------


@register_model_view(FiberCableType, "list", path="", detail=False)
class FiberCableTypeListView(generic.ObjectListView):
    """List all fiber cable types."""

    queryset = FiberCableType.objects.annotate(instance_count=models.Count("instances"))
    table = FiberCableTypeTable
    filterset = FiberCableTypeFilterSet
    filterset_form = FiberCableTypeFilterForm


@register_model_view(FiberCableType)
class FiberCableTypeView(generic.ObjectView):
    """Display a single fiber cable type."""

    queryset = FiberCableType.objects.all()


@register_model_view(FiberCableType, "add", detail=False)
@register_model_view(FiberCableType, "edit")
class FiberCableTypeEditView(generic.ObjectEditView):
    """Handle fiber cable type creation and editing."""

    queryset = FiberCableType.objects.all()
    form = FiberCableTypeForm


@register_model_view(FiberCableType, "delete")
class FiberCableTypeDeleteView(generic.ObjectDeleteView):
    """Delete a fiber cable type."""

    queryset = FiberCableType.objects.all()


@register_model_view(FiberCableType, "bulk_import", path="import", detail=False)
class FiberCableTypeBulkImportView(generic.BulkImportView):
    """Bulk import fiber cable types from CSV."""

    queryset = FiberCableType.objects.all()
    model_form = FiberCableTypeImportForm


@register_model_view(FiberCableType, "bulk_edit", path="edit", detail=False)
class FiberCableTypeBulkEditView(generic.BulkEditView):
    """Bulk edit fiber cable types."""

    queryset = FiberCableType.objects.all()
    filterset = FiberCableTypeFilterSet
    table = FiberCableTypeTable
    form = FiberCableTypeBulkEditForm


@register_model_view(FiberCableType, "bulk_delete", path="delete", detail=False)
class FiberCableTypeBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete fiber cable types."""

    queryset = FiberCableType.objects.all()
    filterset = FiberCableTypeFilterSet
    table = FiberCableTypeTable


# ---------------------------------------------------------------------------
# FiberAttenuationSpec
# ---------------------------------------------------------------------------


@register_model_view(FiberAttenuationSpec, "list", path="", detail=False)
class FiberAttenuationSpecListView(generic.ObjectListView):
    """List per-wavelength attenuation specs."""

    queryset = FiberAttenuationSpec.objects.all()
    table = FiberAttenuationSpecTable
    filterset = FiberAttenuationSpecFilterSet
    filterset_form = FiberAttenuationSpecFilterForm


@register_model_view(FiberAttenuationSpec)
class FiberAttenuationSpecView(generic.ObjectView):
    """Display a single attenuation spec."""

    queryset = FiberAttenuationSpec.objects.all()


@register_model_view(FiberAttenuationSpec, "add", detail=False)
@register_model_view(FiberAttenuationSpec, "edit")
class FiberAttenuationSpecEditView(generic.ObjectEditView):
    """Create or edit an attenuation spec."""

    queryset = FiberAttenuationSpec.objects.all()
    form = FiberAttenuationSpecForm


@register_model_view(FiberAttenuationSpec, "delete")
class FiberAttenuationSpecDeleteView(generic.ObjectDeleteView):
    """Delete an attenuation spec."""

    queryset = FiberAttenuationSpec.objects.all()


@register_model_view(FiberAttenuationSpec, "bulk_import", path="import", detail=False)
class FiberAttenuationSpecBulkImportView(generic.BulkImportView):
    """Bulk-import attenuation specs from CSV."""

    queryset = FiberAttenuationSpec.objects.all()
    model_form = FiberAttenuationSpecImportForm


@register_model_view(FiberAttenuationSpec, "bulk_edit", path="edit", detail=False)
class FiberAttenuationSpecBulkEditView(generic.BulkEditView):
    """Bulk edit attenuation specs."""

    queryset = FiberAttenuationSpec.objects.all()
    filterset = FiberAttenuationSpecFilterSet
    table = FiberAttenuationSpecTable
    form = FiberAttenuationSpecBulkEditForm


@register_model_view(FiberAttenuationSpec, "bulk_delete", path="delete", detail=False)
class FiberAttenuationSpecBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete attenuation specs."""

    queryset = FiberAttenuationSpec.objects.all()
    filterset = FiberAttenuationSpecFilterSet
    table = FiberAttenuationSpecTable


# ---------------------------------------------------------------------------
# FiberCableType component tab views
# ---------------------------------------------------------------------------


class FiberCableTypeComponentsView(generic.ObjectChildrenView):
    """Base view for fiber cable type component tabs."""

    queryset = FiberCableType.objects.all()
    actions = (EditObject, DeleteObject, BulkEdit, BulkDelete)
    viewname = None

    def get_children(self, request, parent):
        """Return child components filtered by parent fiber cable type."""
        return self.child_model.objects.restrict(request.user, "view").filter(fiber_cable_type=parent)

    def get_extra_context(self, request, instance):
        return {
            "return_url": reverse(self.viewname, kwargs={"pk": instance.pk}),
        }


@register_model_view(FiberCableType, "buffertubes", path="buffer-tubes")
class FiberCableTypeBufferTubesView(FiberCableTypeComponentsView):
    """Display buffer tube templates for a fiber cable type."""

    child_model = BufferTubeTemplate
    table = BufferTubeTemplateTable
    filterset = BufferTubeTemplateFilterSet
    viewname = "plugins:netbox_fms:fibercabletype_buffertubes"
    tab = ViewTab(
        label=_("Buffer Tubes"),
        badge=lambda obj: obj.buffer_tube_template_count,
        permission="netbox_fms.view_buffertubetemplate",
        weight=500,
        hide_if_empty=True,
    )


@register_model_view(FiberCableType, "ribbons", path="ribbons")
class FiberCableTypeRibbonsView(FiberCableTypeComponentsView):
    """Display ribbon templates for a fiber cable type."""

    child_model = RibbonTemplate
    table = RibbonTemplateTable
    filterset = RibbonTemplateFilterSet
    viewname = "plugins:netbox_fms:fibercabletype_ribbons"
    tab = ViewTab(
        label=_("Ribbons"),
        badge=lambda obj: obj.ribbon_template_count,
        permission="netbox_fms.view_ribbontemplate",
        weight=510,
        hide_if_empty=True,
    )


@register_model_view(FiberCableType, "cableelements", path="cable-elements")
class FiberCableTypeCableElementsView(FiberCableTypeComponentsView):
    """Display cable element templates for a fiber cable type."""

    child_model = CableElementTemplate
    table = CableElementTemplateTable
    filterset = CableElementTemplateFilterSet
    viewname = "plugins:netbox_fms:fibercabletype_cableelements"
    tab = ViewTab(
        label=_("Cable Elements"),
        badge=lambda obj: obj.cable_element_template_count,
        permission="netbox_fms.view_cableelementtemplate",
        weight=520,
        hide_if_empty=True,
    )


@register_model_view(FiberCableType, "instances", path="instances")
class FiberCableTypeInstancesView(generic.ObjectChildrenView):
    """Display fiber cable instances of a fiber cable type."""

    queryset = FiberCableType.objects.all()
    child_model = FiberCable
    table = FiberCableTable
    viewname = "plugins:netbox_fms:fibercabletype_instances"
    tab = ViewTab(
        label=_("Instances"),
        badge=lambda obj: FiberCable.objects.filter(fiber_cable_type=obj).count(),
        weight=530,
        hide_if_empty=True,
    )

    def get_children(self, request, parent):
        """Return fiber cable instances for the parent type."""
        return FiberCable.objects.restrict(request.user, "view").filter(fiber_cable_type=parent)

    def get_extra_context(self, request, instance):
        return {
            "return_url": reverse(self.viewname, kwargs={"pk": instance.pk}),
        }


# ---------------------------------------------------------------------------
# FiberCableType component bulk edit/delete views
# ---------------------------------------------------------------------------


@register_model_view(BufferTubeTemplate, "bulk_edit", path="edit", detail=False)
class BufferTubeTemplateBulkEditView(generic.BulkEditView):
    """Bulk edit buffer tube templates."""

    queryset = BufferTubeTemplate.objects.all()
    filterset = BufferTubeTemplateFilterSet
    table = BufferTubeTemplateTable
    form = BufferTubeTemplateBulkEditForm


@register_model_view(BufferTubeTemplate, "bulk_delete", path="delete", detail=False)
class BufferTubeTemplateBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete buffer tube templates."""

    queryset = BufferTubeTemplate.objects.all()
    filterset = BufferTubeTemplateFilterSet
    table = BufferTubeTemplateTable


@register_model_view(RibbonTemplate, "bulk_edit", path="edit", detail=False)
class RibbonTemplateBulkEditView(generic.BulkEditView):
    """Bulk edit ribbon templates."""

    queryset = RibbonTemplate.objects.all()
    filterset = RibbonTemplateFilterSet
    table = RibbonTemplateTable
    form = RibbonTemplateBulkEditForm


@register_model_view(RibbonTemplate, "bulk_delete", path="delete", detail=False)
class RibbonTemplateBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete ribbon templates."""

    queryset = RibbonTemplate.objects.all()
    filterset = RibbonTemplateFilterSet
    table = RibbonTemplateTable


@register_model_view(CableElementTemplate, "bulk_edit", path="edit", detail=False)
class CableElementTemplateBulkEditView(generic.BulkEditView):
    """Bulk edit cable element templates."""

    queryset = CableElementTemplate.objects.all()
    filterset = CableElementTemplateFilterSet
    table = CableElementTemplateTable
    form = CableElementTemplateBulkEditForm


@register_model_view(CableElementTemplate, "bulk_delete", path="delete", detail=False)
class CableElementTemplateBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete cable element templates."""

    queryset = CableElementTemplate.objects.all()
    filterset = CableElementTemplateFilterSet
    table = CableElementTemplateTable


# ---------------------------------------------------------------------------
# BufferTubeTemplate
# ---------------------------------------------------------------------------


@register_model_view(BufferTubeTemplate, "list", path="", detail=False)
class BufferTubeTemplateListView(generic.ObjectListView):
    """List all buffer tube templates."""

    queryset = BufferTubeTemplate.objects.select_related("fiber_cable_type")
    table = BufferTubeTemplateTable
    actions = (AddObject, BulkExport, BulkEdit, BulkDelete)
    filterset = BufferTubeTemplateFilterSet


@register_model_view(BufferTubeTemplate)
class BufferTubeTemplateView(generic.ObjectView):
    """Display a single buffer tube template."""

    queryset = BufferTubeTemplate.objects.all()


@register_model_view(BufferTubeTemplate, "add", detail=False)
@register_model_view(BufferTubeTemplate, "edit")
class BufferTubeTemplateEditView(generic.ObjectEditView):
    """Handle buffer tube template creation and editing."""

    queryset = BufferTubeTemplate.objects.all()
    form = BufferTubeTemplateForm


@register_model_view(BufferTubeTemplate, "delete")
class BufferTubeTemplateDeleteView(generic.ObjectDeleteView):
    """Delete a buffer tube template."""

    queryset = BufferTubeTemplate.objects.all()


# ---------------------------------------------------------------------------
# CableElementTemplate
# ---------------------------------------------------------------------------


@register_model_view(CableElementTemplate, "list", path="", detail=False)
class CableElementTemplateListView(generic.ObjectListView):
    """List all cable element templates."""

    queryset = CableElementTemplate.objects.all()
    table = CableElementTemplateTable
    actions = (AddObject, BulkExport, BulkEdit, BulkDelete)
    filterset = CableElementTemplateFilterSet


@register_model_view(CableElementTemplate)
class CableElementTemplateView(generic.ObjectView):
    """Display a single cable element template."""

    queryset = CableElementTemplate.objects.all()


@register_model_view(CableElementTemplate, "add", detail=False)
@register_model_view(CableElementTemplate, "edit")
class CableElementTemplateEditView(generic.ObjectEditView):
    """Handle cable element template creation and editing."""

    queryset = CableElementTemplate.objects.all()
    form = CableElementTemplateForm


@register_model_view(CableElementTemplate, "delete")
class CableElementTemplateDeleteView(generic.ObjectDeleteView):
    """Delete a cable element template."""

    queryset = CableElementTemplate.objects.all()


# ---------------------------------------------------------------------------
# RibbonTemplate
# ---------------------------------------------------------------------------


@register_model_view(RibbonTemplate, "list", path="", detail=False)
class RibbonTemplateListView(generic.ObjectListView):
    """List all ribbon templates."""

    queryset = RibbonTemplate.objects.select_related("fiber_cable_type", "buffer_tube_template")
    table = RibbonTemplateTable
    actions = (AddObject, BulkExport, BulkEdit, BulkDelete)
    filterset = RibbonTemplateFilterSet


@register_model_view(RibbonTemplate)
class RibbonTemplateView(generic.ObjectView):
    """Display a single ribbon template."""

    queryset = RibbonTemplate.objects.all()


@register_model_view(RibbonTemplate, "add", detail=False)
@register_model_view(RibbonTemplate, "edit")
class RibbonTemplateEditView(generic.ObjectEditView):
    """Handle ribbon template creation and editing."""

    queryset = RibbonTemplate.objects.all()
    form = RibbonTemplateForm


@register_model_view(RibbonTemplate, "delete")
class RibbonTemplateDeleteView(generic.ObjectDeleteView):
    """Delete a ribbon template."""

    queryset = RibbonTemplate.objects.all()


# ---------------------------------------------------------------------------
# FiberCable (instance)
# ---------------------------------------------------------------------------


@register_model_view(FiberCable, "list", path="", detail=False)
class FiberCableListView(generic.ObjectListView):
    """List all fiber cables."""

    queryset = FiberCable.objects.select_related("cable", "fiber_cable_type")
    table = FiberCableTable
    filterset = FiberCableFilterSet
    filterset_form = FiberCableFilterForm


@register_model_view(FiberCable)
class FiberCableView(generic.ObjectView):
    """Display a single fiber cable."""

    queryset = FiberCable.objects.all()

    def get_extra_context(self, request, instance):
        total_strands = instance.fiber_strands.count()
        active_strands = instance.fiber_strands.filter(path_hops__path__assignments__active=True).distinct().count()
        available_strands = total_strands - active_strands
        return {
            "open_faults": instance.faults.restrict(request.user, "view")
            .open()
            .prefetch_related(Prefetch("strands", queryset=FiberStrand.objects.restrict(request.user, "view"))),
            "strand_stats": {
                "total": total_strands,
                "active": active_strands,
                "available": available_strands,
                "active_pct": round(active_strands / total_strands * 100) if total_strands else 0,
                "available_pct": round(available_strands / total_strands * 100) if total_strands else 0,
            },
        }


@register_model_view(FiberCable, "add", detail=False)
@register_model_view(FiberCable, "edit")
class FiberCableEditView(generic.ObjectEditView):
    """Handle fiber cable creation and editing."""

    queryset = FiberCable.objects.all()
    form = FiberCableForm


@register_model_view(FiberCable, "delete")
class FiberCableDeleteView(generic.ObjectDeleteView):
    """Delete a fiber cable."""

    queryset = FiberCable.objects.all()


@register_model_view(FiberCable, "bulk_import", path="import", detail=False)
class FiberCableBulkImportView(generic.BulkImportView):
    """Bulk import fiber cables from CSV."""

    queryset = FiberCable.objects.all()
    model_form = FiberCableImportForm


@register_model_view(FiberCable, "bulk_edit", path="edit", detail=False)
class FiberCableBulkEditView(generic.BulkEditView):
    """Bulk edit fiber cables."""

    queryset = FiberCable.objects.all()
    filterset = FiberCableFilterSet
    table = FiberCableTable
    form = FiberCableBulkEditForm


@register_model_view(FiberCable, "bulk_delete", path="delete", detail=False)
class FiberCableBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete fiber cables."""

    queryset = FiberCable.objects.all()
    filterset = FiberCableFilterSet
    table = FiberCableTable


# ---------------------------------------------------------------------------
# FiberCable component tab views
# ---------------------------------------------------------------------------


class FiberCableComponentsView(generic.ObjectChildrenView):
    """Base view for fiber cable component tabs."""

    queryset = FiberCable.objects.all()
    actions = ()
    viewname = None

    def get_children(self, request, parent):
        """Return child components filtered by parent fiber cable."""
        return self.child_model.objects.restrict(request.user, "view").filter(fiber_cable=parent)

    def get_extra_context(self, request, instance):
        return {
            "return_url": reverse(self.viewname, kwargs={"pk": instance.pk}),
        }


@register_model_view(FiberCable, "buffertubes", path="buffer-tubes")
class FiberCableBufferTubesView(FiberCableComponentsView):
    """Display buffer tubes for a fiber cable."""

    child_model = BufferTube
    table = BufferTubeTable
    filterset = BufferTubeFilterSet
    viewname = "plugins:netbox_fms:fibercable_buffertubes"
    tab = ViewTab(
        label=_("Buffer Tubes"),
        badge=lambda obj: obj.buffer_tubes.count(),
        permission="netbox_fms.view_buffertube",
        weight=500,
        hide_if_empty=True,
    )


@register_model_view(FiberCable, "ribbons", path="ribbons")
class FiberCableRibbonsView(FiberCableComponentsView):
    """Display ribbons for a fiber cable."""

    child_model = Ribbon
    table = RibbonTable
    filterset = RibbonFilterSet
    viewname = "plugins:netbox_fms:fibercable_ribbons"
    tab = ViewTab(
        label=_("Ribbons"),
        badge=lambda obj: obj.ribbons.count(),
        permission="netbox_fms.view_ribbon",
        weight=510,
        hide_if_empty=True,
    )


@register_model_view(FiberCable, "strands", path="strands")
class FiberCableStrandsView(FiberCableComponentsView):
    """Display fiber strands for a fiber cable."""

    child_model = FiberStrand
    table = FiberStrandTable
    filterset = FiberStrandFilterSet
    viewname = "plugins:netbox_fms:fibercable_strands"
    tab = ViewTab(
        label=_("Fiber Strands"),
        badge=lambda obj: obj.fiber_strands.count(),
        permission="netbox_fms.view_fiberstrand",
        weight=520,
    )


@register_model_view(FiberCable, "cableelements", path="cable-elements")
class FiberCableCableElementsView(FiberCableComponentsView):
    """Display cable elements for a fiber cable."""

    child_model = CableElement
    table = CableElementTable
    filterset = CableElementFilterSet
    viewname = "plugins:netbox_fms:fibercable_cableelements"
    tab = ViewTab(
        label=_("Cable Elements"),
        badge=lambda obj: obj.cable_elements.count(),
        permission="netbox_fms.view_cableelement",
        weight=530,
        hide_if_empty=True,
    )


@register_model_view(CableElement)
class CableElementView(generic.ObjectView):
    """Detail view for a single CableElement."""

    queryset = CableElement.objects.all()


def _assignments_on_cable(queryset, cable):
    """Assignments whose path crosses the cable, by the same lookups the protecting endpoint uses."""
    crosses = reduce(operator.or_, (Q(**{lookup: cable.pk}) for lookup in ASSIGNMENT_REFERENCE_LOOKUPS["cable"]))
    return queryset.filter(crosses).distinct()


@register_model_view(Cable, "fibercircuits", path="fiber-circuits")
class CableFiberCircuitsView(generic.ObjectChildrenView):
    """Fiber circuit assignments whose path crosses a dcim.Cable."""

    queryset = Cable.objects.all()
    child_model = FiberCircuitPath
    table = FiberCircuitPathTable
    filterset = FiberCircuitPathFilterSet
    actions = ()
    tab = ViewTab(
        label=_("Fiber Circuits"),
        badge=lambda obj: _assignments_on_cable(FiberCircuitPath.objects.all(), obj).count(),
        permission="netbox_fms.view_fibercircuitpath",
        weight=600,
        hide_if_empty=True,
    )

    def get_children(self, request, parent):
        queryset = FiberCircuitPath.objects.restrict(request.user, "view").select_related("circuit", "strand_path")
        return _assignments_on_cable(queryset, parent)


# ---------------------------------------------------------------------------
# SplicePlan
# ---------------------------------------------------------------------------


@register_model_view(SplicePlan, "list", path="", detail=False)
class SplicePlanListView(generic.ObjectListView):
    """List all splice plans."""

    queryset = SplicePlan.objects.select_related("project", "closure", "submitted_by").with_counts()
    table = SplicePlanTable
    filterset = SplicePlanFilterSet
    filterset_form = SplicePlanFilterForm


@register_model_view(SplicePlan)
class SplicePlanView(generic.ObjectView):
    """Display a single splice plan with its entries."""

    queryset = SplicePlan.objects.all()

    def get_extra_context(self, request, instance):
        entries_table = SplicePlanEntryTable(
            instance.entries.select_related("tray").prefetch_related(
                "fiber_a__fiber_strands_a__fiber_cable__cable",
                "fiber_a__fiber_strands_b__fiber_cable__cable",
                "fiber_b__fiber_strands_a__fiber_cable__cable",
                "fiber_b__fiber_strands_b__fiber_cable__cable",
            )
        )
        entries_table.configure(request)
        return {
            "entries_table": entries_table,
        }


@register_model_view(SplicePlan, "add", detail=False)
@register_model_view(SplicePlan, "edit")
class SplicePlanEditView(generic.ObjectEditView):
    """Handle splice plan creation and editing."""

    queryset = SplicePlan.objects.all()
    form = SplicePlanForm


@register_model_view(SplicePlan, "delete")
class SplicePlanDeleteView(generic.ObjectDeleteView):
    """Delete a splice plan."""

    queryset = SplicePlan.objects.all()


@register_model_view(SplicePlan, "bulk_import", path="import", detail=False)
class SplicePlanBulkImportView(generic.BulkImportView):
    """Bulk import splice plans from CSV."""

    queryset = SplicePlan.objects.all()
    model_form = SplicePlanImportForm


@register_model_view(SplicePlan, "bulk_edit", path="edit", detail=False)
class SplicePlanBulkEditView(generic.BulkEditView):
    """Bulk edit splice plans."""

    queryset = SplicePlan.objects.all()
    filterset = SplicePlanFilterSet
    table = SplicePlanTable
    form = SplicePlanBulkEditForm


@register_model_view(SplicePlan, "bulk_delete", path="delete", detail=False)
class SplicePlanBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete splice plans."""

    queryset = SplicePlan.objects.all()
    filterset = SplicePlanFilterSet
    table = SplicePlanTable


@register_model_view(SplicePlan, "quick_add_form", path="quick-add-form", detail=False)
class SplicePlanQuickAddFormView(LoginRequiredMixin, View):
    """Return the rendered quick-add form fragment for the splice editor modal."""

    def get(self, request):
        """Render the splice plan quick-add form, optionally pre-filled with a closure."""
        closure_id = request.GET.get("closure_id")
        initial = {}
        if closure_id:
            initial["closure"] = closure_id
        form = SplicePlanQuickAddForm(initial=initial)
        html = render(
            request,
            "netbox_fms/spliceplan_quick_add_form.html",
            {"form": form},
        ).content.decode()
        return HttpResponse(html)


@register_model_view(SplicePlan, "import_device", path="import")
class SplicePlanImportFromDeviceView(LoginRequiredMixin, View):
    """Import current live connections into a splice plan."""

    def post(self, request, pk):
        """Import live device connections into the splice plan."""
        plan = get_object_or_404(SplicePlan, pk=pk)
        try:
            result = import_live_state(plan)
            messages.success(
                request,
                _('Imported {count} connections into "{plan}".').format(count=result["imported"], plan=plan),
            )
            if result["skipped_unassigned"]:
                messages.warning(
                    request,
                    _(
                        "Skipped {count} splice(s) on tubes not assigned to any tray -- plan entries require a tray."
                    ).format(count=result["skipped_unassigned"]),
                )
            if result["skipped_claimed"]:
                messages.warning(
                    request,
                    _("Skipped {count} splice(s) on fibers already claimed by another active plan.").format(
                        count=result["skipped_claimed"]
                    ),
                )
        except (ValueError, ValidationError) as e:
            messages.error(request, str(e))
        return redirect(plan.get_absolute_url())


def _build_enriched_diff(plan):
    """Build an enriched diff with readable names for the apply preview."""
    raw_diff = get_or_recompute_diff(plan)

    all_fp_ids = set()
    tray_ids = set()
    for tray_id, tray_diff in raw_diff.items():
        tray_ids.add(tray_id)
        for pair in tray_diff.get("add", []) + tray_diff.get("remove", []) + tray_diff.get("unchanged", []):
            all_fp_ids.update(pair)

    fp_lookup = {}
    if all_fp_ids:
        for fp in FrontPort.objects.filter(pk__in=all_fp_ids).select_related("module"):
            fp_lookup[fp.pk] = str(fp)

    tray_lookup = {}
    if tray_ids:
        for m in Module.objects.filter(pk__in=tray_ids).select_related("module_type"):
            tray_lookup[m.pk] = str(m)

    def _enrich_pairs(pairs):
        return [
            {
                "fp_a": p[0],
                "fp_b": p[1],
                "name_a": fp_lookup.get(p[0], str(p[0])),
                "name_b": fp_lookup.get(p[1], str(p[1])),
            }
            for p in pairs
        ]

    diff = []
    total_add = 0
    total_remove = 0
    total_unchanged = 0
    for tray_id, tray_diff in raw_diff.items():
        adds = _enrich_pairs(tray_diff.get("add", []))
        removes = _enrich_pairs(tray_diff.get("remove", []))
        unchanged = _enrich_pairs(tray_diff.get("unchanged", []))
        total_add += len(adds)
        total_remove += len(removes)
        total_unchanged += len(unchanged)
        if adds or removes or unchanged:
            is_unassigned = tray_id == UNASSIGNED_TRAY_ID
            diff.append(
                {
                    "tray_id": tray_id,
                    "tray_name": _("Unassigned tubes")
                    if is_unassigned
                    else tray_lookup.get(tray_id, f"Tray #{tray_id}"),
                    "is_unassigned": is_unassigned,
                    "add": adds,
                    "remove": removes,
                    "unchanged": unchanged,
                }
            )

    # The unassigned bucket is a plan inconsistency, not a tray: render it
    # after the real trays so the warning group stands apart.
    diff.sort(key=lambda group: group["is_unassigned"])

    return diff, total_add, total_remove, total_unchanged


def _splice_plan_has_changes(instance):
    """Return True if the splice plan diff has pending additions or removals."""
    try:
        raw_diff = get_or_recompute_diff(instance)
        for tray_diff in raw_diff.values():
            if tray_diff.get("add") or tray_diff.get("remove"):
                return True
    except Exception:  # noqa: S110
        return False
    return False


@register_model_view(SplicePlan, "apply", path="apply")
class SplicePlanApplyView(generic.ObjectView):
    """Read-only preview tab on a SplicePlan — shows diff of what this plan would contribute."""

    queryset = SplicePlan.objects.all()
    tab = ViewTab(
        label=_("Pending Changes"),
        weight=600,
        visible=_splice_plan_has_changes,
    )

    def get_template_name(self):
        return "netbox_fms/spliceplan_apply_confirm.html"

    def get_extra_context(self, request, instance):
        diff, total_add, total_remove, total_unchanged = _build_enriched_diff(instance)

        # Detect invalid entries (tray not on this closure device)
        local_module_ids = set(Module.objects.filter(device=instance.closure).values_list("pk", flat=True))
        invalid_entries = []
        for entry in instance.entries.select_related("tray", "fiber_a", "fiber_b"):
            if entry.tray_id not in local_module_ids:
                invalid_entries.append(
                    {
                        "id": entry.pk,
                        "fiber_a": str(entry.fiber_a),
                        "fiber_b": str(entry.fiber_b),
                        "tray": str(entry.tray),
                    }
                )

        # Fetch recent changelog messages for this plan (with non-empty messages)
        from core.models import ObjectChange
        from django.contrib.contenttypes.models import ContentType
        from django.db.models import Q

        plan_ct = ContentType.objects.get_for_model(SplicePlan)
        recent_changes = (
            ObjectChange.objects.filter(
                Q(changed_object_type=plan_ct, changed_object_id=instance.pk)
                | Q(related_object_type=plan_ct, related_object_id=instance.pk)
            )
            .exclude(message="")
            .order_by("-time")[:10]
            .values_list("time", "user_name", "message")
        )
        changelog_messages = [{"time": t, "user": u, "message": m} for t, u, m in recent_changes]

        return {
            "diff": diff,
            "total_add": total_add,
            "total_remove": total_remove,
            "total_unchanged": total_unchanged,
            "invalid_entries": invalid_entries,
            "changelog_messages": changelog_messages,
        }


@register_model_view(SplicePlan, "export")
class SplicePlanExportDrawioView(LoginRequiredMixin, View):
    """Export splice plan as draw.io XML."""

    def get(self, request, pk):
        """Generate and return the draw.io XML file as a download."""
        plan = get_object_or_404(SplicePlan, pk=pk)
        xml_content = generate_drawio(plan)
        response = HttpResponse(xml_content, content_type="application/xml")
        response["Content-Disposition"] = f'attachment; filename="{plan.name}.drawio"'
        return response


@register_model_view(SplicePlan, "transition")
class SplicePlanTransitionView(LoginRequiredMixin, View):
    """Handle splice plan status transitions via POST."""

    def post(self, request, pk):
        plan = get_object_or_404(SplicePlan, pk=pk)
        action = request.POST.get("action")

        if action == "submit":
            if plan.status != SplicePlanStatusChoices.DRAFT:
                messages.error(request, _("Only draft plans can be submitted."))
                return redirect(plan.get_absolute_url())
            if not request.user.has_perm("netbox_fms.change_spliceplan"):
                messages.error(request, _("You do not have permission to submit plans."))
                return redirect(plan.get_absolute_url())
            plan.status = SplicePlanStatusChoices.PENDING_APPROVAL
            plan.submitted_by = request.user
            plan.full_clean()
            plan.save()
            messages.success(request, _('Plan "{plan}" submitted for approval.').format(plan=plan))

        elif action == "approve":
            if plan.status != SplicePlanStatusChoices.PENDING_APPROVAL:
                messages.error(request, _("Only plans pending approval can be approved."))
                return redirect(plan.get_absolute_url())
            if plan.transition_requires_approver(
                SplicePlanStatusChoices.APPROVED, request.user
            ) and not request.user.has_perm("netbox_fms.approve_spliceplan"):
                messages.error(request, _("You do not have permission to approve plans."))
                return redirect(plan.get_absolute_url())
            plan.status = SplicePlanStatusChoices.APPROVED
            plan.full_clean()
            plan.save()
            messages.success(request, _('Plan "{plan}" approved.').format(plan=plan))

        elif action == "reject":
            if plan.status != SplicePlanStatusChoices.PENDING_APPROVAL:
                messages.error(request, _("Only plans pending approval can be rejected."))
                return redirect(plan.get_absolute_url())
            if plan.transition_requires_approver(
                SplicePlanStatusChoices.DRAFT, request.user
            ) and not request.user.has_perm("netbox_fms.approve_spliceplan"):
                messages.error(request, _("You do not have permission to reject plans."))
                return redirect(plan.get_absolute_url())
            plan.status = SplicePlanStatusChoices.DRAFT
            plan.full_clean()
            plan.save()
            messages.success(request, _('Plan "{plan}" rejected, returned to draft.').format(plan=plan))

        elif action == "withdraw":
            if plan.status != SplicePlanStatusChoices.PENDING_APPROVAL:
                messages.error(request, _("Only plans pending approval can be withdrawn."))
                return redirect(plan.get_absolute_url())
            if plan.transition_requires_approver(
                SplicePlanStatusChoices.DRAFT, request.user
            ) and not request.user.has_perm("netbox_fms.approve_spliceplan"):
                messages.error(request, _("Only the submitter can withdraw this plan."))
                return redirect(plan.get_absolute_url())
            plan.status = SplicePlanStatusChoices.DRAFT
            plan.full_clean()
            plan.save()
            messages.success(request, _('Plan "{plan}" withdrawn, returned to draft.').format(plan=plan))

        elif action == "reopen":
            if plan.status != SplicePlanStatusChoices.APPROVED:
                messages.error(request, _("Only approved plans can be reopened."))
                return redirect(plan.get_absolute_url())
            if plan.transition_requires_approver(
                SplicePlanStatusChoices.DRAFT, request.user
            ) and not request.user.has_perm("netbox_fms.approve_spliceplan"):
                messages.error(request, _("You do not have permission to reopen plans."))
                return redirect(plan.get_absolute_url())
            plan.status = SplicePlanStatusChoices.DRAFT
            plan.full_clean()
            plan.save()
            messages.success(request, _('Plan "{plan}" reopened as draft.').format(plan=plan))

        elif action == "archive":
            if plan.status == SplicePlanStatusChoices.ARCHIVED:
                messages.error(request, _("Plan is already archived."))
                return redirect(plan.get_absolute_url())
            if plan.transition_requires_approver(SplicePlanStatusChoices.ARCHIVED, request.user):
                if not request.user.has_perm("netbox_fms.approve_spliceplan"):
                    messages.error(request, _("You do not have permission to archive this plan."))
                    return redirect(plan.get_absolute_url())
            else:
                if not request.user.has_perm("netbox_fms.change_spliceplan"):
                    messages.error(request, _("You do not have permission."))
                    return redirect(plan.get_absolute_url())
            plan.status = SplicePlanStatusChoices.ARCHIVED
            plan.full_clean()
            plan.save()
            messages.success(request, _('Plan "{plan}" archived.').format(plan=plan))

        else:
            messages.error(request, _("Unknown action."))

        return redirect(plan.get_absolute_url())


# ---------------------------------------------------------------------------
# ClosureCableEntry
# ---------------------------------------------------------------------------


@register_model_view(ClosureCableEntry, "list", path="", detail=False)
class ClosureCableEntryListView(generic.ObjectListView):
    """List all closure cable entries."""

    queryset = ClosureCableEntry.objects.select_related("closure", "fiber_cable")
    table = ClosureCableEntryTable
    actions = (AddObject, BulkExport, BulkDelete)
    filterset = ClosureCableEntryFilterSet
    filterset_form = ClosureCableEntryFilterForm


@register_model_view(ClosureCableEntry)
class ClosureCableEntryView(generic.ObjectView):
    """Display a single closure cable entry with strand linkage info."""

    queryset = ClosureCableEntry.objects.all()

    def get_extra_context(self, request, instance):
        strand_info = None
        if instance.fiber_cable:
            total = instance.fiber_cable.fiber_strands.count()
            linked = instance.fiber_cable.fiber_strands.filter(
                Q(front_port_a__device=instance.closure) | Q(front_port_b__device=instance.closure)
            ).count()
            strand_info = {"linked": linked, "total": total}
        return {"strand_info": strand_info}


@register_model_view(ClosureCableEntry, "add", detail=False)
@register_model_view(ClosureCableEntry, "edit")
class ClosureCableEntryEditView(generic.ObjectEditView):
    """Handle closure cable entry creation and editing."""

    queryset = ClosureCableEntry.objects.all()
    form = ClosureCableEntryForm


@register_model_view(ClosureCableEntry, "delete")
class ClosureCableEntryDeleteView(generic.ObjectDeleteView):
    """Delete a closure cable entry."""

    queryset = ClosureCableEntry.objects.all()


@register_model_view(ClosureCableEntry, "bulk_delete", path="delete", detail=False)
class ClosureCableEntryBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete closure cable entries."""

    queryset = ClosureCableEntry.objects.all()
    filterset = ClosureCableEntryFilterSet
    table = ClosureCableEntryTable


# ---------------------------------------------------------------------------
# SplicePlanEntry
# ---------------------------------------------------------------------------


@register_model_view(SplicePlanEntry, "list", path="", detail=False)
class SplicePlanEntryListView(generic.ObjectListView):
    """List all splice plan entries."""

    queryset = SplicePlanEntry.objects.select_related("plan", "tray", "fiber_a", "fiber_b").prefetch_related(
        "fiber_a__fiber_strands_a__fiber_cable__cable",
        "fiber_a__fiber_strands_b__fiber_cable__cable",
        "fiber_b__fiber_strands_a__fiber_cable__cable",
        "fiber_b__fiber_strands_b__fiber_cable__cable",
    )
    table = SplicePlanEntryTable
    actions = (AddObject, BulkExport, BulkDelete)
    filterset = SplicePlanEntryFilterSet
    filterset_form = SplicePlanEntryFilterForm


@register_model_view(SplicePlanEntry)
class SplicePlanEntryView(generic.ObjectView):
    """Display a single splice plan entry."""

    queryset = SplicePlanEntry.objects.all()


@register_model_view(SplicePlanEntry, "add", detail=False)
@register_model_view(SplicePlanEntry, "edit")
class SplicePlanEntryEditView(generic.ObjectEditView):
    """Handle splice plan entry creation and editing."""

    queryset = SplicePlanEntry.objects.all()
    form = SplicePlanEntryForm


@register_model_view(SplicePlanEntry, "delete")
class SplicePlanEntryDeleteView(generic.ObjectDeleteView):
    """Delete a splice plan entry."""

    queryset = SplicePlanEntry.objects.all()


@register_model_view(SplicePlanEntry, "bulk_delete", path="delete", detail=False)
class SplicePlanEntryBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete splice plan entries."""

    queryset = SplicePlanEntry.objects.all()
    filterset = SplicePlanEntryFilterSet
    table = SplicePlanEntryTable


# ---------------------------------------------------------------------------
# SpliceProject
# ---------------------------------------------------------------------------


@register_model_view(SpliceProject, "list", path="", detail=False)
class SpliceProjectListView(generic.ObjectListView):
    """List all splice projects."""

    queryset = SpliceProject.objects.prefetch_related("tags").annotate(plan_count=models.Count("plans"))
    table = SpliceProjectTable
    actions = (AddObject, BulkExport, BulkDelete)
    filterset = SpliceProjectFilterSet
    filterset_form = SpliceProjectFilterForm


@register_model_view(SpliceProject)
class SpliceProjectView(generic.ObjectView):
    """Display a single splice project with its plans."""

    queryset = SpliceProject.objects.all()

    def get_extra_context(self, request, instance):
        plans_table = SplicePlanTable(instance.plans.select_related("project", "closure").with_counts())
        plans_table.configure(request)
        return {"plans_table": plans_table}


@register_model_view(SpliceProject, "add", detail=False)
@register_model_view(SpliceProject, "edit")
class SpliceProjectEditView(generic.ObjectEditView):
    """Handle splice project creation and editing."""

    queryset = SpliceProject.objects.all()
    form = SpliceProjectForm


@register_model_view(SpliceProject, "delete")
class SpliceProjectDeleteView(generic.ObjectDeleteView):
    """Delete a splice project."""

    queryset = SpliceProject.objects.all()


@register_model_view(SpliceProject, "bulk_delete", path="delete", detail=False)
class SpliceProjectBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete splice projects."""

    queryset = SpliceProject.objects.all()
    filterset = SpliceProjectFilterSet
    table = SpliceProjectTable


# ---------------------------------------------------------------------------
# TrayProfile
# ---------------------------------------------------------------------------


@register_model_view(TrayProfile, "list", path="", detail=False)
class TrayProfileListView(generic.ObjectListView):
    """List all tray profiles."""

    queryset = TrayProfile.objects.select_related("module_type")
    table = TrayProfileTable
    filterset = TrayProfileFilterSet
    filterset_form = TrayProfileFilterForm


@register_model_view(TrayProfile)
class TrayProfileView(generic.ObjectView):
    """Display a single tray profile."""

    queryset = TrayProfile.objects.select_related("module_type")


@register_model_view(TrayProfile, "add", detail=False)
@register_model_view(TrayProfile, "edit")
class TrayProfileEditView(generic.ObjectEditView):
    """Handle tray profile creation and editing."""

    queryset = TrayProfile.objects.all()
    form = TrayProfileForm


@register_model_view(TrayProfile, "delete")
class TrayProfileDeleteView(generic.ObjectDeleteView):
    """Handle tray profile deletion."""

    queryset = TrayProfile.objects.all()


@register_model_view(TrayProfile, "bulk_import", path="import", detail=False)
class TrayProfileBulkImportView(generic.BulkImportView):
    """Handle bulk import of tray profiles."""

    queryset = TrayProfile.objects.all()
    model_form = TrayProfileImportForm


@register_model_view(TrayProfile, "bulk_edit", path="edit", detail=False)
class TrayProfileBulkEditView(generic.BulkEditView):
    """Handle bulk editing of tray profiles."""

    queryset = TrayProfile.objects.select_related("module_type")
    filterset = TrayProfileFilterSet
    table = TrayProfileTable
    form = TrayProfileBulkEditForm


@register_model_view(TrayProfile, "bulk_delete", path="delete", detail=False)
class TrayProfileBulkDeleteView(generic.BulkDeleteView):
    """Handle bulk deletion of tray profiles."""

    queryset = TrayProfile.objects.select_related("module_type")
    filterset = TrayProfileFilterSet
    table = TrayProfileTable


# ---------------------------------------------------------------------------
# TubeAssignment
# ---------------------------------------------------------------------------


@register_model_view(TubeAssignment, "list", path="", detail=False)
class TubeAssignmentListView(generic.ObjectListView):
    """List all tube assignments."""

    queryset = TubeAssignment.objects.select_related("closure", "tray", "buffer_tube")
    table = TubeAssignmentTable
    filterset = TubeAssignmentFilterSet
    filterset_form = TubeAssignmentFilterForm


@register_model_view(TubeAssignment)
class TubeAssignmentView(generic.ObjectView):
    """Display a single tube assignment."""

    queryset = TubeAssignment.objects.select_related("closure", "tray", "buffer_tube")

    def get_extra_context(self, request, instance):
        return {"tray_util": tray_utilization(instance.closure).get(instance.tray_id)}


@register_model_view(TubeAssignment, "add", detail=False)
@register_model_view(TubeAssignment, "edit")
class TubeAssignmentEditView(generic.ObjectEditView):
    """Handle tube assignment creation and editing."""

    queryset = TubeAssignment.objects.all()
    form = TubeAssignmentForm


@register_model_view(TubeAssignment, "delete")
class TubeAssignmentDeleteView(generic.ObjectDeleteView):
    """Handle tube assignment deletion."""

    queryset = TubeAssignment.objects.all()


@register_model_view(TubeAssignment, "bulk_import", path="import", detail=False)
class TubeAssignmentBulkImportView(generic.BulkImportView):
    """Handle bulk import of tube assignments."""

    queryset = TubeAssignment.objects.all()
    model_form = TubeAssignmentImportForm


@register_model_view(TubeAssignment, "bulk_edit", path="edit", detail=False)
class TubeAssignmentBulkEditView(generic.BulkEditView):
    """Handle bulk editing of tube assignments."""

    queryset = TubeAssignment.objects.select_related("closure", "tray", "buffer_tube")
    filterset = TubeAssignmentFilterSet
    table = TubeAssignmentTable
    form = TubeAssignmentBulkEditForm


@register_model_view(TubeAssignment, "bulk_delete", path="delete", detail=False)
class TubeAssignmentBulkDeleteView(generic.BulkDeleteView):
    """Handle bulk deletion of tube assignments."""

    queryset = TubeAssignment.objects.select_related("closure", "tray", "buffer_tube")
    filterset = TubeAssignmentFilterSet
    table = TubeAssignmentTable


# ---------------------------------------------------------------------------
# SlackLoop
# ---------------------------------------------------------------------------


@register_model_view(SlackLoop, "list", path="", detail=False)
class SlackLoopListView(generic.ObjectListView):
    """List all slack loops."""

    queryset = SlackLoop.objects.prefetch_related("fiber_cable", "site", "location", "tags")
    table = SlackLoopTable
    filterset = SlackLoopFilterSet
    filterset_form = SlackLoopFilterForm


@register_model_view(SlackLoop)
class SlackLoopView(generic.ObjectView):
    """Display a single slack loop."""

    queryset = SlackLoop.objects.all()


@register_model_view(SlackLoop, "add", detail=False)
@register_model_view(SlackLoop, "edit")
class SlackLoopEditView(generic.ObjectEditView):
    """Handle slack loop creation and editing."""

    queryset = SlackLoop.objects.all()
    form = SlackLoopForm


@register_model_view(SlackLoop, "delete")
class SlackLoopDeleteView(generic.ObjectDeleteView):
    """Delete a slack loop."""

    queryset = SlackLoop.objects.all()


@register_model_view(SlackLoop, "bulk_import", path="import", detail=False)
class SlackLoopBulkImportView(generic.BulkImportView):
    """Bulk import slack loops from CSV."""

    queryset = SlackLoop.objects.all()
    model_form = SlackLoopImportForm


@register_model_view(SlackLoop, "bulk_edit", path="edit", detail=False)
class SlackLoopBulkEditView(generic.BulkEditView):
    """Bulk edit slack loops."""

    queryset = SlackLoop.objects.all()
    filterset = SlackLoopFilterSet
    table = SlackLoopTable
    form = SlackLoopBulkEditForm


@register_model_view(SlackLoop, "bulk_delete", path="delete", detail=False)
class SlackLoopBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete slack loops."""

    queryset = SlackLoop.objects.all()
    filterset = SlackLoopFilterSet
    table = SlackLoopTable


# ---------------------------------------------------------------------------
# FiberFault
# ---------------------------------------------------------------------------

# strand_count tells whole-cable faults (0) apart from strand-level ones in FiberFaultTable.
FIBER_FAULT_QUERYSET = FiberFault.objects.prefetch_related("fiber_cable", "tags").annotate(
    strand_count=Count("strands", distinct=True)
)


@register_model_view(FiberFault, "list", path="", detail=False)
class FiberFaultListView(generic.ObjectListView):
    """List all fiber faults."""

    queryset = FIBER_FAULT_QUERYSET
    table = FiberFaultTable
    filterset = FiberFaultFilterSet
    filterset_form = FiberFaultFilterForm


@register_model_view(FiberFault)
class FiberFaultView(generic.ObjectView):
    """Display a single fiber fault."""

    queryset = FiberFault.objects.all()

    def get_extra_context(self, request, instance):
        """Add the route segment holding the fault's distance, or why it cannot be placed."""
        place = place_on_route(instance)
        segment = place and place.segment_pk and pathways_compat.cable_segment(place.segment_pk)
        cable_url = instance.fiber_cable.cable.get_absolute_url()
        return {
            "route_place": place,
            "route_segment": segment,
            "segment_map_url": segment and f"{cable_url}route-map/?segment={segment.pk}",
            "closure_map_url": instance.located_at and pathways_compat.site_map_url(instance.located_at),
        }


class FiberFaultMapSegmentsView(LoginRequiredMixin, View):
    """GeoJSON of located fault segments for the netbox-pathways map layers."""

    def get(self, request):
        return JsonResponse(
            fault_segment_features(
                request.user,
                located_at_status=request.GET.get("located_at_status", ""),
                bbox=parse_bbox(request.GET.get("bbox")),
            )
        )


class FaultLocationActionView(LoginRequiredMixin, View):
    """Apply one location change to a fault from its page, then return there with the outcome."""

    change = None  # staticmethod(fault) -> bool: whether the fault's location status allowed the change
    success_message = None
    refusal_message = None

    def post(self, request, pk):
        fault = fault_to_change(request.user, pk)
        if self.change(fault):
            messages.success(request, self.success_message)
        else:
            messages.error(request, self.refusal_message)
        return redirect(fault.get_absolute_url())


@register_model_view(FiberFault, "confirm_location", path="confirm-location")
class FiberFaultConfirmLocationView(FaultLocationActionView):
    """Confirm the estimated location of a fault."""

    change = staticmethod(confirm_estimate)
    success_message = _("Confirmed the fault location.")
    refusal_message = _("There is no estimated location to confirm.")


@register_model_view(FiberFault, "reestimate", path="re-estimate")
class FiberFaultReestimateView(FaultLocationActionView):
    """Estimate the location of a fault again from its evidence and the cable's current route."""

    change = staticmethod(reestimate)
    success_message = _("Re-estimated the fault location.")
    refusal_message = _("A confirmed location is not re-estimated; clear it first.")


@register_model_view(FiberFault, "add", detail=False)
@register_model_view(FiberFault, "edit")
class FiberFaultEditView(generic.ObjectEditView):
    """Handle fiber fault creation and editing."""

    queryset = FiberFault.objects.all()
    form = FiberFaultForm


@register_model_view(FiberFault, "delete")
class FiberFaultDeleteView(generic.ObjectDeleteView):
    """Delete a fiber fault."""

    queryset = FiberFault.objects.all()


@register_model_view(FiberFault, "bulk_import", path="import", detail=False)
class FiberFaultBulkImportView(generic.BulkImportView):
    """Bulk import whole-cable fiber faults from CSV."""

    queryset = FiberFault.objects.all()
    model_form = FiberFaultImportForm


@register_model_view(FiberFault, "bulk_edit", path="edit", detail=False)
class FiberFaultBulkEditView(generic.BulkEditView):
    """Bulk edit fiber faults."""

    queryset = FIBER_FAULT_QUERYSET
    filterset = FiberFaultFilterSet
    table = FiberFaultTable
    form = FiberFaultBulkEditForm


@register_model_view(FiberFault, "bulk_delete", path="delete", detail=False)
class FiberFaultBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete fiber faults."""

    queryset = FIBER_FAULT_QUERYSET
    filterset = FiberFaultFilterSet
    table = FiberFaultTable


# ---------------------------------------------------------------------------
# Insert Slack Loop into Closure
# ---------------------------------------------------------------------------


def insert_slack_loop_into_closure(slack_loop, closure, a_side_rear_ports, b_side_rear_ports, express_strand_positions):
    """Split a cable at a slack loop location and connect both halves through a closure."""
    old_fiber_cable = slack_loop.fiber_cable
    old_cable = old_fiber_cable.cable
    fct = old_fiber_cable.fiber_cable_type
    old_metadata = {
        "serial_number": old_fiber_cable.serial_number,
        "install_date": old_fiber_cable.install_date,
        "notes": old_fiber_cable.notes,
    }

    # Capture actual endpoint objects (survive cable deletion)
    old_a_terms = list(old_cable.a_terminations)
    old_b_terms = list(old_cable.b_terminations)
    old_cable_attrs = {
        "type": old_cable.type,
        "status": old_cable.status,
        "label": old_cable.label,
        "color": old_cable.color,
    }

    with transaction.atomic():
        # Snapshot for change logging
        old_cable.snapshot()

        # Circuits riding this cable are re-routed over the two halves and the new splices.
        riding = {
            assignment.circuit
            for assignment in protecting_assignments(
                "fiber_strand", old_fiber_cable.fiber_strands.values_list("pk", flat=True)
            ).select_related("circuit")
        }

        # Delete old cable (cascades FiberCable, strands, etc.); the authorization below covers the circuits
        with fms_protection_bypass():
            old_cable.delete()

        # Create Cable A (original A-side -> closure)
        cable_a = Cable(a_terminations=old_a_terms, b_terminations=a_side_rear_ports, **old_cable_attrs)
        cable_a.save()

        # Create Cable B (closure -> original B-side)
        cable_b = Cable(a_terminations=b_side_rear_ports, b_terminations=old_b_terms, **old_cable_attrs)
        cable_b.save()

        # Create FiberCable instances (auto-instantiates strands)
        fc_a = FiberCable.objects.create(cable=cable_a, fiber_cable_type=fct, **old_metadata)
        fc_b = FiberCable.objects.create(cable=cable_b, fiber_cable_type=fct, **old_metadata)

        # Create/get SplicePlan
        plan, _ = SplicePlan.objects.get_or_create(
            closure=closure,
            defaults={"name": f"Plan for {closure.name}"},
        )

        # The authorization lets the next analysis of each riding circuit accept the new hops. The source is
        # the splice plan that joins the two halves; it outlives the slack loop deleted below.
        for circuit in riding:
            authorize_route_change(circuit, plan)

        # Find FrontPorts mapped to our RearPorts via PortMapping
        a_front_ports = list(
            FrontPort.objects.filter(mappings__rear_port__in=a_side_rear_ports).order_by("mappings__rear_port_position")
        )
        b_front_ports = list(
            FrontPort.objects.filter(mappings__rear_port__in=b_side_rear_ports).order_by("mappings__rear_port_position")
        )

        # Create SplicePlanEntries
        tray = a_front_ports[0].module if a_front_ports and a_front_ports[0].module else None
        entries = []
        for i, (fp_a, fp_b) in enumerate(zip(a_front_ports, b_front_ports, strict=False)):
            strand_pos = i + 1
            entry_tray = fp_a.module or tray
            entries.append(
                SplicePlanEntry(
                    plan=plan,
                    tray=entry_tray,
                    fiber_a=fp_a,
                    fiber_b=fp_b,
                    is_express=strand_pos in express_strand_positions,
                )
            )
        SplicePlanEntry.objects.bulk_create(entries)

        # Create ClosureCableEntry records
        ClosureCableEntry.objects.create(closure=closure, fiber_cable=fc_a)
        ClosureCableEntry.objects.create(closure=closure, fiber_cable=fc_b)

        # Delete the SlackLoop
        slack_loop.delete()

    return cable_a, cable_b, fc_a, fc_b, plan


@register_model_view(SlackLoop, "insert")
class SlackLoopInsertView(LoginRequiredMixin, View):
    """Insert a slack loop into a splice closure by splitting the cable."""

    def get(self, request, pk):
        """Render the slack loop insertion form."""
        slack_loop = get_object_or_404(SlackLoop, pk=pk)
        form = InsertSlackLoopForm()
        return render(request, "netbox_fms/slackloop_insert.html", {"object": slack_loop, "form": form})

    def post(self, request, pk):
        """Process the slack loop insertion, splitting the cable at the closure."""
        slack_loop = get_object_or_404(SlackLoop, pk=pk)
        form = InsertSlackLoopForm(request.POST)
        if form.is_valid():
            try:
                cable_a, cable_b, fc_a, fc_b, plan = insert_slack_loop_into_closure(
                    slack_loop=slack_loop,
                    closure=form.cleaned_data["closure"],
                    a_side_rear_ports=list(form.cleaned_data["a_side_rear_ports"]),
                    b_side_rear_ports=list(form.cleaned_data["b_side_rear_ports"]),
                    express_strand_positions=form.cleaned_data["express_strand_positions"],
                )
                messages.success(request, f"Slack loop inserted into {form.cleaned_data['closure']}.")
                return redirect(plan.get_absolute_url())
            except Exception as e:
                messages.error(request, f"Failed to insert slack loop: {e}")
        return render(request, "netbox_fms/slackloop_insert.html", {"object": slack_loop, "form": form})


# ---------------------------------------------------------------------------
# FiberCircuit
# ---------------------------------------------------------------------------


@register_model_view(FiberCircuit, "list", path="", detail=False)
class FiberCircuitListView(generic.ObjectListView):
    """List all fiber circuits."""

    queryset = FiberCircuit.objects.select_related("tenant").annotate(
        path_count=Count("paths", filter=Q(paths__active=True))
    )
    table = FiberCircuitTable
    filterset = FiberCircuitFilterSet
    filterset_form = FiberCircuitFilterForm
    template_name = "netbox_fms/fibercircuit_list.html"


@register_model_view(FiberCircuit)
class FiberCircuitView(generic.ObjectView):
    """Display a single fiber circuit with its paths."""

    queryset = FiberCircuit.objects.all()

    def get_extra_context(self, request, instance):
        # An assignment shows its fiber path and the path's end ports, so both must be viewable.
        paths = (
            instance.paths.restrict(request.user, "view")
            .filter(strand_path__in=FiberStrandPath.objects.restrict(request.user, "view"))
            .select_related("strand_path__end_a_port", "strand_path__end_b_port")
            .order_by("position")
        )
        return {"paths": paths, "broken_diffs": broken_assignment_diffs(request.user, instance, paths)}


@register_model_view(FiberCircuit, "add", detail=False)
@register_model_view(FiberCircuit, "edit")
class FiberCircuitEditView(generic.ObjectEditView):
    """Handle fiber circuit creation and editing."""

    queryset = FiberCircuit.objects.all()
    form = FiberCircuitForm


@register_model_view(FiberCircuit, "delete")
class FiberCircuitDeleteView(generic.ObjectDeleteView):
    """Delete a fiber circuit."""

    queryset = FiberCircuit.objects.all()


@register_model_view(FiberCircuit, "bulk_import", path="import", detail=False)
class FiberCircuitBulkImportView(generic.BulkImportView):
    """Bulk import fiber circuits from CSV."""

    queryset = FiberCircuit.objects.all()
    model_form = FiberCircuitImportForm


@register_model_view(FiberCircuit, "bulk_edit", path="edit", detail=False)
class FiberCircuitBulkEditView(generic.BulkEditView):
    """Bulk edit fiber circuits."""

    queryset = FiberCircuit.objects.all()
    filterset = FiberCircuitFilterSet
    table = FiberCircuitTable
    form = FiberCircuitBulkEditForm


@register_model_view(FiberCircuit, "bulk_delete", path="delete", detail=False)
class FiberCircuitBulkDeleteView(generic.BulkDeleteView):
    """Bulk delete fiber circuits."""

    queryset = FiberCircuit.objects.all()
    filterset = FiberCircuitFilterSet
    table = FiberCircuitTable


@register_model_view(FiberCircuitPath, "list", path="", detail=False)
class FiberCircuitPathListView(generic.ObjectListView):
    """List all fiber circuit paths."""

    queryset = FiberCircuitPath.objects.select_related("circuit", "strand_path")
    table = FiberCircuitPathTable
    actions = (BulkExport,)
    filterset = FiberCircuitPathFilterSet
    filterset_form = FiberCircuitPathFilterForm


@register_model_view(FiberCircuitPath)
class FiberCircuitPathView(generic.ObjectView):
    """Display a single assignment."""

    queryset = FiberCircuitPath.objects.select_related("circuit", "strand_path")

    def get_extra_context(self, request, instance):
        return {"broken_diffs": broken_assignment_diffs(request.user, instance.circuit, [instance])}


@register_model_view(FiberCircuitPath, "edit")
class FiberCircuitPathEditView(generic.ObjectEditView):
    """Edit the measured optical parameters of an assignment."""

    queryset = FiberCircuitPath.objects.all()
    form = FiberCircuitPathForm


@register_model_view(FiberCircuitPath, "delete")
class FiberCircuitPathDeleteView(generic.ObjectDeleteView):
    """Delete an assignment, releasing its fiber path."""

    queryset = FiberCircuitPath.objects.all()


@register_model_view(FiberStrandPath, "list", path="", detail=False)
class FiberStrandPathListView(generic.ObjectListView):
    """Analyzed fiber paths (read-only: the analysis job is the only writer)."""

    queryset = FiberStrandPath.objects.select_related("end_a_port__device", "end_b_port__device")
    table = FiberStrandPathTable
    filterset = FiberStrandPathFilterSet
    filterset_form = FiberStrandPathFilterForm
    actions = ()

    def get_queryset(self, request):
        """Hop counts, and the active assignments the user may see (the circuit is linked, so it must be viewable)."""
        assignments = (
            FiberCircuitPath.objects.restrict(request.user, "view")
            .filter(active=True, circuit__in=FiberCircuit.objects.restrict(request.user, "view"))
            .select_related("circuit")
        )
        return (
            super()
            .get_queryset(request)
            .annotate(hop_count=Count("hops", distinct=True))
            .prefetch_related(Prefetch("assignments", queryset=assignments, to_attr="visible_assignments"))
        )


def _cell(visible, ref_id):
    """(object, hidden) for a reference: hidden when it points at something the user may not view."""
    return visible.get(ref_id), ref_id is not None and ref_id not in visible


def _hop_rows(user, hops):
    """The hops of a path with every referenced strand, cable and provider circuit restricted to the user."""

    def cable_id(hop):
        return hop.strand.fiber_cable.cable_id if hop.strand_id else hop.cable_id

    strands = visible_by_pk(user, FiberStrand.objects, (hop.strand_id for hop in hops))
    cables = visible_by_pk(user, Cable.objects, (cable_id(hop) for hop in hops))
    circuits = visible_by_pk(user, Circuit.objects, (hop.provider_circuit_id for hop in hops))
    rows = []
    for hop in hops:
        row = {"position": hop.position}
        for key, visible, ref_id in (
            ("strand", strands, hop.strand_id),
            ("cable", cables, cable_id(hop)),
            ("provider_circuit", circuits, hop.provider_circuit_id),
        ):
            row[key], row[f"{key}_hidden"] = _cell(visible, ref_id)
        rows.append(row)
    return rows


def _end_cells(user, path):
    """The two end ports of a path and their devices, hidden where the user may not view them."""
    ports = visible_by_pk(user, FrontPort.objects, (path.end_a_port_id, path.end_b_port_id))
    devices = visible_by_pk(user, Device.objects, (port.device_id for port in ports.values()))
    cells = {}
    for side in ("a", "b"):
        port, hidden = _cell(ports, getattr(path, f"end_{side}_port_id"))
        cells[f"end_{side}_port"], cells[f"end_{side}_hidden"] = port, hidden
        cells[f"end_{side}_device"] = devices.get(port.device_id) if port else None
        cells[f"end_{side}_device_hidden"] = port is not None and port.device_id not in devices
    return cells


@register_model_view(FiberStrandPath)
class FiberStrandPathView(generic.ObjectView):
    """One analyzed fiber path with its hops and assignments."""

    queryset = FiberStrandPath.objects.all()

    def get_extra_context(self, request, instance):
        # Assignments link their circuits, so both the assignment and the
        # circuit must be ones the requesting user may view; hops and ends
        # likewise show only the references the user may view.
        assignments = (
            instance.assignments.restrict(request.user, "view")
            .filter(circuit__in=FiberCircuit.objects.restrict(request.user, "view"))
            .select_related("circuit")
        )
        hops = list(instance.hops.select_related("strand__fiber_cable"))
        return {
            "hop_rows": _hop_rows(request.user, hops),
            "assignments": assignments,
            **_end_cells(request.user, instance),
        }


@register_model_view(PathAnomaly, "list", path="", detail=False)
class PathAnomalyListView(generic.ObjectListView):
    """Plant shapes the analysis refused to trace (read-only)."""

    queryset = PathAnomaly.objects.select_related("strand", "front_port")
    table = PathAnomalyTable
    filterset = PathAnomalyFilterSet
    filterset_form = PathAnomalyFilterForm
    actions = ()


@register_model_view(PathAnalysisQueue, "list", path="", detail=False)
class PathAnalysisQueueListView(generic.ObjectListView):
    """Devices waiting for the next analysis run (read-only)."""

    queryset = PathAnalysisQueue.objects.select_related("device")
    table = PathAnalysisQueueTable
    filterset = PathAnalysisQueueFilterSet
    filterset_form = PathAnalysisQueueFilterForm
    actions = ()


# ---------------------------------------------------------------------------
# Assign fibers and the circuit wizard (both on the shared picker)
# ---------------------------------------------------------------------------


def group_state(group):
    """The session-safe form of a picker group."""
    return {
        "route_key": group.route_key,
        "path_ids": group.path_ids,
        "is_contiguous": group.is_contiguous,
        "crosses_damaged_cable": group.crosses_damaged_cable,
        "hop_count": group.hop_count,
        "lowest_position": group.lowest_position,
    }


def _group_row(state, paths):
    """What the templates show per group: the group facts plus its paths."""
    return {**state, "paths": paths, "path_ids_csv": ",".join(str(pk) for pk in state["path_ids"])}


def _group_rows(groups):
    return [_group_row(group_state(group), group.paths) for group in groups]


def _rows_from_state(user, state_groups):
    """Rows for stored groups, re-fetching their paths through the user's view permission."""
    by_pk = visible_by_pk(user, FiberStrandPath.objects, (pk for group in state_groups for pk in group["path_ids"]))
    return [_group_row(group, [by_pk[pk] for pk in group["path_ids"] if pk in by_pk]) for group in state_groups]


@register_model_view(FiberCircuit, "assign")
class FiberCircuitAssignView(LoginRequiredMixin, View):
    """Assign fibers to an existing circuit through the shared picker."""

    template_name = "netbox_fms/fibercircuit_assign.html"

    def _circuit(self, request, pk):
        circuit = circuit_to_change(request.user, pk)
        require_assign_permission(request.user)
        return circuit

    def _render(self, request, circuit, form, groups=None):
        allow_incomplete = form.is_bound and form.is_valid() and form.cleaned_data["allow_incomplete"]
        context = {"object": circuit, "form": form, "groups": groups, "allow_incomplete": allow_incomplete}
        return render(request, self.template_name, context)

    def get(self, request, pk):
        circuit = self._circuit(request, pk)
        return self._render(request, circuit, AssignFibersForm(user=request.user))

    def post(self, request, pk):
        circuit = self._circuit(request, pk)
        if request.POST.get("action") == "assign":
            return self._assign(request, circuit)
        form = AssignFibersForm(request.POST, user=request.user)
        groups = None
        if form.is_valid():
            remaining = circuit.strand_count - circuit.paths.filter(active=True).count()
            if remaining <= 0:
                messages.error(request, _("This circuit already has all its fiber paths assigned."))
            else:
                found = find_assignable_path_groups(
                    remaining, circuit_status=circuit.status, **picker_kwargs(form.cleaned_data)
                )
                groups = _group_rows(viewable_groups(found, request.user))
        return self._render(request, circuit, form, groups)

    def _assign(self, request, circuit):
        selection = AssignFibersSelectionForm(request.POST)
        if selection.is_valid():
            try:
                paths = visible_paths(request.user, selection.cleaned_data["strand_paths"])
                assigned = assign_paths_for(
                    request.user, circuit, paths, allow_incomplete=selection.cleaned_data["allow_incomplete"]
                )
            except ValidationError as exc:
                messages.error(request, "; ".join(exc.messages))
            else:
                messages.success(request, _("Assigned {count} fiber path(s).").format(count=len(assigned)))
                return redirect(circuit.get_absolute_url())
        else:
            messages.error(request, "; ".join(m for errors in selection.errors.values() for m in errors))
        return redirect(reverse("plugins:netbox_fms:fibercircuit_assign", args=[circuit.pk]))


@register_model_view(FiberCircuit, "acknowledge_route", path="acknowledge-route")
class FiberCircuitAcknowledgeRouteView(LoginRequiredMixin, View):
    """Accept the current hops of a circuit's broken assignments."""

    def post(self, request, pk):
        circuit = circuit_to_change(request.user, pk)
        count = acknowledge_route_for(request.user, circuit)
        messages.success(request, _("Acknowledged the route of {count} assignment(s).").format(count=count))
        return redirect(circuit.get_absolute_url())


@register_model_view(FiberCircuit, "wizard", detail=False)
class CircuitWizardView(LoginRequiredMixin, View):
    """Four-step htmx wizard: basics, picker filters, pick a route group, create and assign in one transaction."""

    SESSION_KEY = "circuit_wizard"
    SESSION_TTL = 3600  # 1 hour

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            require_assign_permission(request.user)
            if not request.user.has_perm("netbox_fms.add_fibercircuit"):
                raise PermissionDenied("Creating a circuit requires add_fibercircuit.")
        return super().dispatch(request, *args, **kwargs)

    def _get_state(self, request):
        state = request.session.get(self.SESSION_KEY, {})
        if state and time.time() - state.get("timestamp", 0) > self.SESSION_TTL:
            request.session.pop(self.SESSION_KEY, None)
            return {}
        return state

    def _set_state(self, request, state):
        state["timestamp"] = time.time()
        request.session[self.SESSION_KEY] = state
        request.session.modified = True

    def _clear_state(self, request):
        request.session.pop(self.SESSION_KEY, None)

    def get(self, request):
        if request.GET.get("restart"):
            self._clear_state(request)
            return redirect("plugins:netbox_fms:fibercircuit_wizard")
        state = self._get_state(request)
        return self._render_step(request, state.get("step", 1), state)

    def post(self, request):
        state = self._get_state(request)
        step = state.get("step", 1)
        if "_back" in request.POST and step > 1:
            state["step"] = step - 1
            self._set_state(request, state)
            return self._render_step(request, step - 1, state)
        return getattr(self, f"_process_step{step}")(request, state)

    def _render_step(self, request, step, state, form=None, wizard_error=None):
        ctx = {"state": state, "current_step": step, "wizard_error": wizard_error}
        if step == 1:
            ctx["form"] = form or CircuitWizardStep1Form(
                initial={key: state.get(key) for key in ("name", "cid", "strand_count", "status", "tenant")},
                user=request.user,
            )
        elif step == 2:
            ctx["form"] = form or AssignFibersForm(user=request.user)
        elif step == 3:
            ctx["groups"] = _rows_from_state(request.user, state["groups"])
        else:
            ctx["group"] = _rows_from_state(request.user, [state["groups"][state["selected_group"]]])[0]
            ctx["status_label"] = dict(FiberCircuitStatusChoices.CHOICES)[state["status"]]
        template = f"netbox_fms/htmx/circuit_wizard_step{step}.html"
        if request.headers.get("HX-Request"):
            return render(request, template, ctx)
        return render(request, "netbox_fms/circuit_wizard.html", {**ctx, "step_template": template})

    def _process_step1(self, request, state):
        form = CircuitWizardStep1Form(request.POST, user=request.user)
        if not form.is_valid():
            return self._render_step(request, 1, state, form=form)
        state.update({"step": 2, **{k: (v.pk if hasattr(v, "pk") else v) for k, v in form.cleaned_data.items()}})
        self._set_state(request, state)
        return self._render_step(request, 2, state)

    def _process_step2(self, request, state):
        form = AssignFibersForm(request.POST, user=request.user)
        if not form.is_valid():
            return self._render_step(request, 2, state, form=form)
        found = find_assignable_path_groups(
            state["strand_count"], circuit_status=state["status"], **picker_kwargs(form.cleaned_data)
        )
        groups = viewable_groups(found, request.user)
        if not groups:
            messages.error(request, _("No assignable fiber paths match these filters."))
            return self._render_step(request, 2, state, form=form)
        state.update(
            {
                "step": 3,
                "allow_incomplete": form.cleaned_data["allow_incomplete"],
                "groups": [group_state(group) for group in groups[:50]],
            }
        )
        self._set_state(request, state)
        return self._render_step(request, 3, state)

    def _process_step3(self, request, state):
        try:
            index = int(request.POST.get("selected_group", 0))
        except ValueError:
            index = -1
        if not 0 <= index < len(state["groups"]):
            messages.error(request, _("Invalid route selection."))
            return self._render_step(request, 3, state)
        state.update({"step": 4, "selected_group": index})
        self._set_state(request, state)
        return self._render_step(request, 4, state)

    def _process_step4(self, request, state):
        path_ids = state["groups"][state["selected_group"]]["path_ids"]
        try:
            paths = visible_paths(request.user, path_ids)
            with transaction.atomic():
                circuit = FiberCircuit.objects.create(
                    name=state["name"],
                    cid=state.get("cid") or "",
                    status=state["status"],
                    strand_count=state["strand_count"],
                    tenant_id=state.get("tenant"),
                )
                if not FiberCircuit.objects.restrict(request.user, "add").filter(pk=circuit.pk).exists():
                    raise PermissionDenied("This circuit is outside your add permission on fiber circuits.")
                assign_paths_for(request.user, circuit, paths, allow_incomplete=state["allow_incomplete"])
        except ValidationError as exc:
            error = "; ".join(exc.messages)
            messages.error(request, _("Could not assign the fiber paths: {error}").format(error=error))
            return self._render_step(request, 4, state, wizard_error=error)
        self._clear_state(request)
        messages.success(
            request,
            _('Circuit "{name}" created with {count} fiber path(s).').format(name=circuit.name, count=len(paths)),
        )
        return redirect(circuit.get_absolute_url())


# ---------------------------------------------------------------------------
# Splice Editor
# ---------------------------------------------------------------------------


#: Splice plan statuses in the order the editor prefers to load them. Drafts
#: are the only editable plans, so they come first; the remaining statuses
#: rank by how close they still are to the work being done in the field.
PLAN_SELECTION_ORDER = (
    SplicePlanStatusChoices.DRAFT,
    SplicePlanStatusChoices.PENDING_APPROVAL,
    SplicePlanStatusChoices.APPROVED,
    SplicePlanStatusChoices.ARCHIVED,
)


def _closure_plans(closure):
    """Return the closure's splice plans, most editable first and oldest first within a status."""
    ranking = Case(
        *[When(status=status, then=Value(rank)) for rank, status in enumerate(PLAN_SELECTION_ORDER)],
        default=Value(len(PLAN_SELECTION_ORDER)),
        output_field=IntegerField(),
    )
    return SplicePlan.objects.filter(closure=closure).annotate(_status_rank=ranking).order_by("_status_rank", "pk")


def _select_closure_plan(closure, requested_id=None):
    """
    Return the splice plan an editor should load for a closure.

    A requested plan id must belong to this closure; anything else is a 404
    rather than a silent fall back, so a stale or copied link cannot drop the
    operator into a different closure's plan. Without an explicit request the
    highest-ranked plan wins: a draft when one exists, otherwise the most
    relevant non-draft plan, and None when the closure has no plans at all.
    """
    plans = _closure_plans(closure)
    if requested_id:
        try:
            requested_pk = int(requested_id)
        except (TypeError, ValueError) as exc:
            raise Http404("Invalid splice plan id") from exc
        return get_object_or_404(plans, pk=requested_pk)
    return plans.first()


def _closure_plan_counts(closure):
    """Count all and draft splice plans for a closure, for editor preflight warnings."""
    counts = SplicePlan.objects.filter(closure=closure).aggregate(
        total=Count("pk"),
        draft=Count("pk", filter=Q(status=SplicePlanStatusChoices.DRAFT)),
    )
    return {
        "closure_plan_count": counts["total"],
        "closure_draft_plan_count": counts["draft"],
    }


@register_model_view(SplicePlan, "splice_editor", path="editor")
class SpliceEditorView(generic.ObjectView):
    """Visual splice editor tab on a SplicePlan detail page."""

    queryset = SplicePlan.objects.all()
    tab = ViewTab(
        label=_("Visual Editor"),
        weight=500,
    )

    def get_template_name(self):
        """Return the splice editor template."""
        return "netbox_fms/splice_editor.html"

    def get_extra_context(self, request, instance):
        """Return context for the splice editor."""
        return {
            "context_mode": "plan-edit",
            "is_readonly": not instance.is_editable,
            **_closure_plan_counts(instance.closure),
        }


# ---------------------------------------------------------------------------
# Device tab: Splice Editor injected on dcim.Device detail pages
# ---------------------------------------------------------------------------


def _device_has_modules_or_fiber_cables(device):
    """Return True if device has modules (trays) or FiberCable terminations."""
    if device.modules.exists():
        return True
    cable_ids = device_cable_ids(device.pk)
    return FiberCable.objects.filter(cable_id__in=cable_ids).exists()


def _build_cable_rows(device):
    """Build context dicts for Fiber Overview, grouped by cable."""
    cable_ids = device_topology_cable_ids(device.pk)

    cables = Cable.objects.filter(pk__in=cable_ids).order_by("pk")
    fc_by_cable = {
        fc.cable_id: fc for fc in FiberCable.objects.filter(cable_id__in=cable_ids).select_related("fiber_cable_type")
    }

    fiber_cable_ids = [fc.pk for fc in fc_by_cable.values()]
    strand_totals = {}
    strand_linked = {}
    if fiber_cable_ids:
        totals = (
            FiberStrand.objects.filter(fiber_cable_id__in=fiber_cable_ids)
            .values("fiber_cable_id")
            .annotate(
                total=Count("pk"),
                linked=Count("pk", filter=Q(front_port_a__device=device) | Q(front_port_b__device=device)),
            )
        )
        for row in totals:
            strand_totals[row["fiber_cable_id"]] = row["total"]
            strand_linked[row["fiber_cable_id"]] = row["linked"]

    gland_by_fc = {}
    if fiber_cable_ids:
        for entry in ClosureCableEntry.objects.filter(closure=device, fiber_cable_id__in=fiber_cable_ids):
            gland_by_fc[entry.fiber_cable_id] = entry

    rows = []
    for cable in cables:
        fc = fc_by_cable.get(cable.pk)
        strand_info = None
        gland_entry = None
        if fc:
            strand_info = {
                "linked": strand_linked.get(fc.pk, 0),
                "total": strand_totals.get(fc.pk, 0),
            }
            gland_entry = gland_by_fc.get(fc.pk)
        rows.append(
            {
                "cable": cable,
                "fiber_cable": fc,
                "strand_info": strand_info,
                "gland_entry": gland_entry,
            }
        )
    return rows


def _device_has_splice_plan_or_fiber_cables(device):
    """Return True if this device has a splice plan or FiberCable terminations."""
    if SplicePlan.objects.filter(closure=device).exists():
        return True
    cable_ids = device_cable_ids(device.pk)
    return FiberCable.objects.filter(cable_id__in=cable_ids).exists()


def _build_tray_assignment_data(device):
    """Build tray assignment context for the Fiber Overview tab."""
    tube_assignments = TubeAssignment.objects.filter(closure=device).select_related(
        "tray", "buffer_tube__fiber_cable__fiber_cable_type"
    )

    assignment_map = {}
    for ta in tube_assignments:
        assignment_map.setdefault(ta.tray_id, []).append(ta)

    splice_trays = []
    express_baskets = []

    for util in tray_utilization(device).values():
        entry = {
            "module": util.tray,
            "profile": util.profile,
            "assigned_tubes": assignment_map.get(util.tray.pk, []),
            "util": util,
        }
        if util.profile.tray_role == TrayRoleChoices.SPLICE_TRAY:
            splice_trays.append(entry)
        else:
            express_baskets.append(entry)

    assigned_tube_ids = set(tube_assignments.values_list("buffer_tube_id", flat=True))
    cable_entry_fc_ids = ClosureCableEntry.objects.filter(closure=device).values_list("fiber_cable_id", flat=True)
    unassigned_tubes = (
        BufferTube.objects.filter(
            fiber_cable_id__in=cable_entry_fc_ids,
        )
        .exclude(pk__in=assigned_tube_ids)
        .select_related("fiber_cable__fiber_cable_type")
    )

    return {
        "splice_trays": splice_trays,
        "express_baskets": express_baskets,
        "unassigned_tubes": list(unassigned_tubes),
        "has_trays": bool(splice_trays or express_baskets),
    }


@register_model_view(Device, "fiber_overview", path="fiber-overview")
class DeviceFiberOverviewView(View):
    """Fiber Overview tab on a dcim.Device detail page."""

    tab = ViewTab(
        label=_("Fiber Overview"),
        visible=_device_has_modules_or_fiber_cables,
        weight=1400,
    )

    def get(self, request, pk):
        """Render the fiber overview tab with cable rows and statistics."""
        device = get_object_or_404(Device, pk=pk)
        cable_rows = _build_cable_rows(device)
        plan = _select_closure_plan(device)
        stats = {
            "tray_count": device.modules.count(),
            "cable_count": len(cable_rows),
            "fiber_cable_count": sum(1 for r in cable_rows if r["fiber_cable"]),
            "strand_linked": sum(r["strand_info"]["linked"] for r in cable_rows if r["strand_info"]),
            "strand_total": sum(r["strand_info"]["total"] for r in cable_rows if r["strand_info"]),
        }
        show_on_map_url = pathways_compat.site_map_url(device)

        tray_data = _build_tray_assignment_data(device)

        return render(
            request,
            "netbox_fms/device_fiber_overview.html",
            {
                "object": device,
                "device": device,
                "cable_rows": cable_rows,
                "plan": plan,
                "stats": stats,
                "show_on_map_url": show_on_map_url,
                "tray_data": tray_data,
                "tab": self.tab,
            },
        )


@register_model_view(Device, "splice_editor", path="splice-editor")
class DeviceSpliceEditorView(View):
    """
    Splice editor tab on a dcim.Device detail page.

    Finds all SplicePlans for this closure device. If none exist,
    creates a default one. Renders the splice editor for the selected plan.
    """

    tab = ViewTab(
        label=_("Splice Editor"),
        visible=_device_has_splice_plan_or_fiber_cables,
        weight=1500,
    )

    def get(self, request, pk):
        """Render the splice editor tab for a device, loading the plan selected for this closure."""
        device = get_object_or_404(Device, pk=pk)
        plan = _select_closure_plan(device, request.GET.get("plan"))
        context_mode = "edit" if plan else "view"

        return render(
            request,
            "netbox_fms/device_splice_editor.html",
            {
                "object": device,
                "device": device,
                "plan": plan,
                "context_mode": context_mode,
                # No plan at all still allows editing: the first save quick-adds one.
                "is_readonly": plan is not None and not plan.is_editable,
                "closure_draft_plans": list(_closure_plans(device).filter(status=SplicePlanStatusChoices.DRAFT)),
                "tab": self.tab,
                **_closure_plan_counts(device),
            },
        )


# ---------------------------------------------------------------------------
# Fiber Overview HTMX action views (placeholders)
# ---------------------------------------------------------------------------


def _get_closure_fiber_cable_or_404(device, fiber_cable_id):
    """Fetch a FiberCable only when its dcim.Cable terminates on this closure."""
    fiber_cable = get_object_or_404(FiberCable, pk=fiber_cable_id)
    if not fiber_cable_terminates_on(fiber_cable, device.pk):
        raise Http404("Fiber cable does not terminate on this closure")
    return fiber_cable


class UpdateGlandLabelView(LoginRequiredMixin, View):
    """Edit the entrance/gland label for a closure cable entry via HTMX modal."""

    def get(self, request, pk):
        if not request.user.has_perm("netbox_fms.change_closurecableentry") and not request.user.has_perm(
            "netbox_fms.add_closurecableentry"
        ):
            return HttpResponse("Permission denied", status=403)
        device = get_object_or_404(Device, pk=pk)
        fiber_cable = _get_closure_fiber_cable_or_404(device, request.GET.get("fiber_cable_id"))

        entry = ClosureCableEntry.objects.filter(closure=device, fiber_cable=fiber_cable).first()
        current_label = entry.entrance_label if entry else ""

        return render(
            request,
            "netbox_fms/htmx/edit_gland_modal.html",
            {
                "device": device,
                "fiber_cable": fiber_cable,
                "current_label": current_label,
                "post_url": reverse("plugins:netbox_fms:fiber_overview_update_gland", kwargs={"pk": pk}),
            },
        )

    def post(self, request, pk):
        if not request.user.has_perm("netbox_fms.change_closurecableentry") and not request.user.has_perm(
            "netbox_fms.add_closurecableentry"
        ):
            return HttpResponse("Permission denied", status=403)
        device = get_object_or_404(Device, pk=pk)
        fiber_cable = _get_closure_fiber_cable_or_404(device, request.POST.get("fiber_cable_id"))
        entrance_label = request.POST.get("entrance_label", "").strip()

        ClosureCableEntry.objects.update_or_create(
            closure=device,
            fiber_cable=fiber_cable,
            defaults={"entrance_label": entrance_label},
        )

        return _hx_redirect_to_fiber_overview(pk)


def _device_has_approved_plans(device):
    """Return True if the device (closure) has at least one approved splice plan."""
    return SplicePlan.objects.filter(
        closure=device,
        status=SplicePlanStatusChoices.APPROVED,
    ).exists()


@register_model_view(Device, "pending_work", path="pending-work")
class DevicePendingWorkView(generic.ObjectView):
    """Closure-level view showing combined changes from all approved splice plans."""

    queryset = Device.objects.all()
    tab = ViewTab(
        label=_("Pending Work"),
        visible=_device_has_approved_plans,
        weight=1600,
    )

    def get_template_name(self):
        return "netbox_fms/device_pending_work.html"

    def get_extra_context(self, request, instance):
        approved_plans = SplicePlan.objects.filter(
            closure=instance,
            status=SplicePlanStatusChoices.APPROVED,
        ).select_related("project")

        # Build combined diff from all approved plans
        combined_diff = []
        total_add = 0
        total_remove = 0
        total_unchanged = 0

        for plan in approved_plans:
            plan_diff, p_add, p_remove, p_unchanged = _build_enriched_diff(plan)
            for tray_data in plan_diff:
                for action_key in ("add", "remove", "unchanged"):
                    for pair in tray_data.get(action_key, []):
                        pair["plan_name"] = plan.name
                        pair["project_name"] = plan.project.name if plan.project else ""
            combined_diff.extend(plan_diff)
            total_add += p_add
            total_remove += p_remove
            total_unchanged += p_unchanged

        return {
            "diff": combined_diff,
            "total_add": total_add,
            "total_remove": total_remove,
            "total_unchanged": total_unchanged,
            "approved_plans": approved_plans,
        }

    def post(self, request, pk):
        """Apply all approved plans atomically."""
        device = get_object_or_404(Device, pk=pk)

        if not request.user.has_perm("netbox_fms.approve_spliceplan"):
            messages.error(request, _("Applying splice plans requires the approve_spliceplan permission."))
            return redirect(device.get_absolute_url())

        try:
            with transaction.atomic():
                # Lock the approved plans; select_for_update requires an
                # enclosing transaction, and the row locks guard against a
                # concurrent status change (issue #65).
                approved_plans = list(
                    SplicePlan.objects.filter(
                        closure=device,
                        status=SplicePlanStatusChoices.APPROVED,
                    ).select_for_update()
                )

                if not approved_plans:
                    messages.error(request, _("No approved plans to apply."))
                    return redirect(device.get_absolute_url())

                # Block applying if any splices are protected by active fiber circuits
                fp_ids = set()
                for plan in approved_plans:
                    for entry in plan.entries.all():
                        fp_ids.add(entry.fiber_a_id)
                        fp_ids.add(entry.fiber_b_id)
                if fp_ids:
                    protected_circuits = {c.name for c in protecting_circuits_by_front_port(fp_ids).values()}
                    if protected_circuits:
                        names = ", ".join(sorted(protected_circuits))
                        messages.error(
                            request,
                            _("Cannot apply: splices are protected by circuit(s): {names}").format(names=names),
                        )
                        return redirect(device.get_absolute_url())

                total_added = 0
                total_removed = 0

                for plan in approved_plans:
                    # Clean up invalid entries before applying (tray not on this closure)
                    local_module_ids = set(Module.objects.filter(device=plan.closure).values_list("pk", flat=True))
                    plan.entries.exclude(tray_id__in=local_module_ids).delete()

                    # apply_diff() archives each plan after a successful apply
                    result = apply_diff(plan)
                    total_added += result["added"]
                    total_removed += result["removed"]

            msg = _("Applied {added} additions and {removed} removals from {count} plan(s).").format(
                added=total_added,
                removed=total_removed,
                count=len(approved_plans),
            )
            messages.success(request, msg)
        except PlanNotApplicable as e:
            messages.error(request, " ".join(e.messages))
        except ProtectedError as e:
            # A delete guard refused what the checks above let through; everything rolled back.
            messages.error(request, e.args[0])
        except (ValueError, ValidationError, IntegrityError) as e:
            messages.error(request, str(e))

        return redirect(device.get_absolute_url())


def _get_closure_cable_or_404(device, cable_id):
    """Fetch a cable only when it belongs to this closure's fiber topology."""
    cable = get_object_or_404(Cable, pk=cable_id)
    if cable.pk not in device_topology_cable_ids(device.pk):
        raise Http404("Cable is not part of this device's fiber topology")
    return cable


def _flash_warnings(request, warnings):
    """Queue provisioning warnings as messages, so they survive the redirect that follows."""
    for warning in warnings:
        messages.warning(request, warning)


def _hx_redirect_to_fiber_overview(pk):
    """200 response redirecting the HTMX client to the device's Fiber Overview tab."""
    response = HttpResponse(status=200)
    response["HX-Redirect"] = reverse("dcim:device", kwargs={"pk": pk}) + "fiber-overview/"
    return response


def _link_topology_modal_context(device, cable, fiber_cable, form, pk):
    """Context for the link-topology modal, shared by GET and the invalid-form re-render.

    ``show_port_type`` hides the port-type field when the cable already
    terminates on the device's rear ports (the adopt path creates none).
    """
    rp_ct = ContentType.objects.get_for_model(RearPort)
    has_existing = CableTermination.objects.filter(
        cable=cable,
        termination_type=rp_ct,
        termination_id__in=RearPort.objects.filter(device=device).values("pk"),
    ).exists()
    return {
        "device": device,
        "cable": cable,
        "fiber_cable": fiber_cable,
        "form": form,
        "show_port_type": not has_existing,
        "post_url": reverse("plugins:netbox_fms:fiber_overview_link_topology", kwargs={"pk": pk}),
    }


def _link_topology_perm(fiber_cable):
    """Creating a FiberCable needs add; linking strands into an existing one needs change."""
    return "netbox_fms.change_fibercable" if fiber_cable else "netbox_fms.add_fibercable"


class LinkTopologyView(LoginRequiredMixin, View):
    """Link a dcim.Cable's FiberCable strands to ports, creating the FiberCable if needed."""

    def get(self, request, pk):
        """Render the link topology modal for a cable, with or without an existing FiberCable."""
        device = get_object_or_404(Device, pk=pk)
        cable_id = request.GET.get("cable_id")
        cable = _get_closure_cable_or_404(device, cable_id)
        fiber_cable = fiber_cable_for(cable)
        if not request.user.has_perm(_link_topology_perm(fiber_cable)):
            return HttpResponse("Permission denied", status=403)

        return render(
            request,
            "netbox_fms/htmx/link_topology_modal.html",
            _link_topology_modal_context(device, cable, fiber_cable, LinkTopologyForm(), pk),
        )

    def post(self, request, pk):
        """Link strands to ports, with optional mapping confirmation."""
        device = get_object_or_404(Device, pk=pk)
        cable = _get_closure_cable_or_404(device, request.POST.get("cable_id"))
        fiber_cable = fiber_cable_for(cable)
        if not request.user.has_perm(_link_topology_perm(fiber_cable)):
            return HttpResponse("Permission denied", status=403)

        if request.POST.get("confirm_mapping"):
            fct = None if fiber_cable else get_object_or_404(FiberCableType, pk=request.POST.get("fiber_cable_type_id"))
            port_mapping = {}
            for key, value in request.POST.items():
                if key.startswith("mapping_"):
                    port_mapping[int(key.split("_")[1])] = int(value)
            _fc, warnings = link_cable_topology(cable, fct, device, port_mapping=port_mapping)
            _flash_warnings(request, warnings)
            return _hx_redirect_to_fiber_overview(pk)

        form = LinkTopologyForm(request.POST)
        if fiber_cable:
            # The existing FiberCable fixes the type; the field is not asked for.
            form.fields["fiber_cable_type"].required = False
        if not form.is_valid():
            return render(
                request,
                "netbox_fms/htmx/link_topology_modal.html",
                _link_topology_modal_context(device, cable, fiber_cable, form, pk),
            )

        fct = None if fiber_cable else form.cleaned_data["fiber_cable_type"]
        port_type = form.cleaned_data.get("port_type") or "splice"
        strand_count = (fiber_cable.fiber_cable_type if fiber_cable else fct).strand_count

        try:
            _fc, warnings = link_cable_topology(cable, fct, device, port_type=port_type)
        except NeedsMappingConfirmation as exc:
            mapping_entries = []
            for pos in range(1, strand_count + 1):
                fp_id = exc.proposed_mapping.get(pos)
                fp_name = None
                if fp_id:
                    fp = FrontPort.objects.filter(pk=fp_id).first()
                    fp_name = fp.name if fp else None
                mapping_entries.append(
                    {
                        "position": pos,
                        "frontport_id": fp_id,
                        "frontport_name": fp_name,
                    }
                )
            return render(
                request,
                "netbox_fms/htmx/link_topology_confirm.html",
                {
                    "cable_id": cable.pk,
                    "fiber_cable_type_id": fct.pk if fct else "",
                    "mapping_entries": mapping_entries,
                    "warnings": exc.warnings,
                    "post_url": reverse("plugins:netbox_fms:fiber_overview_link_topology", kwargs={"pk": pk}),
                },
            )

        _flash_warnings(request, warnings)
        return _hx_redirect_to_fiber_overview(pk)


# ---------------------------------------------------------------------------
# Tray Assignment HTMX views
# ---------------------------------------------------------------------------


class TrayAssignmentsSectionView(LoginRequiredMixin, View):
    """Return the tray assignments HTML fragment for HTMX refresh."""

    def get(self, request, pk):
        device = get_object_or_404(Device, pk=pk)
        tray_data = _build_tray_assignment_data(device)
        return render(
            request,
            "netbox_fms/htmx/tray_assignments_card.html",
            {"device": device, "tray_data": tray_data},
        )


class AssignTubeView(LoginRequiredMixin, View):
    """HTMX modal for assigning a buffer tube to a tray."""

    def get(self, request, pk):
        if not request.user.has_perm("netbox_fms.add_tubeassignment"):
            return HttpResponse("Permission denied", status=403)
        device = get_object_or_404(Device, pk=pk)
        tube_id = request.GET.get("tube_id")
        tube = get_object_or_404(BufferTube, pk=tube_id)

        strand_count = tube.fiber_strands.count()
        available_trays = [
            {"module": util.tray, "util": util, "fits": util.fits(1, strand_count)}
            for util in tray_utilization(device).values()
            if util.profile.tray_role == TrayRoleChoices.SPLICE_TRAY
        ]

        return render(
            request,
            "netbox_fms/htmx/assign_tube_modal.html",
            {
                "device": device,
                "tube": tube,
                "available_trays": available_trays,
                "post_url": reverse("plugins:netbox_fms:fiber_overview_assign_tube", kwargs={"pk": pk}),
            },
        )

    def post(self, request, pk):
        if not request.user.has_perm("netbox_fms.add_tubeassignment"):
            return HttpResponse("Permission denied", status=403)
        device = get_object_or_404(Device, pk=pk)
        tube_id = request.POST.get("tube_id")
        tray_id = request.POST.get("tray_id")
        tube = get_object_or_404(BufferTube, pk=tube_id)
        tray = get_object_or_404(Module, pk=tray_id)

        ta = TubeAssignment(closure=device, tray=tray, buffer_tube=tube)
        ta.full_clean()
        ta.save()

        return self._respond(request, device)

    @staticmethod
    def _respond(request, device):
        """Return refreshed tray card (HTMX) or redirect (plain form)."""
        if request.headers.get("HX-Request"):
            tray_data = _build_tray_assignment_data(device)
            response = render(
                request, "netbox_fms/htmx/tray_assignments_card.html", {"device": device, "tray_data": tray_data}
            )
            response["HX-Trigger"] = "fmsCloseModal"
            return response
        return redirect(reverse("dcim:device", kwargs={"pk": device.pk}) + "fiber-overview/")


class UnassignTubeView(LoginRequiredMixin, View):
    """Remove a tube assignment via HTMX POST."""

    def post(self, request, pk):
        if not request.user.has_perm("netbox_fms.delete_tubeassignment"):
            return HttpResponse("Permission denied", status=403)
        device = get_object_or_404(Device, pk=pk)
        tube_id = request.POST.get("tube_id")
        TubeAssignment.objects.filter(closure=device, buffer_tube_id=tube_id).delete()

        if request.headers.get("HX-Request"):
            tray_data = _build_tray_assignment_data(device)
            return render(
                request, "netbox_fms/htmx/tray_assignments_card.html", {"device": device, "tray_data": tray_data}
            )
        return redirect(reverse("dcim:device", kwargs={"pk": device.pk}) + "fiber-overview/")


class AutoAssignTubesView(LoginRequiredMixin, View):
    """Auto-assign unassigned tubes to splice trays, pairing by tube position.

    Tubes at the same position across cables (e.g. T1 from Cable A and T1
    from Cable B) are assigned to the same tray when capacity allows.
    """

    def post(self, request, pk):
        if not request.user.has_perm("netbox_fms.add_tubeassignment"):
            return HttpResponse("Permission denied", status=403)
        device = get_object_or_404(Device, pk=pk)

        auto_assign_tubes(device)

        if request.headers.get("HX-Request"):
            tray_data = _build_tray_assignment_data(device)
            return render(
                request, "netbox_fms/htmx/tray_assignments_card.html", {"device": device, "tray_data": tray_data}
            )
        return redirect(reverse("dcim:device", kwargs={"pk": pk}) + "fiber-overview/")


# ---------------------------------------------------------------------------
# Splice Closure wizard
# ---------------------------------------------------------------------------


class SpliceClosureCreateView(LoginRequiredMixin, View):
    """Guided creation of a splice closure device with tray modules."""

    required_perms = ("dcim.add_device", "dcim.add_modulebay", "dcim.add_module")
    template_name = "netbox_fms/spliceclosure_add.html"

    def _check_perms(self, request):
        return request.user.has_perms(self.required_perms)

    def get(self, request):
        """Render the closure creation form."""
        if not self._check_perms(request):
            return HttpResponse("Permission denied", status=403)
        form = SpliceClosureCreateForm()
        return render(request, self.template_name, {"form": form})

    def post(self, request):
        """Create the closure and redirect to its Fiber Overview tab."""
        if not self._check_perms(request):
            return HttpResponse("Permission denied", status=403)
        form = SpliceClosureCreateForm(request.POST)
        if form.is_valid():
            try:
                device = create_splice_closure(
                    name=form.cleaned_data["name"],
                    site=form.cleaned_data["site"],
                    location=form.cleaned_data["location"],
                    device_type=form.cleaned_data["device_type"],
                    role=form.cleaned_data["role"],
                    status=form.cleaned_data["status"],
                    tenant=form.cleaned_data["tenant"],
                    tray_module_type=form.cleaned_data["tray_module_type"],
                    tray_count=form.cleaned_data["tray_count"],
                    basket_module_type=form.cleaned_data["basket_module_type"],
                    basket_count=form.cleaned_data["basket_count"] or 0,
                )
            except ValidationError as e:
                error_map = getattr(e, "error_dict", None) or {"__all__": list(e)}
                for field, errors in error_map.items():
                    target = field if field in form.fields else None
                    for error in errors:
                        form.add_error(target, error)
            else:
                messages.success(request, _('Created splice closure "{name}".').format(name=device.name))
                return redirect(reverse("dcim:device", kwargs={"pk": device.pk}) + "fiber-overview/")
        return render(request, self.template_name, {"form": form})


# ---------------------------------------------------------------------------
# Closure cable wizard
# ---------------------------------------------------------------------------


class ClosureCableWizardView(LoginRequiredMixin, View):
    """3-step htmx wizard creating a fiber cable between two closures."""

    SESSION_KEY = "closure_cable_wizard"
    SESSION_TTL = 3600  # 1 hour
    required_perms = (
        "netbox_fms.add_fibercable",
        "dcim.add_cable",
        "dcim.add_rearport",
        "dcim.add_frontport",
    )

    def _check_perms(self, request):
        return request.user.has_perms(self.required_perms)

    def _get_state(self, request, device):
        state = request.session.get(self.SESSION_KEY, {})
        expired = state and time.time() - state.get("timestamp", 0) > self.SESSION_TTL
        if expired or (state and state.get("device_id") not in (None, device.pk)):
            request.session.pop(self.SESSION_KEY, None)
            return {}
        return state

    def _set_state(self, request, state):
        state["timestamp"] = time.time()
        request.session[self.SESSION_KEY] = state
        request.session.modified = True

    def _clear_state(self, request):
        request.session.pop(self.SESSION_KEY, None)

    def get(self, request, pk):
        """Render the wizard at its current step."""
        if not self._check_perms(request):
            return HttpResponse("Permission denied", status=403)
        device = get_object_or_404(Device, pk=pk)
        if request.GET.get("restart"):
            self._clear_state(request)
            return redirect("plugins:netbox_fms:fiber_overview_add_cable", pk=pk)
        state = self._get_state(request, device)
        return self._render_step(request, device, state.get("step", 1), state)

    def post(self, request, pk):
        """Advance (or rewind) the wizard."""
        if not self._check_perms(request):
            return HttpResponse("Permission denied", status=403)
        device = get_object_or_404(Device, pk=pk)
        state = self._get_state(request, device)
        step = state.get("step", 1)
        if request.POST.get("_back"):
            state["step"] = max(1, step - 1)
            self._set_state(request, state)
            return self._render_step(request, device, state["step"], state)
        if step == 1:
            return self._process_step1(request, device, state)
        if step == 2:
            return self._process_step2(request, device, state)
        if step == 3:
            return self._process_step3(request, device, state)
        return self._render_step(request, device, 1, {})

    def _render_step(self, request, device, step, state, form=None, error=None):
        ctx = {"device": device, "state": state, "current_step": step, "wizard_error": error}
        if step == 1:
            ctx["form"] = form or ClosureCableWizardStep1Form(
                near_device=device,
                initial={
                    "far_end_device": state.get("far_end_device_id"),
                    "fiber_cable_type": state.get("fiber_cable_type_id"),
                    "port_type": state.get("port_type", "splice"),
                },
            )
        elif step == 2:
            initial = {
                name: state[f"cable_{name}"]
                for name in ClosureCableWizardStep2Form.base_fields
                if f"cable_{name}" in state
            }
            if not initial.get("label"):
                far_device = Device.objects.filter(pk=state.get("far_end_device_id")).first()
                if far_device:
                    initial["label"] = f"{device.name} <-> {far_device.name}"
            ctx["form"] = form or ClosureCableWizardStep2Form(initial=initial)
        elif step == 3:
            review = self._build_review(state)
            if review is None:
                messages.error(request, _("Session expired. Please start over."))
                self._clear_state(request)
                return redirect("plugins:netbox_fms:fiber_overview_add_cable", pk=device.pk)
            ctx.update(review)
        template = f"netbox_fms/htmx/closure_cable_wizard_step{step}.html"
        if request.headers.get("HX-Request"):
            return render(request, template, ctx)
        return render(request, "netbox_fms/closure_cable_wizard.html", {**ctx, "step_template": template})

    def _build_review(self, state):
        far_device = Device.objects.filter(pk=state.get("far_end_device_id")).first()
        fct = FiberCableType.objects.filter(pk=state.get("fiber_cable_type_id")).first()
        if far_device is None or fct is None:
            return None
        tube_count = fct.buffer_tube_templates.count()
        # Rear ports mirror the physical hierarchy: one per ribbon for
        # ribbon constructions, else one per tube, else one for the cable.
        ribbon_count = fct.ribbon_templates.count()
        return {
            "far_device": far_device,
            "fiber_cable_type": fct,
            "port_type": state.get("port_type", "splice"),
            "tube_count": tube_count,
            "strand_count": fct.strand_count,
            "rear_ports_per_device": ribbon_count or tube_count or 1,
            "profile_key": fct.get_cable_profile(),
            "cable_label": state.get("cable_label", ""),
            "cable_status": state.get("cable_status", ""),
        }

    def _process_step1(self, request, device, state):
        form = ClosureCableWizardStep1Form(request.POST, near_device=device)
        if not form.is_valid():
            return self._render_step(request, device, 1, state, form=form)
        state.update(
            {
                "device_id": device.pk,
                "step": 2,
                "far_end_device_id": form.cleaned_data["far_end_device"].pk,
                "fiber_cable_type_id": form.cleaned_data["fiber_cable_type"].pk,
                "port_type": form.cleaned_data["port_type"],
            }
        )
        self._set_state(request, state)
        return self._render_step(request, device, 2, state)

    def _process_step2(self, request, device, state):
        form = ClosureCableWizardStep2Form(request.POST)
        if not form.is_valid():
            return self._render_step(request, device, 2, state, form=form)
        for name, value in form.cleaned_data.items():
            if name == "tenant":
                state["cable_tenant"] = value.pk if value else None
            elif name == "length":
                # Decimal is not JSON-serializable for the session store
                state["cable_length"] = str(value) if value is not None else None
            else:
                state[f"cable_{name}"] = value
        state["step"] = 3
        self._set_state(request, state)
        return self._render_step(request, device, 3, state)

    def _process_step3(self, request, device, state):
        far_device = Device.objects.filter(pk=state.get("far_end_device_id")).first()
        fct = FiberCableType.objects.filter(pk=state.get("fiber_cable_type_id")).first()
        if far_device is None or fct is None:
            messages.error(request, _("Session expired. Please start over."))
            self._clear_state(request)
            return redirect("plugins:netbox_fms:fiber_overview_add_cable", pk=device.pk)
        cable_attrs = {
            "type": state.get("cable_type") or "",
            "status": state.get("cable_status") or LinkStatusChoices.STATUS_CONNECTED,
            "tenant_id": state.get("cable_tenant"),
            "label": state.get("cable_label") or "",
            "color": state.get("cable_color") or "",
            "description": state.get("cable_description") or "",
        }
        if state.get("cable_length"):
            cable_attrs["length"] = state["cable_length"]
            cable_attrs["length_unit"] = state.get("cable_length_unit") or ""
        try:
            fc, warnings = create_closure_cable(
                device_a=device,
                device_b=far_device,
                fiber_cable_type=fct,
                port_type=state.get("port_type", "splice"),
                cable_attrs=cable_attrs,
            )
        except (ValidationError, ValueError) as e:
            error_text = "; ".join(e.messages) if isinstance(e, ValidationError) else str(e)
            return self._render_step(request, device, 3, state, error=error_text)
        _flash_warnings(request, warnings)
        messages.success(
            request,
            _('Created fiber cable "{cable}" between {a} and {b}.').format(
                cable=fc.cable, a=device.name, b=far_device.name
            ),
        )
        self._clear_state(request)
        target = reverse("dcim:device", kwargs={"pk": device.pk}) + "fiber-overview/"
        if request.headers.get("HX-Request"):
            response = HttpResponse(status=204)
            response["HX-Redirect"] = target
            return response
        return redirect(target)
