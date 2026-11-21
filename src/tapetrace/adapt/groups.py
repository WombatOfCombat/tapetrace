"""Rigid groups: parts whose pad geometry must survive placement changes unchanged.

Every footprint is rigid on its own. Connectors that clearly belong together (an Arduino shield's
four headers, the two sockets a module plugs into) are locked into one group: they must point
the same way, sit close, and have pad offsets on a common 10 mil lattice. A 2.54 mm lattice is
not enough: the Uno's D7/D8 gap is 160 mil.
"""
from __future__ import annotations

import math
import re

from ..config import Config
from ..model import Board, Component

CONNECTOR_REF = re.compile(r"^(J|P|CN|X|CON|SV)\d", re.I)
CONNECTOR_LIB = re.compile(r"connector|pinheader|pinsocket|pin_header|pin_socket|arduino|module|header", re.I)


def is_connector(c: Component) -> bool:
    if not c.tht_pads or "mountinghole" in c.footprint.lower():
        return False
    return bool(CONNECTOR_REF.match(c.ref) or CONNECTOR_LIB.search(c.footprint))


def _on_lattice(v: float, step: float, tol: float = 0.02) -> bool:
    k = v / step
    return abs(k - round(k)) * step < tol


def _belong(a: Component, b: Component, cfg: Config) -> bool:
    pc = cfg.placement
    if (a.angle - b.angle) % 180 > 1e-3 and (b.angle - a.angle) % 180 > 1e-3:
        return False
    pa, pb = a.tht_pads or a.pads, b.tht_pads or b.pads
    if not pa or not pb:
        return False
    d = min(math.dist((p.x, p.y), (q.x, q.y)) for p in pa for q in pb)
    if d > pc.group_max_distance:
        return False
    p, q = pa[0], pb[0]
    return _on_lattice(q.x - p.x, pc.group_lattice) and _on_lattice(q.y - p.y, pc.group_lattice)


def detect_groups(board: Board, cfg: Config) -> list[list[str]]:
    comps = [c for c in board.components if not c.virtual]
    refs = [c.ref for c in comps]
    parent = {r: r for r in refs}

    def find(r):
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        return r

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    pc = cfg.placement
    if pc.auto_group_connectors:
        conns = [c for c in comps if is_connector(c) and c.ref not in pc.no_group]
        for i, a in enumerate(conns):
            for b in conns[i + 1:]:
                if _belong(a, b, cfg):
                    union(a.ref, b.ref)
    for grp in pc.rigid_groups:
        grp = [r for r in grp if r in parent]
        for r in grp[1:]:
            union(grp[0], r)
    out: dict[str, list[str]] = {}
    for r in refs:
        out.setdefault(find(r), []).append(r)
    return sorted((sorted(v) for v in out.values()), key=lambda g: (-len(g), g))


def spread_tight(board: Board, cfg: Config) -> list[str]:
    """Spread small leaded parts (2-4 pins, not connectors) whose pins sit closer than tape allows.

    Pins move away from their centre (in a line or a triangle, e.g. TO-92) until the closest pair
    is `spread_pitch` apart; the legs get bent to fit. Returns report notes.
    """
    import itertools
    notes = []
    target = cfg.placement.spread_pitch
    for c in board.components:
        pads = c.tht_pads
        if not (2 <= len(pads) <= 4) or len(pads) != len(c.pads) or is_connector(c):
            continue
        dmin = min(math.dist((a.lx, a.ly), (b.lx, b.ly)) for a, b in itertools.combinations(pads, 2))
        if dmin < 1e-6 or dmin >= target - 1e-6:
            continue
        k = target / dmin
        cx = sum(p.lx for p in pads) / len(pads)
        cy = sum(p.ly for p in pads) / len(pads)
        for p in pads:
            p.lx, p.ly = cx + (p.lx - cx) * k, cy + (p.ly - cy) * k
        c.place()
        from shapely.geometry import MultiPoint
        hull = MultiPoint([(p.lx, p.ly) for p in c.pads]).buffer(1.6)
        c.courtyard_local = hull if c.courtyard_local is None else c.courtyard_local.union(hull)
        notes.append(f"{c.ref}: pins spread from {dmin:.2f} to {target:g} mm apart (bend the legs to fit)")
    return notes
