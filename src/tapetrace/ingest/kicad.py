""".kicad_pcb (KiCad 6..10, plus the old `module` form) -> Board."""
from __future__ import annotations

import math
from pathlib import Path

from shapely import affinity
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.ops import unary_union

from .. import sexpr as S
from ..geom import arc3, circle_pts, disk
from ..model import Board, Component, Pad, Track, Via, Zone
from .outline import build_outline

EDGE = "Edge.Cuts"


def _layer(node) -> str | None:
    lay = S.child(node, "layer")
    return str(lay[1]) if lay is not None and len(lay) > 1 else None


def _layers(node) -> tuple[str, ...]:
    lay = S.child(node, "layers")
    return tuple(str(x) for x in lay[1:] if not isinstance(x, list)) if lay is not None else ()


def _at(node) -> tuple[float, float, float]:
    at = S.child(node, "at")
    if at is None:
        return 0.0, 0.0, 0.0
    return float(at[1]), float(at[2]), S.num(at, 3, 0.0) or 0.0


def _pts(node) -> list:
    """Points of a (pts ...) list; arcs inside are expanded later by the caller."""
    pts = S.child(node, "pts")
    return [] if pts is None else [c for c in pts[1:] if isinstance(c, list)]


def _poly_points(node, tol: float) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for c in _pts(node):
        if c[0] == "xy":
            out.append(S.xy(c))
        elif c[0] == "arc":
            a = arc3(S.xy(S.child(c, "start")), S.xy(S.child(c, "mid")), S.xy(S.child(c, "end")), tol)
            out.extend(a if not out or out[-1] != a[0] else a[1:])
    return out


def _bezier(p, n=24):
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = p
    out = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
        out.append((a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3))
    return out


def graphic_lines(node, tol: float) -> list[list[tuple[float, float]]]:
    """gr_* / fp_* item -> polylines (closed shapes come back closed)."""
    kind = S.head(node).split("_", 1)[1]
    if kind == "line":
        return [[S.xy(S.child(node, "start")), S.xy(S.child(node, "end"))]]
    if kind == "rect":
        (x0, y0), (x1, y1) = S.xy(S.child(node, "start")), S.xy(S.child(node, "end"))
        return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]]
    if kind == "circle":
        (cx, cy), (ex, ey) = S.xy(S.child(node, "center")), S.xy(S.child(node, "end"))
        pts = circle_pts(cx, cy, math.hypot(ex - cx, ey - cy), tol)
        return [pts + [pts[0]]]
    if kind == "arc":
        mid = S.child(node, "mid")
        if mid is not None:
            return [arc3(S.xy(S.child(node, "start")), S.xy(mid), S.xy(S.child(node, "end")), tol)]
        # KiCad 5 form: (start = centre) (end = arc start) (angle = sweep, clockwise on screen)
        (cx, cy), (sx, sy) = S.xy(S.child(node, "start")), S.xy(S.child(node, "end"))
        ang = math.radians(S.num(S.child(node, "angle"), 1, 0.0))
        r, a0 = math.hypot(sx - cx, sy - cy), math.atan2(sy - cy, sx - cx)
        n = max(2, int(abs(ang) / 0.1) + 1)
        return [[(cx + r * math.cos(a0 + ang * i / n), cy + r * math.sin(a0 + ang * i / n)) for i in range(n + 1)]]
    if kind in ("poly",):
        pts = _poly_points(node, tol)
        return [pts + [pts[0]]] if len(pts) > 2 else []
    if kind == "curve":
        pts = [S.xy(c) for c in _pts(node)]
        return [_bezier(pts)] if len(pts) == 4 else []
    return []


def _filled(node) -> bool:
    f = S.child(node, "fill")
    return f is not None and len(f) > 1 and str(f[1]) in ("solid", "yes")


def _pad_local_shape(pad, shape: str, w: float, h: float, tol: float):
    """Copper shape in the pad frame (pad rotation not applied)."""
    if shape == "circle":
        return disk(0, 0, w / 2, tol)
    if shape == "oval":
        if abs(w - h) < 1e-9:
            return disk(0, 0, w / 2, tol)
        r = min(w, h) / 2
        half = (max(w, h) - min(w, h)) / 2
        seg = LineString([(-half, 0), (half, 0)]) if w > h else LineString([(0, -half), (0, half)])
        return seg.buffer(r, quad_segs=12)
    if shape == "roundrect":
        rr = S.num(S.child(pad, "roundrect_rratio"), 1, 0.25) or 0.0
        r = min(w, h) * rr
        core = box(-w / 2 + r, -h / 2 + r, w / 2 - r, h / 2 - r)
        return core.buffer(r, quad_segs=6) if r > 0 else box(-w / 2, -h / 2, w / 2, h / 2)
    if shape == "custom":
        parts = []
        opts = S.child(pad, "options")
        anchor = S.text_of(opts, "anchor") if opts is not None else "circle"
        parts.append(disk(0, 0, w / 2, tol) if anchor == "circle" else box(-w / 2, -h / 2, w / 2, h / 2))
        prims = S.child(pad, "primitives")
        for g in (prims or [])[1:]:
            if not isinstance(g, list):
                continue
            width = S.num(S.child(g, "width"), 1, 0.0) or 0.0
            for pl in graphic_lines(["fp_" + S.head(g).split("_", 1)[1], *g[1:]], tol):
                closed = len(pl) > 2 and pl[0] == pl[-1]
                if closed and (_filled(g) or S.head(g) == "gr_poly"):
                    parts.append(Polygon(pl).buffer(width / 2))
                elif len(pl) > 1:
                    parts.append(LineString(pl).buffer(max(width, 0.01) / 2))
        return unary_union(parts)
    return box(-w / 2, -h / 2, w / 2, h / 2)   # rect, trapezoid, chamfered rect -> bounding rect


def _net_name(node, table: dict[str, str]) -> str | None:
    n = S.child(node, "net")
    if n is None:
        return None
    vals = [x for x in n[1:] if not isinstance(x, list)]
    name = next((str(v) for v in vals if isinstance(v, S.Str)), None)
    if name is None and vals:
        name = table.get(str(vals[0]))
    return name or None


def _parse_footprint(fp, nets: dict[str, str], tol: float, board: Board, edge_lines: list) -> Component | None:
    x, y, a = _at(fp)
    layer = _layer(fp) or "F.Cu"
    side = "B" if layer.startswith("B") else "F"
    ref, value = "", ""
    for prop in S.children(fp, "property"):
        if len(prop) > 2 and str(prop[1]) == "Reference":
            ref = str(prop[2])
        elif len(prop) > 2 and str(prop[1]) == "Value":
            value = str(prop[2])
    for t in S.children(fp, "fp_text"):
        if len(t) > 2 and t[1] == "reference" and not ref:
            ref = str(t[2])
        elif len(t) > 2 and t[1] == "value" and not value:
            value = str(t[2])
    attr = S.child(fp, "attr")
    attrs = {str(v) for v in (attr or [])[1:] if not isinstance(v, list)}
    if attr is not None:
        attrs |= {str(c[0]) for c in attr[1:] if isinstance(c, list) and len(c) > 1 and str(c[1]) == "yes"}
    if S.flag(fp, "dnp"):
        attrs.add("dnp")
    if "board_only" in attrs or "dnp" in attrs:
        return None
    comp = Component(ref=ref or "?", footprint=str(fp[1]), x=x, y=y, angle=a, side=side, value=value,
                     smd="smd" in attrs)

    court_lines, court_polys, fab, fab_lines = [], [], [], []
    for g in fp[1:]:
        h = S.head(g)
        if not h or not h.startswith("fp_") or h == "fp_text":
            continue
        lay = _layer(g) or ""
        lines = graphic_lines(g, tol)
        if lay == EDGE:
            edge_lines.extend(comp.to_board(LineString(pl)) for pl in lines if len(pl) > 1)
        elif lay.endswith("CrtYd"):
            for pl in lines:
                if len(pl) > 2 and pl[0] == pl[-1]:
                    court_polys.append(Polygon(pl))
                elif len(pl) > 1:
                    court_lines.append(LineString(pl))
        elif lay.endswith("Fab"):
            fab.extend(pt for pl in lines for pt in pl)
            fab_lines.extend(pl for pl in lines if len(pl) > 1)

    for pad in S.children(fp, "pad"):
        num = str(pad[1])
        ptype = str(pad[2])
        shape = str(pad[3]) if len(pad) > 3 and not isinstance(pad[3], list) else "rect"
        if ptype == "connect":
            continue
        px, py, pa = _at(pad)
        size = S.child(pad, "size")
        w, h = (float(size[1]), float(size[2])) if size is not None else (0.0, 0.0)
        drill = None
        offset = (0.0, 0.0)
        dr = S.child(pad, "drill")
        if dr is not None:
            vals = [v for v in dr[1:] if not isinstance(v, list)]
            oval = bool(vals) and vals[0] == "oval"
            nums = [float(v) for v in vals if v != "oval"]
            if nums:
                drill = (nums[0], nums[1] if oval and len(nums) > 1 else nums[0])
            off = S.child(dr, "offset")
            if off is not None:
                offset = S.xy(off)
        kind = {"thru_hole": "tht", "np_thru_hole": "npth", "smd": "smd"}.get(ptype, "smd")
        if kind == "npth" and drill is None:
            drill = (w, h)
        local = _pad_local_shape(pad, shape, w, h, tol)
        if offset != (0.0, 0.0):
            local = affinity.translate(local, offset[0], offset[1])
        comp.pads.append(Pad(number=num, kind=kind, lx=px, ly=py, rel_angle=(pa - a) % 360, shape=shape,
                             size=(w, h), drill=drill, drill_offset=offset, net=_net_name(pad, nets),
                             layers=_layers(pad), local_poly=local))
    comp.assign_keys()
    comp.place()

    # courtyard in the footprint frame
    court = None
    if court_polys:
        court = unary_union(court_polys)
    elif court_lines:
        from shapely.ops import polygonize
        faces = list(polygonize(unary_union(court_lines)))
        if faces:
            court = unary_union(faces)
    if court is None or court.is_empty:
        pts = [(p.lx, p.ly) for p in comp.pads] + fab
        if pts:
            hull = MultiPoint(pts).convex_hull
            court = hull.buffer(max(max(p.size) for p in comp.pads) / 2 if comp.pads else 0.5)
    comp.courtyard_local = court
    comp.body_local = _body(fab_lines)
    comp.mark_covered()
    return comp


def _body(lines) -> object | None:
    """Closed faces of the Fab drawing = the part body (None when nothing closes)."""
    from shapely.ops import polygonize
    if not lines:
        return None
    faces = [f for f in polygonize(unary_union([LineString(pl) for pl in lines])) if f.area > 0.05]
    return unary_union(faces) if faces else None


def load_kicad(path: str | Path, tol: float = 0.02) -> Board:
    text = Path(path).read_text(encoding="utf-8")
    root = S.parse(text)
    if S.head(root) != "kicad_pcb":
        raise ValueError(f"{path}: not a KiCad board (top node is {S.head(root)!r})")
    board = Board(source=str(path), version=S.text_of(root, "version") or "")
    nets = {str(n[1]): str(n[2]) for n in S.children(root, "net") if len(n) > 2}

    edge_lines: list = []
    for node in root[1:]:
        h = S.head(node)
        if h in ("footprint", "module"):
            comp = _parse_footprint(node, nets, tol, board, edge_lines)
            if comp is not None:
                board.components.append(comp)
        elif h and h.startswith("gr_") and _layer(node) == EDGE:
            edge_lines.extend(LineString(pl) for pl in graphic_lines(node, tol) if len(pl) > 1)
        elif h == "segment":
            board.tracks.append(Track(_net_name(node, nets), _layer(node) or "", S.num(S.child(node, "width"), 1, 0.25),
                                      [S.xy(S.child(node, "start")), S.xy(S.child(node, "end"))]))
        elif h == "arc":
            pts = arc3(S.xy(S.child(node, "start")), S.xy(S.child(node, "mid")), S.xy(S.child(node, "end")), tol)
            board.tracks.append(Track(_net_name(node, nets), _layer(node) or "", S.num(S.child(node, "width"), 1, 0.25),
                                      pts))
        elif h == "via":
            x, y, _ = _at(node)
            board.vias.append(Via(x, y, S.num(S.child(node, "size"), 1, 0.6), S.num(S.child(node, "drill"), 1, 0.3),
                                  _net_name(node, nets)))
        elif h == "zone":
            name = S.text_of(node, "net_name") or _net_name(node, nets)
            for fpoly in S.children(node, "filled_polygon"):
                pts = _poly_points(fpoly, tol)
                if len(pts) > 2:
                    board.zones.append(Zone(name or None, _layer(fpoly) or _layer(node) or "", Polygon(pts).buffer(0)))
    # merge zone fragments per (net, layer)
    merged: dict = {}
    for z in board.zones:
        merged.setdefault((z.net, z.layer), []).append(z.poly)
    board.zones = [Zone(n, lay, unary_union(ps)) for (n, lay), ps in merged.items()]

    board.outline, warns = build_outline(edge_lines)
    board.warnings.extend(warns)
    refs = [c.ref for c in board.components]
    dupes = sorted({r for r in refs if refs.count(r) > 1})
    if dupes:
        board.warnings.append(f"duplicate references: {', '.join(dupes)}")
    return board


def pad_polygon(p: Pad, comp: Component | None = None):
    """Exact copper shape of a footprint pad on the board (KiCad frame)."""
    g = affinity.rotate(p.local_poly, -p.angle, origin=(0, 0))
    return affinity.translate(g, p.x, p.y)


def hole_point(p: Pad) -> Point:
    return Point(*p.hole_center)
