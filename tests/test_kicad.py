import math

import pytest
from conftest import VERSIONS, demo

from tapetrace.ingest.kicad import load_kicad

BOARD = """(kicad_pcb (version 20260206)
  (net "SIG") (net "GND")
  (footprint "Test:R" (layer "F.Cu") (at 100 50 90)
    (property "Reference" "R1")
    (pad "1" thru_hole rect (at 0 0 90) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "SIG"))
    (pad "2" thru_hole circle (at 7.62 0 90) (size 1.6 1.6) (drill 0.8) (layers "*.Cu") (net "GND")))
  (footprint "Test:J" (layer "B.Cu") (at 20 30 180)
    (property "Reference" "J1")
    (pad "1" thru_hole oval (at 0 2.54 180) (size 1.7 2.0) (drill oval 1.0 1.4 (offset 0 0.2)) (layers "*.Cu")
      (net "SIG")))
  (module "Old:Part" (layer F.Cu) (at 5 5)
    (fp_text reference "U9" (at 0 0) (layer F.SilkS))
    (pad 1 thru_hole circle (at 1 0) (size 1.6 1.6) (drill 0.8) (layers *.Cu) (net 2 "GND")))
  (gr_arc (start 0 0) (mid 10 -10) (end 20 0) (layer "Edge.Cuts"))
  (gr_line (start 20 0) (end 20 20) (layer "Edge.Cuts"))
  (gr_line (start 20 20) (end 0 20) (layer "Edge.Cuts"))
  (gr_line (start 0 20) (end 0 0) (layer "Edge.Cuts"))
  (gr_circle (center 10 10) (end 12 10) (layer "Edge.Cuts"))
)"""


def test_synthetic_board(tmp_path):
    f = tmp_path / "b.kicad_pcb"
    f.write_text(BOARD)
    b = load_kicad(f)
    r1 = b.component("R1")
    p2 = next(p for p in r1.pads if p.number == "2")
    # footprint rotated 90 deg (screen CCW, y down): local +x goes to screen up (-y)
    assert (p2.x, p2.y) == pytest.approx((100, 50 - 7.62))
    assert p2.net == "GND"
    j1 = b.component("J1")
    assert j1.side == "B"
    pj = j1.pads[0]
    assert (pj.x, pj.y) == pytest.approx((20, 30 - 2.54))      # stored already flipped: same transform
    assert pj.drill == (1.0, 1.4)
    hx, hy = pj.hole_center                                     # offset rotated with the 180 deg pad
    assert (hx, hy) == pytest.approx((20, 30 - 2.54 - 0.2))
    assert b.component("U9").pads[0].net == "GND"               # KiCad 5 `module` + numbered net
    # outline: arc-topped box with a round cutout
    assert b.outline is not None and len(b.outline.interiors) == 1
    assert b.outline.bounds[1] == pytest.approx(-10, abs=0.05)


@pytest.mark.parametrize("name", ["ecc83-pp.kicad_pcb", "pic_programmer.kicad_pcb"])
def test_versions_6_to_10_give_the_same_pads(name):
    def key(b):
        return {(c.ref, p.key): (round(p.x, 3), round(p.y, 3)) for c, p in b.pads()}
    ref = key(load_kicad(demo("6.0.0", name)))
    for v in VERSIONS[1:]:
        k = key(load_kicad(demo(v, name)))
        common = set(ref) & set(k)
        assert len(common) >= 0.95 * len(ref)
        assert all(ref[x] == k[x] for x in common), v


def test_track_ends_land_on_pad_centres():
    """Rotation maths: on a routed board most THT pads have a track ending exactly on their centre."""
    b = load_kicad(demo("10.0.0", "pic_programmer.kicad_pcb"))
    ends = {}
    for t in b.tracks:
        for pt in (t.points[0], t.points[-1]):
            ends.setdefault(t.net, []).append(pt)
    by_angle = {}
    for c, p in b.pads():
        if p.kind != "tht" or p.net not in ends:
            continue
        hit = any(math.dist(e, (p.x, p.y)) < 0.02 for e in ends[p.net])
        a = round(c.angle) % 360
        by_angle.setdefault(a, []).append(hit)
    for a, hits in by_angle.items():
        assert sum(hits) / len(hits) > 0.6, (a, sum(hits), len(hits))
