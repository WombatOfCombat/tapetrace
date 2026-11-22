"""Two-plate boards: alignment dowels, plate labels, and each plate's 2D layers in its print frame.

Both plates are printed ridges up. The top plate (component side, layer 1) is seen from F, i.e.
KiCad's view with y up; the bottom plate (solder side, layer 0) is seen from B, i.e. mirrored.
After taping, the plates are glued flat face to flat face, dowels through the alignment holes.
"""
from __future__ import annotations

import math

from shapely import prepared
from shapely.geometry import Point, box
from shapely.ops import nearest_points, unary_union

from .config import Config
from .font import text_geom, text_width
from .geom import kicad_to_print, polyhole
from .layout import Hole, Layout
from .solid import Layers

PLATES = ((1, "top"), (0, "bottom"))


def to_plate(g, layer: int):
    """KiCad frame -> print frame of the plate carrying copper layer `layer` (ridges up)."""
    return kicad_to_print(g, "flat" if layer == 0 else "ridge")


def place_dowels(lay: Layout, cfg: Config) -> list[Hole]:
    """Alignment holes near the corners, clear of copper and holes on both plates.

    The corners are used in the order top-left, top-right, bottom-left, bottom-right, then edge
    middles. Three corners form an L, which only lines up one way: the plates can't be glued
    turned round or flipped.
    """
    pr = cfg.process
    n = pr.dowels
    if n <= 0:
        return []
    d = pr.dowel_diameter + pr.dowel_clearance
    r = d / 2 / math.cos(math.pi / cfg.printer.hole_sides) + 0.01   # polygon corners reach further
    gap = cfg.printer.min_gap
    keep = lay.outline.buffer(-(pr.edge_clearance + r))
    cu = [g for side in (lay.copper, lay.copper_top) for g in side.values() if not g.is_empty]
    blocked = [g.buffer(gap + r) for g in cu] + [h.poly.buffer(gap + r) for h in lay.holes]
    if blocked:
        keep = keep.difference(unary_union(blocked))
    x0, y0, x1, y1 = lay.outline.bounds
    xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
    spots = [(x0, y0), (x1, y0), (x0, y1), (x1, y1), (xm, y0), (xm, y1), (x0, ym), (x1, ym)]
    out = []
    for k, corner in enumerate(spots[:n]):
        if keep.is_empty:
            break
        p, _ = nearest_points(keep, Point(corner))
        out.append(Hole(p.x, p.y, polyhole(p.x, p.y, d, cfg.printer.hole_sides), f"dowel:{k + 1}", plated=False))
        keep = keep.difference(Point(p.x, p.y).buffer(2 * r + gap + 2.0))
    return out


def plate_holes(lay: Layout, cfg: Config, layer: int) -> list:
    """Hole shapes of one plate (KiCad frame). On the top plate, holes with no copper around them
    there grow by process.align_tolerance, so a small offset between the glued plates doesn't
    pinch the leads; holes with a pad keep their size and their ring."""
    from shapely import affinity
    tol = cfg.process.align_tolerance
    if layer != 1 or tol <= 0:
        return [h.poly for h in lay.holes]
    cu = unary_union([g for g in lay.copper_top.values() if not g.is_empty])
    out = []
    for h in lay.holes:
        if h.label.startswith("dowel:") or (not cu.is_empty and cu.intersects(h.poly.buffer(cfg.copper.min_ring))):
            out.append(h.poly)
            continue
        x0, y0, x1, y1 = h.poly.bounds
        fx, fy = (x1 - x0 + tol) / max(x1 - x0, 1e-9), (y1 - y0 + tol) / max(y1 - y0, 1e-9)
        out.append(affinity.scale(h.poly, fx, fy, origin=(h.x, h.y)))
    return out


def find_label_spot(text: str, area, blocked, height: float, stroke: float):
    """Engraved text geometry in a free spot of `area` (print frame), or None."""
    w = text_width(text, height) + stroke
    h = height + stroke
    if area.is_empty:
        return None
    x0, y0, x1, y1 = area.bounds
    inner = prepared.prep(area)
    blk = prepared.prep(blocked) if blocked is not None and not blocked.is_empty else None
    step = max(height / 2, 0.5)
    y = y0 + h / 2
    while y <= y1 - h / 2:
        x = x0 + w / 2
        while x <= x1 - w / 2:
            b = box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
            if inner.contains(b) and (blk is None or not blk.intersects(b)):
                return text_geom(text, x, y, height, stroke)
            x += step
        y += step
    return None


def plate_layers(lay: Layout, cfg: Config, layer: int, guide_view=None) -> Layers:
    """One plate's outline, ridges, holes and engraving, in its print frame."""
    gap = cfg.printer.min_gap
    outline_p = to_plate(lay.outline, layer)
    cu = unary_union([g for g in lay.plate_copper(layer).values() if not g.is_empty])
    ridges = to_plate(cu, layer).intersection(outline_p) if not cu.is_empty else None
    holes = to_plate(unary_union(plate_holes(lay, cfg, layer)), layer) if lay.holes else None
    keep_off = unary_union([g.buffer(gap) for g in (ridges, holes) if g is not None and not g.is_empty])
    engr = []
    if guide_view is not None and layer == 1:   # the guide is drawn in the top plate's frame already
        g = guide_view.intersection(outline_p.buffer(-0.8))
        if not keep_off.is_empty:
            g = g.difference(keep_off)
        if not g.is_empty:
            engr.append(g)
    name = "TOP" if layer == 1 else "BOTTOM"
    area = outline_p.buffer(-(cfg.process.edge_clearance + 0.5))
    lbl = find_label_spot(name, area, unary_union([keep_off] + [e.buffer(1.0) for e in engr]),
                          cfg.text.height, cfg.text.stroke)
    if lbl is not None:
        engr.append(lbl)
    rim = None
    if cfg.process.rim_width > 0:
        rim = outline_p.difference(outline_p.buffer(-cfg.process.rim_width))
    return Layers(plate=outline_p, ridges=ridges, holes=holes,
                  engrave_top=unary_union(engr) if engr else None, rim=rim)


def bed_layout(sizes: list[tuple[float, float]], cfg: Config) -> list[tuple[float, float]] | None:
    """Offsets placing the plates side by side (or one above the other) on the bed, or None."""
    sp = cfg.printer.plate_spacing
    (w1, h1), (w2, h2) = sizes
    bx, by = cfg.printer.bed_x, cfg.printer.bed_y
    if w1 + sp + w2 <= bx and max(h1, h2) <= by:
        return [(0.0, 0.0), (w1 + sp, 0.0)]
    if max(w1, w2) <= bx and h1 + sp + h2 <= by:
        return [(0.0, 0.0), (0.0, h1 + sp)]
    return None
