"""The finished 2D result of either mode, in the KiCad frame."""
from __future__ import annotations

from dataclasses import dataclass, field

from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from .model import Board


@dataclass
class Jumper:
    net: str
    a: tuple[float, float]
    b: tuple[float, float]

    @property
    def length(self) -> float:
        return ((self.a[0] - self.b[0]) ** 2 + (self.a[1] - self.b[1]) ** 2) ** 0.5


@dataclass
class Bridge:
    """Wire through a hole joining the two plates' copper (soldered on both sides)."""
    net: str
    x: float
    y: float


@dataclass
class Hole:
    x: float
    y: float
    poly: BaseGeometry          # printed shape (compensated)
    label: str                  # e.g. "U1.3"
    plated: bool = True         # False = mounting hole (no ridge ring expected)


@dataclass
class Layout:
    board: Board
    mode: str                                   # "as-is" | "reroute"
    outline: Polygon
    copper: dict[str, BaseGeometry]             # net -> ridge copper on the solder side (bottom plate)
    holes: list[Hole] = field(default_factory=list)
    jumpers: list[Jumper] = field(default_factory=list)
    pad_net: dict[str, str] = field(default_factory=dict)     # "U1.3" -> net
    pad_xy: dict[str, tuple[float, float]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    traces: dict = field(default_factory=dict)                 # net -> [polyline, ...] (reroute mode)
    sides: int = 1
    copper_top: dict[str, BaseGeometry] = field(default_factory=dict)   # component side (top plate)
    bridges: list[Bridge] = field(default_factory=list)
    top_joints: list[str] = field(default_factory=list)       # pads soldered on the component side too
    kept_nets: list[str] = field(default_factory=list)        # nets whose original tracks were kept

    def plate_copper(self, layer: int) -> dict[str, BaseGeometry]:
        return self.copper if layer == 0 else self.copper_top
