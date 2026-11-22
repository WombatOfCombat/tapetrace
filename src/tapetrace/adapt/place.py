"""Make room for tape-width traces: spread rigid groups apart, snap them to the grid, route, repeat.

Groups keep their rotation and their internal pad geometry exactly. Positions are scaled about
the largest group (which stays put), pin 1 of every group snaps to `placement.snap` relative to
that anchor (so 2.54 mm parts land on the routing lattice), and any overlap left over is pushed
out along the direction away from the anchor. An outer loop tries growing spacing while the
number of jumpers keeps falling and the board still fits the bed.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass

from shapely import affinity
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..config import Config
from ..model import Board, Component
from .groups import detect_groups


@dataclass
class Group:
    refs: list[str]
    comps: list[Component]
    shape: object               # courtyards + margin, original placement
    ref_pt: tuple[float, float]  # pin 1 of the group's first part (what gets snapped)
    pads: int
    fixed: bool = False         # never moves (anchor; connectors when the outline is kept)


def _pin1(c: Component):
    def key(p):
        try:
            return (0, int(p.number))
        except ValueError:
            return (1, p.number)
    ps = sorted(c.tht_pads or c.pads, key=key)
    return (ps[0].x, ps[0].y) if ps else (c.x, c.y)


def build_groups(board: Board, cfg: Config) -> list[Group]:
    m = cfg.placement.part_margin
    out = []
    for refs in detect_groups(board, cfg):
        comps = [board.component(r) for r in refs]
        shapes = []
        for c in comps:
            court = c.courtyard
            if court is None or court.is_empty:
                from shapely.geometry import MultiPoint
                court = MultiPoint([(p.x, p.y) for p in c.pads]).buffer(1.3) if c.pads else None
            if court is not None:
                shapes.append(court)
        shape = unary_union(shapes).buffer(m / 2, quad_segs=4) if shapes else None
        out.append(Group(refs, comps, shape, _pin1(comps[0]), sum(len(c.pads) for c in comps)))
    out.sort(key=lambda g: (-len(g.refs), -g.pads, g.refs))
    return [g for g in out if g.shape is not None]


def _overlaps(shapes: list) -> bool:
    tree = STRtree(shapes)
    a, b = tree.query(shapes, predicate="intersects")
    for i, j in zip(a, b):
        if i < j and shapes[i].intersection(shapes[j]).area > 1e-6:
            return True
    return False


def _scaled_offsets(groups: list[Group], s: float) -> list[tuple[float, float]]:
    ax, ay = groups[0].ref_pt
    return [(0.0, 0.0) if g.fixed else
            ((ax + s * (g.ref_pt[0] - ax)) - g.ref_pt[0], (ay + s * (g.ref_pt[1] - ay)) - g.ref_pt[1])
            for g in groups]


def min_scale(groups: list[Group], cfg: Config) -> float:
    def ok(s):
        offs = _scaled_offsets(groups, s)
        return not _overlaps([affinity.translate(g.shape, dx, dy) for g, (dx, dy) in zip(groups, offs)])
    if len(groups) < 2 or ok(1.0):
        return 1.0
    lo, hi = 1.0, cfg.placement.max_scale
    if not ok(hi):
        return hi
    for _ in range(24):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if ok(mid) else (mid, hi)
    return hi


def placement_offsets(groups: list[Group], cfg: Config, s: float) -> list[tuple[float, float]]:
    """Scale, snap pin 1 to the grid (relative to the anchor), then push leftover overlaps outwards."""
    ax, ay = groups[0].ref_pt
    snap = cfg.placement.snap
    offs = []
    for g, (dx, dy) in zip(groups, _scaled_offsets(groups, s)):
        if snap > 0 and not g.fixed:
            tx, ty = g.ref_pt[0] + dx, g.ref_pt[1] + dy
            tx = ax + snap * round((tx - ax) / snap)
            ty = ay + snap * round((ty - ay) / snap)
            dx, dy = tx - g.ref_pt[0], ty - g.ref_pt[1]
        offs.append((dx, dy))
    order = sorted(range(len(groups)), key=lambda i: (not groups[i].fixed, math.dist(groups[i].ref_pt, (ax, ay))))
    placed = []
    step = snap if snap > 0 else 1.0
    for i in order:
        g = groups[i]
        dx, dy = offs[i]
        vx, vy = g.ref_pt[0] - ax, g.ref_pt[1] - ay
        if abs(vx) >= abs(vy):
            px, py = (step if vx >= 0 else -step), 0.0
        else:
            px, py = 0.0, (step if vy >= 0 else -step)
        for _ in range(0 if g.fixed else 400):
            sh = affinity.translate(g.shape, dx, dy)
            if not any(sh.intersection(o).area > 1e-6 for o in placed):
                break
            dx, dy = dx + px, dy + py
        offs[i] = (dx, dy)
        placed.append(affinity.translate(g.shape, dx, dy))
    return offs


def apply(board: Board, groups: list[Group], offs, keep_outline: bool) -> Board:
    out = copy.deepcopy(board)
    for g, (dx, dy) in zip(groups, offs):
        for c in g.comps:
            oc = out.component(c.ref)
            oc.place(x=oc.x + dx, y=oc.y + dy)
    _move_tracks(out, groups, offs)
    if not keep_outline:
        out.outline = None
    return out


def _move_tracks(board: Board, groups: list[Group], offs) -> None:
    """Tracks and vias move with the parts they join when all those parts moved the same way;
    the rest no longer line up and are dropped (the router re-routes those connections)."""
    from shapely.geometry import Point

    def offset_for(points):
        seen = set()
        for x, y in (points[0], points[-1]):
            pt = Point(x, y)
            hit = [o for g, o in zip(groups, offs) if g.shape.covers(pt)]
            if not hit:
                return None
            seen.update((round(dx, 9), round(dy, 9)) for dx, dy in hit)
        return next(iter(seen)) if len(seen) == 1 else None

    tracks = []
    for t in board.tracks:
        o = offset_for(t.points) if t.points else None
        if o is not None:
            t.points = [(x + o[0], y + o[1]) for x, y in t.points]
            tracks.append(t)
    board.tracks = tracks
    vias = []
    for v in board.vias:
        o = offset_for([(v.x, v.y)])
        if o is not None:
            v.x, v.y = v.x + o[0], v.y + o[1]
            vias.append(v)
    board.vias = vias
    if board.tracks != tracks or any(abs(dx) > 1e-9 or abs(dy) > 1e-9 for dx, dy in offs):
        board.zones = []


def adapt_and_route(board: Board, cfg: Config):
    from ..drc import bed_fit
    from ..progress import emit
    from ..route.router import make_routed
    groups = build_groups(board, cfg)
    pc = cfg.placement
    multi = [g.refs for g in groups if len(g.refs) > 1]
    has = board.outline is not None
    frame = has and pc.keep_outline != "no" and _frames_board(board, groups)
    strict = has and (pc.keep_outline == "yes" or frame)      # never leave the outline
    soft = has and pc.keep_outline == "auto" and not frame    # keep it while everything fits
    notes = [f"rigid groups locked together: {', '.join('+'.join(r) for r in multi)}"] if multi else []
    from .groups import is_connector
    groups[0].fixed = True
    if frame:
        for g in groups:
            if any(is_connector(c) for c in g.comps):
                g.fixed = True
        notes.append("outline kept: its connectors frame the board, so they stay put and other parts move")
    s0 = 1.0          # overlaps left at x1 are pushed apart by placement_offsets
    quick = cfg.model_copy(deep=True)
    quick.route.passes = min(cfg.route.passes, 2)
    quick.route.ripup_rounds = min(cfg.route.ripup_rounds, 1)
    tried, best = [], None
    if pc.try_original_first:
        # the design's own placement first: if it routes completely, nothing moves at all
        orig = copy.deepcopy(board)
        if not (strict or soft) or (soft and not _inside(orig, cfg)):
            orig.outline = None
        emit("placement", "trying the original placement")
        lay, _ = make_routed(orig, quick, outline=orig.outline)
        if lay.stats["unrouted_pads"] == 0 and bed_fit(lay.outline, cfg)[0]:
            emit("route", "final routing at the original placement")
            lay, extra = make_routed(orig, cfg, outline=orig.outline)
            if lay.stats["unrouted_pads"] == 0:
                lay.notes += notes + ["parts kept where the design put them (everything connects)"]
                lay.stats["scale"] = 1.0
                lay.stats["groups"] = [g.refs for g in groups]
                return lay, extra
        x0, y0, x1, y1 = lay.outline.bounds
        if bed_fit(lay.outline, cfg)[0]:
            score = (lay.stats["unrouted_pads"], lay.stats["jumpers"] + lay.stats.get("bridges", 0),
                     round((x1 - x0) * (y1 - y0)))
            tried.append(("as designed", score[:2]))
            best = (score, None, [(0.0, 0.0)] * len(groups), orig)
    s, stall = s0, 0
    while s <= pc.max_scale + 1e-9:
        offs = placement_offsets(groups, cfg, s)
        placed = apply(board, groups, offs, keep_outline=strict or soft)
        if (strict or soft) and not _inside(placed, cfg):
            if strict:
                notes.append(f"spacing x{s:.2f} no longer fits the original outline; stopped there")
                break
            placed.outline = None          # soft: grow the board from here on
        emit("placement", f"trying spacing x{s:.2f}", (s - 1) / max(pc.max_scale - 1, 1e-9))
        lay, _ = make_routed(placed, quick, outline=placed.outline)
        fits, _rot = bed_fit(lay.outline, cfg)
        if not fits:
            notes.append(f"spacing x{s:.2f} would not fit the bed; stopped there")
            break
        x0, y0, x1, y1 = lay.outline.bounds
        score = (lay.stats["unrouted_pads"], lay.stats["jumpers"] + lay.stats.get("bridges", 0),
                 round((x1 - x0) * (y1 - y0)))
        tried.append((round(s, 3), score[:2]))
        if best is None or score < best[0]:
            best, stall = (score, s, offs, placed), 0
        else:
            stall += 1
        if score[0] == 0 and score[1] == 0:
            break
        if stall >= 2:
            break
        s *= 1 + pc.scale_step
    if best is None:   # nothing fitted: route the original placement and say so
        lay, extra = make_routed(board, cfg)
        lay.notes += notes + ["placement could not be expanded within the limits; original kept"]
        return lay, extra
    score, s, offs, placed = best
    if soft and placed.outline is None:
        notes.append("original outline dropped: " + (f"at spacing x{s:.2f} " if s else "")
                     + "the parts no longer fit inside it")
    emit("route", "final routing" + (f" at spacing x{s:.2f}" if s else " at the original placement"))
    lay, extra = make_routed(placed, cfg, outline=placed.outline)
    moved = sum(1 for dx, dy in offs if abs(dx) > 1e-6 or abs(dy) > 1e-6)
    where = (f"parts spread by x{s:.2f} about {'+'.join(groups[0].refs)} "
             f"({moved} of {len(groups)} groups moved, pin 1 snapped to {pc.snap:g} mm)" if s is not None
             else "parts kept where the design put them (no spreading did better)")
    lay.notes += notes + [where, "spacings tried (scale: unrouted, jumpers + bridges): " +
                          ", ".join(f"{a}: {b[0]}, {b[1]}" for a, b in tried)]
    lay.stats["scale"] = round(s, 3) if s is not None else 1.0
    lay.stats["groups"] = [g.refs for g in groups]
    return lay, extra


def _inside(board: Board, cfg: Config) -> bool:
    """Every pad (with its tape pad) still inside the kept outline."""
    from shapely.geometry import Point
    inner = board.outline.buffer(-(cfg.process.edge_clearance + cfg.copper.pad_max / 2))
    return all(inner.contains(Point(p.x, p.y)) for c in board.components for p in c.pads)


def _frames_board(board: Board, groups: list[Group]) -> bool:
    """Locked connectors spanning at least half the board: they define its mechanical frame (shields)."""
    from .groups import is_connector
    x0, y0, x1, y1 = board.outline.bounds
    for g in groups:
        if len(g.refs) < 2 or not all(is_connector(c) for c in g.comps):
            continue
        pts = [(p.x, p.y) for c in g.comps for p in c.pads]
        w = max(x for x, _ in pts) - min(x for x, _ in pts)
        h = max(y for _, y in pts) - min(y for _, y in pts)
        if w >= 0.5 * (x1 - x0) or h >= 0.5 * (y1 - y0):
            return True
    return False
