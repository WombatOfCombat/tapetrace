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


def _joint_allowed(comp, pad, cfg: Config) -> bool:
    """Settings say a joint on the part's body side is fine for this pin (same rule as documented)."""
    rc = cfg.route
    if comp.ref in rc.no_top_joint_parts:
        return False
    if comp.ref in rc.top_joint_parts or rc.top_joints == "all":
        return True
    return rc.top_joints == "exposed" and not pad.covered


def _islands_at(islands, xy):
    pt = Point(xy)
    for i, isl in enumerate(islands):
        if isl.buffer(1e-3).contains(pt):
            return i
    return None


def check(lay: Layout, cfg: Config) -> dict:
    gap, soft = cfg.printer.min_gap, cfg.copper.clearance
    w = cfg.copper.trace_width
    two = lay.sides == 2
    sides = [(0, "bottom"), (1, "top")] if two else [(0, "")]
    holes = unary_union([h.poly for h in lay.holes]) if lay.holes else None
    out: dict = {"shorts": [], "gaps": [], "soft_gaps": 0, "thin": [], "edge": [], "ring": [],
                 "broken": [], "min_gap_found": None}
    if two:
        out.update({"covered_joints": [], "bridges_under_parts": [], "thickness": []})

    def tag(d: dict, side: str) -> dict:
        if side:
            d["side"] = side
        return d

    # Side each part's body sits on (two plates only); holes without a part keep the top-plate rule.
    body_layer = {c.ref: (1 if c.side == "F" else 0) for c in lay.board.components} if two else {}
    min_found = None
    allcu_by = {}
    for layer, side in sides:
        copper = lay.plate_copper(layer)
        nets = [k for k, g in copper.items() if not g.is_empty]
        geoms = [copper[k] for k in nets]
        # ---- spacing between different nets --------------------------------------------------------
        if geoms:
            tree = STRtree(geoms)
            left, right = tree.query(geoms, predicate="dwithin", distance=soft)
            for i, j in zip(left, right):
                if i >= j:
                    continue
                a, b = geoms[i], geoms[j]
                d = a.distance(b)
                min_found = d if min_found is None else min(min_found, d)
                pa, _ = nearest_points(a, b)
                if d <= 1e-6:
                    out["shorts"].append(tag({"nets": [nets[i], nets[j]], "at": _xy(pa)}, side))
                elif d < gap - 1e-6:
                    out["gaps"].append(tag({"nets": [nets[i], nets[j]], "gap": round(d, 3), "at": _xy(pa)}, side))
                elif d < soft - 1e-6:
                    out["soft_gaps"] += 1
        # ---- width: anything an opening with the trace disk removes, longer than a corner -----------
        r = (w - 0.05) / 2
        for k, g in zip(nets, geoms):
            opened = g.buffer(-r, quad_segs=8).buffer(r + 1e-3, quad_segs=8)
            for piece in as_polys(g.difference(opened)):
                if piece.area < 0.02:
                    continue
                long_side = _long_side(piece)
                if long_side > w:
                    est = 2 * piece.area / max(piece.length / 2, 1e-9) if piece.length else 0
                    out["thin"].append(tag({"net": k, "at": _xy(piece.representative_point()),
                                            "length": round(long_side, 2), "approx_width": round(min(est, w), 2)},
                                           side))
        # ---- board edge, and holes that carry no copper (mounting holes, dowels) --------------------
        inner = lay.outline.buffer(-cfg.process.edge_clearance)
        allcu = unary_union(geoms) if geoms else None
        allcu_by[layer] = allcu
        if allcu is not None:
            for piece in as_polys(allcu.difference(inner)):
                if piece.area > 0.01:
                    out["edge"].append(tag({"at": _xy(piece.representative_point()), "area": round(piece.area, 3)},
                                           side))
            if two:
                for h in lay.holes:
                    if not h.plated and allcu.distance(h.poly) < gap - 1e-6:
                        out["edge"].append(tag({"at": [round(h.x, 2), round(h.y, 2)], "hole": h.label}, side))
        # ---- ring of ridge left round each plated hole (on the part's body side, which is the top
        # plate unless the part sits on B.Cu: only where that side has copper) ------------------------
        cu_minus_holes = allcu.difference(holes) if (allcu is not None and holes is not None) else allcu
        for h in lay.holes:
            if not h.plated:
                continue
            if layer == body_layer.get(h.label.split(".", 1)[0], 1) and (
                    allcu is None or not allcu.intersects(h.poly.buffer(cfg.copper.min_ring))):
                continue
            ring = h.poly.buffer(cfg.copper.min_ring - 0.02, quad_segs=4).difference(h.poly)
            if cu_minus_holes is None or not cu_minus_holes.buffer(1e-3).contains(ring):
                out["ring"].append(tag({"pad": h.label, "at": [round(h.x, 2), round(h.y, 2)]}, side))
    out["min_gap_found"] = None if min_found is None else round(min_found, 3)

    # ---- connectivity: islands per side, joined by jumpers, bridges and pins ----------------------------
    by_net: dict[str, list[str]] = collections.defaultdict(list)
    for pad, net in lay.pad_net.items():
        by_net[net].append(pad)
    for net, pads in by_net.items():
        if len(pads) < 2:
            continue
        isl = {layer: as_polys(lay.plate_copper(layer).get(net)) for layer, _ in sides}
        offs = {0: 0, 1: len(isl[0])}
        parent = list(range(sum(len(v) for v in isl.values())))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def at(layer, xy):
            i = _islands_at(isl[layer], xy)
            return None if i is None else offs[layer] + i

        def join(a, b):
            if a is not None and b is not None:
                parent[find(a)] = find(b)

        for j in lay.jumpers:
            if j.net == net:
                join(at(0, j.a), at(0, j.b))
        if two:
            for b in lay.bridges:
                if b.net == net:
                    join(at(0, (b.x, b.y)), at(1, (b.x, b.y)))
            for pad in pads:      # a pin soldered on both sides joins them
                join(at(0, lay.pad_xy[pad]), at(1, lay.pad_xy[pad]))
        groups = collections.defaultdict(list)
        for pad in pads:
            i = at(0, lay.pad_xy[pad])
            if i is None and two:
                i = at(1, lay.pad_xy[pad])
            groups["none" if i is None else find(i)].append(pad)
        if len(groups) > 1:
            out["broken"].append({"net": net, "pieces": [sorted(v) for v in groups.values()]})

    if two:
        # ---- joints on the body side of a pin the body covers -----------------------------------------
        others = [Point(xy) for xy in lay.pad_xy.values()] + [Point(b.x, b.y) for b in lay.bridges]
        for c in lay.board.components:
            body_layer = 1 if c.side == "F" else 0
            for p in c.pads:
                if p.kind != "tht" or _joint_allowed(c, p, cfg):
                    continue
                lab = f"{c.ref}.{p.key}"
                g = lay.plate_copper(body_layer).get(lay.pad_net.get(lab, ""))
                if g is None:
                    continue
                pt = Point(p.x, p.y)
                i = _islands_at(as_polys(g), (p.x, p.y))
                if i is None:
                    continue
                island = as_polys(g)[i].buffer(1e-3)
                if any(island.contains(q) for q in others if q.distance(pt) > 1e-6):
                    out["covered_joints"].append({"pad": lab, "at": [round(p.x, 2), round(p.y, 2)]})
        court = unary_union([c.courtyard for c in lay.board.components if c.courtyard is not None])
        if not court.is_empty:
            for b in lay.bridges:
                if court.contains(Point(b.x, b.y)):
                    out["bridges_under_parts"].append({"net": b.net, "at": [round(b.x, 2), round(b.y, 2)]})
        if cfg.total_h > cfg.process.max_thickness + 1e-9:
            out["thickness"].append({"total": round(cfg.total_h, 3), "max": cfg.process.max_thickness})

    keys = ["shorts", "gaps", "thin", "edge", "ring", "broken"]
    if two:
        keys += ["covered_joints", "bridges_under_parts", "thickness"]
    out["ok"] = sum(len(out[k]) for k in keys) == 0
    out["summary"] = (f"{len(out['shorts'])} shorts, {len(out['gaps'])} gaps < {gap:g} mm, "
                      f"{out['soft_gaps']} gaps < {soft:g} mm (soft), {len(out['thin'])} thin spots, "
                      f"{len(out['edge'])} too close to the edge, {len(out['ring'])} weak hole rings, "
                      f"{len(out['broken'])} broken nets")
    if two:
        out["summary"] += (f", {len(out['covered_joints'])} joints under part bodies, "
                           f"{len(out['bridges_under_parts'])} bridges under parts"
                           + (", too thick" if out["thickness"] else ""))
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

