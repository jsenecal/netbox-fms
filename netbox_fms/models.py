from dcim.choices import CableLengthUnitChoices
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from netbox.models import NetBoxModel
from netbox.models.features import ChangeLoggingMixin
from utilities.fields import ColorField, CounterCacheField
from utilities.querysets import RestrictedQuerySet
from utilities.tracking import TrackingModelMixin

from .branching_compat import atomic, branch_is_active, on_main, replaying
from .choices import (
    ArmorTypeChoices,
    AssignmentBrokenReasonChoices,
    CableElementTypeChoices,
    ConstructionChoices,
    DeploymentChoices,
    FiberCircuitStatusChoices,
    FiberColorSchemeChoices,
    FiberFaultLocatedAtStatusChoices,
    FiberFaultStatusChoices,
    FireRatingChoices,
    MarkerTypeChoices,
    PathAnalysisReasonChoices,
    PathAnomalyKindChoices,
    PathCompletenessChoices,
    PathEndKindChoices,
    PathEndReasonChoices,
    SheathMaterialChoices,
    SplicePlanStatusChoices,
    StorageMethodChoices,
    TrayRoleChoices,
)
from .constants import FIBER_CABLE_TYPES, get_strand_color

__all__ = (
    "FiberCableType",
    "FiberAttenuationSpec",
    "BufferTubeTemplate",
    "RibbonTemplate",
    "CableElementTemplate",
    "FiberCable",
    "BufferTube",
    "Ribbon",
    "FiberStrand",
    "FiberFault",
    "CableElement",
    "SpliceProject",
    "SplicePlan",
    "SplicePlanEntry",
    "ClosureCableEntry",
    "TrayProfile",
    "TubeAssignment",
    "SlackLoop",
    "FiberCircuit",
    "FiberCircuitPath",
    "FiberStrandPath",
    "FiberStrandPathHop",
    "PathAnomaly",
    "RouteChangeAuthorization",
    "PathAnalysisQueue",
)


# ---------------------------------------------------------------------------
# Type-level models (blueprints)
# ---------------------------------------------------------------------------


class FiberCableType(NetBoxModel):
    """
    A type/model of fiber cable, analogous to DeviceType.
    Defines the physical construction, sheathing, ratings, and inner structure
    of a cable via component templates (BufferTubeTemplate, CableElementTemplate).
    """

    manufacturer = models.ForeignKey(
        to="dcim.Manufacturer",
        on_delete=models.PROTECT,
        related_name="fiber_cable_types",
    )
    model = models.CharField(
        verbose_name=_("model"),
        max_length=100,
    )
    part_number = models.CharField(
        verbose_name=_("part number"),
        max_length=100,
        blank=True,
    )

    # Fiber properties
    construction = models.CharField(
        verbose_name=_("construction"),
        max_length=50,
        choices=ConstructionChoices,
    )
    strand_count = models.PositiveIntegerField(
        verbose_name=_("strand count"),
        help_text=_("Total number of fiber strands in the cable."),
    )
    color_scheme = models.CharField(
        verbose_name=_("fiber color scheme"),
        max_length=20,
        choices=FiberColorSchemeChoices,
        default=FiberColorSchemeChoices.EIA_598,
        help_text=_(
            "Color standard used to auto-assign strand colors when a FiberCable "
            "of this type is created. Changing it later does not recolor existing cables."
        ),
    )

    # Sheath / jacket
    sheath_material = models.CharField(
        verbose_name=_("sheath material"),
        max_length=50,
        choices=SheathMaterialChoices,
        blank=True,
    )
    jacket_color = ColorField(
        verbose_name=_("jacket color"),
        blank=True,
    )

    # Armor
    is_armored = models.BooleanField(
        verbose_name=_("armored"),
        default=False,
    )
    armor_type = models.CharField(
        verbose_name=_("armor type"),
        max_length=50,
        choices=ArmorTypeChoices,
        blank=True,
    )

    # Deployment / environment
    deployment = models.CharField(
        verbose_name=_("deployment type"),
        max_length=50,
        choices=DeploymentChoices,
        blank=True,
    )
    fire_rating = models.CharField(
        verbose_name=_("fire rating"),
        max_length=50,
        choices=FireRatingChoices,
        blank=True,
    )

    # Sheath markings printed on the jacket by the manufacturer.
    # Empty = "no sheath marks on this cable type". When set, instances
    # (FiberCable, SlackLoop) read mark values in this unit.
    mark_unit = models.CharField(
        verbose_name=_("sheath mark unit"),
        max_length=10,
        choices=CableLengthUnitChoices,
        blank=True,
        help_text=_(
            "Unit of the distance markings printed on the cable jacket by the manufacturer. "
            "Empty if the cable type has no sheath markings."
        ),
    )

    # Strand markers (tight-buffer cables without tubes)
    strand_marker_interval = models.PositiveSmallIntegerField(
        verbose_name=_("strand marker interval"),
        default=0,
        help_text=_("Number of strands per marker group. 0 = no strand markers."),
    )
    strand_marker_color = ColorField(
        verbose_name=_("strand marker color"),
        blank=True,
    )
    strand_marker_type = models.CharField(
        verbose_name=_("strand marker type"),
        max_length=20,
        choices=MarkerTypeChoices,
        blank=True,
    )

    construction_image = models.ImageField(
        upload_to="fibercabletype-images",
        blank=True,
        verbose_name=_("construction image"),
        help_text=_("Cross-section or construction diagram of the cable."),
    )

    # Physical construction
    outer_diameter = models.FloatField(
        verbose_name=_("outer diameter"),
        blank=True,
        null=True,
        help_text=_("Cable outer diameter in millimeters."),
    )
    twist_factor_ratio = models.FloatField(
        verbose_name=_("twist factor ratio"),
        blank=True,
        null=True,
        help_text=_(
            "Dimensionless ratio of (glass length excess) over (sheath length); "
            "manufacturer spec for the helical pitch / lay factor. "
            "FiberCable.glass_length uses this to convert sheath distance to fiber distance."
        ),
    )

    notes = models.TextField(
        verbose_name=_("notes"),
        blank=True,
    )

    buffer_tube_template_count = CounterCacheField(
        to_model="netbox_fms.BufferTubeTemplate",
        to_field="fiber_cable_type",
    )
    ribbon_template_count = CounterCacheField(
        to_model="netbox_fms.RibbonTemplate",
        to_field="fiber_cable_type",
    )
    cable_element_template_count = CounterCacheField(
        to_model="netbox_fms.CableElementTemplate",
        to_field="fiber_cable_type",
    )

    clone_fields = (
        "manufacturer",
        "construction",
        "strand_count",
        "color_scheme",
        "mark_unit",
        "sheath_material",
        "jacket_color",
        "is_armored",
        "armor_type",
        "deployment",
        "fire_rating",
        "outer_diameter",
        "twist_factor_ratio",
    )

    class Meta:
        ordering = ("manufacturer", "model")
        unique_together = ("manufacturer", "model")
        verbose_name = _("fiber cable type")
        verbose_name_plural = _("fiber cable types")

    def __str__(self):
        """Return manufacturer and model name."""
        return f"{self.manufacturer} {self.model}"

    def get_absolute_url(self):
        """Return the detail URL for this fiber cable type."""
        return reverse("plugins:netbox_fms:fibercabletype", args=[self.pk])

    def clean(self):
        """Validate armor consistency and strand count against templates."""
        super().clean()

        # Armor type required if armored
        if self.is_armored and not self.armor_type:
            raise ValidationError({"armor_type": _("Armor type is required when cable is armored.")})
        if not self.is_armored and self.armor_type:
            raise ValidationError({"armor_type": _("Armor type should be blank when cable is not armored.")})

        # Validate strand_count matches templates (only if templates exist)
        if self.pk:
            template_count = self.get_strand_count_from_templates()
            if template_count > 0 and template_count != self.strand_count:
                raise ValidationError(
                    {
                        "strand_count": _(
                            "strand_count ({declared}) does not match the total fibers from templates ({computed})."
                        ).format(declared=self.strand_count, computed=template_count)
                    }
                )

    def get_strand_count_from_templates(self):
        """Compute total fiber count from buffer tube templates."""
        return sum(btt.get_total_fiber_count() for btt in self.buffer_tube_templates.all())

    def get_cable_profile(self):
        """Derive the cable profile key from template topology.

        The profile mirrors the rear-port structure the provisioning
        services create: one connector per RIBBON for ribbon constructions
        (ribbon-in-tube and central-core alike), else one per buffer tube,
        else a single connector spanning every strand. Checks both built-in
        NetBox profiles (CableProfileChoices) and custom fiber profiles
        registered via monkey-patch (FIBER_CABLE_PROFILES).
        """
        from dcim.choices import CableProfileChoices

        # Flatten all valid profile keys (built-in + monkey-patched custom)
        valid = set()
        for group in CableProfileChoices.CHOICES:
            for choice in group[1]:
                if isinstance(choice, (list, tuple)):
                    valid.add(choice[0])

        ribbons = list(self.ribbon_templates.all())
        if ribbons:
            fiber_counts = {rt.fiber_count for rt in ribbons}
            if len(fiber_counts) != 1:
                return None
            fibers = next(iter(fiber_counts))
            key = f"single-1c{fibers}p" if len(ribbons) == 1 else f"trunk-{len(ribbons)}c{fibers}p"
            return key if key in valid else None

        tubes = list(self.buffer_tube_templates.all())
        if not tubes:
            key = f"single-1c{self.strand_count}p"
            return key if key in valid else None

        fiber_counts = [t.get_total_fiber_count() for t in tubes]
        if len(set(fiber_counts)) != 1:
            return None

        key = f"trunk-{len(tubes)}c{fiber_counts[0]}p"
        return key if key in valid else None

    def get_attenuation(self, wavelength_nm):
        """Look up the maximum attenuation (dB/km) at a given wavelength.

        Returns ``None`` when no ``FiberAttenuationSpec`` row exists for
        this cable type at the requested wavelength.
        """
        spec = self.attenuation_specs.filter(wavelength_nm=wavelength_nm).first()
        return spec.max_loss_db_per_km if spec else None


class FiberAttenuationSpec(NetBoxModel):
    """Manufacturer-published max attenuation (dB/km) for a FiberCableType
    at a specific wavelength.

    The parent ``FiberCableType.fiber_type`` already encodes singlemode
    vs multimode, so the spec carries only wavelength + value. Multiple
    rows per cable type let a single product cover several operating
    wavelengths (e.g. SMF at 1310/1550/1625, MMF at 850/1300, CWDM/DWDM
    grid points). The loss-budget engine consults these rows to compute
    path loss from cable glass length.
    """

    fiber_cable_type = models.ForeignKey(
        to="netbox_fms.FiberCableType",
        on_delete=models.CASCADE,
        related_name="attenuation_specs",
        verbose_name=_("fiber cable type"),
    )
    wavelength_nm = models.PositiveSmallIntegerField(
        verbose_name=_("wavelength (nm)"),
        help_text=_("Operating wavelength in nanometres (e.g. 1310, 1550, 1625, 850, 1300)."),
    )
    max_loss_db_per_km = models.DecimalField(
        verbose_name=_("max loss (dB/km)"),
        max_digits=6,
        decimal_places=4,
        help_text=_("Manufacturer-specified maximum attenuation at this wavelength."),
    )

    clone_fields = ("fiber_cable_type",)

    class Meta:
        ordering = ("fiber_cable_type", "wavelength_nm")
        unique_together = (("fiber_cable_type", "wavelength_nm"),)
        verbose_name = _("fiber attenuation spec")
        verbose_name_plural = _("fiber attenuation specs")

    def __str__(self):
        """Return cable type, wavelength, and value."""
        return f"{self.fiber_cable_type} @ {self.wavelength_nm} nm: {self.max_loss_db_per_km} dB/km"

    def get_absolute_url(self):
        """Return the detail URL for this attenuation spec."""
        return reverse("plugins:netbox_fms:fiberattenuationspec", args=[self.pk])


class BufferTubeTemplate(TrackingModelMixin, NetBoxModel):
    """
    Defines a buffer tube within a FiberCableType.
    A tube contains either loose fibers (fiber_count set) or ribbons
    (fiber_count left blank, RibbonTemplates attached instead).
    """

    fiber_cable_type = models.ForeignKey(
        to="netbox_fms.FiberCableType",
        on_delete=models.CASCADE,
        related_name="buffer_tube_templates",
    )
    name = models.CharField(
        verbose_name=_("name"),
        max_length=64,
    )
    position = models.PositiveIntegerField(
        verbose_name=_("position"),
    )
    color = ColorField(
        verbose_name=_("color"),
        blank=True,
    )
    marker_count = models.PositiveSmallIntegerField(
        verbose_name=_("marker count"),
        default=0,
        help_text=_("Number of markers (dashes/rings/stripes) on this tube."),
    )
    marker_color = ColorField(
        verbose_name=_("marker color"),
        blank=True,
    )
    marker_type = models.CharField(
        verbose_name=_("marker type"),
        max_length=20,
        choices=MarkerTypeChoices,
        blank=True,
    )
    strand_marker_interval = models.PositiveSmallIntegerField(
        verbose_name=_("strand marker interval"),
        default=0,
        help_text=_("Number of strands per marker group. 0 = no strand markers."),
    )
    strand_marker_color = ColorField(
        verbose_name=_("strand marker color"),
        blank=True,
    )
    strand_marker_type = models.CharField(
        verbose_name=_("strand marker type"),
        max_length=20,
        choices=MarkerTypeChoices,
        blank=True,
    )
    fiber_count = models.PositiveIntegerField(
        verbose_name=_("fiber count"),
        help_text=_("Number of loose fibers in this tube. Leave blank if tube contains ribbons."),
        blank=True,
        null=True,
    )
    description = models.CharField(
        verbose_name=_("description"),
        max_length=200,
        blank=True,
    )

    class Meta:
        ordering = ("fiber_cable_type", "position")
        unique_together = ("fiber_cable_type", "name")
        verbose_name = _("buffer tube template")
        verbose_name_plural = _("buffer tube templates")

    def __str__(self):
        """Return cable type and tube name."""
        return f"{self.fiber_cable_type} → {self.name}"

    def get_absolute_url(self):
        """Return the detail URL for this buffer tube template."""
        return reverse("plugins:netbox_fms:buffertubetemplate", args=[self.pk])

    def clean(self):
        """Validate that fiber_count and ribbon templates are mutually exclusive."""
        super().clean()
        if self.pk and self.fiber_count and self.ribbon_templates.exists():
            raise ValidationError(
                {
                    "fiber_count": _(
                        "A tube cannot have both fiber_count and ribbon templates. "
                        "Set fiber_count to blank if this tube uses ribbons."
                    )
                }
            )

    def get_total_fiber_count(self):
        """Total fibers: either fiber_count (loose) or sum of ribbon fiber counts."""
        if self.fiber_count:
            return self.fiber_count
        total = self.ribbon_templates.aggregate(total=models.Sum("fiber_count"))["total"]
        return total or 0

    def instantiate(self, fiber_cable):
        """Create a BufferTube instance for the given FiberCable."""
        return BufferTube(
            fiber_cable=fiber_cable,
            name=self.name,
            position=self.position,
            color=self.color,
            marker_count=self.marker_count,
            marker_color=self.marker_color,
            marker_type=self.marker_type,
        )


class RibbonTemplate(TrackingModelMixin, NetBoxModel):
    """
    Defines a fiber ribbon within a FiberCableType.
    A ribbon may live inside a BufferTubeTemplate (ribbon-in-tube construction)
    or directly on the FiberCableType (central-core ribbon construction).
    """

    fiber_cable_type = models.ForeignKey(
        to="netbox_fms.FiberCableType",
        on_delete=models.CASCADE,
        related_name="ribbon_templates",
    )
    buffer_tube_template = models.ForeignKey(
        to="netbox_fms.BufferTubeTemplate",
        on_delete=models.CASCADE,
        related_name="ribbon_templates",
        blank=True,
        null=True,
        help_text=_("Parent tube for ribbon-in-tube construction. Leave blank for central-core ribbon."),
    )
    name = models.CharField(
        verbose_name=_("name"),
        max_length=64,
    )
    position = models.PositiveIntegerField(
        verbose_name=_("position"),
    )
    color = ColorField(
        verbose_name=_("color"),
        blank=True,
    )
    marker_count = models.PositiveSmallIntegerField(
        verbose_name=_("marker count"),
        default=0,
        help_text=_("Number of markers (dashes/rings/stripes) on this ribbon."),
    )
    marker_color = ColorField(
        verbose_name=_("marker color"),
        blank=True,
    )
    marker_type = models.CharField(
        verbose_name=_("marker type"),
        max_length=20,
        choices=MarkerTypeChoices,
        blank=True,
    )
    strand_marker_interval = models.PositiveSmallIntegerField(
        verbose_name=_("strand marker interval"),
        default=0,
        help_text=_("Number of strands per marker group. 0 = no strand markers."),
    )
    strand_marker_color = ColorField(
        verbose_name=_("strand marker color"),
        blank=True,
    )
    strand_marker_type = models.CharField(
        verbose_name=_("strand marker type"),
        max_length=20,
        choices=MarkerTypeChoices,
        blank=True,
    )
    fiber_count = models.PositiveIntegerField(
        verbose_name=_("fiber count"),
        help_text=_("Number of fibers in this ribbon (typically 12 or 24)."),
    )
    description = models.CharField(
        verbose_name=_("description"),
        max_length=200,
        blank=True,
    )

    class Meta:
        ordering = ("fiber_cable_type", "buffer_tube_template", "position")
        constraints = [
            models.UniqueConstraint(
                fields=["fiber_cable_type", "buffer_tube_template", "name"],
                name="unique_ribbon_template_with_tube",
                condition=models.Q(buffer_tube_template__isnull=False),
            ),
            models.UniqueConstraint(
                fields=["fiber_cable_type", "name"],
                name="unique_ribbon_template_without_tube",
                condition=models.Q(buffer_tube_template__isnull=True),
            ),
        ]
        verbose_name = _("ribbon template")
        verbose_name_plural = _("ribbon templates")

    def __str__(self):
        """Return parent (tube or cable type) and ribbon name."""
        parent = self.buffer_tube_template or self.fiber_cable_type
        return f"{parent} → {self.name}"

    def get_absolute_url(self):
        """Return the detail URL for this ribbon template."""
        return reverse("plugins:netbox_fms:ribbontemplate", args=[self.pk])

    def instantiate(self, fiber_cable, buffer_tube=None):
        """Create a Ribbon instance for the given FiberCable."""
        return Ribbon(
            fiber_cable=fiber_cable,
            buffer_tube=buffer_tube,
            name=self.name,
            position=self.position,
            color=self.color,
            marker_count=self.marker_count,
            marker_color=self.marker_color,
            marker_type=self.marker_type,
        )


class CableElementTemplate(TrackingModelMixin, NetBoxModel):
    """
    Defines a non-fiber component within a FiberCableType
    (strength members, power conductors, tracer wire, etc.).
    """

    fiber_cable_type = models.ForeignKey(
        to="netbox_fms.FiberCableType",
        on_delete=models.CASCADE,
        related_name="cable_element_templates",
    )
    name = models.CharField(
        verbose_name=_("name"),
        max_length=64,
    )
    element_type = models.CharField(
        verbose_name=_("element type"),
        max_length=50,
        choices=CableElementTypeChoices,
    )
    description = models.CharField(
        verbose_name=_("description"),
        max_length=200,
        blank=True,
    )

    class Meta:
        ordering = ("fiber_cable_type", "name")
        unique_together = ("fiber_cable_type", "name")
        verbose_name = _("cable element template")
        verbose_name_plural = _("cable element templates")

    def __str__(self):
        """Return cable type and element name."""
        return f"{self.fiber_cable_type} → {self.name}"

    def get_absolute_url(self):
        """Return the detail URL for this cable element template."""
        return reverse("plugins:netbox_fms:cableelementtemplate", args=[self.pk])

    def instantiate(self, fiber_cable):
        """Create a CableElement instance for the given FiberCable."""
        return CableElement(
            fiber_cable=fiber_cable,
            name=self.name,
            element_type=self.element_type,
        )


# ---------------------------------------------------------------------------
# Instance-level models
# ---------------------------------------------------------------------------


class FiberCable(NetBoxModel):
    """
    An instance of a FiberCableType, linked 1:1 to a NetBox Cable.
    Analogous to Device (instance of DeviceType).
    On creation, auto-instantiates BufferTubes, FiberStrands, and CableElements
    from the FiberCableType's templates.
    """

    cable = models.OneToOneField(
        to="dcim.Cable",
        on_delete=models.CASCADE,
        related_name="fiber_attributes",
    )
    fiber_cable_type = models.ForeignKey(
        to="netbox_fms.FiberCableType",
        on_delete=models.PROTECT,
        related_name="instances",
    )
    serial_number = models.CharField(
        verbose_name=_("serial number"),
        max_length=100,
        blank=True,
    )
    install_date = models.DateField(
        verbose_name=_("install date"),
        blank=True,
        null=True,
    )
    installed_by = models.ForeignKey(
        to="tenancy.Tenant",
        on_delete=models.PROTECT,
        related_name="installed_fiber_cables",
        verbose_name=_("installed by"),
        blank=True,
        null=True,
        help_text=_("Contractor or workforce that physically installed this cable."),
    )
    start_mark = models.DecimalField(
        verbose_name=_("start sheath mark"),
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
        help_text=_("Sheath distance mark at the A-end of the cable, read in the cable type's mark_unit."),
    )
    end_mark = models.DecimalField(
        verbose_name=_("end sheath mark"),
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
        help_text=_("Sheath distance mark at the B-end of the cable, read in the cable type's mark_unit."),
    )
    notes = models.TextField(
        verbose_name=_("notes"),
        blank=True,
    )

    clone_fields = ("fiber_cable_type",)

    # Not a field: a quiet import clears it before the first save, so the strands and cable elements
    # that save creates send no post_save (see netbox_fms.bulk).
    announce_components = True

    class Meta:
        ordering = ("cable",)
        verbose_name = _("fiber cable")
        verbose_name_plural = _("fiber cables")

    def __str__(self):
        """Return cable and fiber cable type."""
        return f"{self.cable} ({self.fiber_cable_type})"

    def get_absolute_url(self):
        """Return the detail URL for this fiber cable."""
        return reverse("plugins:netbox_fms:fibercable", args=[self.pk])

    @property
    def glass_length(self):
        """Optical-fibre length, derived from sheath length and the type's twist factor.

        Returns ``cable.length * (1 + twist_factor_ratio)`` as a Decimal in the
        same unit as ``cable.length_unit``. Returns ``None`` when either the
        sheath length or the cable type's twist factor is unset, since the
        conversion cannot be computed without both.
        """
        from decimal import Decimal

        sheath = self.cable.length if self.cable_id else None
        ratio = self.fiber_cable_type.twist_factor_ratio if self.fiber_cable_type_id else None
        if sheath is None or ratio is None:
            return None
        return sheath * (Decimal("1") + Decimal(str(ratio)))

    @property
    def calculated_loss_db(self):
        """Per-wavelength loss for this cable, sorted by wavelength.

        Returns a list of ``(wavelength_nm, loss_db)`` tuples computed
        as ``glass_length_km * spec.max_loss_db_per_km`` for each
        ``FiberAttenuationSpec`` row on the cable type, quantised to
        0.001 dB. Returns ``[]`` when ``glass_length`` is unresolvable
        or no spec rows exist.
        """
        from decimal import ROUND_HALF_UP, Decimal

        from utilities.conversion import to_meters

        gl = self.glass_length
        if gl is None or not self.fiber_cable_type_id or not self.cable_id:
            return []
        length_km = Decimal(to_meters(gl, self.cable.length_unit)) / Decimal(1000)
        quant = Decimal("0.001")
        result = [
            (int(spec.wavelength_nm), (length_km * spec.max_loss_db_per_km).quantize(quant, rounding=ROUND_HALF_UP))
            for spec in self.fiber_cable_type.attenuation_specs.all()
        ]
        return sorted(result)

    def clean(self):
        """Validate the linked Cable carries a fibre type and sheath marks are coherent."""
        super().clean()
        if self.cable_id and self.cable.type and self.cable.type not in FIBER_CABLE_TYPES:
            raise ValidationError(
                {
                    "cable": _(
                        "FiberCable can only be linked to a Cable with a fibre type (SMF or MMF variant); got '%(t)s'."
                    )
                    % {"t": self.cable.type}
                }
            )
        if self.cable_id:
            from .services import is_intra_closure_jumper

            if is_intra_closure_jumper(self.cable):
                raise ValidationError(
                    {
                        "cable": _(
                            "This cable joins front ports of a single device (a splice jumper); "
                            "it cannot carry a FiberCable."
                        )
                    }
                )
        if self.start_mark is not None and self.start_mark < 0:
            raise ValidationError({"start_mark": _("Start mark must be non-negative.")})
        if self.end_mark is not None and self.end_mark < 0:
            raise ValidationError({"end_mark": _("End mark must be non-negative.")})
        if (self.start_mark is not None or self.end_mark is not None) and self.fiber_cable_type_id:
            if not self.fiber_cable_type.mark_unit:
                raise ValidationError(
                    {
                        "start_mark": _(
                            "Cannot set sheath marks: the cable type does not declare a mark_unit "
                            "(no sheath markings on this product)."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        """Save and auto-instantiate components on first creation.

        Mirrors ``SlackLoop.save``: when start_mark and end_mark are inverted,
        swap them so the pair always represents a forward interval.
        """
        if self.start_mark is not None and self.end_mark is not None and self.end_mark < self.start_mark:
            self.start_mark, self.end_mark = self.end_mark, self.start_mark
        is_new = self.pk is None
        if is_new:
            with atomic():
                super().save(*args, **kwargs)
                self._instantiate_components()
        else:
            super().save(*args, **kwargs)

    @staticmethod
    def _strand_marker(local_position, template):
        """Compute strand marker fields from a template's strand_marker_* config."""
        interval = template.strand_marker_interval
        if not interval or interval <= 0:
            return 0, "", ""
        group = (local_position - 1) // interval
        if group == 0:
            return 0, "", ""
        return group, template.strand_marker_color, template.strand_marker_type

    def _instantiate_components(self):
        """
        Create tubes, ribbons, fibers, and cable elements from the type's templates.

        Handles four construction cases:
        1. Loose tube: tubes with fiber_count → fibers directly in tube
        2. Ribbon-in-tube: tubes with RibbonTemplates → ribbons inside tubes → fibers in ribbons
        3. Central-core ribbon: RibbonTemplates on type (no tube) → ribbons → fibers in ribbons
        4. Tight buffer / no tubes: fibers directly on cable
        """
        fct = self.fiber_cable_type
        strand_position = 1

        tube_templates = fct.buffer_tube_templates.all().order_by("position")
        # Central-core ribbons: ribbon templates not assigned to any tube
        central_ribbon_templates = fct.ribbon_templates.filter(
            buffer_tube_template__isnull=True,
        ).order_by("position")

        # Process buffer tubes
        for tt in tube_templates:
            tube = tt.instantiate(fiber_cable=self)
            tube.save()

            ribbon_templates = tt.ribbon_templates.all().order_by("position")
            if ribbon_templates.exists():
                # Ribbon-in-tube: create ribbons and fibers within each ribbon
                for rt in ribbon_templates:
                    ribbon = rt.instantiate(fiber_cable=self, buffer_tube=tube)
                    ribbon.save()
                    strand_position = self._create_fibers_in_ribbon(
                        ribbon,
                        tube,
                        rt,
                        strand_position,
                    )
            elif tt.fiber_count:
                # Loose tube: create fibers directly in tube
                fibers = []
                for i in range(1, tt.fiber_count + 1):
                    hex_color, _ = get_strand_color(i, fct.color_scheme)
                    mk_count, mk_color, mk_type = self._strand_marker(i, tt)
                    fibers.append(
                        FiberStrand(
                            fiber_cable=self,
                            buffer_tube=tube,
                            name=f"{tube.name}-F{i}",
                            position=strand_position,
                            color=hex_color,
                            marker_count=mk_count,
                            marker_color=mk_color,
                            marker_type=mk_type,
                        )
                    )
                    strand_position += 1
                self._create_components(FiberStrand, fibers)

        # Central-core ribbons (no tube)
        if central_ribbon_templates.exists():
            for rt in central_ribbon_templates:
                ribbon = rt.instantiate(fiber_cable=self)
                ribbon.save()
                strand_position = self._create_fibers_in_ribbon(
                    ribbon,
                    None,
                    rt,
                    strand_position,
                )
        elif not tube_templates.exists():
            # Tight buffer / simple cable: create fibers directly on cable
            fibers = []
            for i in range(1, fct.strand_count + 1):
                hex_color, _ = get_strand_color(i, fct.color_scheme)
                mk_count, mk_color, mk_type = self._strand_marker(i, fct)
                fibers.append(
                    FiberStrand(
                        fiber_cable=self,
                        name=f"F{i}",
                        position=i,
                        color=hex_color,
                        marker_count=mk_count,
                        marker_color=mk_color,
                        marker_type=mk_type,
                    )
                )
            self._create_components(FiberStrand, fibers)

        # Instantiate cable elements
        elements = [et.instantiate(fiber_cable=self) for et in fct.cable_element_templates.all()]
        self._create_components(CableElement, elements)

    def _create_components(self, model, instances):
        """Insert components in bulk and, unless the caller asked for quiet, send the post_save a bulk insert skips."""
        from .bulk import announce

        model.objects.bulk_create(instances)
        if self.announce_components:
            announce(model, instances)

    def _create_fibers_in_ribbon(self, ribbon, buffer_tube, ribbon_template, start_position):
        """Create fiber strands within a ribbon. Returns next strand position."""
        fibers = []
        for i in range(1, ribbon_template.fiber_count + 1):
            hex_color, _ = get_strand_color(i, self.fiber_cable_type.color_scheme)
            mk_count, mk_color, mk_type = self._strand_marker(i, ribbon_template)
            fibers.append(
                FiberStrand(
                    fiber_cable=self,
                    buffer_tube=buffer_tube,
                    ribbon=ribbon,
                    name=f"{ribbon.name}-F{i}",
                    position=start_position,
                    color=hex_color,
                    marker_count=mk_count,
                    marker_color=mk_color,
                    marker_type=mk_type,
                )
            )
            start_position += 1
        self._create_components(FiberStrand, fibers)
        return start_position


class BufferTube(NetBoxModel):
    """
    A buffer tube instance within a FiberCable.
    Contains FiberStrand children.
    """

    fiber_cable = models.ForeignKey(
        to="netbox_fms.FiberCable",
        on_delete=models.CASCADE,
        related_name="buffer_tubes",
    )
    name = models.CharField(
        verbose_name=_("name"),
        max_length=64,
    )
    position = models.PositiveIntegerField(
        verbose_name=_("position"),
    )
    color = ColorField(
        verbose_name=_("color"),
        blank=True,
    )
    marker_count = models.PositiveSmallIntegerField(
        verbose_name=_("marker count"),
        default=0,
    )
    marker_color = ColorField(
        verbose_name=_("marker color"),
        blank=True,
    )
    marker_type = models.CharField(
        verbose_name=_("marker type"),
        max_length=20,
        choices=MarkerTypeChoices,
        blank=True,
    )

    class Meta:
        ordering = ("fiber_cable", "position")
        unique_together = ("fiber_cable", "name")
        verbose_name = _("buffer tube")
        verbose_name_plural = _("buffer tubes")

    def __str__(self):
        """Return cable and tube name."""
        return f"{self.fiber_cable.cable} → {self.name}"

    def get_absolute_url(self):
        """Return the detail URL for the parent fiber cable."""
        return reverse("plugins:netbox_fms:fibercable", args=[self.fiber_cable.pk])


class Ribbon(NetBoxModel):
    """
    A fiber ribbon instance within a FiberCable, optionally inside a BufferTube.
    Contains FiberStrand children.
    """

    fiber_cable = models.ForeignKey(
        to="netbox_fms.FiberCable",
        on_delete=models.CASCADE,
        related_name="ribbons",
    )
    buffer_tube = models.ForeignKey(
        to="netbox_fms.BufferTube",
        on_delete=models.CASCADE,
        related_name="ribbons",
        blank=True,
        null=True,
    )
    name = models.CharField(
        verbose_name=_("name"),
        max_length=64,
    )
    position = models.PositiveIntegerField(
        verbose_name=_("position"),
    )
    color = ColorField(
        verbose_name=_("color"),
        blank=True,
    )
    marker_count = models.PositiveSmallIntegerField(
        verbose_name=_("marker count"),
        default=0,
    )
    marker_color = ColorField(
        verbose_name=_("marker color"),
        blank=True,
    )
    marker_type = models.CharField(
        verbose_name=_("marker type"),
        max_length=20,
        choices=MarkerTypeChoices,
        blank=True,
    )

    class Meta:
        ordering = ("fiber_cable", "position")
        unique_together = ("fiber_cable", "name")
        verbose_name = _("ribbon")
        verbose_name_plural = _("ribbons")

    def __str__(self):
        """Return cable and ribbon name."""
        return f"{self.fiber_cable.cable} → {self.name}"

    def get_absolute_url(self):
        """Return the detail URL for the parent fiber cable."""
        return reverse("plugins:netbox_fms:fibercable", args=[self.fiber_cable.pk])


class FiberStrandQuerySet(RestrictedQuerySet):
    def landed_on(self, front_port_ids):
        """Strands whose A or B end landed on any of the given FrontPort ids.

        The single definition of "a strand is landed on this port" -- FMS
        ownership checks, circuit node creation, and trace prefetches must
        all agree on it.
        """
        return self.filter(models.Q(front_port_a_id__in=front_port_ids) | models.Q(front_port_b_id__in=front_port_ids))

    def faulted(self):
        """Strands named by an open fault, or on a cable with an open whole-cable fault.

        Built on FiberFaultQuerySet, the single definition of an open fault.
        """
        open_faults = FiberFault.objects.open()
        return self.filter(
            models.Q(pk__in=FiberStrand.objects.filter(faults__in=open_faults).values("pk"))
            | models.Q(fiber_cable__in=open_faults.whole_cable().values("fiber_cable"))
        )


class FiberStrand(NetBoxModel):
    """
    An individual fiber strand within a FiberCable, optionally inside a BufferTube
    and/or a Ribbon.
    """

    fiber_cable = models.ForeignKey(
        to="netbox_fms.FiberCable",
        on_delete=models.CASCADE,
        related_name="fiber_strands",
    )
    buffer_tube = models.ForeignKey(
        to="netbox_fms.BufferTube",
        on_delete=models.CASCADE,
        related_name="fiber_strands",
        blank=True,
        null=True,
    )
    ribbon = models.ForeignKey(
        to="netbox_fms.Ribbon",
        on_delete=models.CASCADE,
        related_name="fiber_strands",
        blank=True,
        null=True,
    )
    name = models.CharField(
        verbose_name=_("name"),
        max_length=64,
    )
    position = models.PositiveIntegerField(
        verbose_name=_("position"),
        help_text=_("Overall strand position within the cable (1-indexed)."),
    )
    color = ColorField(
        verbose_name=_("color"),
        blank=True,
    )
    marker_count = models.PositiveSmallIntegerField(
        verbose_name=_("marker count"),
        default=0,
    )
    marker_color = ColorField(
        verbose_name=_("marker color"),
        blank=True,
    )
    marker_type = models.CharField(
        verbose_name=_("marker type"),
        max_length=20,
        choices=MarkerTypeChoices,
        blank=True,
    )
    front_port_a = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.SET_NULL,
        related_name="fiber_strands_a",
        blank=True,
        null=True,
        verbose_name=_("front port (A-side)"),
        help_text=_("The dcim FrontPort on the cable's A-side termination."),
    )
    front_port_b = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.SET_NULL,
        related_name="fiber_strands_b",
        blank=True,
        null=True,
        verbose_name=_("front port (B-side)"),
        help_text=_("The dcim FrontPort on the cable's B-side termination."),
    )

    objects = FiberStrandQuerySet.as_manager()

    class Meta:
        ordering = ("fiber_cable", "position")
        unique_together = ("fiber_cable", "position")
        verbose_name = _("fiber strand")
        verbose_name_plural = _("fiber strands")

    def __str__(self):
        """Return cable and strand name."""
        return f"{self.fiber_cable.cable} → {self.name}"

    def get_absolute_url(self):
        """Return the detail URL for the parent fiber cable."""
        return reverse("plugins:netbox_fms:fibercable", args=[self.fiber_cable.pk])


def cable_device_ids(cable_id):
    """Devices on either end of a cable, from the terminations' cached device column."""
    from dcim.models import CableTermination

    return set(
        CableTermination.objects.filter(cable_id=cable_id, _device_id__isnull=False).values_list(
            "_device_id", flat=True
        )
    )


def validate_fault_strands(fiber_cable, strands):
    """Refuse strands that do not belong to ``fiber_cable``.

    FiberFault.clean() cannot see an unsaved many-to-many, so forms and serializers call this.
    """
    foreign = [strand.name for strand in strands if strand.fiber_cable_id != fiber_cable.pk]
    if foreign:
        raise ValidationError({"strands": _("Strands not on this cable: %(names)s.") % {"names": ", ".join(foreign)}})


class FiberFaultQuerySet(RestrictedQuerySet):
    def open(self):
        """Faults still open. The single definition of "open" shared by filters, views and path analysis."""
        return self.filter(status=FiberFaultStatusChoices.OPEN)

    def whole_cable(self):
        """Faults naming no strands, which affect every strand on the cable."""
        return self.filter(strands__isnull=True)


class FiberFault(NetBoxModel):
    """
    A reported fault on a FiberCable, either on the whole cable or on specific strands.

    An empty ``strands`` set means the whole cable is affected.
    """

    fiber_cable = models.ForeignKey(
        to="netbox_fms.FiberCable",
        on_delete=models.CASCADE,
        related_name="faults",
    )
    strands = models.ManyToManyField(
        to="netbox_fms.FiberStrand",
        related_name="faults",
        blank=True,
        help_text=_("Affected strands. Leave empty when the whole cable is affected."),
    )
    status = models.CharField(
        verbose_name=_("status"),
        max_length=30,
        choices=FiberFaultStatusChoices,
        default=FiberFaultStatusChoices.OPEN,
    )
    reported_at = models.DateTimeField(
        verbose_name=_("reported at"),
        default=timezone.now,
    )
    resolved_at = models.DateTimeField(
        verbose_name=_("resolved at"),
        blank=True,
        null=True,
    )
    location_mark = models.DecimalField(
        verbose_name=_("location mark"),
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
        help_text=_("Approximate sheath mark of the fault, in the cable type's mark_unit."),
    )
    located_at_status = models.CharField(
        verbose_name=_("located at status"),
        max_length=30,
        choices=FiberFaultLocatedAtStatusChoices,
        default=FiberFaultLocatedAtStatusChoices.NONE,
    )
    located_at = models.ForeignKey(
        to="dcim.Device",
        on_delete=models.CASCADE,
        related_name="located_faults",
        blank=True,
        null=True,
        verbose_name=_("located at"),
        help_text=_("Closure the fault sits at, such as a broken splice."),
    )
    distance_from_a = models.DecimalField(
        verbose_name=_("distance from A end"),
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        blank=True,
        null=True,
        help_text=_("Where the fault lies along the cable, in meters from its A end."),
    )
    estimate_note = models.CharField(
        verbose_name=_("estimate note"),
        max_length=200,
        blank=True,
    )
    otdr_origin = models.ForeignKey(
        to="dcim.Device",
        on_delete=models.SET_NULL,
        related_name="+",
        blank=True,
        null=True,
        help_text=_("Device the OTDR trace was shot from."),
    )
    otdr_distance = models.DecimalField(
        verbose_name=_("OTDR distance"),
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        blank=True,
        null=True,
        help_text=_("Optical distance from the OTDR origin, in meters."),
    )
    otdr_strand = models.ForeignKey(
        to="netbox_fms.FiberStrand",
        on_delete=models.SET_NULL,
        related_name="+",
        blank=True,
        null=True,
        help_text=_("Strand the OTDR trace was shot on."),
    )
    description = models.CharField(
        verbose_name=_("description"),
        max_length=200,
        blank=True,
    )
    comments = models.TextField(
        verbose_name=_("comments"),
        blank=True,
    )

    EVIDENCE_FIELDS = ("location_mark", "otdr_origin_id", "otdr_distance", "otdr_strand_id")

    objects = FiberFaultQuerySet.as_manager()

    class Meta:
        ordering = ("-reported_at", "pk")
        verbose_name = _("fiber fault")
        verbose_name_plural = _("fiber faults")

    def __str__(self):
        """Return the cable and the report date."""
        return f"Fault on {self.fiber_cable.cable} ({self.reported_at:%Y-%m-%d})"

    def get_absolute_url(self):
        """Return the detail URL."""
        return reverse("plugins:netbox_fms:fiberfault", args=[self.pk])

    def get_status_color(self):
        """Return the badge color of the current status."""
        return FiberFaultStatusChoices.colors.get(self.status)

    def get_located_at_status_color(self):
        """Return the badge color of the location status."""
        return FiberFaultLocatedAtStatusChoices.colors.get(self.located_at_status)

    def confirm_located_at(self):
        """Mark the location confirmed and drop the estimate note (does not save)."""
        self.located_at_status = FiberFaultLocatedAtStatusChoices.CONFIRMED
        self.estimate_note = ""

    def clear_located_at(self):
        """Remove the closure, the distance, their status and the note (does not save)."""
        self.located_at_status = FiberFaultLocatedAtStatusChoices.NONE
        self.located_at = None
        self.distance_from_a = None
        self.estimate_note = ""

    def _clean_location(self):
        """Field errors for a closure, distance or mark that does not fit the cable, keyed by field.

        Each is checked against the cable only when it is new or changed: a cable re-terminated, re-measured
        or cut shorter later must not block other edits, such as resolving the fault.
        """
        if self.located_at_id is not None and self.distance_from_a is not None:
            return {"distance_from_a": _("A fault sits at a closure or at a distance along the cable, not both.")}
        if not self.fiber_cable_id:
            return {}
        stored = FiberFault.objects.filter(pk=self.pk, fiber_cable_id=self.fiber_cable_id).values(
            "located_at_id", "distance_from_a", "location_mark"
        )
        stored = stored.first() if self.pk else None
        if self.located_at_id is not None and (stored is None or stored["located_at_id"] != self.located_at_id):
            if self.located_at_id not in cable_device_ids(self.fiber_cable.cable_id):
                return {"located_at": _("The device does not terminate this cable.")}
        from .fault_location import distance_past_cable, mark_within_cable

        if self.distance_from_a is not None and (stored is None or stored["distance_from_a"] != self.distance_from_a):
            if distance_past_cable(self.fiber_cable, self.distance_from_a):
                return {"distance_from_a": _("The distance runs past the end of the cable.")}
        if (
            self.location_mark is not None
            and (stored is None or stored["location_mark"] != self.location_mark)
            and not mark_within_cable(self.fiber_cable, self.location_mark)
        ):
            return {"location_mark": _("Location mark must lie between the cable's start and end marks.")}
        return {}

    def clean(self):
        """Validate the location mark, the closure or distance, the OTDR evidence and the resolution date."""
        super().clean()
        errors = self._clean_location()
        if (self.otdr_origin_id is None) != (self.otdr_distance is None):
            missing = "otdr_origin" if self.otdr_origin_id is None else "otdr_distance"
            errors[missing] = _("OTDR origin and distance go together.")
        if errors:
            raise ValidationError(errors)
        if self.resolved_at and self.reported_at and self.resolved_at < self.reported_at:
            raise ValidationError({"resolved_at": _("Resolved time cannot precede the reported time.")})

    def save(self, *args, **kwargs):
        """Keep resolved_at consistent with the status, and re-estimate the location when its evidence changed."""
        from .fault_location import apply_estimate

        if self.status == FiberFaultStatusChoices.RESOLVED:
            if self.resolved_at is None:
                self.resolved_at = timezone.now()
        else:
            self.resolved_at = None
        stored = FiberFault.objects.filter(pk=self.pk).values(*self.EVIDENCE_FIELDS).first() if self.pk else None
        if stored is None or any(stored[name] != getattr(self, name) for name in self.EVIDENCE_FIELDS):
            apply_estimate(self)
        super().save(*args, **kwargs)


def apply_user_located_at(fault, located_at, distance_from_a):
    """Apply the closure and distance a user submitted, and set the location status to match (does not save).

    A closure or distance the user sets is confirmed. Clearing both resets the location, whatever its status.
    An unchanged location keeps its status, so re-saving an estimated distance does not confirm it. Forms and
    serializers share this rule.
    """
    changed = (fault.located_at_id, fault.distance_from_a) != (getattr(located_at, "pk", None), distance_from_a)
    fault.located_at, fault.distance_from_a = located_at, distance_from_a
    if not changed:
        return
    if fault.located_at_id is not None or fault.distance_from_a is not None:
        fault.confirm_located_at()
    else:
        fault.clear_located_at()


class CableElement(NetBoxModel):
    """
    A non-fiber component within a FiberCable
    (strength member, power conductor, tracer wire, etc.).
    """

    fiber_cable = models.ForeignKey(
        to="netbox_fms.FiberCable",
        on_delete=models.CASCADE,
        related_name="cable_elements",
    )
    name = models.CharField(
        verbose_name=_("name"),
        max_length=64,
    )
    element_type = models.CharField(
        verbose_name=_("element type"),
        max_length=50,
        choices=CableElementTypeChoices,
    )

    class Meta:
        ordering = ("fiber_cable", "name")
        unique_together = ("fiber_cable", "name")
        verbose_name = _("cable element")
        verbose_name_plural = _("cable elements")

    def __str__(self):
        """Return cable and element name."""
        return f"{self.fiber_cable.cable} → {self.name}"

    def get_absolute_url(self):
        """Return the detail URL for this cable element."""
        return reverse("plugins:netbox_fms:cableelement", args=[self.pk])


# ---------------------------------------------------------------------------
# Splice planning
# ---------------------------------------------------------------------------


class SpliceProject(NetBoxModel):
    """Groups multiple closure-level splice plans into a route/job scope."""

    name = models.CharField(
        verbose_name=_("name"),
        max_length=100,
    )
    description = models.TextField(
        verbose_name=_("description"),
        blank=True,
    )

    clone_fields = ("description",)

    class Meta:
        ordering = ("name",)
        verbose_name = _("splice project")
        verbose_name_plural = _("splice projects")

    def __str__(self):
        """Return the project name."""
        return self.name

    def get_absolute_url(self):
        """Return the detail URL for this splice project."""
        return reverse("plugins:netbox_fms:spliceproject", args=[self.pk])


class SplicePlanQuerySet(RestrictedQuerySet):
    def with_counts(self):
        return self.annotate(
            entry_count=models.Count("entries"),
            tray_count=models.Count("entries__tray", distinct=True),
            cable_count=models.Count("closure__cable_entries", distinct=True),
        )

    def mark_stale(self):
        """Flag the plans for a fresh diff, without a change-log entry."""
        return self.filter(diff_stale=False).update(diff_stale=True)


class SplicePlan(NetBoxModel):
    """
    A splice plan represents the desired state of all splice connections
    within a closure (Device). One plan per closure.
    """

    closure = models.ForeignKey(
        to="dcim.Device",
        on_delete=models.CASCADE,
        related_name="splice_plans",
        verbose_name=_("closure"),
    )
    project = models.ForeignKey(
        to="netbox_fms.SpliceProject",
        on_delete=models.SET_NULL,
        related_name="plans",
        verbose_name=_("project"),
        blank=True,
        null=True,
    )
    name = models.CharField(
        verbose_name=_("name"),
        max_length=100,
    )
    description = models.TextField(
        verbose_name=_("description"),
        blank=True,
    )
    status = models.CharField(
        verbose_name=_("status"),
        max_length=50,
        choices=SplicePlanStatusChoices,
        default=SplicePlanStatusChoices.DRAFT,
    )
    submitted_by = models.ForeignKey(
        to="users.User",
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("submitted by"),
        blank=True,
        null=True,
    )
    cached_diff = models.JSONField(
        verbose_name=_("cached diff"),
        blank=True,
        null=True,
    )
    diff_stale = models.BooleanField(
        verbose_name=_("diff stale"),
        default=True,
    )

    objects = SplicePlanQuerySet.as_manager()

    clone_fields = ("project", "closure")

    # Valid status transitions: {from_status: set(to_statuses)}
    _VALID_TRANSITIONS = {
        SplicePlanStatusChoices.DRAFT: {
            SplicePlanStatusChoices.PENDING_APPROVAL,
            SplicePlanStatusChoices.ARCHIVED,
        },
        SplicePlanStatusChoices.PENDING_APPROVAL: {
            SplicePlanStatusChoices.APPROVED,
            SplicePlanStatusChoices.DRAFT,
            SplicePlanStatusChoices.ARCHIVED,
        },
        SplicePlanStatusChoices.APPROVED: {
            SplicePlanStatusChoices.ARCHIVED,
            SplicePlanStatusChoices.DRAFT,
        },
        SplicePlanStatusChoices.ARCHIVED: set(),  # Terminal state
    }

    class Meta:
        ordering = ("closure", "name")
        verbose_name = _("splice plan")
        verbose_name_plural = _("splice plans")
        permissions = [
            ("approve_spliceplan", "Can approve/reject splice plans"),
        ]

    def transition_requires_approver(self, new_status, user):
        """Whether moving this plan to ``new_status`` needs approve_spliceplan.

        Leaving draft (submit, archive) is open to anyone with change
        permission; every transition out of a non-draft status requires an
        approver, except the submitter withdrawing their own pending plan
        back to draft.
        """
        if self.status == SplicePlanStatusChoices.DRAFT:
            return False
        if (
            self.status == SplicePlanStatusChoices.PENDING_APPROVAL
            and new_status == SplicePlanStatusChoices.DRAFT
            and user is not None
            and self.submitted_by_id == user.pk
        ):
            return False
        return True

    def clean(self):
        super().clean()

        # Validate status transition for existing plans; reverting a branch walks them backwards
        if self.pk and not replaying():
            old_status = SplicePlan.objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if old_status and old_status != self.status:
                valid = self._VALID_TRANSITIONS.get(old_status, set())
                if self.status not in valid:
                    raise ValidationError({"status": f"Invalid transition from '{old_status}' to '{self.status}'."})

        # pending_approval requires submitted_by
        if self.status == SplicePlanStatusChoices.PENDING_APPROVAL and not self.submitted_by_id:
            raise ValidationError({"submitted_by": "A plan in 'pending_approval' must have a submitted_by user."})

    @property
    def is_editable(self):
        """Return True when the plan's entries may still be changed."""
        return self.status == SplicePlanStatusChoices.DRAFT

    def __str__(self):
        """Return the plan name."""
        return self.name

    def save(self, *args, **kwargs):
        """Drop the cached diff with every full save.

        The closure may have changed, and an instance loaded earlier must not
        write an outdated cache back as fresh.
        """
        if kwargs.get("update_fields") is None and not self._state.adding:
            self.diff_stale = True
        super().save(*args, **kwargs)

    def serialize_object(self, exclude=None):
        """Leave the diff cache out of change records: it is derived data and differs between branches."""
        return super().serialize_object(exclude=[*(exclude or []), "cached_diff", "diff_stale"])

    def get_absolute_url(self):
        """Return the detail URL for this splice plan."""
        return reverse("plugins:netbox_fms:spliceplan", args=[self.pk])


class SplicePlanEntryQuerySet(RestrictedQuerySet):
    def referencing(self, front_port_id):
        """Entries splicing the given FrontPort on either side."""
        return self.filter(models.Q(fiber_a_id=front_port_id) | models.Q(fiber_b_id=front_port_id))

    def live(self):
        """Entries of plans that are not archived."""
        return self.exclude(plan__status=SplicePlanStatusChoices.ARCHIVED)


class SplicePlanEntry(NetBoxModel):
    """
    A single desired FrontPort↔FrontPort connection within a splice plan.
    Each entry represents one splice or inter-platter route.
    """

    plan = models.ForeignKey(
        to="netbox_fms.SplicePlan",
        on_delete=models.CASCADE,
        related_name="entries",
    )
    tray = models.ForeignKey(
        to="dcim.Module",
        on_delete=models.CASCADE,
        related_name="splice_plan_entries",
        verbose_name=_("tray"),
        help_text=_("Tray owning fiber_a (canonical tray for this entry)."),
    )
    fiber_a = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.CASCADE,
        related_name="splice_entries_a",
        verbose_name=_("fiber A"),
    )
    fiber_b = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.CASCADE,
        related_name="splice_entries_b",
        verbose_name=_("fiber B"),
    )
    notes = models.TextField(
        verbose_name=_("notes"),
        blank=True,
    )
    is_express = models.BooleanField(
        verbose_name=_("express"),
        default=False,
        help_text=_("Fiber passes through closure without being physically spliced."),
    )
    change_note = models.CharField(
        verbose_name=_("change note"),
        max_length=200,
        blank=True,
        help_text=_("Changelog message from the save that created/modified this entry."),
    )

    objects = SplicePlanEntryQuerySet.as_manager()

    class Meta:
        ordering = ("plan", "pk")
        unique_together = (
            ("plan", "fiber_a"),
            ("plan", "fiber_b"),
        )
        verbose_name = _("splice plan entry")
        verbose_name_plural = _("splice plan entries")

    def __str__(self):
        """Return fiber A to fiber B representation."""
        return f"{self.fiber_a} → {self.fiber_b}"

    def get_absolute_url(self):
        """Return the detail URL for this splice plan entry."""
        return reverse("plugins:netbox_fms:spliceplanentry", args=[self.pk])

    def to_objectchange(self, action):
        """Link changelog entries to the parent SplicePlan."""
        objectchange = super().to_objectchange(action)
        objectchange.related_object = self.plan
        return objectchange

    @property
    def is_inter_platter(self):
        """True if fiber_a and fiber_b are on different tray modules."""
        return self.fiber_a.module_id != self.fiber_b.module_id

    def clean(self):
        """Validate both FrontPorts belong to the closure and tray matches fiber_a."""
        super().clean()
        # Validate both FrontPorts belong to the plan's closure Device
        if self.fiber_a.device_id != self.plan.closure_id:
            raise ValidationError({"fiber_a": _("FrontPort must belong to the plan's closure device.")})
        if self.fiber_b.device_id != self.plan.closure_id:
            raise ValidationError({"fiber_b": _("FrontPort must belong to the plan's closure device.")})
        # Validate tray matches fiber_a's module
        if self.fiber_a.module_id != self.tray_id:
            raise ValidationError({"tray": _("Tray must match fiber_a's parent module.")})

        # Fiber exclusivity: check that fiber_a and fiber_b aren't claimed
        # by another non-archived plan on the same closure
        if not self.plan_id:
            return

        active_statuses = [
            SplicePlanStatusChoices.DRAFT,
            SplicePlanStatusChoices.PENDING_APPROVAL,
            SplicePlanStatusChoices.APPROVED,
        ]

        # Get all non-archived plans on the same closure, excluding this entry's plan
        other_plan_ids = (
            SplicePlan.objects.filter(
                closure_id=self.plan.closure_id,
                status__in=active_statuses,
            )
            .exclude(pk=self.plan_id)
            .values_list("pk", flat=True)
        )

        if not other_plan_ids:
            return

        # Check fiber_a
        if self.fiber_a_id:
            conflict = (
                SplicePlanEntry.objects.filter(
                    plan_id__in=other_plan_ids,
                )
                .referencing(self.fiber_a_id)
                .select_related("plan")
                .first()
            )

            if conflict:
                raise ValidationError(
                    {"fiber_a": f"Fiber {self.fiber_a} is already claimed by plan '{conflict.plan.name}'."}
                )

        # Check fiber_b
        if self.fiber_b_id:
            conflict = (
                SplicePlanEntry.objects.filter(
                    plan_id__in=other_plan_ids,
                )
                .referencing(self.fiber_b_id)
                .select_related("plan")
                .first()
            )

            if conflict:
                raise ValidationError(
                    {"fiber_b": f"Fiber {self.fiber_b} is already claimed by plan '{conflict.plan.name}'."}
                )


class ClosureCableEntry(NetBoxModel):
    """Tracks which port/gland on a closure each cable enters through."""

    closure = models.ForeignKey(
        to="dcim.Device",
        on_delete=models.CASCADE,
        related_name="cable_entries",
        verbose_name=_("closure"),
    )
    fiber_cable = models.ForeignKey(
        to="netbox_fms.FiberCable",
        on_delete=models.CASCADE,
        related_name="closure_entries",
        verbose_name=_("fiber cable"),
    )
    entrance_label = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("entrance label"),
        help_text=_("Free-text gland/entrance name"),
    )
    notes = models.TextField(
        verbose_name=_("notes"),
        blank=True,
    )

    clone_fields = ("closure",)

    class Meta:
        ordering = ("closure", "entrance_label")
        unique_together = (("closure", "fiber_cable"),)
        verbose_name = _("closure cable entry")
        verbose_name_plural = _("closure cable entries")

    def __str__(self):
        """Return closure, entrance label, and fiber cable."""
        label = self.entrance_label or "\u2014"
        return f"{self.closure} \u2192 {label} ({self.fiber_cable})"

    def clean(self):
        """Reject pairs where the fiber cable's dcim.Cable does not reach the closure.

        A branch replay restores a cable's terminations and its entries one
        by one, so the pair can be incomplete at that moment.
        """
        super().clean()
        if self.closure_id and self.fiber_cable_id and not replaying():
            from .services import fiber_cable_terminates_on

            if not fiber_cable_terminates_on(self.fiber_cable, self.closure_id):
                raise ValidationError(
                    {"fiber_cable": _("This fiber cable does not terminate on the selected closure.")}
                )

    def get_absolute_url(self):
        """Return the detail URL for this closure cable entry."""
        return reverse("plugins:netbox_fms:closurecableentry", args=[self.pk])


# ---------------------------------------------------------------------------
# Tray Profiles & Tube Assignments
# ---------------------------------------------------------------------------


class TrayProfile(NetBoxModel):
    """Overlay on dcim.ModuleType declaring it as a splice tray or express basket."""

    module_type = models.OneToOneField(
        to="dcim.ModuleType",
        on_delete=models.CASCADE,
        related_name="tray_profile",
        verbose_name=_("module type"),
    )
    tray_role = models.CharField(
        max_length=50,
        choices=TrayRoleChoices,
        verbose_name=_("tray role"),
    )
    splice_capacity = models.PositiveIntegerField(
        default=24,
        verbose_name=_("splice capacity"),
        help_text=_("Number of splice positions in this tray. Each position joins one A-side and one B-side strand."),
    )
    tube_capacity = models.PositiveIntegerField(
        blank=True,
        null=True,
        verbose_name=_("tube capacity"),
        help_text=_("Number of buffer tubes this tray can hold. Leave blank for no limit."),
    )
    description = models.TextField(blank=True, verbose_name=_("description"))

    clone_fields = ("tray_role", "splice_capacity", "tube_capacity")

    class Meta:
        ordering = ("module_type",)
        verbose_name = _("tray profile")
        verbose_name_plural = _("tray profiles")

    def __str__(self):
        return f"{self.module_type} ({self.get_tray_role_display()})"

    def get_absolute_url(self):
        return reverse("plugins:netbox_fms:trayprofile", args=[self.pk])

    def clean(self):
        """Refuse a non-splice-tray role while tube assignments depend on this module type.

        TubeAssignment.clean() only accepts splice trays, so letting the
        profile leave that role afterwards (or be recreated as an express
        basket over leftover assignments) would strand assignments in a
        state the rest of the plugin considers impossible.
        """
        super().clean()
        if self.tray_role != TrayRoleChoices.SPLICE_TRAY and self.module_type_id:
            from dcim.models import Device

            closures = sorted(
                {
                    str(closure)
                    for closure in Device.objects.filter(
                        pk__in=TubeAssignment.objects.filter(tray__module_type_id=self.module_type_id).values(
                            "closure_id"
                        )
                    )
                }
            )
            if closures:
                raise ValidationError(
                    {
                        "tray_role": _(
                            "Cannot set role to %(role)s: tube assignments still reference trays of "
                            "this module type on %(closures)s. Delete or re-point those assignments first."
                        )
                        % {"role": self.get_tray_role_display(), "closures": ", ".join(closures)}
                    }
                )


class TubeAssignment(NetBoxModel):
    """Links a BufferTube to a splice tray (dcim.Module) on a closure device.

    The closure FK is an intentional denormalization (derivable from tray.device)
    kept to enable the unique_together constraint on (closure, buffer_tube).
    """

    closure = models.ForeignKey(
        to="dcim.Device",
        on_delete=models.CASCADE,
        related_name="tube_assignments",
        verbose_name=_("closure"),
    )
    tray = models.ForeignKey(
        to="dcim.Module",
        on_delete=models.CASCADE,
        related_name="tube_assignments",
        verbose_name=_("tray"),
    )
    buffer_tube = models.ForeignKey(
        to="netbox_fms.BufferTube",
        on_delete=models.CASCADE,
        related_name="tray_assignments",
        verbose_name=_("buffer tube"),
    )
    position = models.PositiveIntegerField(
        verbose_name=_("position"),
        blank=True,
        null=True,
        help_text=_("Display order of this tube within the tray."),
    )
    notes = models.TextField(blank=True, verbose_name=_("notes"))

    clone_fields = ("closure", "tray")

    class Meta:
        ordering = ("closure", "tray", "position")
        unique_together = (("closure", "buffer_tube"),)
        verbose_name = _("tube assignment")
        verbose_name_plural = _("tube assignments")

    def __str__(self):
        return f"{self.buffer_tube} → {self.tray}"

    def get_absolute_url(self):
        return reverse("plugins:netbox_fms:tubeassignment", args=[self.pk])

    def conflicting_front_ports(self):
        """Target ports already owned by a module other than this assignment's tray.

        "Allowed" modules are: none (device level), the target tray, and --
        on updates -- the tray currently stored in the DB for this
        assignment. Anything else is a conflict the user must confirm.
        """
        from .services import _tube_assignment_target_ports

        allowed = {None, self.tray_id}
        if self.pk:
            allowed.add(TubeAssignment.objects.filter(pk=self.pk).values_list("tray_id", flat=True).first())
        return [
            port
            for port in _tube_assignment_target_ports(self.closure_id, self.buffer_tube_id)
            if port.module_id not in allowed
        ]

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        if self.tray_id and self.closure_id and self.tray.device_id != self.closure_id:
            raise ValidationError({"tray": _("Tray must belong to the closure device.")})

        if self.tray_id:
            from .services import is_splice_tray

            if not hasattr(self.tray.module_type, "tray_profile"):
                raise ValidationError({"tray": _("The selected module's type does not have a Tray Profile.")})
            if not is_splice_tray(self.tray):
                raise ValidationError({"tray": _("Tubes can only be assigned to splice trays, not express baskets.")})

        # A branch replay restores entries and assignments one by one, so the entry may still be to come.
        if self.buffer_tube_id and self.closure_id and not replaying():
            if not ClosureCableEntry.objects.filter(
                closure_id=self.closure_id,
                fiber_cable_id=self.buffer_tube.fiber_cable_id,
            ).exists():
                raise ValidationError(
                    {"buffer_tube": _("The tube's fiber cable must have a ClosureCableEntry on this closure.")}
                )


# ---------------------------------------------------------------------------
# Slack Loops
# ---------------------------------------------------------------------------


class SlackLoop(NetBoxModel):
    """A coil of spare fiber cable left at a specific location along a route."""

    fiber_cable = models.ForeignKey(
        to="netbox_fms.FiberCable",
        on_delete=models.CASCADE,
        related_name="slack_loops",
        verbose_name=_("fiber cable"),
    )
    site = models.ForeignKey(
        to="dcim.Site",
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name=_("site"),
    )
    location = models.ForeignKey(
        to="dcim.Location",
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name=_("location"),
        blank=True,
        null=True,
    )
    start_mark = models.DecimalField(
        verbose_name=_("start mark"),
        max_digits=10,
        decimal_places=2,
        help_text=_("Sheath distance mark where the loop begins, read in the cable type's mark_unit."),
    )
    end_mark = models.DecimalField(
        verbose_name=_("end mark"),
        max_digits=10,
        decimal_places=2,
        help_text=_("Sheath distance mark where the loop ends, read in the cable type's mark_unit."),
    )
    storage_method = models.CharField(
        verbose_name=_("storage method"),
        max_length=50,
        choices=StorageMethodChoices,
        blank=True,
    )
    notes = models.TextField(verbose_name=_("notes"), blank=True)

    clone_fields = ("fiber_cable", "site", "location", "storage_method")

    class Meta:
        ordering = ("fiber_cable", "start_mark")
        unique_together = ("fiber_cable", "start_mark", "end_mark")
        verbose_name = _("slack loop")
        verbose_name_plural = _("slack loops")

    @property
    def mark_unit(self):
        """Return the cable type's sheath mark unit (or '')."""
        if self.fiber_cable_id and self.fiber_cable.fiber_cable_type_id:
            return self.fiber_cable.fiber_cable_type.mark_unit
        return ""

    def __str__(self):
        """Return cable, start/end marks, and mark unit."""
        return f"{self.fiber_cable} @ {self.start_mark}\u2013{self.end_mark} {self.mark_unit}"

    @property
    def name(self):
        """Return the loop's display string, for consumers that label objects by ``name``.

        A slack loop has no name of its own; the netbox-pathways map reads
        ``name`` for popup and sidebar titles.
        """
        return str(self)

    def get_absolute_url(self):
        """Return the detail URL for this slack loop."""
        return reverse("plugins:netbox_fms:slackloop", args=[self.pk])

    @property
    def loop_length(self):
        """Return the length of the slack loop (end_mark minus start_mark)."""
        return self.end_mark - self.start_mark

    def clean(self):
        """Validate that start and end marks are non-negative and the cable type declares a mark_unit."""
        super().clean()
        if self.start_mark is not None and self.start_mark < 0:
            raise ValidationError({"start_mark": _("Start mark must be non-negative.")})
        if self.end_mark is not None and self.end_mark < 0:
            raise ValidationError({"end_mark": _("End mark must be non-negative.")})
        if self.fiber_cable_id and not self.fiber_cable.fiber_cable_type.mark_unit:
            raise ValidationError(
                {
                    "fiber_cable": _(
                        "Cannot record a slack loop: the cable's type does not declare a mark_unit "
                        "(no sheath markings on this product)."
                    )
                }
            )

    def save(self, *args, **kwargs):
        """Swap start/end marks if inverted, then save."""
        if self.start_mark is not None and self.end_mark is not None and self.end_mark < self.start_mark:
            self.start_mark, self.end_mark = self.end_mark, self.start_mark
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Fiber Circuits
# ---------------------------------------------------------------------------


class FiberCircuit(NetBoxModel):
    """End-to-end logical fiber service with one or more parallel strand paths."""

    name = models.CharField(max_length=200, verbose_name=_("name"))
    cid = models.CharField(
        max_length=200,
        blank=True,
        verbose_name=_("circuit ID"),
        help_text=_("External circuit identifier"),
    )
    status = models.CharField(
        max_length=50,
        choices=FiberCircuitStatusChoices,
        default=FiberCircuitStatusChoices.PLANNED,
        verbose_name=_("status"),
    )
    description = models.TextField(blank=True, verbose_name=_("description"))
    strand_count = models.PositiveIntegerField(verbose_name=_("strand count"))
    tenant = models.ForeignKey(
        to="tenancy.Tenant",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="fiber_circuits",
        verbose_name=_("tenant"),
    )
    provider_circuits = models.ManyToManyField(
        to="circuits.Circuit",
        related_name="fiber_circuits",
        blank=True,
        verbose_name=_("provider circuits"),
        help_text=_("Provider circuits this fiber circuit crosses. Derived from assigned paths; not editable."),
    )
    is_broken = models.BooleanField(
        default=False,
        verbose_name=_("broken"),
        help_text=_("An active assignment's fiber path no longer matches the hops it was assigned with."),
    )
    comments = models.TextField(blank=True, verbose_name=_("comments"))

    clone_fields = ("status", "strand_count", "tenant")

    class Meta:
        ordering = ("name",)
        verbose_name = _("fiber circuit")
        verbose_name_plural = _("fiber circuits")

    def __str__(self):
        """Return the circuit name."""
        return self.name

    def get_absolute_url(self):
        """Return the detail URL for this fiber circuit."""
        return reverse("plugins:netbox_fms:fibercircuit", args=[self.pk])

    def save(self, *args, **kwargs):
        """Save; a transition into or out of decommissioned deactivates or reactivates the assignments.

        Decommissioning clears the broken flag, which only active assignments
        hold up. Reactivation is refused while another circuit holds one of
        the paths, and re-evaluates the assignments against the hops the paths
        have now.
        """
        old_status = None
        if self.pk is not None:
            old_status = FiberCircuit.objects.filter(pk=self.pk).values_list("status", flat=True).first()
        decommissioned = FiberCircuitStatusChoices.DECOMMISSIONED
        reactivating = old_status == decommissioned and self.status != decommissioned
        if reactivating:
            self._check_reactivation()
        super().save(*args, **kwargs)
        if old_status is None or old_status == self.status:
            return
        from .path_analysis import AnalysisStats, evaluate_assignments, sync_circuit_broken

        if self.status == decommissioned:
            self._set_paths_active(False)
            sync_circuit_broken(self)
        elif reactivating:
            self._set_paths_active(True)
            # A branch has no analysis of its own to compare with; the merge replays this save in main.
            if not branch_is_active():
                evaluate_assignments(FiberStrandPath.objects.filter(assignments__circuit=self), AnalysisStats())
                self.refresh_from_db(fields=["is_broken"])
        self.sync_provider_circuits()

    def _set_paths_active(self, active):
        from .bulk import change_logged

        for assignment in self.paths.filter(active=not active):
            change_logged(assignment, active=active)

    def _check_reactivation(self):
        """Refuse reactivation while another circuit actively holds one of this circuit's paths."""
        held = (
            FiberCircuitPath.objects.filter(active=True, strand_path__in=self.paths.values("strand_path"))
            .exclude(circuit=self)
            .select_related("circuit", "strand_path")
        )
        if held.exists():
            names = ", ".join(sorted(f"{a.strand_path} ({a.circuit})" for a in held))
            raise ValidationError(
                {"status": _("Cannot reactivate: fiber path(s) now assigned elsewhere: %(names)s") % {"names": names}}
            )

    def sync_provider_circuits(self):
        """Recompute the provider-circuit projection from the hops of the active assignments."""
        from circuits.models import Circuit

        self.provider_circuits.set(
            Circuit.objects.filter(
                fiber_path_hops__path__assignments__circuit=self,
                fiber_path_hops__path__assignments__active=True,
            ).distinct()
        )


class FiberCircuitPath(NetBoxModel):
    """A circuit's assignment of one analyzed fiber path.

    ``assigned_hops`` is the snapshot taken when the path was assigned: a
    deliberate record the analysis compares the live hops against. Any
    difference marks the assignment broken until the new route is
    authorized or acknowledged.
    """

    circuit = models.ForeignKey(
        to="netbox_fms.FiberCircuit",
        on_delete=models.CASCADE,
        related_name="paths",
        verbose_name=_("circuit"),
    )
    strand_path = models.ForeignKey(
        to="netbox_fms.FiberStrandPath",
        on_delete=models.PROTECT,
        related_name="assignments",
        verbose_name=_("fiber path"),
    )
    position = models.PositiveIntegerField(verbose_name=_("position"))
    active = models.BooleanField(default=True, help_text=_("False while the circuit is decommissioned."))
    assigned_hops = models.JSONField(default=list, verbose_name=_("assigned hops"))
    delivered_incomplete = models.BooleanField(
        default=False,
        verbose_name=_("delivered incomplete"),
        help_text=_("Assigned with incomplete paths allowed."),
    )
    is_broken = models.BooleanField(default=False, verbose_name=_("broken"))
    broken_reason = models.CharField(max_length=20, choices=AssignmentBrokenReasonChoices, blank=True)
    actual_loss_db = models.DecimalField(
        verbose_name=_("actual loss (dB)"),
        max_digits=6,
        decimal_places=3,
        blank=True,
        null=True,
    )
    wavelength_nm = models.PositiveIntegerField(
        verbose_name=_("wavelength (nm)"),
        blank=True,
        null=True,
    )

    class Meta:
        ordering = ("circuit", "position")
        unique_together = (("circuit", "position"),)
        constraints = [
            models.UniqueConstraint(
                fields=["strand_path"],
                condition=models.Q(active=True),
                name="fibercircuitpath_one_active_per_path",
            ),
        ]
        verbose_name = _("fiber circuit path")
        verbose_name_plural = _("fiber circuit paths")

    def __str__(self):
        return f"{self.circuit} path {self.position}"

    def get_absolute_url(self):
        """Return the detail URL for this assignment."""
        return reverse("plugins:netbox_fms:fibercircuitpath", args=[self.pk])

    @property
    def calculated_loss_db(self):
        """Per-wavelength calculated loss summed over the strand hops of the assigned path.

        Each strand's FiberCable contributes ``FiberCable.calculated_loss_db``;
        a wavelength is included only when every cable reports a value at
        it. A plain-cable or provider-circuit hop has no spec, so a path
        crossing one reports nothing. The path is main's, so inside a branch
        its cables are read from main too.
        """
        from decimal import ROUND_HALF_UP, Decimal

        per_cable = []
        hops = FiberStrandPathHop.objects.filter(path_id=self.strand_path_id)
        with on_main():
            for hop in hops.select_related("strand__fiber_cable__fiber_cable_type"):
                if hop.strand_id is None:
                    return []
                per_cable.append(dict(hop.strand.fiber_cable.calculated_loss_db))
        if not per_cable:
            return []
        common_wavelengths = set.intersection(*(set(d.keys()) for d in per_cable))
        quant = Decimal("0.001")
        return [
            (wl, sum((d[wl] for d in per_cable), start=Decimal(0)).quantize(quant, rounding=ROUND_HALF_UP))
            for wl in sorted(common_wavelengths)
        ]

    def get_calculated_loss_db(self, wavelength_nm=None):
        """Calculated loss (Decimal dB) at a single wavelength, or None.

        Defaults to the assignment's own ``wavelength_nm`` field. Returns
        ``None`` if no spec rows cover that wavelength or if no operating
        wavelength is set.
        """
        wl = wavelength_nm if wavelength_nm is not None else self.wavelength_nm
        if wl is None:
            return None
        return dict(self.calculated_loss_db).get(int(wl))

    def clean(self):
        """Wavelength is required when an actual loss is recorded."""
        super().clean()
        if self.actual_loss_db is not None and self.wavelength_nm is None:
            raise ValidationError({"wavelength_nm": _("Wavelength is required when an actual loss is recorded.")})


def _exactly_one_of(*fields):
    """Build a Q requiring exactly one of the given FK fields to be set."""
    condition = models.Q()
    for populated in fields:
        condition |= models.Q(**{f"{field}__isnull": field != populated for field in fields})
    return condition


# ---------------------------------------------------------------------------
# Fiber path analysis (internal, not NetBoxModel: rewritten in bulk by the
# analysis job, so they must not flood the change log)
#
# These tables exist in main only: netbox-branching gives a branch no copy of
# them. Their foreign keys to plant are therefore DO_NOTHING here and cascade
# (or set null) in the database, by constraints a migration creates. A cascade
# run by Django follows the delete's connection, and the connection of a branch
# finds main's analysis tables, so deleting plant in a branch would empty them.
# ---------------------------------------------------------------------------

# The reference FK fields of a path hop, exactly one of which is populated.
HOP_REFERENCE_FIELDS = ("strand", "cable", "provider_circuit")


def hops_to_json(refs):
    """The assignment snapshot shape of a hop reference list."""
    return [{"type": kind, "id": ref_id} for kind, ref_id in refs]


def refs_from_json(data):
    """Hop references back from the snapshot shape."""
    return [(entry["type"], entry["id"]) for entry in data]


def hops_snapshot(strand_path):
    """The assignment snapshot of a path's current hops."""
    return hops_to_json(strand_path.hop_refs())


class FiberStrandPath(models.Model):
    """One continuous fiber chain between two ends, derived from the plant by analysis.

    The analysis job is the only writer. Ports, rear ports, splices and
    devices are joined through the hops, never stored twice.
    """

    objects = RestrictedQuerySet.as_manager()

    end_a_port = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.DO_NOTHING,
        blank=True,
        null=True,
        related_name="fiber_path_ends_a",
        verbose_name=_("end A port"),
    )
    end_b_port = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.DO_NOTHING,
        blank=True,
        null=True,
        related_name="fiber_path_ends_b",
        verbose_name=_("end B port"),
    )
    end_a_kind = models.CharField(max_length=20, choices=PathEndKindChoices, default=PathEndKindChoices.OPEN)
    end_b_kind = models.CharField(max_length=20, choices=PathEndKindChoices, default=PathEndKindChoices.OPEN)
    end_a_reason = models.CharField(max_length=20, choices=PathEndReasonChoices, blank=True)
    end_b_reason = models.CharField(max_length=20, choices=PathEndReasonChoices, blank=True)
    completeness = models.CharField(
        max_length=30,
        choices=PathCompletenessChoices,
        default=PathCompletenessChoices.OPEN_OPEN,
        db_index=True,
    )
    route_key = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
        help_text=_("sha256 of the ordered cable ids; paths sharing a key share fate."),
    )
    is_proposed = models.BooleanField(default=False, help_text=_("Touches planned cables or devices."))
    is_defective = models.BooleanField(default=False, help_text=_("Crosses a faulted strand or cable."))
    computed_at = models.DateTimeField()

    class Meta:
        ordering = ("pk",)
        verbose_name = _("fiber path")
        verbose_name_plural = _("fiber paths")

    def __str__(self):
        return f"Fiber path #{self.pk}"

    def get_absolute_url(self):
        return reverse("plugins:netbox_fms:fiberstrandpath", args=[self.pk])

    def hop_refs(self):
        """Ordered ``(type, id)`` references of the hops; works on prefetched hops too."""
        return [hop.ref for hop in self.hops.all()]

    def via_refs(self):
        """The ``(cable_id, front_port_a_id, front_port_b_id)`` set of the via cables; works on a prefetch too."""
        return {(via.cable_id, via.front_port_a_id, via.front_port_b_id) for via in self.via_cables.all()}


class FiberStrandPathHop(models.Model):
    """One step of a fiber path: a strand, a plain cable or a provider circuit."""

    REFERENCE_FIELDS = HOP_REFERENCE_FIELDS

    path = models.ForeignKey(
        to="netbox_fms.FiberStrandPath",
        on_delete=models.CASCADE,
        related_name="hops",
    )
    position = models.PositiveIntegerField()
    strand = models.ForeignKey(
        to="netbox_fms.FiberStrand",
        on_delete=models.DO_NOTHING,
        blank=True,
        null=True,
        related_name="path_hops",
    )
    cable = models.ForeignKey(
        to="dcim.Cable",
        on_delete=models.DO_NOTHING,
        blank=True,
        null=True,
        related_name="fiber_path_hops",
        help_text=_("Cables without a FiberCable, or a fiber position with no landed strand."),
    )
    provider_circuit = models.ForeignKey(
        to="circuits.Circuit",
        on_delete=models.DO_NOTHING,
        blank=True,
        null=True,
        related_name="fiber_path_hops",
    )

    class Meta:
        ordering = ("path", "position")
        constraints = [
            models.UniqueConstraint(fields=["path", "position"], name="fiberstrandpathhop_unique_position"),
            models.CheckConstraint(
                name="fiberstrandpathhop_exactly_one_ref",
                condition=_exactly_one_of(*HOP_REFERENCE_FIELDS),
            ),
        ]

    def __str__(self):
        kind, ref_id = self.ref
        return f"{kind} {ref_id}"

    @property
    def ref(self):
        """``(type, id)`` of the populated reference."""
        for field_name in self.REFERENCE_FIELDS:
            ref_id = getattr(self, f"{field_name}_id")
            if ref_id is not None:
                return (field_name, ref_id)
        raise ValueError("hop has no reference")


class FiberStrandPathViaCable(models.Model):
    """A front-to-front cable a fiber path runs through: a patch cord or a splice jumper.

    Written by path analysis next to the hops and read only by protection.
    The two ports are the cable's own A and B ends, whichever way the path
    runs, so the row is the same for a path and its reverse. A cable with
    several terminations on one end can carry a path through more than one
    pair of its ports, so a row is one such pair, not one cable.
    """

    path = models.ForeignKey(
        to="netbox_fms.FiberStrandPath",
        on_delete=models.CASCADE,
        related_name="via_cables",
    )
    cable = models.ForeignKey(
        to="dcim.Cable",
        on_delete=models.DO_NOTHING,
        related_name="fiber_path_vias",
    )
    front_port_a = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.DO_NOTHING,
        related_name="+",
    )
    front_port_b = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.DO_NOTHING,
        related_name="+",
    )

    class Meta:
        ordering = ("path", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=["path", "cable", "front_port_a", "front_port_b"],
                name="fiberstrandpathviacable_unique_leg",
            ),
        ]

    def __str__(self):
        return f"via cable {self.cable_id}"


class PathAnomaly(models.Model):
    """A plant shape the analysis quarantined instead of tracing."""

    objects = RestrictedQuerySet.as_manager()

    kind = models.CharField(max_length=30, choices=PathAnomalyKindChoices)
    strand = models.ForeignKey(
        to="netbox_fms.FiberStrand",
        on_delete=models.DO_NOTHING,
        blank=True,
        null=True,
        related_name="path_anomalies",
    )
    front_port = models.ForeignKey(
        to="dcim.FrontPort",
        on_delete=models.DO_NOTHING,
        blank=True,
        null=True,
        related_name="fiber_path_anomalies",
    )
    detected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-detected_at", "pk")
        verbose_name = _("path anomaly")
        verbose_name_plural = _("path anomalies")

    def __str__(self):
        return f"{self.get_kind_display()} ({self.strand or self.front_port})"


class RouteChangeAuthorization(ChangeLoggingMixin, models.Model):
    """Permission for one circuit's assigned hops to change without becoming broken.

    Written when an approved change that names the circuit is applied,
    consumed by the next analysis of that circuit, and purged by the
    reconcile when older than one reconcile cycle. It is change-logged so
    that one written in a branch is merged along with the change it permits.
    """

    circuit = models.ForeignKey(
        to="netbox_fms.FiberCircuit",
        on_delete=models.CASCADE,
        related_name="route_change_authorizations",
    )
    source_type = models.ForeignKey(to="contenttypes.ContentType", on_delete=models.CASCADE)
    source_id = models.PositiveBigIntegerField()
    source = GenericForeignKey("source_type", "source_id")

    class Meta:
        ordering = ("created", "pk")

    def __str__(self):
        return f"route change authorization for {self.circuit}"


class PathAnalysisQueue(models.Model):
    """One plant change on one device, waiting for the next analysis run."""

    objects = RestrictedQuerySet.as_manager()

    device = models.ForeignKey(
        to="dcim.Device",
        on_delete=models.DO_NOTHING,
        related_name="fiber_path_analysis_queue",
    )
    reason = models.CharField(max_length=30, choices=PathAnalysisReasonChoices)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created", "pk")
        verbose_name = _("path analysis queue entry")
        verbose_name_plural = _("path analysis queue entries")

    def __str__(self):
        return f"{self.device}: {self.get_reason_display()}"
