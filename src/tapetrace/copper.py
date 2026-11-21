"""Copper extraction for as-is mode, and holes shared by both modes."""
from __future__ import annotations

import collections

from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from .config import Config
from .geom import slot
from .ingest.kicad import pad_polygon
from .layout import Hole
from .model import Board


def pad_label(ref: str, num: str) -> str:
    return f"{ref}.{num}"


def net_key(net: str | None, ref: str, num: str) -> str:
    """Pads without a net still get their own copper island."""
    return net if net else f"~{ref}.{num}"


def track_layers(board: Board) -> collections.Counter:
    cnt = collections.Counter(t.layer for t in board.tracks if t.layer.endswith(".Cu"))
    for z in board.zones:
        if z.layer.endswith(".Cu"):
            cnt[z.layer] += 0
    return cnt


def pick_layer(board: Board, cfg: Config) -> tuple[str, list[str]]:
    """The single copper layer used in as-is mode, plus problems found."""
    problems = []
    cnt = track_layers(board)
    if cfg.route.layer != "auto":
        layer = cfg.route.layer
    elif not cnt:
        layer = "B.Cu"
    else:
        layer = cnt.most_common(1)[0][0]
    others = {lay: n for lay, n in cnt.items() if lay != layer and n > 0}
    for lay, n in others.items():
        problems.append(f"{n} track(s) on {lay} are ignored: the tape board has one copper side ({layer})")
    zones_other = [z for z in board.zones if z.layer != layer and z.layer.endswith(".Cu")]
    if zones_other:
        problems.append(f"{len(zones_other)} filled zone(s) on other layers ignored")
    return layer, problems


def holes_for(board: Board, cfg: Config) -> list[Hole]:
    sides = cfg.printer.hole_sides
    out = []
    for c, p in board.pads():
        if not p.has_hole:
            continue
        w, h = p.drill
        if p.kind == "npth":
            w2, h2 = w + cfg.printer.hole_compensation, h + cfg.printer.hole_compensation
        else:
            w2, h2 = cfg.hole_d(w), cfg.hole_d(h)
        hx, hy = p.hole_center
        out.append(Hole(hx, hy, slot(hx, hy, w2, h2, p.angle, sides), pad_label(c.ref, p.key),
                        plated=p.kind == "tht"))
    return out


def asis_copper(board: Board, cfg: Config, layer: str) -> dict:
    """Net -> copper exactly as designed on one layer (tracks, pads, zones, vias)."""
    parts: dict[str, list] = collections.defaultdict(list)
    for c, p in board.pads():
        if p.kind == "npth":
            continue
        if p.kind == "smd" and not p.on_layer(layer):
            continue
        parts[net_key(p.net, c.ref, p.key)].append(pad_polygon(p))
    for t in board.tracks:
        if t.layer != layer:
            continue
        g = LineString(t.points).buffer(t.width / 2, quad_segs=8) if len(t.points) > 1 \
            else Point(t.points[0]).buffer(t.width / 2)
        parts[t.net or "~track"].append(g)
    for z in board.zones:
        if z.layer == layer:
            parts[z.net or "~zone"].append(z.poly)
    for v in board.vias:
        parts[v.net or "~via"].append(Point(v.x, v.y).buffer(v.size / 2, quad_segs=8))
    return {k: unary_union(v) for k, v in parts.items()}
