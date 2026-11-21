"""2D helpers: arcs, polyholes, frames."""
from __future__ import annotations

import math

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry


def arc_segments(r: float, sweep_rad: float, tol: float) -> int:
    if r <= tol:
        return 1
    step = 2 * math.acos(max(-1.0, min(1.0, 1 - tol / r)))
    return max(1, math.ceil(abs(sweep_rad) / max(step, 1e-6)))


def arc3(start, mid, end, tol: float) -> list[tuple[float, float]]:
    """Points along the circular arc through start, mid, end (inclusive)."""
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return [tuple(start), tuple(end)]
    ux = ((x1**2 + y1**2) * (y2 - y3) + (x2**2 + y2**2) * (y3 - y1) + (x3**2 + y3**2) * (y1 - y2)) / d
    uy = ((x1**2 + y1**2) * (x3 - x2) + (x2**2 + y2**2) * (x1 - x3) + (x3**2 + y3**2) * (x2 - x1)) / d
    r = math.hypot(x1 - ux, y1 - uy)
    a1 = math.atan2(y1 - uy, x1 - ux)
    a2 = math.atan2(y2 - uy, x2 - ux)
    a3 = math.atan2(y3 - uy, x3 - ux)

    def ccw(a, b):  # angle from a to b going counter-clockwise (math sense), in [0, 2pi)
        return (b - a) % (2 * math.pi)

    sweep = ccw(a1, a3)
    if ccw(a1, a2) > sweep:       # mid not on the ccw path -> go clockwise
        sweep = sweep - 2 * math.pi
    n = arc_segments(r, sweep, tol)
    pts = [(ux + r * math.cos(a1 + sweep * i / n), uy + r * math.sin(a1 + sweep * i / n)) for i in range(n + 1)]
    pts[0], pts[-1] = tuple(start), tuple(end)
    return pts


def circle_pts(cx: float, cy: float, r: float, tol: float) -> list[tuple[float, float]]:
    n = max(8, arc_segments(r, 2 * math.pi, tol))
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def disk(cx: float, cy: float, r: float, tol: float = 0.01) -> Polygon:
    return Polygon(circle_pts(cx, cy, r, tol))


def polyhole(cx: float, cy: float, d: float, sides: int) -> Polygon:
    """Regular polygon whose INSCRIBED circle has diameter d (prints closer to size than a circle)."""
    rv = d / 2 / math.cos(math.pi / sides)
    off = math.pi / sides   # flat at the bottom
    return Polygon([(cx + rv * math.cos(off + 2 * math.pi * i / sides),
                     cy + rv * math.sin(off + 2 * math.pi * i / sides)) for i in range(sides)])


def slot(cx: float, cy: float, w: float, h: float, angle_deg: float, sides: int) -> Polygon:
    """Oval drill w x h centred at (cx, cy), rotated (KiCad screen-CCW angle)."""
    if abs(w - h) < 1e-9:
        return polyhole(cx, cy, w, sides)
    d = min(w, h)
    half = (max(w, h) - d) / 2
    seg = LineString([(-half, 0), (half, 0)]) if w > h else LineString([(0, -half), (0, half)])
    rv = d / 2 / math.cos(math.pi / max(sides, 8))
    g = seg.buffer(rv, quad_segs=max(2, sides // 4))
    g = affinity.rotate(g, -angle_deg, origin=(0, 0))
    return affinity.translate(g, cx, cy)


def bevel_buffer(g: BaseGeometry, r: float, tol: float = 0.01) -> BaseGeometry:
    return g.buffer(r, quad_segs=max(4, arc_segments(r, math.pi / 2, tol)))


def as_polys(g: BaseGeometry | None) -> list[Polygon]:
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    if isinstance(g, MultiPolygon):
        return list(g.geoms)
    return [p for p in getattr(g, "geoms", []) if isinstance(p, Polygon)] + \
        [q for p in getattr(g, "geoms", []) if isinstance(p, MultiPolygon) for q in p.geoms]


def clean(g: BaseGeometry) -> BaseGeometry:
    g = shapely.make_valid(g) if not g.is_valid else g
    return MultiPolygon(as_polys(g)) if not isinstance(g, (Polygon, MultiPolygon)) else g


# ---- frames ---------------------------------------------------------------------------------------
# KiCad frame: x right, y down, seen from F.  "Print frame": x, y with y UP, seen from ABOVE the
# printed part, ridges facing up. With parts inserted from the flat side, the ridge side is the
# back of the board, so the print frame is the KiCad view mirrored.
def kicad_to_print(g: BaseGeometry, component_side: str) -> BaseGeometry:
    """Map KiCad-frame geometry into the print frame (ridges up)."""
    yflip = affinity.scale(g, 1, -1, origin=(0, 0))        # y down -> y up, still seen from F
    ridges_on_back = component_side == "flat"
    if ridges_on_back:
        return affinity.scale(yflip, -1, 1, origin=(0, 0))  # seen from B
    return yflip


def kicad_xy_to_print(x: float, y: float, component_side: str) -> tuple[float, float]:
    p = kicad_to_print(Point(x, y), component_side)
    return p.x, p.y


def bounds_size(g: BaseGeometry) -> tuple[float, float]:
    x0, y0, x1, y1 = g.bounds
    return x1 - x0, y1 - y0


def unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    n = np.linalg.norm(v)
    return v / n if n > 0 else v
