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
from .progress import emit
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
    if cfg.two_sided:
        return make_asis_two(board, cfg)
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


def make_asis_two(board: Board, cfg: Config) -> tuple[Layout, dict]:
    """Both copper layers as designed: F.Cu on the top plate, B.Cu on the bottom one, vias as bridges."""
    from .geom import polyhole
    from .layout import Bridge, Hole
    problems = []
    inner = sorted({t.layer for t in board.tracks if t.layer.endswith(".Cu") and t.layer not in ("F.Cu", "B.Cu")})
    if inner:
        problems.append(f"tracks on inner layers ignored ({', '.join(inner)}): two plates carry F.Cu and B.Cu only")
    copper, copper_top = asis_copper(board, cfg, "B.Cu"), asis_copper(board, cfg, "F.Cu")
    holes = holes_for(board, cfg)
    bridges = []
    for v in sorted(board.vias, key=lambda v: (v.x, v.y)):
        net = v.net or "~via"
        bridges.append(Bridge(net, v.x, v.y))
        holes.append(Hole(v.x, v.y, polyhole(v.x, v.y, cfg.hole_d(v.drill), cfg.printer.hole_sides), f"bridge:{net}"))
    outline = board.outline
    notes = []
    if outline is None:
        outline = generated_outline(list(copper.values()) + list(copper_top.values()), cfg)
        notes.append("board outline generated around the copper")
    pad_net, pad_xy = pad_maps(board)
    lay = Layout(board=board, mode="as-is", outline=outline, copper=copper, holes=holes,
                 pad_net=pad_net, pad_xy=pad_xy, warnings=list(board.warnings) + problems, notes=notes,
                 sides=2, copper_top=copper_top, bridges=bridges)
    lay.top_joints = asis_top_joints(board, lay)
    lay.stats = {"bridges": len(bridges), "top_joints": len(lay.top_joints)}
    return lay, {"layer": "F.Cu + B.Cu"}


def asis_top_joints(board: Board, lay: Layout) -> list[str]:
    """Through-hole pads whose top-plate copper runs on to another pad or a bridge."""
    from shapely.geometry import Point

    from .geom import as_polys
    pts = [(lab, Point(xy)) for lab, xy in lay.pad_xy.items()] + [("~b", Point(b.x, b.y)) for b in lay.bridges]
    out = []
    for c, p in board.pads():
        if p.kind != "tht":
            continue
        lab = pad_label(c.ref, p.key)
        g = lay.copper_top.get(lay.pad_net.get(lab, ""))
        if g is None:
            continue
        pt = Point(p.x, p.y)
        isl = next((i for i in as_polys(g) if i.buffer(1e-3).contains(pt)), None)
        if isl is not None and any(o != lab and isl.buffer(1e-3).contains(q) for o, q in pts):
            out.append(lab)
    return sorted(out)


def _thickness_warnings(lay: Layout, cfg: Config) -> None:
    total = cfg.total_h
    if total > cfg.process.lead_length - cfg.process.min_protrusion + 1e-9:
        msg = (f"board is {total:g} mm thick at the pads; leads of {cfg.process.lead_length:g} mm "
               f"stick out less than {cfg.process.min_protrusion:g} mm")
        if cfg.two_sided:
            msg += " (use long-tail headers / machined sockets, or lower process.raise_height)"
        lay.warnings.append(msg)
    if cfg.two_sided and total > cfg.process.max_thickness + 1e-9:
        lay.warnings.append(f"the glued plates are {total:g} mm thick, more than process.max_thickness "
                            f"{cfg.process.max_thickness:g} mm")


def export(lay: Layout, cfg: Config, out_dir: str, extra: dict) -> dict:
    if lay.sides == 2:
        return export_two(lay, cfg, out_dir, extra)
    os.makedirs(out_dir, exist_ok=True)
    to_p = lambda g: kicad_to_print(g, cfg.process.component_side)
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
                  [(outline_p, 'data-layer="plate" fill="#d8d2c4" stroke="#8a8170" stroke-width="0.2"'),
                   (ridges_p, 'data-layer="ridges" fill="#c87533"'), (holes_p, 'data-layer="holes" fill="#ffffff"')],
                  outline_p.bounds, title="tapetrace ridges (ridge side, as printed)")
        write_svg(os.path.join(out_dir, "copper_cut_template.svg"),
                  [(ridges_p.difference(holes_p) if holes_p is not None else ridges_p, 'data-layer="cut" fill="#000000"')],
                  outline_p.bounds, title="tapetrace copper shapes 1:1 (ridge side) for a vinyl cutter")
        if guide is not None:
            # component side, readable: mirror back into the view frame
            gview = view_to_print(guide, cfg)
            write_svg(os.path.join(out_dir, "component_side_guide.svg"),
                      [(view_to_print(outline_p, cfg), 'data-layer="plate" fill="#d8d2c4"'), (gview, 'data-layer="engrave" fill="#6b6457"'),
                       (view_to_print(holes_p, cfg) if holes_p is not None else None, 'data-layer="holes" fill="#ffffff"')],
                      view_to_print(outline_p, cfg).bounds, title="component side (parts go in here)")
    n_through = len(lay.holes)
    mesh = mesh_checks(solid, n_through)
    return _finish(lay, cfg, out_dir, extra, mesh, [(solid, 0.0)], layers.engrave_bottom is not None, False)


def _finish(lay: Layout, cfg: Config, out_dir: str, extra: dict, mesh: dict, parts, eng_bottom: bool,
            eng_top: bool, more: dict | None = None) -> dict:
    """Rule check, warnings, reports and preview (shared by one and two plates)."""
    emit("check", "rule check and reports")
    rep = DRC.check(lay, cfg)
    from .electrical import analyse
    elec = analyse(lay, cfg, rep)
    fits, rot = DRC.bed_fit(lay.outline, cfg)
    x0, y0, x1, y1 = lay.outline.bounds
    _thickness_warnings(lay, cfg)
    lay.notes.extend(cfg.rounding_notes())
    if not fits:
        lay.warnings.append(f"board {x1 - x0:.1f} x {y1 - y0:.1f} mm does not fit the "
                            f"{cfg.printer.bed_x:g} x {cfg.printer.bed_y:g} mm bed")
    info = {**extra, "board_size": [round(x1 - x0, 2), round(y1 - y0, 2)], "fits_bed": fits, "bed_rotate": rot,
            **(more or {}), "electrical": elec}
    data = write_reports(out_dir, lay, cfg, rep, mesh, info) if cfg.output.report else {}
    if cfg.output.preview:
        from .export.preview import write_preview
        emit("preview", "writing the 3D preview")
        write_preview(out_dir, parts, lay, cfg, data, eng_bottom, eng_top)
    return {"drc": rep, "mesh": mesh, **info}


def export_two(lay: Layout, cfg: Config, out_dir: str, extra: dict) -> dict:
    """Two plates: plate_top.stl, plate_bottom.stl (+ plates_bed.stl), SVGs per plate, reports."""
    from manifold3d import Manifold

    from .plates import PLATES, bed_layout, place_dowels, plate_layers
    os.makedirs(out_dir, exist_ok=True)
    lay.holes = [h for h in lay.holes if not h.label.startswith("dowel:")] + place_dowels(lay, cfg)
    gv = guide_view(lay.board, cfg, lay.outline) if cfg.text.guide else None
    solids, plate_layer = {}, {}
    for layer, name in PLATES:
        pl = plate_layers(lay, cfg, layer, gv)
        plate_layer[name] = pl
        emit("export", f"building the {name} plate")
        solids[name] = build(pl, cfg.base_h, cfg.ridge_h, cfg.text.depth,
                             cfg.process.rim_height if pl.rim is not None else 0.0)
    more = {}
    if cfg.output.stl:
        for name, sol in solids.items():
            write_stl(sol, os.path.join(out_dir, f"plate_{name}.stl"))
        boxes = [solids[n].bounding_box() for n in ("top", "bottom")]
        sizes = [(b[3] - b[0], b[4] - b[1]) for b in boxes]
        offs = bed_layout(sizes, cfg)
        if offs is not None:
            both = Manifold()
            for b, (dx, dy), n in zip(boxes, offs, ("top", "bottom")):
                both = both + solids[n].translate((dx - b[0], dy - b[1], 0))
            write_stl(both, os.path.join(out_dir, "plates_bed.stl"))
        else:
            lay.notes.append("the two plates do not fit the bed together: print plate_top.stl and "
                             "plate_bottom.stl one at a time")
        more["plates_on_one_bed"] = offs is not None
    if cfg.output.svg:
        for layer, name in PLATES:
            pl = plate_layer[name]
            write_svg(os.path.join(out_dir, f"copper_{name}.svg"),
                      [(pl.plate, 'data-layer="plate" fill="#d8d2c4" stroke="#8a8170" stroke-width="0.2"'),
                       (pl.engrave_top, 'data-layer="engrave" fill="#6b6457"'), (pl.ridges, 'data-layer="ridges" fill="#c87533"'), (pl.holes, 'data-layer="holes" fill="#ffffff"')],
                      pl.plate.bounds, title=f"tapetrace {name} plate, ridge side up (as printed and taped)")
            if pl.ridges is not None:
                cut = pl.ridges.difference(pl.holes) if pl.holes is not None else pl.ridges
                write_svg(os.path.join(out_dir, f"copper_cut_template_{name}.svg"), [(cut, 'data-layer="cut" fill="#000000"')],
                          pl.plate.bounds, title=f"tapetrace {name} plate copper shapes 1:1, for a vinyl cutter")
        top = plate_layer["top"]
        write_svg(os.path.join(out_dir, "component_side_guide.svg"),
                  [(top.plate, 'data-layer="plate" fill="#d8d2c4"'), (top.ridges, 'data-layer="ridges" fill="#e2b48c"'), (top.engrave_top, 'data-layer="engrave" fill="#6b6457"'),
                   (top.holes, 'data-layer="holes" fill="#ffffff"')], top.plate.bounds,
                  title="component side (top plate): parts go in here")
    n_through = len(lay.holes)
    plates_mesh = {name: mesh_checks(sol, n_through) for name, sol in solids.items()}
    mesh = {"watertight": all(m["watertight"] for m in plates_mesh.values()),
            "genus": plates_mesh["bottom"]["genus"], "expected_genus": n_through,
            "size": plates_mesh["bottom"]["size"], "plates": plates_mesh,
            "total_thickness": round(cfg.total_h, 3)}
    # preview: assembled, top plate as printed, bottom plate turned over underneath it
    parts = [(solids["top"], 1.0), (solids["bottom"].rotate((0, 180, 0)), -1.0)]
    return _finish(lay, cfg, out_dir, extra, mesh, parts, False, True, more)


def layout_for(board: Board, cfg: Config) -> tuple[Layout, dict]:
    """Pick the mode (as-is / reroute with placement) and produce the tape layout. May change `board`."""
    mode = cfg.route.mode
    lay, extra = None, {}
    if mode in ("as-is", "auto"):
        lay, extra = make_asis(board, cfg)
        if mode == "auto":
            emit("check", "checking the design's own copper")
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
    emit("load", f"reading {os.path.basename(path)}")
    board = load_kicad(path, cfg.copper.arc_tolerance)
    lay, extra = layout_for(board, cfg)
    emit("export", "building the printable plates")
    res = export(lay, cfg, out_dir, extra)
    emit("done", "rules OK" if res["drc"]["ok"] else "rules NOT OK", 1.0)
    d = res["drc"]
    links = (f"{len(lay.bridges)} bridges, {len(lay.top_joints)} component-side joints"
             + (f", {len(lay.jumpers)} jumpers" if lay.jumpers else "")) if lay.sides == 2 else f"{len(lay.jumpers)} jumpers"
    print(f"{lay.mode}: {res['board_size'][0]:.1f} x {res['board_size'][1]:.1f} mm, "
          f"{links}, rules {'OK' if d['ok'] else 'NOT OK'} ({d['summary']})")
    stl = "plate_top.stl, plate_bottom.stl" if lay.sides == 2 else "board.stl"
    print(f"wrote {out_dir}/{stl}, report.md" + (", preview/viewer.html" if cfg.output.preview else ""))
    for w in lay.warnings:
        print("warning:", w)
    return 0 if d["ok"] else 2
