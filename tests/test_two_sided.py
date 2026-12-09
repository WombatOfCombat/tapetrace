"""Two plates: bridges, component-side joints only on exposed pins, plate geometry, reused tracks."""
import json

import pytest
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from tapetrace import drc
from tapetrace.config import load_config
from tapetrace.ingest.kicad import load_kicad
from tapetrace.pipeline import run
from tapetrace.route.router import make_routed


def route(path, *sets):
    cfg = load_config(None, list(sets))
    return make_routed(load_kicad(path), cfg)[0], cfg


def convert(src, out, *sets):
    cfg = load_config(None, ["output.preview=false", *sets])
    code = run(str(src), str(out), cfg)
    return code, json.loads((out / "report.json").read_text()), cfg


def test_defaults_are_two_plates_with_a_1mm_base():
    cfg = load_config(None, [])
    assert cfg.two_sided and cfg.base_h == pytest.approx(1.0) and not cfg.jumpers_on
    assert cfg.total_h == pytest.approx(3.6) and cfg.total_h <= cfg.process.max_thickness
    one = load_config(None, ["process.sides=1"])
    assert one.base_h == pytest.approx(1.2) and one.jumpers_on


def test_covered_and_exposed_pins(write_board):
    b = load_kicad(write_board("nano_carrier"))
    cover = {c.ref: [p.covered for p in c.pads] for c in b.components}
    assert not any(cover["U1"])                  # DIP legs stick out of the body
    assert not any(cover["R1"])                  # axial leads
    assert all(cover["A1"]) and all(cover["J1"])  # module / header bodies sit on their pins
    assert all(cover["C1"])                      # no Fab outline: treated as covered


def test_forced_crossing_uses_bridges_not_jumpers(write_board):
    lay, cfg = route(write_board("interleaved_board"))
    assert lay.stats["unrouted_pads"] == 0 and lay.jumpers == []
    assert len(lay.bridges) >= 1                 # header pins are covered: no component-side joint
    assert lay.top_joints == []
    assert drc.check(lay, cfg)["ok"]


def test_component_side_joints_only_on_exposed_pins(write_board):
    b = load_kicad(write_board("nano_carrier"))
    lay, cfg = route(write_board("nano_carrier"))
    covered = {f"{c.ref}.{p.key}" for c in b.components for p in c.pads if p.covered}
    assert not set(lay.top_joints) & covered
    rep = drc.check(lay, cfg)
    assert rep["ok"], rep["summary"]
    assert rep["covered_joints"] == [] and rep["bridges_under_parts"] == []


def test_no_component_side_joints_means_bridges_only(write_board):
    lay, cfg = route(write_board("nano_carrier"), "route.top_joints=none")
    assert lay.top_joints == [] and lay.stats["unrouted_pads"] == 0
    assert drc.check(lay, cfg)["ok"]


def test_drc_flags_a_joint_under_a_part_body(write_board):
    from shapely.ops import unary_union
    lay, cfg = route(write_board("interleaved_board"))
    # copper on the top plate joining the two A pins of the header (covered) must be flagged
    a = [lab for lab, n in lay.pad_net.items() if n == "A"]
    line = LineString([lay.pad_xy[a[0]], lay.pad_xy[a[1]]]).buffer(0.85)
    lay.copper_top["A"] = unary_union([lay.copper_top.get("A", line), line])
    assert drc.check(lay, cfg)["covered_joints"]


def test_two_plates_are_watertight_with_every_hole(tmp_path, write_board):
    code, rep, cfg = convert(write_board("nano_carrier"), tmp_path)
    assert code == 0
    m = rep["mesh"]
    holes = m["expected_genus"]
    assert m["watertight"] and all(p["genus"] == holes for p in m["plates"].values())
    assert sum(1 for b in rep["bridges"]) + 3 <= holes            # bridges + 3 dowels are holes too
    for p in m["plates"].values():
        assert p["size"][2] == pytest.approx(cfg.plate_h)
    assert rep["plates_on_one_bed"]
    for f in ("plate_top.stl", "plate_bottom.stl", "plates_bed.stl", "copper_top.svg", "copper_bottom.svg",
              "copper_cut_template_top.svg", "copper_cut_template_bottom.svg", "component_side_guide.svg"):
        assert (tmp_path / f).exists(), f


def test_plate_frames_top_unmirrored_bottom_mirrored():
    from tapetrace.plates import to_plate
    p = Point(10, 5)                              # KiCad: right of and below the origin
    top, bottom = to_plate(p, 1), to_plate(p, 0)
    assert (top.x, top.y) == (10, -5)             # seen from F: as KiCad shows it
    assert (bottom.x, bottom.y) == (-10, -5)      # seen from B: mirrored


def test_dowels_fit_one_way_and_avoid_copper(tmp_path, write_board):
    from tapetrace.plates import place_dowels
    lay, cfg = route(write_board("nano_carrier"))
    d = place_dowels(lay, cfg)
    assert len(d) == 3
    for h in d:
        for g in list(lay.copper.values()) + list(lay.copper_top.values()):
            assert g.distance(h.poly) >= cfg.printer.min_gap - 1e-6
    # an L of three corners: no 180 degree turn or mirror of the board maps it onto itself
    x0, y0, x1, y1 = lay.outline.bounds
    pts = {(round(h.x - x0) < (x1 - x0) / 2, round(h.y - y0) < (y1 - y0) / 2) for h in d}
    assert len(pts) == 3


def test_designed_tracks_are_kept_and_only_the_bad_net_rerouted(write_board):
    lay, cfg = route(write_board("tracked_board"))
    assert drc.check(lay, cfg)["ok"]
    assert {"A", "Y"} <= set(lay.kept_nets)
    assert not {"B", "C"} <= set(lay.kept_nets)          # C was drawn across B: one of them is re-routed
    # kept copper is exactly the widened original
    orig_a = LineString([(10, 10), (30, 10)]).buffer(cfg.copper.trace_width / 2 - 1e-3)
    assert lay.copper["A"].contains(orig_a)
    assert any(abs(b.x - 48) < 1e-6 and abs(b.y - 20) < 1e-6 for b in lay.bridges)   # the design's via
    assert lay.top_joints == ["R3.2"]


def test_a_board_already_drawn_for_tape_is_used_as_designed(tmp_path, write_board):
    code, rep, _ = convert(write_board("tracked_clean_board"), tmp_path)
    assert code == 0 and rep["mode"] == "as-is"
    assert rep["top_joints"] == ["R3.2"] and len(rep["bridges"]) == 1


def test_reuse_off_reroutes_everything(write_board):
    lay, cfg = route(write_board("tracked_board"), "route.reuse_tracks=false")
    assert lay.kept_nets == [] and drc.check(lay, cfg)["ok"]


def test_real_single_layer_demo_keeps_its_tracks_placement_and_outline(tmp_path):
    from conftest import demo
    code, rep, _ = convert(demo("10.0.0", "ecc83-pp.kicad_pcb"), tmp_path)
    assert code == 0, rep["drc"]["summary"]
    assert rep["board_size"] == pytest.approx([52.07, 46.36], abs=0.05)     # the designed outline
    assert len(rep["kept_nets"]) >= 6
    assert rep["stats"]["unrouted_pads"] == 0


def test_back_side_part_needs_no_ring_under_its_body(write_board):
    lay, cfg = route(write_board("back_side_socket_board"))
    assert lay.stats["unrouted_pads"] == 0
    rep = drc.check(lay, cfg)
    assert rep["ring"] == [] and rep["ok"], rep["summary"]
    # the bottom plate (J2's body side) really has no pad there: the skip was exercised
    bottom = unary_union([g for g in lay.plate_copper(0).values() if not g.is_empty])
    j2 = [Point(lay.pad_xy[lab]) for lab in lay.pad_net if lab.startswith("J2.")]
    assert j2 and not any(bottom.intersects(q.buffer(0.2)) for q in j2)
    # the top plate (its solder side) is still checked: drop J2.1's copper there and it is flagged
    net = lay.pad_net["J2.1"]
    lay.copper_top[net] = lay.copper_top[net].difference(j2[0].buffer(3.0))
    assert any(r["pad"].startswith("J2.") for r in drc.check(lay, cfg)["ring"])


@pytest.mark.parametrize("sides", [1, 2])
def test_report_says_every_pin_needs_solder(tmp_path, write_board, sides):
    convert(write_board("interleaved_board"), tmp_path, f"process.sides={sides}")
    md = (tmp_path / "report.md").read_text()
    assert "**Every pin needs solder.**" in md and "is not a joint" in md
