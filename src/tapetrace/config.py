"""Every tunable number lives here. Units are millimetres unless a field says otherwise.

The tree is a pydantic model so a future front end can read the JSON Schema (`tapetrace schema`)
and build its controls from the descriptions, units and limits.
"""
from __future__ import annotations

import json
import math
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def mm(default: float, desc: str, ge: float | None = 0.0, le: float | None = None, **kw: Any):
    return Field(default, description=desc, ge=ge, le=le, json_schema_extra={"unit": "mm"}, **kw)


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Printer(_Section):
    """What the printer can make."""
    nozzle: float = mm(0.4, "Nozzle diameter.", ge=0.1, le=2.0)
    layer_height: float = mm(0.2, "Layer height; heights are rounded to whole layers.", ge=0.04, le=1.0)
    bed_x: float = mm(219.0, "Usable bed width.", ge=10)
    bed_y: float = mm(219.0, "Usable bed depth.", ge=10)
    min_gap: float = mm(0.6, "Smallest gap between two ridges the printer and a knife can handle. Hard limit.",
                        ge=0.2, le=5)
    hole_compensation: float = mm(0.2, "Added to every drill diameter (FDM holes print undersize).", ge=-1, le=2)
    min_hole: float = mm(0.9, "Smallest printed hole after compensation.", ge=0.2, le=10)
    plate_spacing: float = mm(5.0, "Gap between the two plates in the combined bed file.", ge=0)
    hole_sides: int = Field(8, ge=3, le=128,
                            description="Polygon sides for holes (polyhole: the inscribed circle is the size).")


class Process(_Section):
    """The physical board and the tape process."""
    sides: Literal[1, 2] = Field(
        2, description="Copper sides. 2 = two plates (top = component side, bottom = solder side), each "
                       "printed ridges up, taped, then glued flat face to flat face. 1 = one plate.")
    base_thickness: float | None = Field(
        None, ge=0.2, le=20, json_schema_extra={"unit": "mm"},
        description="Solid base under the ridges, per plate. Empty = 1.0 for two plates, 1.2 for one.")
    raise_height: float = mm(0.8, "Ridge height above the plate.", ge=0.1, le=10)
    component_side: Literal["flat", "ridge"] = Field(
        "flat", description="Side the parts are inserted from. 'flat' = ridges are the solder side (default).")
    lead_length: float = mm(3.0, "Lead/tail length of the shortest through-hole part (headers ~3 mm).", ge=0)
    min_protrusion: float = mm(0.8, "Lead that must stick out past the tape to make a solder joint.", ge=0)
    edge_clearance: float = mm(1.0, "Copper to board edge.", ge=0)
    board_margin: float = mm(3.0, "Margin around the parts when the board outline has to be generated.", ge=0)
    corner_radius: float = mm(2.0, "Corner radius of a generated board outline.", ge=0)
    rim_width: float = mm(0.0, "Optional stiffening rim along the board edge on the ridge side (0 = off).", ge=0)
    rim_height: float = mm(1.6, "Height of the stiffening rim above the plate.", ge=0)
    max_thickness: float = mm(8.0, "Largest total thickness of the glued plates, ridges included (two plates).",
                              ge=1)
    align_tolerance: float = mm(0.1, "Extra size of top-plate holes that carry no copper there, so the glued "
                                     "plates line up despite print error (holes with a pad keep their size).",
                                ge=0, le=2)
    dowels: int = Field(3, ge=0, le=8, description="Alignment dowel holes through both plates (two plates). "
                                                   "Placed near the corners in a pattern that only fits one way.")
    dowel_diameter: float = mm(1.75, "Dowel diameter (1.75 mm filament works).", ge=0.5, le=10)
    dowel_clearance: float = mm(0.15, "Added to the dowel diameter for its hole.", ge=0, le=2)


class Copper(_Section):
    """Ridge (copper) geometry rules."""
    trace_width: float = mm(1.7, "Ridge width of a trace.", ge=0.3, le=10)
    tape_thickness: float = mm(0.035, "Thickness of the tape's metal foil, without the adhesive (copper tape is "
                                      "usually 0.035-0.06 mm; 0.035 mm = 1 oz copper, the PCB standard). Used only "
                                      "for the current and resistance estimate.", ge=0.005, le=1)
    tape_thickness_tolerance: float = Field(
        0.10, ge=0, le=0.9, description="Manufacturing tolerance of the foil thickness, as a fraction (0.10 = "
                                        "+/-10 %, the usual foil tolerance). The estimate uses the thinnest case.")
    tape_resistivity: float = Field(
        1.724e-8, gt=0, le=1e-6, json_schema_extra={"unit": "ohm m"},
        description="Resistivity of the foil at 20 C: 1.724e-8 = annealed copper, 2.65e-8 = aluminium tape.")
    clearance: float = mm(0.8, "Preferred gap between ridges of different nets (soft; min_gap is the hard limit).",
                          ge=0.2, le=10)
    pad_max: float = mm(2.6, "Largest pad diameter. Pads shrink where neighbours are closer.", ge=0.5, le=20)
    min_ring: float = mm(0.3, "Smallest ridge ring left around a hole.", ge=0.0, le=5)
    jumper_pad: float = mm(2.2, "Pad diameter at jumper-wire holes.", ge=0.5, le=20)
    jumper_drill: float = mm(0.8, "Drill (before compensation) for jumper-wire holes.", ge=0.2, le=5)
    via_pad: float = mm(2.2, "Pad diameter, on both plates, at bridges (wire through a hole, soldered both "
                             "sides).", ge=0.5, le=20)
    via_drill: float = mm(0.8, "Drill (before compensation) for bridge holes; fits a lead offcut.", ge=0.2, le=5)
    smd_min_pitch: float = mm(2.0, "SMD parts with a finer pad pitch are reported as unsupported.", ge=0.1)
    regenerate_pads: bool = Field(True, description="Replace footprint pads with tape-friendly pads when routing.")
    arc_tolerance: float = mm(0.02, "Max chord error when turning arcs into segments.", ge=0.001, le=1)


class Electrical(_Section):
    """Rough electrical estimate of the taped traces, and warnings where a normal PCB would do better.
    Changes no geometry. Current capacity follows IPC-2221 (external layers), derated for the plastic."""
    max_temp_rise: float = Field(10.0, gt=0, le=100, json_schema_extra={"unit": "K"},
                                 description="Temperature rise a trace may reach at its rated current (10 K is "
                                             "the usual design value).")
    ambient: float = Field(25.0, ge=-40, le=100, json_schema_extra={"unit": "C"},
                           description="Ambient temperature the board works in.")
    substrate_max_temp: float = Field(
        55.0, ge=30, le=300, json_schema_extra={"unit": "C"},
        description="Temperature at which the printed plastic starts to soften (PLA ~55, PETG ~75, ABS/ASA ~95). "
                    "Traces must stay below it; reflow and hot air are impossible.")
    plastic_derating: float = Field(
        0.75, gt=0, le=1, description="Factor on the IPC-2221 current: the formula assumes FR-4, and printed "
                                      "plastic carries heat away less well. A rough guess until measured.")
    net_currents: dict[str, float] = Field(
        default_factory=dict, json_schema_extra={"unit": "A"},
        description="Expected current per net, e.g. {\"+5V\" = 1.5, \"GND\" = 1.5}. Names may use * and ?. "
                    "Nets above their estimated capacity get a warning.")
    max_voltage: float | None = Field(
        None, ge=0, le=10000, json_schema_extra={"unit": "V"},
        description="Highest voltage between any two nets. Empty = not checked. When set, the gaps are "
                    "checked against IPC-2221B (external, uncoated).")
    max_drop: float = Field(0.1, gt=0, le=100, json_schema_extra={"unit": "V"},
                            description="Largest acceptable voltage drop along a net with an expected current.")
    power_net_pattern: str = Field(
        r"(?i)^/?(\+?\d+V\d*|\+?\d+V\d*_.*|VCC.*|VDD.*|VIN.*|VBAT.*|VBUS.*|VSS.*|V\+|V-|[ADP]?GND.*|PWR.*|"
        r"\+?VS|VSUPPLY.*)$",
        description="Regular expression for power and ground nets; the report lists their capacity.")
    fast_net_pattern: str = Field(
        r"(?i)(USB|^/?D[+-]$|^/?D[PM]$|CLK|SCK$|XTAL|OSC|ETH|HDMI|LVDS|MIPI|RF|^/?ANT)",
        description="Regular expression for nets that may carry fast signals; they get a warning (no ground "
                    "plane, no controlled impedance).")
    hot_part_pattern: str = Field(
        r"(?i)(TO-?220|TO-?247|TO-?3P|TO-?263|TO-?252|D2PAK|DPAK|Heatsink)",
        description="Regular expression on footprint names of parts that can run hot (power packages).")
    tombstone_ratio: float = Field(
        2.5, gt=1, le=100, description="Two-pad SMD parts whose pads have more than this ratio of copper area "
                                       "nearby are flagged: uneven heating lifts one end (tombstoning).")
    tombstone_radius: float = mm(3.0, "Radius around each SMD pad in which copper area is compared.", ge=0.5, le=20)


class Placement(_Section):
    """How parts are spread out to make room for wide traces."""
    mode: Literal["keep", "expand"] = Field("expand", description="'keep' = original positions only.")
    snap: float = mm(2.54, "Pin 1 of every rigid group snaps to this grid (0 = off).", ge=0)
    part_margin: float = mm(1.27, "Extra space added around every part's courtyard.", ge=0)
    scale_step: float = Field(0.08, ge=0.01, le=1, description="Spacing growth per retry (fraction).")
    max_scale: float = Field(2.5, ge=1, le=10, description="Largest spacing factor tried.")
    auto_group_connectors: bool = Field(
        True, description="Lock nearby connectors whose pads share a 10 mil lattice into one rigid group.")
    group_lattice: float = mm(0.254, "Lattice used to decide that connectors belong together.", ge=0.001)
    group_max_distance: float = mm(25.0, "Connectors further apart than this are not grouped.", ge=0)
    rigid_groups: list[list[str]] = Field(
        default_factory=list, description="Extra rigid groups as lists of references, e.g. [[\"J1\",\"J2\"]].")
    no_group: list[str] = Field(default_factory=list, description="References never auto-grouped.")
    spread_tight_pitch: bool = Field(
        True, description="Spread small in-line leaded parts (<= 4 pins, e.g. TO-92 at 1.27 mm) to the "
                          "spread pitch; the legs get bent to fit. Connectors and DIPs are never changed.")
    spread_pitch: float = mm(2.54, "Pitch used when spreading tight in-line parts.", ge=1)
    try_original_first: bool = Field(
        True, description="Route the parts where the design put them before spreading anything; keep that "
                          "placement when everything connects.")
    keep_outline: Literal["auto", "yes", "no"] = Field(
        "auto", description="Original board outline while spreading parts. 'auto': keep it while every pad "
                            "fits inside, grow the board after that; if locked connectors frame the board "
                            "(shields) never leave it. 'yes': never leave it. 'no': always size the board "
                            "to the parts.")


class Route(_Section):
    """The router (one or two copper sides)."""
    mode: Literal["auto", "as-is", "reroute"] = Field(
        "auto", description="'as-is' = use the design's tracks; 'reroute' = route from the netlist; "
                            "'auto' = as-is when the existing copper already meets the rules, else reroute.")
    layer: Literal["auto", "F.Cu", "B.Cu"] = Field("auto", description="Copper layer used in as-is mode.")
    grid: float = mm(0.635, "Routing lattice pitch (2.54/4 keeps header pins on nodes).", ge=0.1, le=5)
    diagonal: bool = Field(True, description="Allow 45 degree segments.")
    allow_jumpers: bool | None = Field(
        None, description="Use jumper wires on the component side. Empty = yes for one plate, no for two "
                          "(bridges between the plates do that job).")
    jumper_spans: list[float] = Field(default_factory=lambda: [5.08, 7.62, 10.16, 12.7, 15.24, 20.32],
                                      description="Allowed jumper lengths (mm), straight, along the axes.",
                                      json_schema_extra={"unit": "mm"})
    jumper_cost: float = mm(40.0, "Cost of one jumper, in mm of trace.", ge=0)
    jumper_over_parts: bool = Field(False, description="Allow jumper wires to run under part bodies (courtyards).")
    via_cost: float = mm(30.0, "Cost of one bridge between the plates, in mm of trace.", ge=0)
    top_joints: Literal["exposed", "all", "none"] = Field(
        "exposed", description="Pins where copper on the component side may join (soldered on that side too). "
                               "'exposed' = pins outside the part's body outline (KiCad Fab layer); pins "
                               "under a body, or of parts without a closed body outline, change sides "
                               "through bridges instead.")
    top_join_cost: float = mm(5.0, "Cost of one component-side solder joint, in mm of trace.", ge=0)
    top_joint_parts: list[str] = Field(default_factory=list,
                                       description="References whose pins always allow component-side joints.")
    no_top_joint_parts: list[str] = Field(default_factory=list,
                                          description="References whose pins never allow component-side joints.")
    reuse_tracks: bool = Field(True, description="Keep the design's own tracks (widened to the trace width) for "
                                                 "every net where they meet the rules; route only the rest.")
    hint_factor: float = Field(0.6, ge=0.05, le=1, description="Cost factor along a net's original tracks "
                               "when it is re-routed (lower = follow the designer's paths more closely).")
    soft_clearance_cost: float = Field(3.0, ge=0, description="Cost multiplier inside the soft clearance band.")
    bend_cost: float = mm(1.0, "Cost of a direction change, in mm of trace.", ge=0)
    escape_radius: float = mm(3.5, "Around pads of nets not yet routed, other traces pay extra (keeps exits free).",
                              ge=0)
    escape_cost: float = Field(1.5, ge=0, description="Extra cost per mm inside an escape zone.")
    trap_radius: float = mm(6.5, "Escape zone used, in later passes, round pads that failed or needed a jumper.",
                            ge=0)
    trap_cost: float = Field(4.0, ge=0, description="Extra cost per mm inside a trap zone.")
    search_margin: float = mm(12.0, "The search window around each connection.", ge=0)
    exit_length: float = mm(8.0, "Longest straight exit from a pad centre to the routing lattice.", ge=0.5)
    ripup_rounds: int = Field(3, ge=0, le=50, description="Rounds of targeted rip-up and reroute for pads "
                                                          "left unconnected (0 = off).")
    ripup_radius: float = mm(8.0, "How far from a stuck pad to look for the traces walling it in.", ge=1)
    passes: int = Field(4, ge=1, le=100, description="Rip-up and reroute passes.")
    seed: int = Field(1, description="Seed for any randomised ordering (runs are deterministic).")


class Text(_Section):
    """Engraved labels."""
    guide: bool = Field(True, description="Engrave part outlines and references on the component side "
                                          "(two plates: into the top plate between the ridges).")
    height: float = mm(3.5, "Cap height of engraved references.", ge=1)
    stroke: float = mm(0.6, "Stroke width of engraved lines.", ge=0.2)
    depth: float = mm(0.4, "Engraving depth.", ge=0.1)


class Output(_Section):
    """Files written by a run."""
    stl: bool = Field(True, description="Write the printable STL files.")
    svg: bool = Field(True, description="Write SVG drawings: plates, vinyl-cutter templates, component guide.")
    report: bool = Field(True, description="Write report.md and report.json (rules, hand wires, continuity list).")
    preview: bool = Field(True, description="Write the offline 3D preview (preview/viewer.html).")


class Gui(_Section):
    """The local app (`tapetrace gui`). Does not change any output."""
    max_upload_mb: float = Field(50.0, ge=1, le=2000, json_schema_extra={"unit": "MB"},
                                 description="Largest board file the app accepts.")
    keep_runs: int = Field(10, ge=1, le=1000, description="Finished runs kept in the cache folder; older ones "
                                                          "are deleted when a new run starts.")
    heartbeat_s: float = Field(5.0, ge=1, le=600, json_schema_extra={"unit": "s"},
                               description="How often the open window tells the app it is still there.")
    idle_timeout_s: float = Field(60.0, ge=5, le=86400, json_schema_extra={"unit": "s"},
                                  description="The app quits this long after its window was closed, "
                                              "unless a run is still going.")
    poll_ms: int = Field(500, ge=100, le=10000, json_schema_extra={"unit": "ms"},
                         description="How often the window asks for run progress.")


class Config(_Section):
    printer: Printer = Field(default_factory=Printer)
    process: Process = Field(default_factory=Process)
    copper: Copper = Field(default_factory=Copper)
    electrical: Electrical = Field(default_factory=Electrical)
    placement: Placement = Field(default_factory=Placement)
    route: Route = Field(default_factory=Route)
    text: Text = Field(default_factory=Text)
    output: Output = Field(default_factory=Output)
    gui: Gui = Field(default_factory=Gui)

    # ---- derived values -------------------------------------------------------------------
    def layers(self, h: float) -> float:
        """Round a height to whole layers (at least one)."""
        lh = self.printer.layer_height
        return max(1, math.floor(h / lh + 0.5 + 1e-9)) * lh

    @property
    def two_sided(self) -> bool:
        return self.process.sides == 2

    @property
    def base_thickness(self) -> float:
        b = self.process.base_thickness
        return b if b is not None else (1.0 if self.two_sided else 1.2)

    @property
    def base_h(self) -> float:
        return self.layers(self.base_thickness)

    @property
    def plate_h(self) -> float:
        return self.base_h + self.ridge_h

    @property
    def total_h(self) -> float:
        """Thickness at the pads: one plate, or both glued plates."""
        return self.plate_h * self.process.sides

    @property
    def jumpers_on(self) -> bool:
        j = self.route.allow_jumpers
        return (not self.two_sided) if j is None else j

    @property
    def ridge_h(self) -> float:
        return self.layers(self.process.raise_height)

    def hole_d(self, drill: float) -> float:
        return max(self.printer.min_hole, drill + self.printer.hole_compensation)

    def hole_reach(self, drill: float) -> float:
        """Radius to the corners of the printed polygon hole for this drill."""
        return self.hole_d(drill) / 2 / math.cos(math.pi / self.printer.hole_sides)

    def rounding_notes(self) -> list[str]:
        notes = []
        for name, want, got in (("process.base_thickness", self.base_thickness, self.base_h),
                                ("process.raise_height", self.process.raise_height, self.ridge_h)):
            if abs(want - got) > 1e-6:
                notes.append(f"{name} {want:g} rounded to {got:g} ({self.printer.layer_height:g} mm layers)")
        return notes


def _parse_value(text: str) -> Any:
    try:
        return tomllib.loads(f"v = {text}")["v"]
    except tomllib.TOMLDecodeError:
        return text  # bare word -> string


def apply_override(data: dict, dotted: str) -> None:
    if "=" not in dotted:
        raise ValueError(f"--set needs key=value, got {dotted!r}")
    key, val = dotted.split("=", 1)
    parts = key.strip().split(".")
    cur = data
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = _parse_value(val.strip())


def load_config(path: str | Path | None = None, overrides: list[str] | None = None) -> Config:
    data: dict = {}
    if path:
        with open(path, "rb") as f:
            data = json.load(f) if str(path).lower().endswith(".json") else tomllib.load(f)
    for o in overrides or []:
        apply_override(data, o)
    return Config.model_validate(data)


def schema_json() -> str:
    return json.dumps(Config.model_json_schema(), indent=2)
