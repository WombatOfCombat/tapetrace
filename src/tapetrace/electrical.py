"""Rough electrical estimate of the taped traces, and warnings where a normal PCB would do better.

Nothing here changes the geometry. It reads the finished layout and the rule-check result:
- current capacity per trace (IPC-2221, external conductors, derated for printed plastic),
  using the thinnest tape the tolerance allows and the narrowest copper on each net;
- resistance and voltage drop along nets with an expected current (`electrical.net_currents`);
- gaps against IPC-2221B clearances when `electrical.max_voltage` is set;
- two-pad SMD parts whose pads sit in very different amounts of copper (tombstoning);
- things a plastic plate can't do that a PCB can: reflow, hot parts, fast signals.

The constants below are published reference values (IPC-2221), not tunables; every tunable lives in
`config.py` (`copper.tape_*`, `electrical.*`).
"""
from __future__ import annotations

import fnmatch
import math
import re

from shapely.geometry import Point

from .config import Config
from .layout import Layout

MIL = 0.0254                 # mm
IPC_K_EXTERNAL = 0.048       # IPC-2221: I = k * dT^0.44 * A^0.725, A in mil^2, external layers
IPC_EXP_DT, IPC_EXP_AREA = 0.44, 0.725
IPC_VALID_AREA_MIL2 = 400.0  # the chart the formula fits stops here
COPPER_ALPHA = 0.00393       # 1/K, temperature coefficient of copper resistance near 20 C

# IPC-2221B table 6-1, column B2: external conductors, uncoated, sea level to 3050 m.
# (up to volts, minimum spacing mm); above 500 V: 0.005 mm per volt.
IPC2221B_B2 = ((15, 0.1), (30, 0.1), (50, 0.6), (100, 0.6), (150, 0.6), (170, 1.25), (250, 1.25), (300, 1.25),
               (500, 2.5))


def ipc_current(width_mm: float, thick_mm: float, dt: float, derating: float) -> float:
    """Current (A) that heats an external trace by dt kelvin (IPC-2221), times the derating."""
    if dt <= 0 or width_mm <= 0 or thick_mm <= 0:
        return 0.0
    area = (width_mm / MIL) * (thick_mm / MIL)
    return derating * IPC_K_EXTERNAL * dt ** IPC_EXP_DT * area ** IPC_EXP_AREA


def ohm_per_mm(width_mm: float, thick_mm: float, resistivity: float, temp_c: float = 20.0) -> float:
    """Resistance of 1 mm of trace. resistivity in ohm m (at 20 C)."""
    rho_mm = resistivity * 1e3 * (1 + COPPER_ALPHA * (temp_c - 20.0))    # ohm mm
    return rho_mm / (width_mm * thick_mm)


def required_clearance(volts: float) -> float:
    for v, gap in IPC2221B_B2:
        if volts <= v:
            return gap
    return 0.005 * volts


def _matches(net: str, pattern: str) -> bool:
    base = net.rsplit("/", 1)[-1]
    return fnmatch.fnmatchcase(net, pattern) or fnmatch.fnmatchcase(base, pattern)


def _fmt_a(a: float) -> str:
    return f"{a:.1f} A" if a >= 1 else f"{a * 1000:.0f} mA"


def analyse(lay: Layout, cfg: Config, drc: dict) -> dict:
    """The estimate for report.json; also appends warnings and notes to the layout."""
    cu, el = cfg.copper, cfg.electrical
    t_min = cu.tape_thickness * (1 - cu.tape_thickness_tolerance)
    w = cu.trace_width
    dt_soft = el.substrate_max_temp - el.ambient
    hot_trace = el.ambient + el.max_temp_rise
    out: dict = {"tape_thickness_mm": cu.tape_thickness, "tolerance": cu.tape_thickness_tolerance,
                 "thinnest_mm": round(t_min, 4), "trace_width_mm": w, "temp_rise_k": el.max_temp_rise,
                 "ambient_c": el.ambient, "substrate_max_c": el.substrate_max_temp,
                 "derating": el.plastic_derating, "basis": "IPC-2221 external conductors, derated for plastic"}
    warn, note = lay.warnings.append, lay.notes.append

    if hot_trace > el.substrate_max_temp:
        warn(f"electrical.max_temp_rise {el.max_temp_rise:g} K on {el.ambient:g} C ambient reaches "
             f"{hot_trace:g} C, above the plastic's {el.substrate_max_temp:g} C: lower the rise or use a "
             f"plastic that takes more heat")

    # narrowest copper per net: the trace width, or a thin spot the rule check found
    narrow: dict[str, float] = {}
    for t in drc.get("thin", []):
        narrow[t["net"]] = min(narrow.get(t["net"], w), max(t.get("approx_width", w), 0.05))
    cap = ipc_current(w, t_min, el.max_temp_rise, el.plastic_derating)
    soft = ipc_current(w, t_min, dt_soft, el.plastic_derating) if dt_soft > 0 else 0.0
    r_mm = ohm_per_mm(w, t_min, cu.tape_resistivity, hot_trace)
    out.update({"capacity_a": round(cap, 3), "softening_a": round(soft, 3),
                "mohm_per_mm": round(r_mm * 1e3, 4),
                "area_mil2": round((w / MIL) * (t_min / MIL), 1)})
    if (w / MIL) * (t_min / MIL) > IPC_VALID_AREA_MIL2:
        note("the trace cross-section is beyond the IPC-2221 chart; the current estimate is extrapolated")

    # ---- nets: length (copper area / width), resistance, expected current ------------------------
    area: dict[str, float] = {}
    for layer in ((0, 1) if lay.sides == 2 else (0,)):
        for k, g in lay.plate_copper(layer).items():
            if not k.startswith("~") and g is not None and not g.is_empty:
                area[k] = area.get(k, 0.0) + g.area
    rows = []
    for net in sorted(area):
        wn = narrow.get(net, w)
        cap_n = ipc_current(wn, t_min, el.max_temp_rise, el.plastic_derating)
        soft_n = ipc_current(wn, t_min, dt_soft, el.plastic_derating) if dt_soft > 0 else 0.0
        length = area[net] / wn
        r_net = ohm_per_mm(wn, t_min, cu.tape_resistivity, hot_trace) * length
        current = None
        for pat, amps in sorted(el.net_currents.items()):
            if _matches(net, pat):
                current = amps
                break
        power = bool(re.search(el.power_net_pattern, net)) if el.power_net_pattern else False
        if current is None and not power and net not in narrow:
            continue
        row = {"net": net, "width_mm": round(wn, 2), "copper_length_mm": round(length, 1),
               "max_resistance_mohm": round(r_net * 1e3, 1), "capacity_a": round(cap_n, 3),
               "softening_a": round(soft_n, 3), "power": power}
        if current is not None:
            drop = current * r_net
            row.update({"current_a": current, "max_drop_v": round(drop, 4),
                        "max_loss_w": round(current * current * r_net, 4)})
            if current > soft_n:
                row["status"] = "softens plastic"
                warn(f"net {net}: {_fmt_a(current)} expected, but about {_fmt_a(soft_n)} already heats its "
                     f"{wn:g} mm tape to the plastic's {el.substrate_max_temp:g} C: widen copper.trace_width, "
                     f"use thicker tape, or add a wire along it")
            elif current > cap_n:
                row["status"] = "hot"
                warn(f"net {net}: {_fmt_a(current)} expected, more than the {_fmt_a(cap_n)} its {wn:g} mm tape "
                     f"carries within +{el.max_temp_rise:g} K: it will run warm; widen copper.trace_width or "
                     f"use thicker tape")
            else:
                row["status"] = "ok"
            if drop > el.max_drop:
                warn(f"net {net}: up to {drop:.2f} V lost along the tape at {_fmt_a(current)} (limit "
                     f"electrical.max_drop {el.max_drop:g} V); shorten it, widen it or add a wire")
        rows.append(row)
    out["nets"] = rows
    power_nets = [r["net"] for r in rows if r["power"] and "current_a" not in r]
    if power_nets:
        note(f"power nets {', '.join(power_nets[:8])}{' ...' if len(power_nets) > 8 else ''}: each trace "
             f"carries about {_fmt_a(cap)} within +{el.max_temp_rise:g} K (estimate); set "
             f"electrical.net_currents to have expected currents checked")

    # ---- voltage: gaps against IPC-2221B -----------------------------------------------------------
    gap_found = drc.get("min_gap_found")
    gap = gap_found if gap_found is not None else cu.clearance
    out["min_gap_mm"] = gap
    if el.max_voltage is not None:
        need = required_clearance(el.max_voltage)
        out["voltage"] = {"max_v": el.max_voltage, "required_gap_mm": need, "ok": gap + 1e-9 >= need}
        if gap + 1e-9 < need:
            warn(f"{el.max_voltage:g} V needs gaps of at least {need:g} mm (IPC-2221B, uncoated), but the "
                 f"tape gaps go down to {gap:g} mm: raise printer.min_gap and copper.clearance")

    # ---- parts ---------------------------------------------------------------------------------
    smd_parts, tomb, hot = [], [], []
    for c in lay.board.components:
        if c.virtual:
            continue
        if el.hot_part_pattern and re.search(el.hot_part_pattern, c.footprint):
            hot.append(c.ref)
        smd = [p for p in c.pads if p.kind == "smd"]
        if not smd:
            continue
        smd_parts.append(c.ref)
        if len(smd) != 2:
            continue
        layer = (1 if c.side == "F" else 0) if lay.sides == 2 else 0
        copper = lay.plate_copper(layer)
        areas = []
        for p in smd:
            g = copper.get(lay.pad_net.get(f"{c.ref}.{p.key}", ""))
            areas.append(g.intersection(Point(p.x, p.y).buffer(el.tombstone_radius)).area if g is not None else 0.0)
        lo, hi = min(areas), max(areas)
        ratio = hi / lo if lo > 1e-9 else math.inf
        if ratio > el.tombstone_ratio:
            tomb.append({"ref": c.ref, "ratio": None if math.isinf(ratio) else round(ratio, 1)})
    out["smd_parts"] = smd_parts
    out["tombstone_risk"] = tomb
    out["hot_parts"] = hot
    if smd_parts:
        warn(f"SMD parts ({', '.join(smd_parts)}): reflow ovens and hot air would melt the plastic "
             f"(softens at {el.substrate_max_temp:g} C); solder them by hand, one pad at a time")
    for t in tomb:
        r = "much" if t["ratio"] is None else f"{t['ratio']:g}x"
        warn(f"{t['ref']}: one pad sits in {r} more copper than the other, so it heats unevenly and the "
             f"part can stand up on one end (tombstoning): tack the pad with more copper first")
    if hot:
        warn(f"parts that can run hot ({', '.join(hot)}) sit on plastic that softens at "
             f"{el.substrate_max_temp:g} C: give them a heatsink, stand them off the board, or keep their "
             f"dissipation low")
    fast = sorted(n for n in area if el.fast_net_pattern and re.search(el.fast_net_pattern, n))
    out["fast_nets"] = fast
    if fast:
        warn(f"nets that may carry fast signals ({', '.join(fast[:8])}{' ...' if len(fast) > 8 else ''}): "
             f"tape boards have no ground plane or controlled impedance, so high-speed USB, RF or edges "
             f"faster than ~10 MHz may not work; keep these traces short")
    return out


def report_lines(e: dict) -> list[str]:
    """The 'Electrical estimate' section of report.md."""
    if not e:
        return []
    L = ["## Electrical estimate (rough)", "",
         (f"- tape: {e['tape_thickness_mm'] * 1000:g} um foil, +/-{e['tolerance'] * 100:g} % "
         f"(estimate uses {e['thinnest_mm'] * 1000:g} um), trace {e['trace_width_mm']:g} mm "
         f"({e['area_mil2']:g} mil^2)"),
         (f"- each trace carries about **{_fmt_a(e['capacity_a'])}** within +{e['temp_rise_k']:g} K "
         f"({e['ambient_c']:g} C ambient); at about {_fmt_a(e['softening_a'])} it reaches the plastic's "
         f"{e['substrate_max_c']:g} C"),
         (f"- resistance {e['mohm_per_mm']:.2f} mOhm per mm of trace (warm), so 100 mm = "
         f"{e['mohm_per_mm'] * 100:.0f} mOhm"),
         f"- basis: {e['basis']} (x{e['derating']:g}); a rough figure until measured on a real board",
         f"- smallest gap between nets: {e['min_gap_mm']:g} mm"]
    if "voltage" in e:
        v = e["voltage"]
        L.append(f"- {v['max_v']:g} V needs {v['required_gap_mm']:g} mm (IPC-2221B, uncoated): "
                 + ("OK" if v["ok"] else "**NOT met**"))
    L += [("- tape seams: the adhesive usually doesn't conduct, so solder across every joint between "
          "two pieces of tape"), ""]
    if e["nets"]:
        L += ["| net | width mm | copper length mm | max resistance mOhm | capacity | expected | max drop V | status |",
              "|---|---|---|---|---|---|---|---|"]
        for r in e["nets"]:
            L.append(f"| {r['net']} | {r['width_mm']:g} | {r['copper_length_mm']:g} | {r['max_resistance_mohm']:g} | "
                     f"{_fmt_a(r['capacity_a'])} | {_fmt_a(r['current_a']) if 'current_a' in r else '-'} | "
                     f"{r.get('max_drop_v', '-')} | {r.get('status', '-')} |")
        L += ["", "Max resistance and drop are upper bounds: they count all of the net's copper as one line.", ""]
    return L
