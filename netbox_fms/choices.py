from django.utils.translation import gettext_lazy as _
from utilities.choices import ChoiceSet

#
# FiberCableType choices
#


class ConstructionChoices(ChoiceSet):
    """Choice set for cable construction method."""

    LOOSE_TUBE = "loose_tube"
    TIGHT_BUFFER = "tight_buffer"
    RIBBON = "ribbon"
    RIBBON_IN_TUBE = "ribbon_in_tube"
    MICRO = "micro"
    BLOWN_FIBER = "blown_fiber"

    CHOICES = (
        (LOOSE_TUBE, "Loose Tube"),
        (TIGHT_BUFFER, "Tight Buffer"),
        (RIBBON, "Ribbon"),
        (RIBBON_IN_TUBE, "Ribbon-in-Tube"),
        (MICRO, "Micro Cable"),
        (BLOWN_FIBER, "Blown Fiber"),
    )


class FiberColorSchemeChoices(ChoiceSet):
    """Choice set for the fiber strand color standard of a cable type."""

    EIA_598 = "eia_598"
    NBR_14771 = "nbr_14771"
    DIN_IEC_60304 = "din_iec_60304"
    FRANCE_TELECOM = "france_telecom"

    CHOICES = (
        (EIA_598, "EIA/TIA-598"),
        (NBR_14771, "ABNT NBR 14771"),
        (DIN_IEC_60304, "DIN IEC 60304"),
        (FRANCE_TELECOM, "France Telecom"),
    )


class SheathMaterialChoices(ChoiceSet):
    """Choice set for cable sheath material."""

    LSZH = "lszh"
    PE = "pe"
    MDPE = "mdpe"
    HDPE = "hdpe"
    PVC = "pvc"
    PVDF = "pvdf"

    CHOICES = (
        (LSZH, "LSZH"),
        (PE, "PE"),
        (MDPE, "MDPE"),
        (HDPE, "HDPE"),
        (PVC, "PVC"),
        (PVDF, "PVDF"),
    )


class ArmorTypeChoices(ChoiceSet):
    """Choice set for cable armor type."""

    STEEL_TAPE = "steel_tape"
    STEEL_WIRE = "steel_wire"
    CORRUGATED_STEEL = "corrugated_steel"
    ALUMINUM = "aluminum"
    DIELECTRIC = "dielectric"

    CHOICES = (
        (STEEL_TAPE, "Steel Tape"),
        (STEEL_WIRE, "Steel Wire"),
        (CORRUGATED_STEEL, "Corrugated Steel"),
        (ALUMINUM, "Aluminum"),
        (DIELECTRIC, "Dielectric"),
    )


class DeploymentChoices(ChoiceSet):
    """Choice set for cable deployment environment."""

    INDOOR = "indoor"
    OUTDOOR = "outdoor"
    INDOOR_OUTDOOR = "indoor_outdoor"
    AERIAL_ADSS = "aerial_adss"
    AERIAL_FIGURE8 = "aerial_figure8"
    AERIAL_LASHED = "aerial_lashed"
    DIRECT_BURIED = "direct_buried"
    DUCT = "duct"
    MICRODUCT = "microduct"
    SUBMARINE = "submarine"

    CHOICES = (
        (
            "Indoor",
            ((INDOOR, "Indoor"),),
        ),
        (
            "Outdoor",
            (
                (OUTDOOR, "Outdoor"),
                (DIRECT_BURIED, "Direct Buried"),
                (DUCT, "Duct"),
                (MICRODUCT, "Microduct"),
                (SUBMARINE, "Submarine"),
            ),
        ),
        (
            "Aerial",
            (
                (AERIAL_ADSS, "Aerial ADSS"),
                (AERIAL_FIGURE8, "Aerial Figure-8"),
                (AERIAL_LASHED, "Aerial Lashed"),
            ),
        ),
        (
            "Universal",
            ((INDOOR_OUTDOOR, "Indoor/Outdoor"),),
        ),
    )


class FireRatingChoices(ChoiceSet):
    """Choice set for cable fire rating classification."""

    OFNR = "ofnr"
    OFNP = "ofnp"
    OFN = "ofn"
    OFNG = "ofng"
    LSZH = "lszh"
    CPR_ACA = "cpr_aca"
    CPR_BCA = "cpr_bca"
    CPR_CCA = "cpr_cca"
    CPR_DCA = "cpr_dca"
    CPR_ECA = "cpr_eca"
    NONE = ""

    CHOICES = (
        (
            "NEC (North America)",
            (
                (OFNP, "OFNP (Plenum)"),
                (OFNR, "OFNR (Riser)"),
                (OFNG, "OFNG (General Purpose)"),
                (OFN, "OFN (General Purpose)"),
            ),
        ),
        (
            "CPR (Europe)",
            (
                (CPR_ACA, "Aca (CPR)"),
                (CPR_BCA, "Bca (CPR)"),
                (CPR_CCA, "Cca (CPR)"),
                (CPR_DCA, "Dca (CPR)"),
                (CPR_ECA, "Eca (CPR)"),
            ),
        ),
        (
            "Other",
            (
                (LSZH, "LSZH"),
                (NONE, "None / Not Applicable"),
            ),
        ),
    )


#
# Cable element choices
#


class CableElementTypeChoices(ChoiceSet):
    """Choice set for non-fiber cable element type."""

    STRENGTH_MEMBER = "strength_member"
    CENTRAL_MEMBER = "central_member"
    POWER_CONDUCTOR = "power_conductor"
    TRACER_WIRE = "tracer_wire"
    MESSENGER_WIRE = "messenger_wire"
    RIPCORD = "ripcord"
    WATER_BLOCKING = "water_blocking"

    CHOICES = (
        (STRENGTH_MEMBER, "Strength Member"),
        (CENTRAL_MEMBER, "Central Strength Member"),
        (POWER_CONDUCTOR, "DC Power Conductor"),
        (TRACER_WIRE, "Tracer Wire"),
        (MESSENGER_WIRE, "Messenger Wire"),
        (RIPCORD, "Ripcord"),
        (WATER_BLOCKING, "Water Blocking"),
    )


class MarkerTypeChoices(ChoiceSet):
    """Choice set for fiber/tube identification marker type."""

    DASH = "dash"
    RING = "ring"
    STRIPE = "stripe"
    BAND = "band"

    CHOICES = (
        (DASH, "Dash"),
        (RING, "Ring"),
        (STRIPE, "Stripe"),
        (BAND, "Band"),
    )


#
# Splice plan choices
#


class FiberFaultStatusChoices(ChoiceSet):
    """Choice set for the lifecycle status of a fiber fault."""

    OPEN = "open"
    RESOLVED = "resolved"

    CHOICES = (
        (OPEN, "Open", "red"),
        (RESOLVED, "Resolved", "green"),
    )


class FiberFaultLocatedAtStatusChoices(ChoiceSet):
    """Choice set for how firmly a fault's located_at link is established."""

    NONE = "none"
    ESTIMATED = "estimated"
    CONFIRMED = "confirmed"

    CHOICES = (
        (NONE, "None", "gray"),
        (ESTIMATED, "Estimated", "orange"),
        (CONFIRMED, "Confirmed", "green"),
    )


class FiberCircuitStatusChoices(ChoiceSet):
    """Choice set for fiber circuit lifecycle status."""

    PLANNED = "planned"
    STAGED = "staged"
    ACTIVE = "active"
    DECOMMISSIONED = "decommissioned"

    CHOICES = (
        (PLANNED, "Planned"),
        (STAGED, "Staged"),
        (ACTIVE, "Active"),
        (DECOMMISSIONED, "Decommissioned"),
    )


class StorageMethodChoices(ChoiceSet):
    """Choice set for slack loop storage method."""

    COIL = "coil"
    FIGURE_8 = "figure_8"
    IN_TRAY = "in_tray"
    ON_POLE = "on_pole"
    IN_VAULT = "in_vault"

    CHOICES = (
        (COIL, _("Coil")),
        (FIGURE_8, _("Figure-8")),
        (IN_TRAY, _("In Tray")),
        (ON_POLE, _("On Pole")),
        (IN_VAULT, _("In Vault")),
    )


class SplicePlanStatusChoices(ChoiceSet):
    """Choice set for splice plan workflow status."""

    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    ARCHIVED = "archived"

    CHOICES = (
        (DRAFT, "Draft"),
        (PENDING_APPROVAL, "Pending Approval"),
        (APPROVED, "Approved"),
        (ARCHIVED, "Archived"),
    )


class TrayRoleChoices(ChoiceSet):
    """Choice set for tray/express basket role."""

    SPLICE_TRAY = "splice_tray"
    EXPRESS_BASKET = "express_basket"

    CHOICES = (
        (SPLICE_TRAY, _("Splice Tray")),
        (EXPRESS_BASKET, _("Express Basket")),
    )


#
# Fiber path analysis choices
#


class PathEndKindChoices(ChoiceSet):
    """How one end of an analyzed fiber path finishes."""

    TERMINATED = "terminated"
    OPEN = "open"

    CHOICES = (
        (TERMINATED, _("Terminated")),
        (OPEN, _("Open")),
    )


class PathEndReasonChoices(ChoiceSet):
    """Why an analyzed fiber path end is open."""

    UNSPLICED = "unspliced"
    CABLE_END = "cable_end"

    CHOICES = (
        (UNSPLICED, _("Unspliced in a closure where sibling fibers are spliced")),
        (CABLE_END, _("Cable end with nothing beyond it")),
    )


class PathCompletenessChoices(ChoiceSet):
    """Both, one or neither end of a fiber path terminated."""

    TERMINATED_TERMINATED = "terminated_terminated"
    TERMINATED_OPEN = "terminated_open"
    OPEN_OPEN = "open_open"

    CHOICES = (
        (TERMINATED_TERMINATED, _("Terminated at both ends")),
        (TERMINATED_OPEN, _("Open at one end")),
        (OPEN_OPEN, _("Open at both ends")),
    )

    @classmethod
    def from_end_kinds(cls, kind_a, kind_b):
        """The completeness value for a path whose ends have these kinds."""
        terminated_ends = (kind_a, kind_b).count(PathEndKindChoices.TERMINATED)
        return (cls.OPEN_OPEN, cls.TERMINATED_OPEN, cls.TERMINATED_TERMINATED)[terminated_ends]


class PathAnomalyKindChoices(ChoiceSet):
    """Plant shapes the analysis refuses to trace."""

    TOO_MANY_CONNECTIONS = "too_many_connections"
    LOOP = "loop"
    DANGLING_REFERENCE = "dangling_reference"

    CHOICES = (
        (TOO_MANY_CONNECTIONS, _("More than two fiber connections")),
        (LOOP, _("Loop")),
        (DANGLING_REFERENCE, _("Dangling reference")),
    )


class AssignmentBrokenReasonChoices(ChoiceSet):
    """Why a circuit's assignment no longer matches its assigned hops."""

    HOPS_CHANGED = "hops_changed"
    PATH_LOST = "path_lost"
    FAULTED = "faulted"

    CHOICES = (
        (HOPS_CHANGED, _("Hops changed")),
        (PATH_LOST, _("Path lost")),
        (FAULTED, _("Fiber faulted")),
    )


class PathAnalysisReasonChoices(ChoiceSet):
    """Why a device was queued for path analysis (observability only)."""

    CABLE_CHANGED = "cable_changed"
    CABLE_DELETED = "cable_deleted"
    SPLICE_CHANGED = "splice_changed"
    PORT_MAPPING_CHANGED = "port_mapping_changed"
    STRAND_CHANGED = "strand_changed"
    FAULT_CHANGED = "fault_changed"
    CLOSURE_ENTRY_CHANGED = "closure_entry_changed"
    BULK_OPERATION = "bulk_operation"
    REPAIR = "repair"

    CHOICES = (
        (CABLE_CHANGED, _("Cable changed")),
        (CABLE_DELETED, _("Cable deleted")),
        (SPLICE_CHANGED, _("Splice changed")),
        (PORT_MAPPING_CHANGED, _("Port mapping changed")),
        (STRAND_CHANGED, _("Strand changed")),
        (FAULT_CHANGED, _("Fault changed")),
        (CLOSURE_ENTRY_CHANGED, _("Closure entry changed")),
        (BULK_OPERATION, _("Bulk operation")),
        (REPAIR, _("Cable repair")),
    )
