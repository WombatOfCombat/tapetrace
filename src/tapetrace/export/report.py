"""report.md / report.json: what was done, what to check, how to assemble."""
from __future__ import annotations

import json
import math

from ..config import Config
from ..layout import Layout

JOINT_NOTE = ("**Every pin needs solder.** Tape laid over a pin, or contact through the tape's adhesive, is "
              "not a joint: it opens when the board flexes, and the adhesive usually doesn't conduct even "
              "on tape sold as conductive. Solder across tape seams too.")


def continuity(lay: Layout, near: float = 3.2, limit: int = 60) -> dict:
    """Pairs to probe with a multimeter after cutting the tape."""
    beep = {}
    for pad, net in sorted(lay.pad_net.items()):
        if net.startswith("~"):
            continue
        beep.setdefault(net, []).append(pad)
    beep = {n: p for n, p in beep.items() if len(p) > 1}
    quiet = []
    items = sorted(lay.pad_xy.items())
    for i, (a, pa) in enumerate(items):
        for b, pb in items[i + 1:]:
            if lay.pad_net.get(a) == lay.pad_net.get(b):
                continue
            d = math.dist(pa, pb)
            if d <= near:
                quiet.append((round(d, 2), a, b))
    quiet.sort()
    return {"beep": beep, "no_beep": [[a, b, d] for d, a, b in quiet[:limit]], "no_beep_total": len(quiet)}


def bodge_wires(lay: Layout, drc: dict) -> list[dict]:
    """For each net left in pieces: the shortest pad-to-pad wires that join the pieces (a spanning tree)."""
    import math
    out = []
    for b in drc.get("broken", []):
        pieces = [[lab for lab in pc if lab in lay.pad_xy] for pc in b["pieces"]]
        pieces = [pc for pc in pieces if pc]
        joined = [pieces[0]] if pieces else []
        rest = pieces[1:]
        while rest:
            best = None
            for i, pc in enumerate(rest):
                for a in (x for g in joined for x in g):
                    for c in pc:
                        d = math.dist(lay.pad_xy[a], lay.pad_xy[c])
                        if best is None or d < best[0]:
                            best = (d, i, a, c)
            d, i, a, c = best
            out.append({"net": b["net"], "from": a, "to": c, "length": round(d, 1)})
            joined.append(rest.pop(i))
    return out


def write_reports(out_dir: str, lay: Layout, cfg: Config, drc: dict, mesh: dict, extra: dict) -> dict:
    cont = continuity(lay)
    wires = bodge_wires(lay, drc)
    data = {
        "source": lay.board.source,
        "kicad_version": lay.board.version,
        "mode": lay.mode,
        **extra,
        "mesh": mesh,
        "drc": drc,
        "jumpers": [{"net": j.net, "from": [round(v, 2) for v in j.a], "to": [round(v, 2) for v in j.b],
                     "length": round(j.length, 2)} for j in lay.jumpers],
        "bridges": [{"net": b.net, "at": [round(b.x, 2), round(b.y, 2)]} for b in lay.bridges],
        "top_joints": lay.top_joints,
        "kept_nets": lay.kept_nets,
        "continuity": cont,
        "bodge_wires": wires,
        "warnings": lay.warnings,
        "notes": lay.notes,
        "stats": lay.stats,
        "config": json.loads(cfg.model_dump_json(exclude={"gui"})),   # gui settings change no output
    }
    with open(f"{out_dir}/report.json", "w") as f:
        json.dump(data, f, indent=2)

    L = [f"# tapetrace report — {lay.board.source.split('/')[-1]}", ""]
    L.append(f"- mode: **{lay.mode}**" + (f" (copper layer {extra['layer']})" if extra.get("layer") else ""))
    L.append(f"- board: {extra['board_size'][0]:.1f} × {extra['board_size'][1]:.1f} mm, "
             + ("fits the bed" + (" turned 90°" if extra.get("bed_rotate") else "") if extra.get("fits_bed")
                else "**does not fit the bed**"))
    if lay.sides == 2:
        L.append(f"- two plates, each base {cfg.base_h:g} + ridge {cfg.ridge_h:g} = {cfg.plate_h:g} mm; "
                 f"glued: {cfg.total_h:g} mm at the pads (limit {cfg.process.max_thickness:g})")
    else:
        L.append(f"- heights: plate {cfg.base_h:g} + ridge {cfg.ridge_h:g} = {cfg.base_h + cfg.ridge_h:g} mm at pads")
    L.append(f"- ridges: trace {cfg.copper.trace_width:g} mm, gap ≥ {cfg.printer.min_gap:g} mm "
             f"(preferred {cfg.copper.clearance:g}), holes = drill + {cfg.printer.hole_compensation:g} mm"
             + (f"; top-plate holes without a pad there + {cfg.process.align_tolerance:g} mm (plate alignment)"
                if lay.sides == 2 else ""))
    L.append(f"- mesh: {'watertight' if mesh.get('watertight') else 'NOT watertight'}, "
             f"{mesh.get('genus')} through-holes, {mesh.get('size')} mm")
    L.append(f"- rule check: {'**pass**' if drc['ok'] else '**problems**'} — {drc['summary']}")
    if lay.sides == 2:
        L.append(f"- bridges: {len(lay.bridges)} (wire through a hole, soldered on both plates); "
                 f"component-side joints: {len(lay.top_joints)}")
    if lay.kept_nets or lay.stats.get("nets_partly_kept"):
        L.append(f"- design's own tracks: {len(lay.kept_nets)} nets kept whole, "
                 f"{lay.stats.get('nets_partly_kept', 0)} partly")
    if lay.jumpers:
        L.append(f"- jumpers: {len(lay.jumpers)} (insulated wire on the component side)")
    L.append("")
    if lay.warnings:
        L += ["## Warnings", ""] + [f"- {w}" for w in lay.warnings] + [""]
    if lay.notes:
        L += ["## Notes", ""] + [f"- {n}" for n in lay.notes] + [""]
    if extra.get("electrical"):
        from ..electrical import report_lines
        L += report_lines(extra["electrical"])
    if not drc["ok"]:
        L += ["## Rule problems (KiCad coordinates, mm)", ""]
        for key in ("shorts", "gaps", "thin", "edge", "ring", "broken"):
            items = drc[key]
            if not items:
                continue
            L.append(f"**{key}** ({len(items)})")
            for it in items[:15]:
                L.append(f"- {json.dumps(it)}")
            if len(items) > 15:
                L.append(f"- … {len(items) - 15} more in report.json")
            L.append("")
    if lay.jumpers:
        L += ["## Jumpers", "", "| # | net | from | to | length |", "|---|---|---|---|---|"]
        for i, j in enumerate(lay.jumpers, 1):
            L.append(f"| J{i} | {j.net} | {j.a[0]:.2f}, {j.a[1]:.2f} | {j.b[0]:.2f}, {j.b[1]:.2f} | {j.length:.2f} |")
        L.append("")
    if lay.bridges:
        L += ["## Bridges", "", "Push a stiff wire (a lead offcut) through each bridge hole, solder it to the tape "
              "on both plates and trim it. KiCad coordinates, mm.", "", "| # | net | at |", "|---|---|---|"]
        for i, b in enumerate(lay.bridges, 1):
            L.append(f"| B{i} | {b.net} | {b.x:.2f}, {b.y:.2f} |")
        L.append("")
    if lay.top_joints:
        L += ["## Component-side joints", "",
              "Solder these pins on the top plate as well (the pin is outside the part's body there):", "",
              ", ".join(lay.top_joints), ""]
    if wires:
        L += ["## Wires to add by hand", "",
              "The router could not reach these pads. Join them with insulated wire: solder each end "
              "to the pad on the ridge side, or to the part's lead on the flat side.", "",
              "| net | from | to | about |", "|---|---|---|---|"]
        for w in wires:
            L.append(f"| {w['net']} | {w['from']} | {w['to']} | {w['length']} mm |")
        L.append("")
    L += ["## Continuity checklist", "", "After cutting the tape, these should **beep** (same net):", ""]
    for net, pads in sorted(cont["beep"].items()):
        L.append(f"- `{net}`: {' – '.join(pads)}")
    L += ["", f"Neighbouring pads that must **not** beep (closest {len(cont['no_beep'])} of "
              f"{cont['no_beep_total']}):", ""]
    for a, b, d in cont["no_beep"]:
        L.append(f"- {a} ↔ {b} ({d} mm)")
    if lay.sides == 2:
        L += ["", "## Assembly (two plates)", "",
              "1. Print plate_top.stl and plate_bottom.stl ridges up (or plates_bed.stl, both at once), no supports. "
              "PETG takes soldering heat better than PLA.",
              "2. Tape each plate on its own: lay copper tape over the ridges, press it down, cut along every "
              "ridge top edge, peel the waste.",
              "3. Poke each hole through the tape from the ridge side.",
              "4. Push dowels (1.75 mm filament) into the corner holes of the bottom plate, put glue on its flat "
              "face, press the top plate on (flat faces together, TOP and BOTTOM labels outwards), let it set, "
              "trim the dowels.",
              "5. Insert parts from the top plate. Solder every pin on the bottom plate, and the listed "
              "component-side joints on the top plate too.",
              "6. Fit the bridges (wire through, solder both sides), add any hand wires, then run the continuity "
              "checklist.", "", JOINT_NOTE]
        with open(f"{out_dir}/report.md", "w") as f:
            f.write("\n".join(L) + "\n")
        return data
    L += ["", "## Assembly", "",
          "1. Print ridges up (as exported), no supports. PETG takes soldering heat better than PLA.",
          "2. Lay copper tape over the ridges, press it down, cut along every ridge top edge "
          "(one cut down the middle of narrow slots is enough), peel the waste.",
          "3. Poke each hole through the tape from the ridge side.",
          "4. Insert parts from the flat side (the engraved guide shows where), solder on the tape quickly.",
          "5. Add jumpers on the flat side, then run the continuity checklist.", "", JOINT_NOTE]
    with open(f"{out_dir}/report.md", "w") as f:
        f.write("\n".join(L) + "\n")
    return data
