"""Generate draw.io (mxGraph XML) diagrams for splice plans."""

import xml.etree.ElementTree as ET
from collections import defaultdict

from dcim.models import FrontPort, Module
from utilities.html import foreground_color

from netbox_fms.models import FiberStrand

from .services import UNASSIGNED_TRAY_ID, compute_diff

EMPTY_DIFF = {"add": [], "remove": [], "unchanged": []}

# How the splices of each diff state are drawn, in drawing order.
EDGE_STYLES = {
    "unchanged": "strokeColor=#000000",
    "add": "strokeColor=#00CC00;dashed=1",
    "remove": "strokeColor=#CC0000;dashed=1",
}

NO_STRAND_COLOR = "CCCCCC"

# Page layout: the two port columns, wide enough apart for the splice lines.
COLUMN_X = (20, 480)
PORT_WIDTH = 260
PORT_HEIGHT = 24
FIRST_ROW_Y = 40
ROW_HEIGHT = 30


def _arrange(port_ids, pairs):
    """Place ports on ``(column, row)`` slots so that spliced ports face each other.

    A port starts in the left column and its partners go to the right one, on
    the same rows. A port being re-spliced has two partners, the one it loses
    and the one it gets. Ports are placed in the order of ``port_ids``,
    spliced ones first; the unspliced ones follow in the left column.
    """
    partners = defaultdict(list)
    for a, b in pairs:
        partners[a].append(b)
        partners[b].append(a)

    slots = {}
    top = 0
    for start in sorted(port_ids, key=lambda port_id: port_id not in partners):
        if start in slots:
            continue
        # Next free row of each column within this group of connected ports.
        rows = [top, top]
        queue = [(start, 0)]
        for port_id, column in queue:
            if port_id in slots:
                continue
            slots[port_id] = (column, rows[column])
            rows[column] += 1
            queue.extend((partner, 1 - column) for partner in partners[port_id])
        top = max(rows)
    return slots


class _Page:
    """One diagram page; hands out cell ids and gives every cell the geometry draw.io needs to draw it."""

    def __init__(self, mxfile, name):
        diagram = ET.SubElement(mxfile, "diagram", name=name)
        model = ET.SubElement(diagram, "mxGraphModel")
        self.root = ET.SubElement(model, "root")
        # Required mxGraph root cells
        ET.SubElement(self.root, "mxCell", id="0")
        ET.SubElement(self.root, "mxCell", id="1", parent="0")
        self.next_id = 2

    def _add_cell(self, geometry, **attributes):
        cell_id = str(self.next_id)
        self.next_id += 1
        cell = ET.SubElement(self.root, "mxCell", id=cell_id, parent="1", **attributes)
        ET.SubElement(cell, "mxGeometry", **geometry, **{"as": "geometry"})
        return cell_id

    def add_box(self, value, style, x, y, width, height):
        geometry = {"x": str(x), "y": str(y), "width": str(width), "height": str(height)}
        return self._add_cell(geometry, value=value, style=style, vertex="1")

    def add_line(self, source, target, style):
        return self._add_cell({"relative": "1"}, style=style, edge="1", source=source, target=target)


def _add_page(mxfile, name, header_text, tray_id, ports, page_diff):
    """Render one diagram page: a header, the ports, and the diff edges.

    ``ports`` lists the page's own ports before any others its splices lead
    to; a port sitting elsewhere than ``tray_id`` is labeled with its tray.
    """
    page = _Page(mxfile, name)
    page.add_box(header_text, "text;fontStyle=1;fontSize=14", x=10, y=10, width=400, height=20)

    port_ids = [port.pk for port in ports]
    colors = {}
    for strand in FiberStrand.objects.landed_on(port_ids):
        colors[strand.front_port_a_id] = colors[strand.front_port_b_id] = strand.color or NO_STRAND_COLOR

    slots = _arrange(port_ids, [pair for pairs in page_diff.values() for pair in pairs])
    cells = {}
    for port in ports:
        color = colors.get(port.pk, NO_STRAND_COLOR)
        column, row = slots[port.pk]
        cells[port.pk] = page.add_box(
            port.name if port.module_id == tray_id else f"{port.name} ({port.module or 'no tray'})",
            f"rounded=1;fillColor=#{color};fontColor=#{foreground_color(color)};strokeColor=#333333",
            x=COLUMN_X[column],
            y=FIRST_ROW_Y + row * ROW_HEIGHT,
            width=PORT_WIDTH,
            height=PORT_HEIGHT,
        )

    for state, style in EDGE_STYLES.items():
        for port_a_id, port_b_id in page_diff[state]:
            # Lines run from the left column to the right one.
            source, target = sorted((port_a_id, port_b_id), key=slots.get)
            page.add_line(cells[source], cells[target], f"{style};strokeWidth=2;endArrow=none")


def generate_drawio(plan):
    """
    Generate a draw.io XML file for a splice plan.
    One page/tab per tray, plus an "Unassigned tubes" page when the diff
    carries splices on device-level ports (tubes not assigned to any tray).
    A splice between two trays is drawn on the page of each.
    Fibers colored by each strand's stored color (assigned from the cable
    type's color scheme), diff annotations.
    """
    diff = compute_diff(plan)
    ports = list(
        FrontPort.objects.filter(device=plan.closure)
        .order_by("name")
        .select_related("module__module_bay", "module__module_type")
    )

    mxfile = ET.Element("mxfile", host="netbox-fms")

    def add_page(name, header_text, tray_id, page_diff):
        spliced_ids = {port_id for pairs in page_diff.values() for pair in pairs for port_id in pair}
        # Every port of a tray is listed, but only the spliced ones among the
        # device-level ports: a closure can have far too many of those.
        own = [p for p in ports if p.module_id == tray_id and (tray_id is not None or p.pk in spliced_ids)]
        foreign = [p for p in ports if p.module_id != tray_id and p.pk in spliced_ids]
        _add_page(mxfile, name, header_text, tray_id, own + foreign, page_diff)

    for tray in Module.objects.filter(device=plan.closure).order_by("module_bay__name"):
        add_page(f"Tray: {tray}", f"Tray: {tray}", tray.pk, diff.get(tray.pk, EMPTY_DIFF))

    # The unassigned bucket is not a tray: it gets its own page, flagged as an
    # inconsistency in the header.
    unassigned_diff = diff.get(UNASSIGNED_TRAY_ID, EMPTY_DIFF)
    if any(unassigned_diff.values()):
        add_page(
            "Unassigned tubes",
            "Unassigned tubes (splices on tubes not assigned to any tray)",
            None,
            unassigned_diff,
        )

    if not len(mxfile):
        add_page(plan.name, plan.name, None, EMPTY_DIFF)

    return ET.tostring(mxfile, encoding="unicode", xml_declaration=True)
