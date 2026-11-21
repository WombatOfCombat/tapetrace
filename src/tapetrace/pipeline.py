"""KiCad file -> Layout -> STL / SVG / report / preview."""
from __future__ import annotations

import os

from shapely import affinity
from shapely.geometry import Point, box
from shapely.ops import unary_union

from . import drc as DRC
from .config import Config
from .copper import asis_copper, holes_for, net_key, pad_label, pick_layer
from .export.report import write_reports
from .export.svg import write_svg
from .font import text_geom, text_width
from .geom import kicad_to_print
from .ingest.kicad import load_kicad
from .layout import Layout
from .model import Board
from .solid import Layers, build, mesh_checks, write_stl


# ---- frames ---------------------------------------------------------------------------------------
def kicad_to_view(g):
    """KiCad frame -> component-side view with y up (what you see when inserting parts)."""
    return affinity.scale(g, 1, -1, origin=(0, 0))


def view_to_print(g, cfg: Config):
    return affinity.scale(g, -1, 1, origin=(0, 0)) if cfg.process.component_side == "flat" else g


# ---- shared pieces --------------------------------------------------------------------------------
def generated_outline(geoms, cfg: Config):
    g = unary_union([x for x in geoms if x is not None and not x.is_empty])
    x0, y0, x1, y1 = g.bounds
    m = cfg.process.board_margin + cfg.process.edge_clearance
    r = min(cfg.process.corner_radius, (x1 - x0) / 2 + m - 0.1, (y1 - y0) / 2 + m - 0.1)
    b = box(x0 - m, y0 - m, x1 + m, y1 + m)
    return b.buffer(-r).buffer(r, quad_segs=8) if r > 0 else b


def pad_maps(board: Board) -> tuple[dict, dict]:
    pad_net, pad_xy = {}, {}
    for c, p in board.pads():
        if p.kind == "npth":
            continue
        lab = pad_label(c.ref, p.key)
        pad_net[lab] = net_key(p.net, c.ref, p.key)
        pad_xy[lab] = (p.x, p.y)
    return pad_net, pad_xy


def guide_view(board: Board, cfg: Config, outline):
    """Courtyard outlines + references, built in the component-side view frame."""
    parts = []
    st = cfg.text.stroke
    board_in = kicad_to_view(outline).buffer(-1.0)
    for c in board.components:
        if c.virtual:
            continue
        court = c.courtyard
        if court is None or court.is_empty:
            continue
        cv = kicad_to_view(court)
        parts.append(cv.boundary.buffer(st / 2, quad_segs=4))
        if "mountinghole" in c.footprint.lower() or all(p.kind == "npth" for p in c.pads):
            continue
        cv = cv.intersection(board_in)
        if cv.is_empty:
            continue
        x0, y0, x1, y1 = cv.bounds
        cw, ch = x1 - x0, y1 - y0
        best = None
        for turned in (False, True):
            wmax, hmax = ((ch, cw) if turned else (cw, ch))
            h = min(cfg.text.height, hmax * 0.6)
            h = min(h, wmax * 0.8 / max(text_width(c.ref, 1.0), 1e-9))
            if best is None or h > best[0] + 0.3:
                best = (h, turned)
        h, turned = best
        if h < 1.5:
            continue
        pads = unary_union([kicad_to_view(Point(p.x, p.y)).buffer(cfg.copper.pad_max / 2 + 0.3)
                            for p in c.pads]) if c.pads else None
        tw = text_width(c.ref, h)
        pt = _label_spot(cv, pads, *((h, tw) if turned else (tw, h)))
        lab = text_geom(c.ref, pt[0], pt[1], h, min(st, h / 5))
        if turned:
            lab = affinity.rotate(lab, 90, origin=pt)
        parts.append(lab)
    return unary_union(parts) if parts else None


def _label_spot(court, pads, tw: float, th: float) -> tuple[float, float]:
    """Spot inside the courtyard where the label box hits the fewest pads, nearest the middle."""
    x0, y0, x1, y1 = court.bounds
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    best, best_score = (cx, cy), None
    inner = court.buffer(0.3)
    for fx in (0.5, 0.35, 0.65, 0.2, 0.8):
        for fy in (0.5, 0.35, 0.65, 0.2, 0.8):
            x, y = x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy
            lab = box(x - tw / 2, y - th / 2, x + tw / 2, y + th / 2)
            outside = lab.difference(inner).area
            hit = lab.intersection(pads).area if pads is not None else 0.0
            score = hit * 10 + outside * 10 + abs(fx - 0.5) + abs(fy - 0.5)
            if best_score is None or score < best_score:
                best, best_score = (x, y), score
    return best


# ---- modes ----------------------------------------------------------------------------------------
def make_asis(board: Board, cfg: Config) -> tuple[Layout, dict]:
    layer, problems = pick_layer(board, cfg)
    copper = asis_copper(board, cfg, layer)
    holes = holes_for(board, cfg)
    outline = board.outline
    notes = []
    if outline is None:
        outline = generated_outline(list(copper.values()), cfg)
        notes.append("board outline generated around the copper")
    pad_net, pad_xy = pad_maps(board)
    lay = Layout(board=board, mode="as-is", outline=outline, copper=copper, holes=holes,
                 pad_net=pad_net, pad_xy=pad_xy, warnings=list(board.warnings) + problems, notes=notes)
    return lay, {"layer": layer}


def export(lay: Layout, cfg: Config, out_dir: str, extra: dict) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    to_p = lambda g: kicad_to_print(g, cfg.process.component_side)  # noqa: E731
    outline_p = to_p(lay.outline)
    cu = unary_union(list(lay.copper.values())) if lay.copper else None
    # jumper pads are part of the copper already; clip ridges to the board
    ridges_p = to_p(cu).intersection(outline_p) if cu is not None else None
    holes_p = to_p(unary_union([h.poly for h in lay.holes])) if lay.holes else None
    guide = None
    if cfg.text.guide and cfg.process.component_side == "flat":
        gv = guide_view(lay.board, cfg, lay.outline)
        if gv is not None:
            guide = view_to_print(gv, cfg).intersection(outline_p.buffer(-0.8))
    rim = None
    if cfg.process.rim_width > 0:
        rim = outline_p.difference(outline_p.buffer(-cfg.process.rim_width))
    layers = Layers(plate=outline_p, ridges=ridges_p, holes=holes_p, engrave_bottom=guide, rim=rim)
    solid = build(layers, cfg.base_h, cfg.ridge_h, cfg.text.depth, cfg.process.rim_height if rim else 0.0)
    if cfg.output.stl:
        write_stl(solid, os.path.join(out_dir, "board.stl"))
    if cfg.output.svg:
        write_svg(os.path.join(out_dir, "copper_ridge_side.svg"),
                  [(outline_p, 'fill="#d8d2c4" stroke="#8a8170" stroke-width="0.2"'),
                   (ridges_p, 'fill="#c87533"'), (holes_p, 'fill="#ffffff"')],
                  outline_p.bounds, title="tapetrace ridges (ridge side, as printed)")
        write_svg(os.path.join(out_dir, "copper_cut_template.svg"),
                  [(ridges_p.difference(holes_p) if holes_p is not None else ridges_p, 'fill="#000000"')],
                  outline_p.bounds, title="tapetrace copper shapes 1:1 (ridge side) for a vinyl cutter")
        if guide is not None:
            # component side, readable: mirror back into the view frame
            gview = view_to_print(guide, cfg)
            write_svg(os.path.join(out_dir, "component_side_guide.svg"),
                      [(view_to_print(outline_p, cfg), 'fill="#d8d2c4"'), (gview, 'fill="#6b6457"'),
                       (view_to_print(holes_p, cfg) if holes_p is not None else None, 'fill="#ffffff"')],
                      view_to_print(outline_p, cfg).bounds, title="component side (parts go in here)")
    n_through = len(lay.holes)
    mesh = mesh_checks(solid, n_through)
    rep = DRC.check(lay, cfg)
    fits, rot = DRC.bed_fit(lay.outline, cfg)
    x0, y0, x1, y1 = lay.outline.bounds
    total = cfg.base_h + cfg.ridge_h
    if total > cfg.process.lead_length - cfg.process.min_protrusion + 1e-9:
        lay.warnings.append(f"board is {total:g} mm thick at the pads; leads of {cfg.process.lead_length:g} mm "
                            f"stick out less than {cfg.process.min_protrusion:g} mm")
    lay.notes.extend(cfg.rounding_notes())
    if not fits:
        lay.warnings.append(f"board {x1 - x0:.1f} x {y1 - y0:.1f} mm does not fit the "
                            f"{cfg.printer.bed_x:g} x {cfg.printer.bed_y:g} mm bed")
    info = {**extra, "board_size": [round(x1 - x0, 2), round(y1 - y0, 2)], "fits_bed": fits, "bed_rotate": rot}
    data = write_reports(out_dir, lay, cfg, rep, mesh, info) if cfg.output.report else {}
    if cfg.output.preview:
        from .export.preview import write_preview
        write_preview(out_dir, solid, lay, cfg, layers, data)
    return {"drc": rep, "mesh": mesh, **info}


def layout_for(board: Board, cfg: Config) -> tuple[Layout, dict]:
    """Pick the mode (as-is / reroute with placement) and produce the tape layout. May change `board`."""
    mode = cfg.route.mode
    lay, extra = None, {}
    if mode in ("as-is", "auto"):
        lay, extra = make_asis(board, cfg)
        if mode == "auto":
            pre = DRC.check(lay, cfg)
            if pre["ok"] and not any("ignored" in w for w in lay.warnings):
                lay.notes.append("existing copper already meets the tape rules: used as designed")
            else:
                lay = None
    if lay is None:
        spread_notes = []
        if cfg.placement.spread_tight_pitch:
            from .adapt.groups import spread_tight
            spread_notes = spread_tight(board, cfg)
        if cfg.placement.mode == "keep":
            from .route.router import make_routed
            lay, extra = make_routed(board, cfg)
        else:
            from .adapt.place import adapt_and_route
            lay, extra = adapt_and_route(board, cfg)
        lay.notes = spread_notes + lay.notes
    return lay, extra


def run(path: str, out_dir: str, cfg: Config) -> int:
    board = load_kicad(path, cfg.copper.arc_tolerance)
    lay, extra = layout_for(board, cfg)
    res = export(lay, cfg, out_dir, extra)
    d = res["drc"]
    print(f"{lay.mode}: {res['board_size'][0]:.1f} x {res['board_size'][1]:.1f} mm, "
          f"{len(lay.jumpers)} jumpers, rules {'OK' if d['ok'] else 'NOT OK'} ({d['summary']})")
    print(f"wrote {out_dir}/board.stl, report.md" + (", preview/viewer.html" if cfg.output.preview else ""))
    for w in lay.warnings:
        print("warning:", w)
    return 0 if d["ok"] else 2
