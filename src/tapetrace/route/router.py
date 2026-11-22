"""Board-level routing: pads, passes, final clean-up. The search itself lives in core.py."""
from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..config import Config
from .core import Router, RPad


def routable_pads(board, cfg: Config):
    """THT pads always; SMD only for 2-pad parts with a coarse enough pitch."""
    from ..copper import net_key, pad_label
    out, warns = [], []
    for c in board.components:
        smd = [p for p in c.pads if p.kind == "smd"]
        smd_ok = False
        if smd:
            if len(smd) == 2:
                pitch = math.dist((smd[0].x, smd[0].y), (smd[1].x, smd[1].y))
                smd_ok = pitch >= cfg.copper.smd_min_pitch
            if not smd_ok:
                warns.append(f"{c.ref}: SMD part not supported (needs 2 pads >= {cfg.copper.smd_min_pitch:g} mm "
                             f"apart); its pads are left out")
        for p in c.pads:
            if p.kind == "tht" or (p.kind == "smd" and smd_ok):
                out.append((c, p, pad_label(c.ref, p.key), net_key(p.net, c.ref, p.key)))
    return out, warns


def build_pads(board, cfg: Config):
    from ..ingest.kicad import pad_polygon
    from ..rules import PadSpec, pad_shapes
    rp, warns = routable_pads(board, cfg)
    specs, smd_shapes = [], {}
    for c, p, lab, net in rp:
        if p.kind == "smd":
            smd_shapes[lab] = pad_polygon(p)
            continue
        hd = cfg.hole_d(min(p.drill)) if p.drill else 0.0
        hx, hy = p.hole_center
        ring = cfg.copper.min_ring + 0.05
        reach = cfg.hole_reach(max(p.drill)) if p.drill else 0.0
        maxd = max(cfg.copper.pad_max, min(p.size) if p.size else 0.0, 2 * (reach + ring))
        specs.append(PadSpec(lab, hx, hy, hd, net, maxd))
    shapes, w2 = pad_shapes(specs, cfg, cfg.copper.arc_tolerance)
    pads = []
    for c, p, lab, net in rp:
        cu = smd_shapes.get(lab, shapes.get(lab))
        pads.append(RPad(lab, net, p.x, p.y, cu, pad_join(c, p, cfg),
                         (1 if c.side == "F" else 0) if cfg.two_sided else None))
    return pads, warns + w2


def pad_join(c, p, cfg: Config) -> dict:
    """Copper sides (0 = solder side / bottom plate, 1 = component side / top plate) a pad may be
    soldered on, with the extra routing cost of each.

    The side the part's body sits on only takes a joint where the pin is exposed (or the settings
    say so); the other side always does. SMD pads sit on their own side.
    """
    if not cfg.two_sided:
        return {0: 0.0}
    body = 1 if c.side == "F" else 0
    if p.kind == "smd":
        return {body: 0.0}
    rc = cfg.route
    if c.ref in rc.no_top_joint_parts:
        ok = False
    elif c.ref in rc.top_joint_parts or rc.top_joints == "all":
        ok = True
    else:
        ok = rc.top_joints == "exposed" and not p.covered
    out = {1 - body: 0.0}
    if ok:
        out[body] = rc.top_join_cost
    return out


@dataclass
class Setup:
    pads: list[RPad]
    warns: list[str]
    holes: list
    hole_union: object
    outline: object
    keepouts: list
    court: object
    anchor: tuple[float, float]
    notes: list[str]
    nets: dict[str, list[RPad]]
    layer_keepouts: list = None      # (net, geom, layers): holes of pads with no copper on a side


def setup(board, cfg: Config, outline=None) -> Setup:
    """Everything the router needs that does not change between passes."""
    from ..copper import holes_for
    from ..pipeline import generated_outline
    pads, warns = build_pads(board, cfg)
    holes = holes_for(board, cfg)
    hole_union = unary_union([h.poly for h in holes]) if holes else None
    notes = []
    if outline is None:
        outline = board.outline
        allcu = unary_union([p.copper for p in pads])
        if outline is None or not outline.buffer(-cfg.process.edge_clearance).contains(allcu):
            if outline is not None:
                notes.append("pads reach past the original outline's edge clearance: outline generated")
            outline = generated_outline([allcu] + [c.courtyard for c in board.components
                                                   if c.courtyard is not None], cfg)
    keepouts = [(f"~npth:{h.label}", h.poly.buffer(1.0)) for h in holes if not h.plated]
    court = unary_union([c.courtyard for c in board.components if c.courtyard is not None])
    big = max(board.components, key=lambda c: len(c.pads)) if board.components else None
    anchor = (big.pads[0].x, big.pads[0].y) if big and big.pads else (0.0, 0.0)
    nets: dict[str, list[RPad]] = {}
    for p in pads:
        nets.setdefault(p.net, []).append(p)
    layer_keepouts = []
    if cfg.two_sided:   # a pin hole on a side where its pad has no copper still keeps traces away
        hole_by = {h.label: h for h in holes}
        for p in pads:
            h = hole_by.get(p.label)
            for lay in (0, 1):
                if h is not None and lay not in p.join:
                    layer_keepouts.append((f"~hole:{p.label}", h.poly, (lay,)))
    return Setup(pads, warns, holes, hole_union, outline, keepouts, court, anchor, notes, nets, layer_keepouts)


def new_router(su: Setup, cfg: Config, traps=None, escapes=None, kept=None, hints=None) -> Router:
    return Router(cfg, su.outline, su.pads, su.keepouts, su.court, su.hole_union, su.anchor,
                  set(traps or ()), set(escapes or ()), layers=cfg.process.sides,
                  layer_keepouts=su.layer_keepouts, kept=kept, hints=hints)


def make_routed(board, cfg: Config, outline=None, reuse: bool | None = None):
    """Route the board. reuse: keep the design's own tracks where they meet the rules (None = setting)."""
    from ..layout import Layout
    su = setup(board, cfg, outline)
    pads, warns, holes, outline, notes, nets = su.pads, su.warns, su.holes, su.outline, su.notes, su.nets

    def span(n):
        ps = nets[n]
        return math.hypot(max(p.x for p in ps) - min(p.x for p in ps), max(p.y for p in ps) - min(p.y for p in ps))

    order0 = sorted((n for n in nets if len(nets[n]) > 1), key=lambda n: (span(n), n))
    kept, hints = {}, {}
    if cfg.route.reuse_tracks if reuse is None else reuse:
        from .reuse import reuse_tracks
        kept, hints, rnotes = reuse_tracks(board, cfg, su)
        notes = notes + rnotes
    score, r, results, order = _route_passes(su, cfg, order0, span, kept, hints)
    if kept and score[0]:
        # the kept tracks leave pads unreachable: also try re-routing everything along the original
        # paths, and keep whichever connects more
        _, hints_all, _ = reuse_tracks(board, cfg, su, keep=False)
        alt = _route_passes(su, cfg, order0, span, {}, hints_all)
        if alt[0] < score:
            score, r, results, order = alt
            kept = {}
            notes = notes[:-1] + ["keeping the design's own tracks left pads unconnected; every net was "
                                  "re-routed instead, following the original paths where they fit"]
    bad, ln = score[0], score[2]

    copper = final_copper(r, pads, cfg)
    jumpers = [j for x in results.values() for j in x.jumpers]
    bridges = [b for n in sorted(results) for b in results[n].kept_bridges + results[n].bridges]
    lay = Layout(board=board, mode="reroute", outline=outline, copper=copper[0],
                 holes=holes + r.holes_added, jumpers=jumpers,
                 pad_net={p.label: p.net for p in pads}, pad_xy={p.label: (p.x, p.y) for p in pads},
                 warnings=list(board.warnings) + warns, notes=notes, sides=cfg.process.sides,
                 copper_top=copper.get(1, {}), bridges=bridges)
    for n, x in results.items():
        if x.unconnected:
            lay.warnings.append(f"net {n}: could not reach {', '.join(x.unconnected)}")
    lay.stats = {"trace_length_mm": round(ln, 1), "jumpers": len(jumpers), "unrouted_pads": bad,
                 "passes": cfg.route.passes, "nets_routed": len(order0)}
    if cfg.two_sided:
        lay.top_joints = top_joints(r, pads)
        lay.stats.update({"bridges": len(bridges), "top_joints": len(lay.top_joints)})
    if kept:
        lay.kept_nets = sorted(n for n, x in results.items() if x.kept and not x.traces and not x.unconnected
                               and not x.bridges and not x.jumpers)
        lay.stats["nets_kept"] = len(lay.kept_nets)
        lay.stats["nets_partly_kept"] = sum(1 for x in results.values() if x.kept) - len(lay.kept_nets)
    lay.traces = {n: x.traces for n, x in results.items()}
    return lay, {}


def _route_passes(su: Setup, cfg: Config, order: list[str], span, kept: dict, hints: dict):
    """Routing passes (each puts the nets that failed or needed a jumper/bridge first), then rip-up.

    -> (score, router, results, order) of the best pass.
    """
    nets = su.nets
    best = None
    traps: set[str] = set()
    escapes: set[str] = set()
    from ..progress import emit
    for k in range(cfg.route.passes):
        emit("pass", f"routing pass {k + 1}/{cfg.route.passes}", k / cfg.route.passes)
        r = new_router(su, cfg, traps, escapes, kept, hints)
        results = {n: r.route_net(n) for n in order}
        score = _score(results)
        bad, nj = score[0], score[1]
        if best is None or score < best[0]:
            best = (score, r, results)
        if bad == 0 and nj == 0:
            break
        trouble = [n for n in order if results[n].unconnected or results[n].jumpers or results[n].bridges]
        order = trouble + [n for n in order if n not in trouble]
        for n in trouble:
            x = results[n]
            traps.update(x.unconnected)
            escapes.update(x.trapped)
            ends = [e for j in x.jumpers for e in (j.a, j.b)] + [(b.x, b.y) for b in x.bridges]
            for end in ends:      # pads of this net nearest each jumper end / bridge
                near = min(nets[n], key=lambda p: (p.x - end[0]) ** 2 + (p.y - end[1]) ** 2)
                traps.add(near.label)
    score, r, results = best
    if score[0] and cfg.route.ripup_rounds:
        results = ripup(r, results, order, span, cfg)
        score = _score(results)
    return score, r, results, order


def _score(results) -> tuple:
    """(unconnected pads, jumpers + bridges, length): lower is better."""
    return (sum(len(x.unconnected) for x in results.values()),
            sum(len(x.jumpers) + len(x.bridges) for x in results.values()),
            round(sum(x.length for x in results.values()), 1))


def top_joints(r: Router, pads: list[RPad]) -> list[str]:
    """Pads whose own net's copper meets them on the part's body side: soldered on that side too."""
    out = []
    for p in pads:
        lays = r._pad_layers(p)
        if p.body is None or p.body not in lays or len(lays) < 2:   # SMD: its normal joint
            continue
        mine = [g for lay, g in r.routed_by_net.get(p.net, []) if lay == p.body]
        if mine and unary_union(mine).intersects(p.copper):
            out.append(p.label)
    return sorted(out)


def ripup(r: Router, results: dict, order: list[str], span, cfg: Config) -> dict:
    """Free stuck pads: rip up the nets walling them in, route the stuck net first, re-route the rest.

    An attempt is kept only if it lowers (unconnected pads, jumpers, length); otherwise it is undone.
    """
    rc = cfg.route
    tried: set = set()
    from ..progress import emit
    for k in range(rc.ripup_rounds):
        emit("ripup", f"rip-up round {k + 1}/{rc.ripup_rounds}", k / rc.ripup_rounds)
        progress = False
        for n in [m for m in order if results[m].unconnected]:
            if not results[n].unconnected:
                continue
            labels = list(dict.fromkeys(results[n].unconnected + results[n].trapped))
            for radius in (rc.ripup_radius, 2 * rc.ripup_radius):
                blk = r.blockers(n, labels, radius)
                key = (n, tuple(blk))
                if not blk or key in tried:
                    continue
                tried.add(key)
                before = _score(results)
                snap = r.snapshot()
                for m in [n, *blk]:
                    r.rip(m)
                new = dict(results)
                new[n] = r.route_net(n)
                for m in sorted(blk, key=lambda m: (span(m), m)):
                    new[m] = r.route_net(m)
                if _score(new) < before:
                    results, progress = new, True
                    break
                r.restore(snap)
        if not progress:
            break
    return results


def final_copper(r: Router, pads: list[RPad], cfg: Config) -> dict:
    """layer -> net -> pads + routed copper on that side."""
    return {lay: _final_layer(r, pads, cfg, lay) for lay in r.all_layers}


def _final_layer(r: Router, pads: list[RPad], cfg: Config, layer: int) -> dict:
    """Pads + routed copper per net on one side; routed copper is trimmed back to min_gap from other nets.

    The search keeps that gap already; the trim only touches the last fraction of a millimetre
    where a trace meets an off-grid pad, and guarantees the hard rule whatever happened before.
    """
    pad_cu: dict[str, list] = {}
    for p in pads:
        if layer in r._pad_layers(p):
            pad_cu.setdefault(p.net, []).append(p.copper)
    routed_by_net = {}
    for n, items in r.routed_by_net.items():
        gs = [g for lay, g in items if lay == layer]
        if gs:
            routed_by_net[n] = gs
    nets = sorted(set(pad_cu) | set(routed_by_net))
    full = {n: unary_union(pad_cu.get(n, []) + routed_by_net.get(n, [])) for n in nets}
    geoms = [full[n] for n in nets]
    tree = STRtree(geoms)
    gap = cfg.printer.min_gap
    out = {}
    for i, n in enumerate(nets):
        routed = routed_by_net.get(n)
        if not routed:
            out[n] = full[n]
            continue
        near = [geoms[j] for j in tree.query(full[n], predicate="dwithin", distance=gap) if j != i]
        if near:
            keep_out = unary_union(near).buffer(gap + 1e-3, quad_segs=8)
            trimmed = unary_union(routed).difference(keep_out)
            out[n] = unary_union(pad_cu.get(n, []) + [trimmed])
        else:
            out[n] = full[n]
    return out
