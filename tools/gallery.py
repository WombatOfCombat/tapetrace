"""Side-by-side gallery: each example board as designed (KiCad view) next to what tapetrace makes of it.

    uv run python tools/gallery.py [-o out/gallery]

Writes one offline page (index.html) plus each board's normal tapetrace output in a sub-folder;
the 3D tab loads <name>/preview/viewer.html from there.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import sys
import time
from pathlib import Path

from shapely.ops import unary_union

from tapetrace import pipeline
from tapetrace.config import load_config
from tapetrace.export.report import bodge_wires
from tapetrace.geom import as_polys, slot
from tapetrace.ingest.kicad import load_kicad, pad_polygon

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

EXAMPLES = [
    ("tests/data/downloads/10.0.0/ecc83-pp.kicad_pcb", "ecc83-pp", "KiCad demo · tube preamp",
     "A real single-sided board from KiCad's demos, drawn with ordinary PCB track widths. "
     "Too thin for tape, so tapetrace re-routes it."),
    ("fixture:nano_carrier", "nano_carrier", "Arduino Nano carrier",
     "A Nano (2×15, rows 15.24 mm apart), a DIP-8, resistors, an LED and a trimmer. "
     "Parts are placed but nothing is routed: the usual starting point after a breadboard."),
    ("fixture:uno_shield", "uno_shield", "Arduino Uno shield",
     "The four Uno headers, including the 160 mil D7/D8 gap, with parts in between. "
     "The headers frame the board, so they must not move at all."),
    ("fixture:interleaved_board", "interleaved", "Forced crossing",
     "A 1×4 header wired A, B, A, B against the board edge. The two nets have to cross. Header pins sit "
     "under the plastic, so they can't be soldered on the top plate: the crossing goes through bridges."),
    ("fixture:fanout_board", "fanout", "Header fan-out",
     "A 2×5 header fanned out to parts spread around it."),
    ("tests/data/downloads/10.0.0/pic_programmer.kicad_pcb", "pic_programmer", "KiCad demo · PIC programmer",
     "A dense double-sided board: the stress test. Its tracks are too thin and too close for tape, "
     "so it is re-routed on the two plates, following the original paths where they fit."),
    ("fixture:tracked_board", "tracked", "Routed two-layer board",
     "Tracks already drawn at tape width on both layers, with one via, but net C is drawn across net B. "
     "Everything else is kept exactly as designed; only the clash is re-routed."),
]

IN_LAYER_COLORS = {"F.Cu": "#d1453b", "B.Cu": "#3f7fd1"}


# ---------------------------------------------------------------------------------------------------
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
    return (f'<text x="{pt.x:.2f}" y="{pt.y:.2f}" font-size="{fs:.2f}" fill="{color}" text-anchor="middle" '
            f'dominant-baseline="central">{esc(c.ref)}</text>')


# ---------------------------------------------------------------------------------------------------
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
        zl.append(f'<path d="{d(unary_union(gs))}" fill="{col}" fill-opacity="0.35" fill-rule="evenodd"/>')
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
        tl.append(f'<path d="{"".join(segs)}" fill="none" stroke="{col}" stroke-opacity="0.85" '
                  f'stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"/>')
    for v in b.vias:
        tl.append(f'<circle cx="{v.x:.2f}" cy="{v.y:.2f}" r="{v.size / 2:.2f}" fill="#bbbbbb"/>'
                  f'<circle cx="{v.x:.2f}" cy="{v.y:.2f}" r="{v.drill / 2:.2f}" fill="#0e3b2e"/>')
    L.append(f'<g class="l-tracks">{"".join(tl)}</g>')
    L.append(f'<path d="{d(unary_union(pad_geo))}" fill="#d4a72c" fill-rule="evenodd"/>' if pad_geo else "")
    holes = []
    for _, p in pads:
        if p.has_hole:
            hx, hy = p.hole_center
            holes.append(slot(hx, hy, p.drill[0], p.drill[1], p.angle, 16))
    if holes:
        L.append(f'<path d="{d(unary_union(holes))}" fill="#14171c"/>')
    cl = [f'<path d="{d(c.courtyard.boundary.buffer(0.06))}" fill="#e05fd0" fill-opacity="0.7"/>'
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
    L.append(f'<g class="l-rats" style="display:{"none" if b.tracks else "inline"}"><path d="{"".join(rl)}" '
             f'fill="none" stroke="#9fd3ff" stroke-width="0.18" stroke-dasharray="0.6 0.4"/></g>')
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


def render_output(lay, wires: list[dict], uid: str) -> tuple[str, str, object]:
    """Returns (defs, component-side view, outline). The ridge view mirrors the same defs.

    Two plates: the component-side view is the top plate (its copper solid, the bottom plate's
    copper showing through); the ridge view is the bottom plate as printed.
    """
    cu = unary_union(list(lay.copper.values())) if lay.copper else None
    top = unary_union(list(lay.copper_top.values())) if lay.copper_top else None
    holes = unary_union([h.poly for h in lay.holes]) if lay.holes else None
    defs = (f'<path id="pl{uid}" d="{d(lay.outline)}" fill-rule="evenodd"/>'
            f'<path id="cu{uid}" d="{d(cu)}" fill-rule="evenodd"/>'
            f'<path id="ct{uid}" d="{d(top)}" fill-rule="evenodd"/>'
            f'<path id="ho{uid}" d="{d(holes)}"/>')
    C = [f'<use href="#pl{uid}" fill="#d8d2c4" stroke="#8a8170" stroke-width="0.25"/>',
         f'<g class="l-xray"><use href="#cu{uid}" fill="{"#3f7fd1" if lay.sides == 2 else "#c87533"}" '
         f'fill-opacity="{0.35 if lay.sides == 2 else 0.5}"/></g>']
    if lay.sides == 2:
        C.append(f'<use href="#ct{uid}" fill="#c87533"/>')
    cl = [f'<path d="{d(c.courtyard.boundary.buffer(0.2))}" fill="#6b6457"/>'
          for c in lay.board.components if c.courtyard is not None and not c.courtyard.is_empty and not c.virtual]
    C.append(f'<g class="l-guide">{"".join(cl)}{"".join(ref_text(c, "#4a443b") for c in lay.board.components)}</g>')
    C.append(f'<use href="#ho{uid}" fill="#14171c"/>')
    jl = []
    for k, j in enumerate(lay.jumpers, 1):
        (ax, ay), (bx, by) = j.a, j.b
        mx, my = (ax + bx) / 2, (ay + by) / 2
        nx, ny = -(by - ay), bx - ax
        ln = math.hypot(nx, ny) or 1
        bow = 0.18 * math.dist(j.a, j.b)
        qx, qy = mx + nx / ln * bow, my + ny / ln * bow
        jl.append(f'<path d="M{ax:.2f},{ay:.2f} Q{qx:.2f},{qy:.2f} {bx:.2f},{by:.2f}" fill="none" '
                  f'stroke="#e8b10f" stroke-width="0.45" stroke-linecap="round"><title>jumper {k}: {esc(j.net)} '
                  f'({j.length:.2f} mm)</title></path>'
                  f'<circle cx="{ax:.2f}" cy="{ay:.2f}" r="0.5" fill="#e8b10f"/>'
                  f'<circle cx="{bx:.2f}" cy="{by:.2f}" r="0.5" fill="#e8b10f"/>')
    for k, b in enumerate(lay.bridges, 1):
        jl.append(f'<circle cx="{b.x:.2f}" cy="{b.y:.2f}" r="1.3" fill="none" stroke="#5ad1c4" stroke-width="0.45">'
                  f'<title>bridge B{k}: {esc(b.net)}</title></circle>')
    for lab in lay.top_joints:
        x, y = lay.pad_xy[lab]
        jl.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="0.45" fill="#fff4c2"><title>component-side joint {esc(lab)}'
                  f'</title></circle>')
    C.append(f'<g class="l-jump">{"".join(jl)}</g>')
    wl = []
    for w in wires:
        (ax, ay), (bx, by) = lay.pad_xy[w["from"]], lay.pad_xy[w["to"]]
        wl.append(f'<path d="M{ax:.2f},{ay:.2f} L{bx:.2f},{by:.2f}" stroke="#e0453a" stroke-width="0.5" '
                  f'stroke-dasharray="1 0.6" fill="none"><title>hand wire: {esc(w["net"])} {esc(w["from"])} → '
                  f'{esc(w["to"])}</title></path>')
    C.append(f'<g class="l-wire">{"".join(wl)}</g>')
    return defs, "".join(C), lay.outline


# ---------------------------------------------------------------------------------------------------
def source_path(spec: str, work: Path) -> Path:
    if spec.startswith("fixture:"):
        from fixtures import boards
        name = spec.split(":", 1)[1]
        p = work / "src" / f"{name}.kicad_pcb"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(getattr(boards, name)())
        return p
    return ROOT / spec


def build(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    cfg_base = load_config(None, [])
    sections, nav, stat_row = [], [], []
    for i, (spec, name, title, blurb) in enumerate(EXAMPLES):
        src = source_path(spec, out)
        if not src.exists():
            print(f"skip {name}: {src} missing (tests/fetch_test_data.sh)")
            continue
        cfg = cfg_base.model_copy(deep=True)
        print(f"{name} ...", flush=True)
        original = load_kicad(src, cfg.copper.arc_tolerance)
        work = load_kicad(src, cfg.copper.arc_tolerance)
        t = time.time()
        lay, extra = pipeline.layout_for(work, cfg)
        res = pipeline.export(lay, cfg, str(out / name), extra)
        dt = time.time() - t
        drc = res["drc"]
        wires = bodge_wires(lay, drc)
        in_svg, in_stats, in_outline = render_input(original)
        defs, comp, out_outline = render_output(lay, wires, str(i))
        x0 = min(in_outline.bounds[0], out_outline.bounds[0]) - 3
        y0 = min(in_outline.bounds[1], out_outline.bounds[1]) - 3
        x1 = max(in_outline.bounds[2], out_outline.bounds[2]) + 3
        y1 = max(in_outline.bounds[3], out_outline.bounds[3]) + 3
        vb = f"{x0:.2f} {y0:.2f} {x1 - x0:.2f} {y1 - y0:.2f}"
        ocx = (out_outline.bounds[0] + out_outline.bounds[2]) / 2
        ridge = (f'<g transform="matrix(-1 0 0 1 {2 * ocx:.3f} 0)"><use href="#pl{i}" fill="#e3ddd0" '
                 f'stroke="#8a8170" stroke-width="0.25"/><use href="#cu{i}" fill="#c87533"/>'
                 f'<use href="#ho{i}" fill="#14171c"/></g>')
        ow, oh = res["board_size"]
        notes = [n for n in lay.notes if not n.startswith("spacings tried")][:4]
        ok = drc["ok"]
        pl = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"
        if lay.sides == 2:
            links = (f"{pl(len(lay.bridges), 'bridge')} · {pl(len(lay.top_joints), 'component-side joint')} · "
                     + (f"{pl(len(lay.jumpers), 'jumper')} · " if lay.jumpers else "")
                     + (f"{len(lay.kept_nets)} nets kept as designed · " if lay.kept_nets else ""))
            files = (f' · <a href="{name}/plate_top.stl">plate_top.stl</a> · <a href="{name}/plate_bottom.stl">'
                     f'plate_bottom.stl</a> · cut templates <a href="{name}/copper_cut_template_top.svg">top</a> '
                     f'<a href="{name}/copper_cut_template_bottom.svg">bottom</a>')
        else:
            links = f"{pl(len(lay.jumpers), 'jumper')} · "
            files = (f' · <a href="{name}/board.stl">board.stl</a> · <a href="{name}/copper_cut_template.svg">'
                     f'cut template</a>')
        out_stats = (
            f'<div><b>{esc(lay.mode)}</b> · {ow:.1f} × {oh:.1f} mm · '
            f'<span class="{"ok" if ok else "fail"}">rules {"OK" if ok else "NOT OK"}</span> · {dt:.0f} s</div>'
            f'<div>{links}{pl(len(wires), "hand wire")} · {len(lay.holes)} holes · '
            f'{drc["soft_gaps"]} gaps under the preferred 0.8 mm (all ≥ 0.6 mm)</div>'
            + "".join(f'<div class="note">{esc(n)}</div>' for n in notes)
            + f'<div class="links"><a href="{name}/report.md">report.md</a>{files}</div>')
        stat_row.append((title, lay, wires, ok, dt, ow, oh))
        has_tracks = in_stats["tracks"] > 0
        in_checks = (('<label><input type="checkbox" data-l="l-tracks" checked> tracks</label>'
                      '<label><input type="checkbox" data-l="l-zones" checked> zones</label>' if has_tracks else "")
                     + f'<label><input type="checkbox" data-l="l-rats"{"" if has_tracks else " checked"}> connections</label>'
                     '<label><input type="checkbox" data-l="l-court" checked> outlines</label>')
        sections.append(f'''
<section id="{esc(name)}">
  <h2>{esc(title)} <span class="file">{esc(src.name)}</span></h2>
  <p class="blurb">{esc(blurb)}</p>
  <div class="pair">
    <div class="pane">
      <div class="bar"><span class="tag">designed</span>{in_checks}</div>
      <div class="stage"><svg class="zoom" viewBox="{vb}" data-vb="{vb}" preserveAspectRatio="xMidYMid meet">{in_svg}</svg></div>
      <div class="stats"><div>{in_stats["parts"]} parts · {in_stats["pads"]} pads · {in_stats["nets"]} nets · {in_stats["size"]}</div>
        <div>{in_stats["tracks"]} tracks · copper: {esc(in_stats["layers"])}</div></div>
    </div>
    <div class="pane">
      <div class="bar"><span class="tag out">tapetrace</span>
        <button data-v="comp" class="on">{"top plate" if lay.sides == 2 else "component side"}</button><button data-v="ridge">{"bottom plate, as printed" if lay.sides == 2 else "ridge side, as printed"}</button><button data-v="3d">3D</button>
        <span class="opts" data-for="comp"><label><input type="checkbox" data-l="l-xray" checked> {"bottom copper behind" if lay.sides == 2 else "ridges behind"}</label>
        <label><input type="checkbox" data-l="l-jump" checked> {"bridges" if lay.sides == 2 else "jumpers"}</label></span></div>
      <div class="stage"><svg class="zoom" viewBox="{vb}" data-vb="{vb}" preserveAspectRatio="xMidYMid meet"><defs>{defs}</defs>
        <g class="v-comp">{comp}</g><g class="v-ridge" style="display:none">{ridge}</g></svg>
        <iframe class="v-3d" data-src="{name}/preview/viewer.html#iso,embed" hidden></iframe></div>
      <div class="stats">{out_stats}</div>
    </div>
  </div>
</section>''')
        nav.append(f'<a href="#{esc(name)}">{esc(title)}</a>')
        print(f"   {lay.mode}, {len(lay.bridges)} bridges, {len(lay.top_joints)} top joints, {len(lay.jumpers)} jumpers, "
              f"{len(lay.kept_nets)} nets kept, {len(wires)} hand wires, rules {'OK' if ok else 'NOT OK'}, {dt:.0f} s")
    print("\n| board | output | bridges | top joints | jumpers | nets kept | hand wires | rules | time |")
    print("|---|---|---|---|---|---|---|---|---|")
    for title, lay, wires, ok, dt, ow, oh in stat_row:
        print(f"| {title} | {ow:.1f} × {oh:.1f} mm | {len(lay.bridges)} | {len(lay.top_joints)} | {len(lay.jumpers)} | "
              f"{len(lay.kept_nets)} | {len(wires)} | {'OK' if ok else 'NOT OK'} | {dt:.0f} s |")
    page = PAGE.replace("%NAV%", "".join(nav)).replace("%SECTIONS%", "".join(sections)).replace(
        "%SETTINGS%", esc(json.dumps({"trace": cfg_base.copper.trace_width, "gap": cfg_base.printer.min_gap})))
    index = out / "index.html"
    index.write_text(page)
    return index


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>tapetrace — designed vs printable</title>
<style>
  :root { --bg:#14171c; --panel:#1c2027; --line:#2c323c; --text:#d8dde6; --dim:#8a93a3; --accent:#d9945a; }
  * { box-sizing:border-box; }
  html, body { margin:0; background:var(--bg); color:var(--text);
    font:13px/1.45 "JetBrains Mono", "Fira Code", ui-monospace, monospace; }
  header { position:sticky; top:0; z-index:5; background:rgba(20,23,28,.94); backdrop-filter:blur(4px);
    border-bottom:1px solid var(--line); padding:12px 24px; display:flex; gap:24px; align-items:center; flex-wrap:wrap; }
  header h1 { font-size:15px; margin:0; }
  nav { display:flex; gap:6px; flex-wrap:wrap; }
  nav a { color:var(--text); text-decoration:none; border:1px solid var(--line); border-radius:4px; padding:3px 9px; }
  nav a:hover { border-color:var(--accent); }
  .hint { color:var(--dim); font-size:11px; margin-left:auto; }
  main { padding:8px 24px 60px; }
  section { margin:26px 0 40px; scroll-margin-top:64px; }
  h2 { font-size:15px; margin:0 0 4px; }
  h2 .file { color:var(--dim); font-weight:normal; font-size:12px; margin-left:8px; }
  .blurb { color:var(--dim); margin:0 0 10px; max-width:1100px; }
  .pair { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
  @media (max-width:1100px) { .pair { grid-template-columns:1fr; } }
  .pane { background:var(--panel); border:1px solid var(--line); border-radius:6px; overflow:hidden; display:flex; flex-direction:column; }
  .bar { display:flex; align-items:center; gap:10px; padding:7px 10px; border-bottom:1px solid var(--line); flex-wrap:wrap; min-height:40px; }
  .tag { background:#2a3a33; color:#9fe0bf; border-radius:3px; padding:1px 7px; font-size:11px; text-transform:uppercase; letter-spacing:.08em; }
  .tag.out { background:#3a2e24; color:#f0b27a; }
  .bar label { color:var(--dim); display:flex; gap:4px; align-items:center; cursor:pointer; }
  .opts { display:flex; gap:10px; }
  button { background:#262b34; color:var(--text); border:1px solid var(--line); border-radius:4px; padding:3px 9px; font:inherit; cursor:pointer; }
  button:hover { border-color:var(--accent); } button.on { border-color:var(--accent); color:#f0b27a; }
  .stage { position:relative; height:460px; background:#101317; }
  .stage svg { width:100%; height:100%; display:block; cursor:grab; }
  .stage svg text { font-family:ui-monospace, monospace; pointer-events:none; }
  .stage iframe { position:absolute; inset:0; width:100%; height:100%; border:0; }
  .stats { padding:8px 10px; border-top:1px solid var(--line); color:var(--text); min-height:62px; }
  .stats .note { color:var(--dim); font-size:11.5px; }
  .stats .links { margin-top:4px; font-size:11.5px; } .stats a { color:#8fb3d9; }
  .ok { color:#8fd19e; } .fail { color:#e08a8a; }
  .legend { display:flex; gap:14px; flex-wrap:wrap; color:var(--dim); font-size:11.5px; margin:6px 0 0; }
  .sw { display:inline-block; width:10px; height:10px; border-radius:2px; vertical-align:-1px; margin-right:5px; }
</style>
</head>
<body>
<header>
  <h1>tapetrace · designed vs printable</h1>
  <nav>%NAV%</nav>
  <span class="hint">wheel = zoom both sides · drag = pan · double-click = reset</span>
</header>
<main>
  <div class="legend">
    <span><span class="sw" style="background:#d1453b"></span>front copper</span>
    <span><span class="sw" style="background:#3f7fd1"></span>back copper</span>
    <span><span class="sw" style="background:#d4a72c"></span>pads</span>
    <span><span class="sw" style="background:#9fd3ff"></span>connections still to route</span>
    <span>→</span>
    <span><span class="sw" style="background:#d8d2c4"></span>printed plastic</span>
    <span><span class="sw" style="background:#c87533"></span>ridge = copper tape (top plate)</span>
    <span><span class="sw" style="background:#3f7fd1;opacity:.6"></span>bottom plate copper, seen through</span>
    <span><span class="sw" style="background:#5ad1c4"></span>bridge (wire through both plates)</span>
    <span><span class="sw" style="background:#fff4c2"></span>pin soldered on the top plate too</span>
    <span><span class="sw" style="background:#e0453a"></span>wire to add by hand</span>
  </div>
  <p class="blurb" style="margin-top:8px">Both sides use KiCad's top view and the same coordinates, so parts line up.
    The output is two plates glued back to back. "Top plate" is the component side: its tape ridges, the engraved part
    outlines, and the bottom plate's copper showing through. "Bottom plate, as printed" is the solder side the way it
    comes off the bed (mirrored). Default settings throughout (%SETTINGS%).</p>
  %SECTIONS%
</main>
<script>
"use strict";
for (const sec of document.querySelectorAll('section')) {
  const svgs = [...sec.querySelectorAll('svg.zoom')];
  const home = svgs[0].dataset.vb.split(' ').map(Number);
  let vb = home.slice();
  const apply = () => svgs.forEach(s => s.setAttribute('viewBox', vb.map(v => v.toFixed(3)).join(' ')));
  const toSvg = (s, e) => { const p = s.createSVGPoint(); p.x = e.clientX; p.y = e.clientY;
    return p.matrixTransform(s.getScreenCTM().inverse()); };
  for (const s of svgs) {
    s.addEventListener('wheel', e => {
      e.preventDefault();
      const p = toSvg(s, e), k = Math.exp(e.deltaY * 0.0015);
      vb = [p.x - (p.x - vb[0]) * k, p.y - (p.y - vb[1]) * k, vb[2] * k, vb[3] * k];
      apply();
    }, { passive: false });
    let drag = null;
    s.addEventListener('mousedown', e => { drag = { x: e.clientX, y: e.clientY, k: 1 / s.getScreenCTM().a }; s.style.cursor = 'grabbing'; });
    addEventListener('mouseup', () => { drag = null; s.style.cursor = 'grab'; });
    addEventListener('mousemove', e => {
      if (!drag) return;
      vb[0] -= (e.clientX - drag.x) * drag.k; vb[1] -= (e.clientY - drag.y) * drag.k;
      drag.x = e.clientX; drag.y = e.clientY; apply();
    });
    s.addEventListener('dblclick', () => { vb = home.slice(); apply(); });
  }
  for (const box of sec.querySelectorAll('input[data-l]')) {
    box.addEventListener('change', () => {
      const svg = box.closest('.pane').querySelector('svg');
      svg.querySelectorAll('.' + box.dataset.l).forEach(g => g.style.display = box.checked ? 'inline' : 'none');
    });
  }
  const outPane = sec.querySelectorAll('.pane')[1];
  for (const b of outPane.querySelectorAll('button[data-v]')) {
    b.addEventListener('click', () => {
      outPane.querySelectorAll('button[data-v]').forEach(x => x.classList.toggle('on', x === b));
      const v = b.dataset.v, svg = outPane.querySelector('svg'), fr = outPane.querySelector('iframe');
      svg.style.display = v === '3d' ? 'none' : 'block';
      svg.querySelector('.v-comp').style.display = v === 'comp' ? 'inline' : 'none';
      svg.querySelector('.v-ridge').style.display = v === 'ridge' ? 'inline' : 'none';
      outPane.querySelector('.opts').style.visibility = v === 'comp' ? 'visible' : 'hidden';
      if (v === '3d' && !fr.src) fr.src = fr.dataset.src;
      fr.hidden = v !== '3d';
    });
  }
}
</script>
</body>
</html>
"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-o", "--out", default=str(ROOT / "out" / "gallery"))
    a = ap.parse_args()
    print("wrote", build(Path(a.out)))


if __name__ == "__main__":
    main()
