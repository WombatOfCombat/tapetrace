"""Keep the design's own tracks where they already work as tape; route only what's left.

Every original track is widened to the trace width (wider ones keep their width) on its plate:
F.Cu on the top plate, B.Cu on the bottom one (one plate: the layer with the most tracks). The
tracks of a net on one side are merged into connected pieces; original vias become bridges.
A piece is dropped when it breaks a hard rule:
- closer than min_gap to another net's pad, to a hole it must not touch, or to the board edge;
- a component-side piece that would need a joint on a pin the part's body covers;
- a via under a part body (its top side could not be soldered).
Pieces of different nets that come too close to each other are dropped greedily: most conflicts
first; with a tie, the shorter piece goes. Pieces left without a pad are dropped too.

The router then starts from the kept pieces. The centrelines of dropped pieces become per-net
hints: lattice nodes along them cost less for that net, so the re-route follows the designer's
corridors where it can.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from shapely.geometry import LineString, Point
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..config import Config
from ..geom import as_polys, disk


@dataclass
class _Piece:
    net: str
    layers: tuple
    geom: object
    lines: list = field(default_factory=list)   # original centrelines (hints when dropped)
    length: float = 0.0
    via: tuple | None = None                   # (x, y) for a bridge


def track_layer_map(board, cfg: Config) -> dict[str, int]:
    """KiCad copper layer -> plate layer (0 = bottom / solder side, 1 = top / component side)."""
    if cfg.two_sided:
        return {"B.Cu": 0, "F.Cu": 1}
    from ..copper import pick_layer
    layer, _ = pick_layer(board, cfg)
    return {layer: 0}


def _pieces(board, cfg: Config) -> list[_Piece]:
    lm = track_layer_map(board, cfg)
    w = cfg.copper.trace_width
    by: dict[tuple, list] = {}
    for t in board.tracks:
        if not t.net or t.layer not in lm or len(t.points) < 2:
            continue
        line = LineString(t.points)
        by.setdefault((t.net, lm[t.layer]), []).append((line, line.buffer(max(t.width, w) / 2, quad_segs=8)))
    out = []
    for (net, lay), items in sorted(by.items()):
        merged = unary_union([g for _, g in items])
        for poly in as_polys(merged):
            lines = [ln for ln, g in items if poly.buffer(1e-6).contains(g.representative_point())]
            out.append(_Piece(net, (lay,), poly, lines, sum(ln.length for ln in lines)))
    if cfg.two_sided:
        for v in sorted(board.vias, key=lambda v: (v.x, v.y)):
            if v.net:
                out.append(_Piece(v.net, (0, 1), disk(v.x, v.y, cfg.copper.via_pad / 2, 0.01), via=(v.x, v.y)))
    return out


def reuse_tracks(board, cfg: Config, su, keep: bool = True) -> tuple[dict, dict, list[str]]:
    """-> (kept {net: {"geoms": [(layer, geom)], "bridges": [(x, y)]}}, hints {net: [(layer, line)]}, notes).

    keep=False: keep nothing, every track becomes a hint.
    """
    pieces = _pieces(board, cfg)
    if not pieces:
        return {}, {}, []
    if not keep:
        hints: dict = {}
        for pc in pieces:
            if pc.via is None:
                hints.setdefault(pc.net, []).extend((pc.layers[0], ln) for ln in pc.lines)
        return {}, hints, []
    gap = cfg.printer.min_gap
    nl = cfg.process.sides
    inner = su.outline.buffer(-cfg.process.edge_clearance)
    # fixed obstacles per layer: (net or None for "everyone", geometry)
    fixed: dict[int, list] = {lay: [] for lay in range(nl)}
    for p in su.pads:
        for lay in p.join:
            if lay < nl:
                fixed[lay].append((p.net, p.copper))
    for _net, g, lays in su.layer_keepouts or ():
        for lay in lays:
            fixed[lay].append((None, g))
    for _net, g in su.keepouts:
        for lay in range(nl):
            fixed[lay].append((None, g))
    holes_other = [(h.label, h.poly) for h in su.holes]
    trees = {lay: (STRtree([g for _, g in fx]) if fx else None, fx) for lay, fx in fixed.items()}
    court = su.court

    def breaks_fixed(pc: _Piece) -> bool:
        if not inner.contains(pc.geom):
            return True
        if pc.via is not None:
            if court is not None and not court.is_empty and court.contains(Point(pc.via)):
                return True
            if any(pc.geom.distance(h) < gap for _, h in holes_other):
                return True
        for lay in pc.layers:
            tree, fx = trees[lay]
            if tree is None:
                continue
            for i in tree.query(pc.geom, predicate="dwithin", distance=gap):
                net, g = fx[i]
                if net is None or net != pc.net:
                    return True
        return False

    alive = [not breaks_fixed(pc) for pc in pieces]
    # conflicts between pieces of different nets on a shared layer
    tree = STRtree([pc.geom for pc in pieces])
    nbr: list[set] = [set() for _ in pieces]
    a_idx, b_idx = tree.query([pc.geom for pc in pieces], predicate="dwithin", distance=gap)
    for i, j in zip(a_idx, b_idx):
        if i < j and pieces[i].net != pieces[j].net and set(pieces[i].layers) & set(pieces[j].layers):
            if pieces[i].geom.distance(pieces[j].geom) < gap - 1e-9:
                nbr[i].add(int(j))
                nbr[j].add(int(i))
    while True:
        deg = [(len([k for k in nbr[i] if alive[k]]), -pieces[i].length, i) for i in range(len(pieces)) if alive[i]]
        deg = [d for d in deg if d[0] > 0]
        if not deg:
            break
        _, _, worst = max(deg)
        alive[worst] = False
    # pieces that no longer reach a pad of their net are useless copper
    pads_by_net: dict[str, list] = {}
    for p in su.pads:
        pads_by_net.setdefault(p.net, []).append(p)
    for net in sorted({pc.net for pc in pieces}):
        idx = [i for i, pc in enumerate(pieces) if pc.net == net and alive[i]]
        if not idx:
            continue
        parent = {i: i for i in idx}

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for x in idx:
            for y in idx:
                if x < y and set(pieces[x].layers) & set(pieces[y].layers) and pieces[x].geom.intersects(pieces[y].geom):
                    parent[find(x)] = find(y)
        touch = {find(i) for i in idx for p in pads_by_net.get(net, [])
                 if set(pieces[i].layers) & set(p.join) and pieces[i].geom.intersects(p.copper)}
        for i in idx:
            if find(i) not in touch:
                alive[i] = False
    kept: dict = {}
    hints: dict = {}
    for pc, ok in zip(pieces, alive):
        if ok:
            k = kept.setdefault(pc.net, {"geoms": [], "bridges": []})
            if pc.via is not None:
                k["bridges"].append(pc.via)
            else:
                k["geoms"].append((pc.layers[0], pc.geom))
        elif pc.via is None:
            hints.setdefault(pc.net, []).extend((pc.layers[0], ln) for ln in pc.lines)
    n_tr = sum(1 for pc in pieces if pc.via is None)
    n_kept = sum(1 for pc, ok in zip(pieces, alive) if ok and pc.via is None)
    n_via = sum(1 for pc in pieces if pc.via is not None)
    notes = [f"design's own tracks: kept {n_kept} of {n_tr} track pieces (widened to the trace width)"
             + (f" and {sum(1 for pc, ok in zip(pieces, alive) if ok and pc.via)} of {n_via} vias as bridges"
                if n_via else "") + "; the rest is re-routed along the original paths where it fits"]
    return kept, hints, notes
