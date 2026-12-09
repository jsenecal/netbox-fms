from django.utils.translation import gettext_lazy as _

from .choices import FiberColorSchemeChoices

# EIA/TIA-598 standard fiber color code.
# Used for buffer tube and fiber strand identification.
# Index 0 = position 1, etc.
EIA_598_COLORS = (
    ("0000ff", "Blue"),
    ("ff8000", "Orange"),
    ("00ff00", "Green"),
    ("8b4513", "Brown"),
    ("708090", "Slate"),
    ("ffffff", "White"),
    ("ff0000", "Red"),
    ("000000", "Black"),
    ("ffff00", "Yellow"),
    ("ee82ee", "Violet"),
    ("ff69b4", "Rose"),
    ("00ffff", "Aqua"),
)


# ABNT NBR 14771 fiber color code (Brazilian standard).
# Same 12 colors as EIA-598, different position order; position 10 is
# named "Gray" (NBR "Cinza") but shares the EIA Slate hex.
NBR_14771_COLORS = (
    ("00ff00", "Green"),
    ("ffff00", "Yellow"),
    ("ffffff", "White"),
    ("0000ff", "Blue"),
    ("ff0000", "Red"),
    ("ee82ee", "Violet"),
    ("8b4513", "Brown"),
    ("ff69b4", "Rose"),
    ("000000", "Black"),
    ("708090", "Gray"),
    ("ff8000", "Orange"),
    ("00ffff", "Aqua"),
)


# DIN VDE 0888 fiber color code (German standard), built on the IEC 60304
# insulated-core color set. Same 12 hexes as EIA-598 in a different order;
# positions 6, 9, and 12 are named "Grey", "Turquoise", and "Pink" but
# share the EIA Slate, Aqua, and Rose hexes.
DIN_IEC_60304_COLORS = (
    ("ff0000", "Red"),
    ("00ff00", "Green"),
    ("0000ff", "Blue"),
    ("ffff00", "Yellow"),
    ("ffffff", "White"),
    ("708090", "Grey"),
    ("8b4513", "Brown"),
    ("ee82ee", "Violet"),
    ("00ffff", "Turquoise"),
    ("000000", "Black"),
    ("ff8000", "Orange"),
    ("ff69b4", "Pink"),
)

# French operator fiber color code, as specified by France Telecom (now
# Orange) and used by French cable makers; no normative standard name is
# known for it. Same 12 hexes as EIA-598 in a different order, with the
# DIN names for Grey, Turquoise, and Pink. French micromodules replace the
# black of position 10 with pale green so a module is never confused with
# the black fiber; this palette describes strands only and keeps Black.
FRANCE_TELECOM_COLORS = (
    ("ff0000", "Red"),
    ("0000ff", "Blue"),
    ("00ff00", "Green"),
    ("ffff00", "Yellow"),
    ("ee82ee", "Violet"),
    ("ffffff", "White"),
    ("ff8000", "Orange"),
    ("708090", "Grey"),
    ("8b4513", "Brown"),
    ("000000", "Black"),
    ("00ffff", "Turquoise"),
    ("ff69b4", "Pink"),
)

COLOR_SCHEME_PALETTES = {
    FiberColorSchemeChoices.EIA_598: EIA_598_COLORS,
    FiberColorSchemeChoices.NBR_14771: NBR_14771_COLORS,
    FiberColorSchemeChoices.DIN_IEC_60304: DIN_IEC_60304_COLORS,
    FiberColorSchemeChoices.FRANCE_TELECOM: FRANCE_TELECOM_COLORS,
}


def get_strand_color(position, scheme):
    """
    Return the (hex_color, name) tuple for a 1-indexed fiber position under
    the given color scheme. Cycles through the palette for positions > 12.
    """
    palette = COLOR_SCHEME_PALETTES[scheme]
    return palette[(position - 1) % len(palette)]


# Subset of dcim.choices.CableTypeChoices values that this plugin treats as
# fibre. A FiberCable can only be linked to a dcim.Cable whose ``type`` is
# in this set. AOC (active optical cable) is intentionally excluded -- it is
# transceiver-bonded and not managed as outside plant.
FIBER_CABLE_TYPES = frozenset(
    {
        "smf",
        "smf-os1",
        "smf-os2",
        "mmf",
        "mmf-om1",
        "mmf-om2",
        "mmf-om3",
        "mmf-om4",
        "mmf-om5",
    }
)


def get_grouped_color_choices(scheme=None):
    """
    Build optgrouped color choices for component color pickers.

    When ``scheme`` is a known color scheme, its palette is the primary
    optgroup (options labelled "position - name"); otherwise every known
    scheme gets a group. A trailing "Other" group carries the NetBox
    generic colors not already present in a scheme group, so off-palette
    values stay selectable.
    """
    from netbox.choices import ColorChoices

    scheme_labels = dict(FiberColorSchemeChoices.CHOICES)
    schemes = [scheme] if scheme in COLOR_SCHEME_PALETTES else list(COLOR_SCHEME_PALETTES)
    groups = []
    used = set()
    for s in schemes:
        options = [
            (hex_color, f"{position} - {name}")
            for position, (hex_color, name) in enumerate(COLOR_SCHEME_PALETTES[s], start=1)
        ]
        groups.append((scheme_labels[s], options))
        used.update(hex_color for hex_color, _label in options)
    other = [(value, label) for value, label in ColorChoices.CHOICES if value not in used]
    groups.append((_("Other"), other))
    return groups
