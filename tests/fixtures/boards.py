"""Synthetic KiCad 10-style boards for tests. Positions in mm, KiCad frame (y down)."""
from __future__ import annotations

from dataclasses import dataclass, field

P = 2.54


@dataclass
class FP:
    ref: str
    lib: str
    x: float
    y: float
    angle: float = 0.0
    pads: list = field(default_factory=list)   # (num, lx, ly, drill, size, net)
    court: tuple | None = None                 # (x0, y0, x1, y1) local
    side: str = "F"
    fab: tuple | None = None                   # body outline (x0, y0, x1, y1) local, on the Fab layer


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def fp_text(f: FP) -> str:
    lay = f"{f.side}.Cu"
    out = [f"\t(footprint {_q(f.lib)}", f"\t\t(layer {_q(lay)})", f"\t\t(at {f.x:g} {f.y:g} {f.angle:g})",
           f'\t\t(property "Reference" {_q(f.ref)} (at 0 -3 {f.angle:g}) (layer "{f.side}.SilkS"))',
           f'\t\t(property "Value" {_q(f.lib.split(":")[-1])} (at 0 3 {f.angle:g}) (layer "{f.side}.Fab"))',
           "\t\t(attr through_hole)"]
    if f.court:
        x0, y0, x1, y1 = f.court
        out.append(f'\t\t(fp_rect (start {x0:g} {y0:g}) (end {x1:g} {y1:g}) (stroke (width 0.05) (type solid)) '
                   f'(fill no) (layer "{f.side}.CrtYd"))')
    if f.fab:
        x0, y0, x1, y1 = f.fab
        out.append(f'\t\t(fp_rect (start {x0:g} {y0:g}) (end {x1:g} {y1:g}) (stroke (width 0.1) (type solid)) '
                   f'(fill no) (layer "{f.side}.Fab"))')
    for num, lx, ly, drill, size, net in f.pads:
        shape = "rect" if str(num) == "1" else "circle"
        net_s = f" (net {_q(net)})" if net else ""
        out.append(f'\t\t(pad {_q(str(num))} thru_hole {shape} (at {lx:g} {ly:g} {f.angle:g}) (size {size:g} {size:g}) '
                   f'(drill {drill:g}) (layers "*.Cu" "*.Mask"){net_s})')
    out.append("\t)")
    return "\n".join(out)


def board_text(fps: list[FP], outline: tuple | None = None, tracks=(), vias=()) -> str:
    """tracks: (net, layer, width, [(x, y), ...]); vias: (x, y, size, drill, net)."""
    out = ["(kicad_pcb", "\t(version 20260206)", '\t(generator "tapetrace-tests")',
           '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))']
    nets = sorted({p[5] for f in fps for p in f.pads if p[5]})
    out += [f"\t(net {_q(n)})" for n in nets]
    out += [fp_text(f) for f in fps]
    for net, layer, width, pts in tracks:
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            out.append(f'\t(segment (start {x0:g} {y0:g}) (end {x1:g} {y1:g}) (width {width:g}) '
                       f'(layer {_q(layer)}) (net {_q(net)}))')
    for x, y, size, drill, net in vias:
        out.append(f'\t(via (at {x:g} {y:g}) (size {size:g}) (drill {drill:g}) (layers "F.Cu" "B.Cu") '
                   f'(net {_q(net)}))')
    if outline:
        x0, y0, x1, y1 = outline
        out.append(f'\t(gr_rect (start {x0:g} {y0:g}) (end {x1:g} {y1:g}) (stroke (width 0.1) (type solid)) '
                   f'(fill no) (layer "Edge.Cuts"))')
    out.append(")")
    return "\n".join(out) + "\n"


# ---- parts ------------------------------------------------------------------------------------------
def header(ref, x, y, nets, rows=1, angle=0.0, drill=1.0, lib="Connector_PinHeader_2.54mm:PinHeader"):
    """nets: list per pin, pin 1 first; rows=2 -> odd pins in row 0, even in row 1 (KiCad numbering)."""
    pads = []
    n = len(nets)
    for i, net in enumerate(nets):
        if rows == 1:
            lx, ly = 0.0, i * P
        else:
            lx, ly = (i % 2) * P, (i // 2) * P
        pads.append((i + 1, lx, ly, drill, 1.7, net))
    xs = [p[1] for p in pads]
    ys = [p[2] for p in pads]
    court = (min(xs) - 1.5, min(ys) - 1.5, max(xs) + 1.5, max(ys) + 1.5)
    fab = (min(xs) - 1.27, min(ys) - 1.27, max(xs) + 1.27, max(ys) + 1.27)   # plastic body over every pin
    return FP(ref, f"{lib}_{rows}x{n // rows:02d}", x, y, angle, pads, court, fab=fab)


def dip(ref, x, y, nets, angle=0.0, row=7.62):
    n = len(nets)
    half = n // 2
    pads = []
    for i, net in enumerate(nets):
        if i < half:
            lx, ly = 0.0, i * P
        else:
            lx, ly = row, (n - 1 - i) * P
        pads.append((i + 1, lx, ly, 0.8, 1.6, net))
    return FP(ref, f"Package_DIP:DIP-{n}_W7.62mm", x, y, angle, pads, (-1.5, -1.5, row + 1.5, (half - 1) * P + 1.5),
              fab=(0.635, -1.27, row - 0.635, (half - 1) * P + 1.27))      # legs stick out of the body


def two_pin(ref, x, y, a, b, pitch=10.16, angle=0.0, lib="Resistor_THT:R_Axial", size=1.6):
    return FP(ref, lib, x, y, angle, [(1, 0, 0, 0.8, size, a), (2, pitch, 0, 0.8, size, b)],
              (-1.2, -1.5, pitch + 1.2, 1.5), fab=(pitch / 2 - 3.15, -1.25, pitch / 2 + 3.15, 1.25))


def nano(ref, x, y, nets_left, nets_right, angle=0.0):
    """Arduino Nano: 2 x 15 pins, rows 15.24 mm apart. pins 1..15 left (top->bottom), 16..30 right (bottom->top)."""
    pads = []
    for i, net in enumerate(nets_left):
        pads.append((i + 1, 0.0, i * P, 1.0, 1.7, net))
    for i, net in enumerate(nets_right):
        pads.append((16 + i, 15.24, (14 - i) * P, 1.0, 1.7, net))
    return FP(ref, "Module:Arduino_Nano", x, y, angle, pads, (-1.5, -2.5, 16.74, 14 * P + 2.5),
              fab=(-1.27, -2.0, 16.51, 14 * P + 2.0))


# ---- boards -----------------------------------------------------------------------------------------
def two_pin_board() -> str:
    return board_text([two_pin("R1", 10, 10, "A", "B"), two_pin("R2", 10, 30, "A", "B", angle=0)],
                      (0, 0, 40, 40))


def interleaved_board() -> str:
    """1x4 header against the top edge with nets A B A B: needs exactly one jumper."""
    h = header("J1", 10, 3.4, ["A", "B", "A", "B"], angle=90)   # horizontal row along the edge
    return board_text([h], (0, 0, 30, 25))


def fanout_board() -> str:
    h = header("J1", 20, 10, [f"S{i}" for i in range(8)])
    rs = [two_pin(f"R{i}", 40, 6 + i * 6, f"S{i}", "GND") for i in range(8)]
    g = header("J2", 70, 25, ["GND"])
    return board_text([h, *rs, g], (0, 0, 80, 60))


def nano_carrier() -> str:
    left = ["D13", "3V3", "AREF", "A0", "A1", "A2", "A3", "A4", "A5", "A6", "A7", "5V", "RST", "GND", "VIN"]
    right = ["D12", "D11", "D10", "D9", "D8", "D7", "D6", "D5", "D4", "D3", "D2", "GND", "RST2", "RX", "TX"]
    # pin 16 (right, bottom) = TX ... pin 30 (right, top) = D12 in real life; order here: index 0 -> pin 16
    right = list(reversed(right))
    u1 = nano("A1", 30, 20, left, right)
    u2 = dip("U1", 70, 25, ["GND", "TRIG", "OUT", "5V", "CV", "TRIG", "DIS", "5V"])
    parts = [u1, u2,
             two_pin("R1", 60, 50, "5V", "DIS"),
             two_pin("R2", 60, 56, "DIS", "TRIG"),
             FP("C1", "Capacitor_THT:C_Disc", 85, 50, 0, [(1, 0, 0, 0.8, 1.6, "TRIG"), (2, 5.08, 0, 0.8, 1.6, "GND")],
                (-1.5, -1.5, 6.6, 1.5)),
             FP("C2", "Capacitor_THT:C_Disc", 85, 56, 0, [(1, 0, 0, 0.8, 1.6, "CV"), (2, 5.08, 0, 0.8, 1.6, "GND")],
                (-1.5, -1.5, 6.6, 1.5)),
             two_pin("R3", 60, 15, "OUT", "LEDA"),
             FP("D1", "LED_THT:LED_D5.0mm", 85, 15, 0, [(1, 0, 0, 0.9, 1.8, "GND"), (2, 2.54, 0, 0.9, 1.8, "LEDA")],
                (-2, -3, 4.6, 3)),
             two_pin("R4", 60, 9, "OUT", "D2"),
             FP("RV1", "Potentiometer_THT:Pot", 10, 30, 0,
                [(1, 0, 0, 1.0, 1.8, "5V"), (2, 0, 2.54, 1.0, 1.8, "A0"), (3, 0, 5.08, 1.0, 1.8, "GND")],
                (-3, -2, 3, 7)),
             header("J1", 10, 50, ["5V", "GND", "D3", "A1"])]
    return board_text(parts, (0, 0, 100, 70))


def tracked_board(clean: bool = False) -> str:
    """A routed two-layer board with tape-width tracks. Not clean: net C is drawn across net B."""
    tb = FP("J1", "TerminalBlock:TB_1x03_P5.08mm", 10, 10, 0,
            [(1, 0, 0, 1.0, 2.6, "A"), (2, 0, 5.08, 1.0, 2.6, "B"), (3, 0, 10.16, 1.0, 2.6, "C")],
            (-3, -3, 3, 13.16), fab=(-2.8, -2.8, 2.8, 12.96))
    parts = [tb, two_pin("R1", 30, 10, "A", "X", size=2.4), two_pin("R2", 30, 20, "B", "Y", size=2.4),
             two_pin("R3", 30, 30, "C", "Y", size=2.4)]
    c_path = [(10, 20.16), (10, 26), (14, 30), (30, 30)] if clean else [(10, 20.16), (19, 20.16), (19, 30), (30, 30)]
    tracks = [("A", "B.Cu", 1.7, [(10, 10), (30, 10)]),
              ("B", "B.Cu", 1.7, [(10, 15.08), (16, 15.08), (21, 20), (30, 20)]),
              ("C", "B.Cu", 1.7, c_path),
              ("Y", "B.Cu", 1.7, [(40.16, 20), (48, 20)]),
              ("Y", "F.Cu", 1.7, [(48, 20), (48, 30), (40.16, 30)])]
    return board_text(parts, (0, 0, 60, 40), tracks, [(48, 20, 2.4, 0.8, "Y")])


def tracked_clean_board() -> str:
    return tracked_board(clean=True)


def back_side_socket_board() -> str:
    """A header on top wired to a 1x3 socket on the back (B.Cu): the socket's body covers its pins on the
    bottom plate, so its joints (and pads) belong on the top plate."""
    top = header("J1", 10, 8, ["A", "B", "C"])
    back = header("J2", 30, 8, ["A", "B", "C"])
    back.side = "B"
    return board_text([top, back], (0, 0, 40, 25))

UNO_TOP_10 = ["SCL", "SDA", "AREF", "GND", "D13", "D12", "D11", "D10", "D9", "D8"]
UNO_TOP_8 = ["D7", "D6", "D5", "D4", "D3", "D2", "D1", "D0"]
UNO_POWER = ["NC", "IOREF", "RESET", "3V3", "5V", "GND", "GND2", "VIN"]
UNO_ANALOG = ["A0", "A1", "A2", "A3", "A4", "A5"]


def uno_headers(extra: bool = True) -> list[FP]:
    """Uno R3 shield headers (mil positions converted), 160 mil gap between D7 and D8."""
    mil = 0.0254
    top_y, bot_y = 100.0 - 2000 * mil, 100.0 - 100 * mil   # KiCad y down: board bottom edge at y=100
    j1 = header("J1", 0, 0, UNO_TOP_10, angle=90)     # angle 90 -> pins run +x? (rot: (0,ly) -> (ly,0)?)
    j1.x, j1.y = 50 + 740 * mil, top_y
    j2 = header("J2", 50 + 1800 * mil + 160 * mil, top_y, UNO_TOP_8, angle=90)
    j3 = header("J3", 50 + 1100 * mil, bot_y, UNO_POWER, angle=90)
    j4 = header("J4", 50 + 1900 * mil, bot_y, UNO_ANALOG, angle=90)
    return [j1, j2, j3, j4]


def uno_shield() -> str:
    hs = uno_headers()
    parts = hs + [two_pin("R1", 70, 70, "D9", "LEDA"),
                  FP("D1", "LED_THT:LED_D5.0mm", 95, 70, 0, [(1, 0, 0, 0.9, 1.8, "GND"), (2, 2.54, 0, 0.9, 1.8, "LEDA")],
                     (-2, -3, 4.6, 3)),
                  FP("RV1", "Potentiometer_THT:Pot", 60, 80, 0,
                     [(1, 0, 0, 1.0, 1.8, "5V"), (2, 2.54, 0, 1.0, 1.8, "A0"), (3, 5.08, 0, 1.0, 1.8, "GND")],
                     (-2, -3, 7, 3)),
                  two_pin("R2", 70, 60, "D2", "5V")]
    return board_text(parts, (45, 45, 125, 100))
