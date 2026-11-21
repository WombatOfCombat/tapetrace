"""Edge.Cuts line work -> board polygon (outer shape with cutouts as holes)."""
from __future__ import annotations

from functools import reduce

import shapely
from shapely.geometry import Polygon
from shapely.ops import polygonize, unary_union


def build_outline(lines: list, snap: float = 0.002) -> tuple[Polygon | None, list[str]]:
    warns: list[str] = []
    if not lines:
        return None, ["no Edge.Cuts outline; one will be generated around the parts"]
    merged = shapely.set_precision(unary_union(lines), snap)
    faces = list(polygonize(merged))
    if not faces:
        # try closing small gaps between endpoints
        merged = shapely.set_precision(unary_union(lines), 0.05)
        faces = list(polygonize(merged))
        if faces:
            warns.append("Edge.Cuts had small gaps; snapped to 0.05 mm")
    if not faces:
        return None, ["Edge.Cuts does not form a closed outline; one will be generated around the parts"]
    shells = [Polygon(f.exterior) for f in faces]
    shells.sort(key=lambda p: -p.area)
    # even-odd: nested loops alternate between board and cutout
    region = reduce(lambda a, b: a.symmetric_difference(b), shells[1:], shells[0])
    if region.geom_type == "MultiPolygon":
        parts = sorted(region.geoms, key=lambda p: -p.area)
        warns.append(f"Edge.Cuts has {len(parts)} separate pieces; using the largest")
        region = parts[0]
    return region, warns
