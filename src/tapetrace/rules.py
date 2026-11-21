"""Tape-friendly pad shapes and hole sizes."""
from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import Polygon
from shapely.strtree import STRtree
from shapely.geometry import Point

from .config import Config
from .geom import disk, polyhole


@dataclass
class PadSpec:
    key: object          # caller's id
    x: float             # KiCad frame
    y: float
    hole_d: float        # printed hole size (0 = no hole)
    net: str | None
    max_d: float         # largest diameter wanted for this pad


def _halfplane_clip(poly: Polygon, cx: float, cy: float, ux: float, uy: float, limit: float) -> Polygon:
    """Keep points p of poly with (p - c) . u <= limit."""
    big = 1000.0
    px, py = -uy, ux
    bx, by = cx + ux * limit, cy + uy * limit
    hp = Polygon([(bx + px * big, by + py * big), (bx - px * big, by - py * big),
                  (bx - px * big - ux * big, by - py * big - uy * big),
                  (bx + px * big - ux * big, by + py * big - uy * big)])
    return poly.intersection(hp)


def pad_shapes(specs: list[PadSpec], cfg: Config, tol: float = 0.01) -> tuple[dict, list[str]]:
    """Circle of pad_max cut back to each pad's share of space, min_gap away from every neighbour.

    Two pads at 2.54 mm pitch get flats 0.6 mm apart; an isolated pad stays a full circle.
    """
    gap = cfg.printer.min_gap
    pts = [Point(s.x, s.y) for s in specs]
    tree = STRtree(pts) if pts else None
    shapes, warns = {}, []
    for i, s in enumerate(specs):
        r = s.max_d / 2
        poly = disk(s.x, s.y, r, tol)
        if tree is not None:
            for j in tree.query(Point(s.x, s.y).buffer(r + max(o.max_d for o in specs) / 2 + gap)):
                if j == i:
                    continue
                o = specs[j]
                dx, dy = o.x - s.x, o.y - s.y
                d = math.hypot(dx, dy)
                if d < 1e-9:
                    warns.append(f"pads {s.key} and {o.key} sit on the same spot")
                    continue
                share = d / 2 - gap / 2
                if share < r:
                    poly = _halfplane_clip(poly, s.x, s.y, dx / d, dy / d, share)
        # same test as the rule checker: ridge all round the printed polygon hole
        if s.hole_d > 0 and not poly.buffer(1e-6).contains(
                polyhole(s.x, s.y, s.hole_d, cfg.printer.hole_sides).buffer(cfg.copper.min_ring - 0.02,
                                                                             quad_segs=4)):
            warns.append(f"pad {s.key}: less than {cfg.copper.min_ring:g} mm ring around its "
                         f"{s.hole_d:.2f} mm hole (neighbours too close)")
        shapes[s.key] = poly
    return shapes, warns
