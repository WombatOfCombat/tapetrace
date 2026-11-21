"""Independent rule check of the finished ridges. Shares no code with the router on purpose."""
from __future__ import annotations

import collections

from shapely.geometry import Point
from shapely.ops import nearest_points, unary_union
from shapely.strtree import STRtree

from .config import Config
from .geom import as_polys
from .layout import Layout


def _xy(p) -> list[float]:
    return [round(p.x, 2), round(p.y, 2)]


def _long_side(g) -> float:
    r = g.minimum_rotated_rectangle
    if r.geom_type != "Polygon":
        return 0.0
    c = list(r.exterior.coords)
    a = Point(c[0]).distance(Point(c[1]))
    b = Point(c[1]).distance(Point(c[2]))
    return max(a, b)


def check(lay: Layout, cfg: Config) -> dict:
    gap, soft = cfg.printer.min_gap, cfg.copper.clearance
    w = cfg.copper.trace_width
    holes = unary_union([h.poly for h in lay.holes]) if lay.holes else None
    nets = [k for k, g in lay.copper.items() if not g.is_empty]
    geoms = [lay.copper[k] for k in nets]
    out: dict = {"shorts": [], "gaps": [], "soft_gaps": 0, "thin": [], "edge": [], "ring": [],
                 "broken": [], "min_gap_found": None}

    # ---- spacing between different nets ------------------------------------------------------------
    tree = STRtree(geoms)
    left, right = tree.query(geoms, predicate="dwithin", distance=soft)
    min_found = None
    for i, j in zip(left, right):
        if i >= j:
            continue
        a, b = geoms[i], geoms[j]
        d = a.distance(b)
        min_found = d if min_found is None else min(min_found, d)
        pa, _ = nearest_points(a, b)
        if d <= 1e-6:
            out["shorts"].append({"nets": [nets[i], nets[j]], "at": _xy(pa)})
        elif d < gap - 1e-6:
            out["gaps"].append({"nets": [nets[i], nets[j]], "gap": round(d, 3), "at": _xy(pa)})
        elif d < soft - 1e-6:
            out["soft_gaps"] += 1
    out["min_gap_found"] = None if min_found is None else round(min_found, 3)

    # ---- width: anything an opening with the trace disk removes, and that is longer than a corner ---
    r = (w - 0.05) / 2
    for k, g in zip(nets, geoms):
        opened = g.buffer(-r, quad_segs=8).buffer(r + 1e-3, quad_segs=8)
        for piece in as_polys(g.difference(opened)):
            if piece.area < 0.02:
                continue
            long_side = _long_side(piece)
            if long_side > w:
                est = 2 * piece.area / max(piece.length / 2, 1e-9) if piece.length else 0
                out["thin"].append({"net": k, "at": _xy(piece.representative_point()),
                                    "length": round(long_side, 2), "approx_width": round(min(est, w), 2)})

    # ---- board edge -------------------------------------------------------------------------------
    inner = lay.outline.buffer(-cfg.process.edge_clearance)
    allcu = unary_union(geoms) if geoms else None
    if allcu is not None:
        for piece in as_polys(allcu.difference(inner)):
            if piece.area > 0.01:
                out["edge"].append({"at": _xy(piece.representative_point()), "area": round(piece.area, 3)})

    # ---- ring of ridge left round each plated hole ------------------------------------------------------
    cu_minus_holes = allcu.difference(holes) if (allcu is not None and holes is not None) else allcu
    for h in lay.holes:
        if not h.plated:
            continue
        ring = h.poly.buffer(cfg.copper.min_ring - 0.02, quad_segs=4).difference(h.poly)
        if cu_minus_holes is None or not cu_minus_holes.buffer(1e-3).contains(ring):
            out["ring"].append({"pad": h.label, "at": [round(h.x, 2), round(h.y, 2)]})

    # ---- connectivity, with jumpers ------------------------------------------------------------------
    by_net: dict[str, list[str]] = collections.defaultdict(list)
    for pad, net in lay.pad_net.items():
        by_net[net].append(pad)
    for net, pads in by_net.items():
        if len(pads) < 2:
            continue
        islands = as_polys(lay.copper.get(net))
        parent = list(range(len(islands)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def island_of(xy):
            pt = Point(xy)
            for i, isl in enumerate(islands):
                if isl.buffer(1e-3).contains(pt):
                    return i
            return None

        for j in lay.jumpers:
            if j.net != net:
                continue
            ia, ib = island_of(j.a), island_of(j.b)
            if ia is not None and ib is not None:
                parent[find(ia)] = find(ib)
        groups = collections.defaultdict(list)
        for pad in pads:
            i = island_of(lay.pad_xy[pad])
            groups["none" if i is None else find(i)].append(pad)
        if len(groups) > 1:
            out["broken"].append({"net": net, "pieces": [sorted(v) for v in groups.values()]})

    hard = len(out["shorts"]) + len(out["gaps"]) + len(out["thin"]) + len(out["edge"]) + \
        len(out["ring"]) + len(out["broken"])
    out["ok"] = hard == 0
    out["summary"] = (f"{len(out['shorts'])} shorts, {len(out['gaps'])} gaps < {gap:g} mm, "
                      f"{out['soft_gaps']} gaps < {soft:g} mm (soft), {len(out['thin'])} thin spots, "
                      f"{len(out['edge'])} too close to the edge, {len(out['ring'])} weak hole rings, "
                      f"{len(out['broken'])} broken nets")
    return out


def bed_fit(outline, cfg: Config) -> tuple[bool, int]:
    """Fits the bed as is (0) or turned 90 degrees (90)?"""
    x0, y0, x1, y1 = outline.bounds
    w, h = x1 - x0, y1 - y0
    bx, by = cfg.printer.bed_x, cfg.printer.bed_y
    if w <= bx and h <= by:
        return True, 0
    if h <= bx and w <= by:
        return True, 90
    return False, 0

