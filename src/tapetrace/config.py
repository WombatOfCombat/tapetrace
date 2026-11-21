"""Every tunable number lives here. Units are millimetres unless a field says otherwise.

The tree is a pydantic model so a future front end can read the JSON Schema (`tapetrace schema`)
and build its controls from the descriptions, units and limits.
"""
from __future__ import annotations

import math
import json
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
    hole_sides: int = Field(8, ge=3, le=128,
                            description="Polygon sides for holes (polyhole: the inscribed circle is the size).")


class Process(_Section):
    """The physical board and the tape process."""
    base_thickness: float = mm(1.2, "Plate thickness under the ridges.", ge=0.2, le=20)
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


class Copper(_Section):
    """Ridge (copper) geometry rules."""
    trace_width: float = mm(1.7, "Ridge width of a trace.", ge=0.3, le=10)
    clearance: float = mm(0.8, "Preferred gap between ridges of different nets (soft; min_gap is the hard limit).",
                          ge=0.2, le=10)
    pad_max: float = mm(2.6, "Largest pad diameter. Pads shrink where neighbours are closer.", ge=0.5, le=20)
    min_ring: float = mm(0.3, "Smallest ridge ring left around a hole.", ge=0.0, le=5)
    jumper_pad: float = mm(2.2, "Pad diameter at jumper-wire holes.", ge=0.5, le=20)
    jumper_drill: float = mm(0.8, "Drill (before compensation) for jumper-wire holes.", ge=0.2, le=5)
    smd_min_pitch: float = mm(2.0, "SMD parts with a finer pad pitch are reported as unsupported.", ge=0.1)
    regenerate_pads: bool = Field(True, description="Replace footprint pads with tape-friendly pads when routing.")
    arc_tolerance: float = mm(0.02, "Max chord error when turning arcs into segments.", ge=0.001, le=1)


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
    keep_outline: Literal["auto", "yes", "no"] = Field(
        "auto", description="Original board outline while spreading parts. 'auto': keep it while every pad "
                            "fits inside, grow the board after that; if locked connectors frame the board "
                            "(shields) never leave it. 'yes': never leave it. 'no': always size the board "
                            "to the parts.")


class Route(_Section):
    """The single-layer router."""
    mode: Literal["auto", "as-is", "reroute"] = Field(
        "auto", description="'as-is' = use the design's tracks; 'reroute' = route from the netlist; "
                            "'auto' = as-is when the existing copper already meets the rules, else reroute.")
    layer: Literal["auto", "F.Cu", "B.Cu"] = Field("auto", description="Copper layer used in as-is mode.")
    grid: float = mm(0.635, "Routing lattice pitch (2.54/4 keeps header pins on nodes).", ge=0.1, le=5)
    diagonal: bool = Field(True, description="Allow 45 degree segments.")
    allow_jumpers: bool = Field(True, description="Use jumper wires for connections that cannot be routed.")
    jumper_spans: list[float] = Field(default_factory=lambda: [5.08, 7.62, 10.16, 12.7, 15.24, 20.32],
                                      description="Allowed jumper lengths (mm), straight, along the axes.",
                                      json_schema_extra={"unit": "mm"})
    jumper_cost: float = mm(40.0, "Cost of one jumper, in mm of trace.", ge=0)
    jumper_over_parts: bool = Field(False, description="Allow jumper wires to run under part bodies (courtyards).")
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
    guide: bool = Field(True, description="Engrave part outlines and references on the component side.")
    height: float = mm(3.5, "Cap height of engraved references.", ge=1)
    stroke: float = mm(0.6, "Stroke width of engraved lines.", ge=0.2)
    depth: float = mm(0.4, "Engraving depth.", ge=0.1)


class Output(_Section):
    stl: bool = True
    svg: bool = True
    report: bool = True
    preview: bool = True


class Config(_Section):
    printer: Printer = Field(default_factory=Printer)
    process: Process = Field(default_factory=Process)
    copper: Copper = Field(default_factory=Copper)
    placement: Placement = Field(default_factory=Placement)
    route: Route = Field(default_factory=Route)
    text: Text = Field(default_factory=Text)
    output: Output = Field(default_factory=Output)

    # ---- derived values -------------------------------------------------------------------
    def layers(self, h: float) -> float:
        """Round a height to whole layers (at least one)."""
        lh = self.printer.layer_height
        return max(1, math.floor(h / lh + 0.5 + 1e-9)) * lh

    @property
    def base_h(self) -> float:
        return self.layers(self.process.base_thickness)

    @property
    def ridge_h(self) -> float:
        return self.layers(self.process.raise_height)

    def hole_d(self, drill: float) -> float:
        return max(self.printer.min_hole, drill + self.printer.hole_compensation)

    def hole_reach(self, drill: float) -> float:
        """Radius to the corners of the printed polygon hole for this drill."""
        import math
        return self.hole_d(drill) / 2 / math.cos(math.pi / self.printer.hole_sides)

    def rounding_notes(self) -> list[str]:
        notes = []
        for name, want, got in (("process.base_thickness", self.process.base_thickness, self.base_h),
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
            data = tomllib.load(f)
    for o in overrides or []:
        apply_override(data, o)
    return Config.model_validate(data)


def schema_json() -> str:
    return json.dumps(Config.model_json_schema(), indent=2)
