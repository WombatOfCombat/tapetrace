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
        pads.append(RPad(lab, net, p.x, p.y, cu))
    return pads, warns + w2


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
    return Setup(pads, warns, holes, hole_union, outline, keepouts, court, anchor, notes, nets)


def new_router(su: Setup, cfg: Config, traps=None, escapes=None) -> Router:
    return Router(cfg, su.outline, su.pads, su.keepouts, su.court, su.hole_union, su.anchor,
                  set(traps or ()), set(escapes or ()))


def make_routed(board, cfg: Config, outline=None):
    from ..layout import Layout
    su = setup(board, cfg, outline)
    pads, warns, holes, outline, notes, nets = su.pads, su.warns, su.holes, su.outline, su.notes, su.nets

    def span(n):
        ps = nets[n]
        return math.hypot(max(p.x for p in ps) - min(p.x for p in ps), max(p.y for p in ps) - min(p.y for p in ps))

    order = sorted((n for n in nets if len(nets[n]) > 1), key=lambda n: (span(n), n))
    best = None
    traps: set[str] = set()
    escapes: set[str] = set()
    for _ in range(cfg.route.passes):
        r = new_router(su, cfg, traps, escapes)
        results = {n: r.route_net(n) for n in order}
        bad = sum(len(x.unconnected) for x in results.values())
        nj = sum(len(x.jumpers) for x in results.values())
        ln = sum(x.length for x in results.values())
        score = (bad, nj, round(ln, 1))
        if best is None or score < best[0]:
            best = (score, r, results)
        if bad == 0 and nj == 0:
            break
        trouble = [n for n in order if results[n].unconnected or results[n].jumpers]
        order = trouble + [n for n in order if n not in trouble]
        for n in trouble:
            x = results[n]
            traps.update(x.unconnected)
            escapes.update(x.trapped)
            for j in x.jumpers:   # pads of this net nearest each jumper end
                for end in (j.a, j.b):
                    near = min(nets[n], key=lambda p: (p.x - end[0]) ** 2 + (p.y - end[1]) ** 2)
                    traps.add(near.label)
    (bad, nj, ln), r, results = best
    if bad and cfg.route.ripup_rounds:
        results = ripup(r, results, order, span, cfg)
        bad, nj, ln = _score(results)

    copper = final_copper(r, pads, cfg)
    jumpers = [j for x in results.values() for j in x.jumpers]
    lay = Layout(board=board, mode="reroute", outline=outline, copper=copper,
                 holes=holes + r.holes_added, jumpers=jumpers,
                 pad_net={p.label: p.net for p in pads}, pad_xy={p.label: (p.x, p.y) for p in pads},
                 warnings=list(board.warnings) + warns, notes=notes)
    for n, x in results.items():
        if x.unconnected:
            lay.warnings.append(f"net {n}: could not reach {', '.join(x.unconnected)}")
    lay.stats = {"trace_length_mm": round(ln, 1), "jumpers": nj, "unrouted_pads": bad,
                 "passes": cfg.route.passes, "nets_routed": len(order)}
    lay.traces = {n: x.traces for n, x in results.items()}
    return lay, {}


def _score(results) -> tuple:
    return (sum(len(x.unconnected) for x in results.values()),
            sum(len(x.jumpers) for x in results.values()),
            round(sum(x.length for x in results.values()), 1))


def ripup(r: Router, results: dict, order: list[str], span, cfg: Config) -> dict:
    """Free stuck pads: rip up the nets walling them in, route the stuck net first, re-route the rest.

    An attempt is kept only if it lowers (unconnected pads, jumpers, length); otherwise it is undone.
    """
    rc = cfg.route
    tried: set = set()
    for _ in range(rc.ripup_rounds):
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
    """Pads + routed copper per net; routed copper is trimmed back to min_gap from other nets.

    The search keeps that gap already; the trim only touches the last fraction of a millimetre
    where a trace meets an off-grid pad, and guarantees the hard rule whatever happened before.
    """
    pad_cu: dict[str, list] = {}
    for p in pads:
        pad_cu.setdefault(p.net, []).append(p.copper)
    nets = sorted(set(pad_cu) | set(r.routed_by_net))
    full = {n: unary_union(pad_cu.get(n, []) + r.routed_by_net.get(n, [])) for n in nets}
    geoms = [full[n] for n in nets]
    tree = STRtree(geoms)
    gap = cfg.printer.min_gap
    out = {}
    for i, n in enumerate(nets):
        routed = r.routed_by_net.get(n)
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
