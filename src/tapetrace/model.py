"""Format-independent board model. Every reader produces this; everything else consumes it.

Coordinates are KiCad's: millimetres, x to the right, y DOWN, seen from the front (F) side.
Angles are degrees, counter-clockwise as seen on screen.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

PadKind = Literal["tht", "smd", "npth"]


def rot(x: float, y: float, deg: float) -> tuple[float, float]:
    """Rotate a point counter-clockwise on screen (KiCad, y down)."""
    if deg == 0:
        return x, y
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return x * c + y * s, -x * s + y * c


@dataclass
class Pad:
    number: str
    kind: PadKind
    lx: float                    # position in the footprint frame (unrotated)
    ly: float
    rel_angle: float             # pad angle relative to the footprint
    shape: str                   # circle, rect, oval, roundrect, trapezoid, custom, ...
    size: tuple[float, float]
    drill: tuple[float, float] | None = None   # (w, h); w == h for a round drill
    drill_offset: tuple[float, float] = (0.0, 0.0)  # in the pad frame
    net: str | None = None
    layers: tuple[str, ...] = ()
    local_poly: BaseGeometry | None = None     # exact copper shape in the pad frame (as-is mode)
    key: str = ""                              # unique within the part (number, or number#k if repeated)
    covered: bool = True                       # under the part body (Fab outline); True when unknown
    # filled in by Component.place()
    x: float = 0.0
    y: float = 0.0
    angle: float = 0.0

    @property
    def has_hole(self) -> bool:
        return self.drill is not None and self.kind in ("tht", "npth")

    @property
    def hole_center(self) -> tuple[float, float]:
        ox, oy = rot(*self.drill_offset, self.angle)
        return self.x + ox, self.y + oy

    def on_layer(self, layer: str) -> bool:
        side = layer.split(".")[0]
        return any(lay in (layer, "*.Cu", f"{side}&*.Cu") or lay == "F&B.Cu" for lay in self.layers)


@dataclass
class Component:
    ref: str
    footprint: str
    x: float
    y: float
    angle: float
    side: Literal["F", "B"]
    pads: list[Pad] = field(default_factory=list)
    courtyard_local: BaseGeometry | None = None   # in the footprint frame
    body_local: BaseGeometry | None = None        # closed Fab outline (part body), footprint frame
    value: str = ""
    virtual: bool = False         # e.g. jumper wires created by the router
    smd: bool = False

    def place(self, x: float | None = None, y: float | None = None, angle: float | None = None) -> None:
        if x is not None:
            self.x = x
        if y is not None:
            self.y = y
        if angle is not None:
            self.angle = angle
        for p in self.pads:
            dx, dy = rot(p.lx, p.ly, self.angle)
            p.x, p.y = self.x + dx, self.y + dy
            p.angle = (self.angle + p.rel_angle) % 360

    def assign_keys(self) -> None:
        """Pad numbers can repeat (shield tabs) or be empty (mechanical pads); give each a unique key."""
        counts: dict[str, int] = {}
        for p in self.pads:
            counts[p.number] = counts.get(p.number, 0) + 1
        seen: dict[str, int] = {}
        for p in self.pads:
            if counts[p.number] == 1 and p.number:
                p.key = p.number
            else:
                seen[p.number] = seen.get(p.number, 0) + 1
                p.key = f"{p.number or 'pad'}#{seen[p.number]}"

    def to_board(self, geom: BaseGeometry) -> BaseGeometry:
        from shapely import affinity
        g = affinity.rotate(geom, -self.angle, origin=(0, 0))   # y-down: screen CCW = math CW
        return affinity.translate(g, self.x, self.y)

    @property
    def courtyard(self) -> BaseGeometry | None:
        return self.to_board(self.courtyard_local) if self.courtyard_local is not None else None

    @property
    def body(self) -> BaseGeometry | None:
        return self.to_board(self.body_local) if self.body_local is not None else None

    def mark_covered(self) -> None:
        """A pad is exposed (can be soldered on the body side) when its hole lies outside the body."""
        from shapely.geometry import Point
        for p in self.pads:
            if self.body_local is None:
                p.covered = True
                continue
            ox, oy = rot(*p.drill_offset, p.rel_angle)
            p.covered = bool(self.body_local.buffer(1e-3).contains(Point(p.lx + ox, p.ly + oy)))

    @property
    def tht_pads(self) -> list[Pad]:
        return [p for p in self.pads if p.kind == "tht"]


@dataclass
class Track:
    net: str | None
    layer: str
    width: float
    points: list[tuple[float, float]]   # polyline (arcs already turned into segments)


@dataclass
class Via:
    x: float
    y: float
    size: float
    drill: float
    net: str | None


@dataclass
class Zone:
    net: str | None
    layer: str
    poly: BaseGeometry                  # filled copper


@dataclass
class Board:
    source: str = ""
    version: str = ""
    components: list[Component] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    zones: list[Zone] = field(default_factory=list)
    outline: Polygon | None = None      # board shape incl. cutouts (holes)
    holes: list[tuple[float, float, float]] = field(default_factory=list)  # free drills (x, y, d)
    warnings: list[str] = field(default_factory=list)

    def pads(self):
        for c in self.components:
            yield from ((c, p) for p in c.pads)

    def nets(self) -> dict[str, list[tuple[Component, Pad]]]:
        out: dict[str, list] = {}
        for c, p in self.pads():
            if p.net and p.kind != "npth":
                out.setdefault(p.net, []).append((c, p))
        return out

    def component(self, ref: str) -> Component | None:
        return next((c for c in self.components if c.ref == ref), None)
