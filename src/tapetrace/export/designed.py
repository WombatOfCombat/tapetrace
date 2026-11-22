"""The board as designed (KiCad view, y down) as SVG: tracks per layer, zones, pads, drills, courtyards,
references and the ratsnest of unrouted boards. Used by tools/gallery.py and the local app.

Every element carries a class (board, zones, tracks, vias, pads, holes, court, refs, rats) so a page
can restyle it; the fill colours here are the gallery's defaults.
"""
from __future__ import annotations

import html
import math

from shapely.ops import unary_union

from ..geom import as_polys, slot
from ..ingest.kicad import pad_polygon

IN_LAYER_COLORS = {"F.Cu": "#d1453b", "B.Cu": "#3f7fd1"}


def d(g, nd: int = 2) -> str:
    """SVG path data for any (multi)polygon, rings closed, KiCad frame (y down = SVG y down)."""
    out = []
    for p in as_polys(g):
        p = p.simplify(0.01, preserve_topology=True)
        for ring in [p.exterior, *p.interiors]:
            cs = list(ring.coords)[:-1]
            if len(cs) >= 3:
                out.append("M" + " ".join(f"{x:.{nd}f},{y:.{nd}f}" for x, y in cs) + "Z")
    return "".join(out)


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def mst(points: list[tuple[float, float]]) -> list[tuple[int, int]]:
    n = len(points)
    if n < 2:
        return []
    inside, best, edges = [False] * n, [(math.inf, -1)] * n, []
    best[0] = (0.0, -1)
    for _ in range(n):
        i = min((k for k in range(n) if not inside[k]), key=lambda k: best[k][0])
        inside[i] = True
        if best[i][1] >= 0:
            edges.append((best[i][1], i))
        for k in range(n):
            if not inside[k]:
                dd = math.dist(points[i], points[k])
                if dd < best[k][0]:
                    best[k] = (dd, i)
    return edges


def ref_text(c, color: str) -> str:
    court = c.courtyard
    if court is None or court.is_empty or c.virtual:
        return ""
    x0, y0, x1, y1 = court.bounds
    fs = max(0.8, min(2.4, 0.3 * min(x1 - x0, y1 - y0) + 0.4))
    pt = court.representative_point() if not court.centroid.within(court) else court.centroid
    return (f'<text class="ref" x="{pt.x:.2f}" y="{pt.y:.2f}" font-size="{fs:.2f}" fill="{color}" text-anchor="middle" '
            f'dominant-baseline="central">{esc(c.ref)}</text>')


def render_input(b) -> tuple[str, dict, object]:
    """Board as designed: tracks per layer, zones, pads, drills, courtyards, refs, ratsnest."""
    pads = [(c, p) for c, p in b.pads()]
    pad_geo = [pad_polygon(p) for _, p in pads if p.local_poly is not None and p.kind != "npth"]
    outline = b.outline
    if outline is None:
        outline = unary_union(pad_geo + [c.courtyard for c in b.components if c.courtyard is not None]).envelope.buffer(2)
    L = [f'<path class="board" d="{d(outline)}" fill="#0e3b2e" stroke="#c9c25a" stroke-width="0.25" fill-rule="evenodd"/>']
    layers: dict[str, list] = {}
    for z in b.zones:
        layers.setdefault(z.layer, []).append(z.poly)
    zl = []
    for lay_name, gs in sorted(layers.items()):
        col = IN_LAYER_COLORS.get(lay_name, "#8a8a8a")
        zl.append(f'<path class="zone" data-cu="{lay_name}" d="{d(unary_union(gs))}" fill="{col}" fill-opacity="0.35" fill-rule="evenodd"/>')
    L.append(f'<g class="l-zones">{"".join(zl)}</g>')
    tl = []
    by: dict[tuple[str, float], list[str]] = {}
    for t in b.tracks:
        if len(t.points) < 2:
            continue
        by.setdefault((t.layer, round(t.width, 3)), []).append(
            "M" + " L".join(f"{x:.2f},{y:.2f}" for x, y in t.points))
    for (lay_name, w), segs in sorted(by.items(), key=lambda kv: (kv[0][0] != "B.Cu", kv[0])):
        col = IN_LAYER_COLORS.get(lay_name, "#8a8a8a")
        tl.append(f'<path class="track" data-cu="{lay_name}" d="{"".join(segs)}" fill="none" stroke="{col}" stroke-opacity="0.85" '
                  f'stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"/>')
    for v in b.vias:
        tl.append(f'<circle class="via" cx="{v.x:.2f}" cy="{v.y:.2f}" r="{v.size / 2:.2f}" fill="#bbbbbb"/>'
                  f'<circle class="hole" cx="{v.x:.2f}" cy="{v.y:.2f}" r="{v.drill / 2:.2f}" fill="#0e3b2e"/>')
    L.append(f'<g class="l-tracks">{"".join(tl)}</g>')
    L.append(f'<path class="pads" d="{d(unary_union(pad_geo))}" fill="#d4a72c" fill-rule="evenodd"/>' if pad_geo else "")
    holes = []
    for _, p in pads:
        if p.has_hole:
            hx, hy = p.hole_center
            holes.append(slot(hx, hy, p.drill[0], p.drill[1], p.angle, 16))
    if holes:
        L.append(f'<path class="hole" d="{d(unary_union(holes))}" fill="#14171c"/>')
    cl = [f'<path class="court" d="{d(c.courtyard.boundary.buffer(0.06))}" fill="#e05fd0" fill-opacity="0.7"/>'
          for c in b.components if c.courtyard is not None and not c.courtyard.is_empty]
    L.append(f'<g class="l-court">{"".join(cl)}{"".join(ref_text(c, "#f0f0f0") for c in b.components)}</g>')
    nets: dict[str, list] = {}
    for c, p in pads:
        if p.net and p.kind != "npth":
            nets.setdefault(p.net, []).append((p.x, p.y))
    rl = []
    for pts in nets.values():
        for i, j in mst(pts):
            (ax, ay), (bx, by_) = pts[i], pts[j]
            rl.append(f"M{ax:.2f},{ay:.2f} L{bx:.2f},{by_:.2f}")
    L.append(f'<g class="l-rats" display="{"none" if b.tracks else "inline"}"><path d="{"".join(rl)}" '
             f'class="rats" fill="none" stroke="#9fd3ff" stroke-width="0.18" stroke-dasharray="0.6 0.4"/></g>')
    track_layers = sorted({t.layer for t in b.tracks})
    stats = {
        "parts": sum(1 for c in b.components if not c.virtual),
        "pads": sum(1 for _, p in pads if p.kind != "npth"),
        "nets": sum(1 for v in nets.values() if len(v) > 1),
        "tracks": len(b.tracks),
        "layers": ", ".join(track_layers) if track_layers else "none (unrouted)",
        "size": "{:.1f} × {:.1f} mm".format(outline.bounds[2] - outline.bounds[0], outline.bounds[3] - outline.bounds[1]),
    }
    return "".join(L), stats, outline




def designed_svg(b, margin: float = 2.0) -> tuple[str, dict]:
    """A complete SVG document of the board as designed, plus its stats."""
    body, stats, outline = render_input(b)
    x0, y0, x1, y1 = outline.bounds
    vb = f"{x0 - margin:.3f} {y0 - margin:.3f} {x1 - x0 + 2 * margin:.3f} {y1 - y0 + 2 * margin:.3f}"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}" preserveAspectRatio="xMidYMid meet">'
            f'{body}</svg>'), stats
