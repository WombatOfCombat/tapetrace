"""Calibration coupon: print it first and tune printer/copper settings from what works.

Sections (labels are engraved into the plate top, readable as printed):
  HOLE   raw hole sizes (no compensation) -> pick the smallest a header pin goes through
  WIDTH  L-shaped traces of several widths  -> which width takes tape well round a corner
  GAP    ridge pairs with shrinking gaps    -> smallest gap you can still cut and that prints open
  RIDGE  trace pairs at several heights     -> which height guides the knife best
  1x8 / 2x8 / DIP8  real footprints built with the current rules (pads, holes, a trace between DIP rows)
"""
from __future__ import annotations

from shapely.geometry import LineString, box
from shapely.ops import unary_union

from .config import Config
from .font import text_geom
from .geom import disk, polyhole
from .rules import PadSpec, pad_shapes
from .solid import Layers

HOLES = [0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4]
WIDTHS = [1.4, 1.5, 1.6, 1.7, 1.8, 2.0]
GAPS = [0.5, 0.6, 0.7, 0.8, 1.0, 1.2]
HEIGHTS = [0.6, 0.8, 1.0, 1.2]


def build_coupon(cfg: Config) -> tuple[Layers, dict]:
    tol = cfg.copper.arc_tolerance
    sides = cfg.printer.hole_sides
    th, st = cfg.text.height, cfg.text.stroke
    tw = cfg.copper.trace_width
    ridges, holes, labels, extra = [], [], [], []
    n_holes = 0

    def label(s, x, y, h=th):
        labels.append(text_geom(s, x, y, h, st))

    def trace(pts, w=tw):
        return LineString(pts).buffer(w / 2, quad_segs=8, join_style="round")

    W, H = 126.0, 106.0
    LX = 12.0                                            # x of the row titles
    # ---- HOLE row ----------------------------------------------------------------------------------
    y = 97.0
    label("HOLE", LX, y)
    for i, d in enumerate(HOLES):
        x = 30 + i * 13.0
        ridges.append(disk(x, y, max(cfg.copper.pad_max, d + 2 * cfg.copper.min_ring) / 2 + 0.3, tol))
        holes.append(polyhole(x, y, d, sides))
        n_holes += 1
        label(f"{d:.1f}", x, y - 5.2, th * 0.8)

    # ---- WIDTH row: L traces ------------------------------------------------------------------------
    y0, y1 = 70.0, 84.0
    label("WIDTH", LX, (y0 + y1) / 2)
    for i, w in enumerate(WIDTHS):
        x = 28 + i * 9.0
        ridges.append(trace([(x, y0), (x, y1), (x + 5.5, y1)], w))
        label(f"{w:.1f}", x + 1.2, y0 - 4.5, th * 0.7)

    # ---- GAP row: ridge pairs ----------------------------------------------------------------------
    y0, y1 = 46.0, 58.0
    label("GAP", LX, (y0 + y1) / 2)
    for i, g in enumerate(GAPS):
        x = 30 + i * 9.0
        xa, xb = x - g / 2 - 1.0, x + g / 2 + 1.0
        ridges.append(box(xa - 1.0, y0, xa + 1.0, y1))
        ridges.append(box(xb - 1.0, y0, xb + 1.0, y1))
        label(f"{g:.1f}", x, y0 - 4.5, th * 0.7)

    # ---- RIDGE heights -----------------------------------------------------------------------------
    y0, y1 = 22.0, 34.0
    label("RIDGE", LX, (y0 + y1) / 2)
    pitch2 = tw + cfg.copper.clearance
    for i, h in enumerate(HEIGHTS):
        hh = cfg.layers(h)
        x = 28 + i * 11.0
        pair = unary_union([trace([(x, y0), (x, y1)]), trace([(x + pitch2, y0), (x + pitch2, y1)])])
        extra.append((pair, hh))
        label(f"{hh:.1f}", x + pitch2 / 2, y0 - 4.5, th * 0.7)

    # ---- footprints built with the real rules (right column) ---------------------------------------
    specs, hole_of = [], {}
    hd_hdr, hd_dip = cfg.hole_d(1.0), cfg.hole_d(0.8)

    def add(key, x, y, hd):
        specs.append(PadSpec(key, x, y, hd, key, cfg.copper.pad_max))
        hole_of[key] = (x, y, hd)

    p = 2.54
    hx = 93.0
    hy = 78.0
    for i in range(8):                                   # 1x8 header
        add(f"A{i}", hx + i * p, hy, hd_hdr)
    label("1X8", hx + 3.5 * p, hy - 5.0, th * 0.8)
    hy2 = 57.0
    for i in range(8):                                   # 2x8 header
        add(f"B{i}", hx + i * p, hy2, hd_hdr)
        add(f"C{i}", hx + i * p, hy2 - p, hd_hdr)
    label("2X8", hx + 3.5 * p, hy2 - p - 5.0, th * 0.8)
    dx, dy = 98.0, 36.0                                  # DIP-8, rows 7.62 apart, vertical
    for i in range(4):
        add(f"D{i}", dx, dy - i * p, hd_dip)
        add(f"E{i}", dx + 3 * p, dy - i * p, hd_dip)
    label("DIP8", dx + 1.5 * p, dy - 3 * p - 5.5, th * 0.8)
    shapes, warns = pad_shapes(specs, cfg, tol)
    for k, (x, y, hd) in hole_of.items():
        ridges.append(shapes[k])
        holes.append(polyhole(x, y, hd, sides))
        n_holes += 1
    # a trace between the DIP rows, and traces leaving the end pins
    mid = dx + 1.5 * p
    ridges.append(trace([(mid, dy + 4), (mid, dy - 3 * p - 3)]))
    ridges.append(trace([(hx, hy), (hx - 5, hy)]))
    ridges.append(trace([(hx + 7 * p, hy), (hx + 7 * p + 5, hy)]))
    ridges.append(trace([(hx + 7 * p, hy2), (hx + 7 * p + 5, hy2)]))
    ridges.append(trace([(dx, dy), (dx - 6, dy)]))
    ridges.append(trace([(dx + 3 * p, dy - 3 * p), (dx + 3 * p + 6, dy - 3 * p), (dx + 3 * p + 6, dy + 4)]))

    # settings stamp
    stamp = f"W{tw:g} G{cfg.printer.min_gap:g} H{cfg.ridge_h:g}"
    label(stamp, W / 2, 7.5, th * 0.8)

    plate = box(0, 0, W, H).buffer(-3).buffer(3, quad_segs=8)
    layers = Layers(
        plate=plate,
        ridges=unary_union(ridges),
        holes=unary_union(holes),
        engrave_top=unary_union(labels),
        ridge_heights=extra,
    )
    info = {
        "holes": n_holes,
        "header_hole": hd_hdr,
        "dip_hole": hd_dip,
        "warnings": warns,
        "size": (W, H),
    }
    return layers, info
