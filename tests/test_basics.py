import json
import math

import pytest
from shapely.geometry import Point

from tapetrace import sexpr as S
from tapetrace.config import Config, load_config, schema_json
from tapetrace.geom import arc3, kicad_to_print, polyhole


def test_sexpr_roundtrip_and_escapes():
    text = '(kicad_pcb (version 20260206) (net "a \\"b\\" c") (at 1.5 -2) (layers "*.Cu" F.Cu))'
    tree = S.parse(text)
    again = S.parse(S.dump(tree))
    assert again == tree
    net = S.child(tree, "net")
    assert net[1] == 'a "b" c' and isinstance(net[1], S.Str)
    lay = S.child(tree, "layers")
    assert isinstance(lay[1], S.Str) and isinstance(lay[2], S.Sym)


def test_sexpr_flags_all_versions():
    assert S.flag(S.parse("(fp (hide yes))"), "hide")
    assert S.flag(S.parse("(fp hide)"), "hide")
    assert not S.flag(S.parse("(fp (hide no))"), "hide")


def test_config_overrides_and_schema():
    cfg = load_config(None, ["copper.trace_width=2.0", "route.jumper_spans=[5.08, 10.16]",
                             "process.component_side=ridge"])
    assert cfg.copper.trace_width == 2.0
    assert cfg.route.jumper_spans == [5.08, 10.16]
    assert cfg.process.component_side == "ridge"
    with pytest.raises(Exception):
        load_config(None, ["copper.nope=1"])
    schema = json.loads(schema_json())
    tw = schema["$defs"]["Copper"]["properties"]["trace_width"]
    assert tw["unit"] == "mm" and tw["default"] == 1.7 and "description" in tw


def test_heights_round_to_layers():
    cfg = load_config(None, ["process.raise_height=0.7", "printer.layer_height=0.2"])
    assert cfg.ridge_h == pytest.approx(0.8)
    assert cfg.rounding_notes()


def test_polyhole_inscribed_circle_is_the_size():
    h = polyhole(0, 0, 1.2, 8)
    assert h.contains(Point(0, 0).buffer(0.6 - 1e-6, quad_segs=32))
    assert not h.contains(Point(0, 0).buffer(0.62, quad_segs=32))


def test_arc3_follows_the_mid_point():
    pts = arc3((1, 0), (0, 1), (-1, 0), 0.001)          # upper half, counter-clockwise
    assert all(y >= -1e-9 for _, y in pts)
    pts = arc3((1, 0), (0, -1), (-1, 0), 0.001)         # lower half
    assert all(y <= 1e-9 for _, y in pts)
    assert all(abs(math.hypot(x, y) - 1) < 1e-9 for x, y in pts)


def test_print_frame_mirrors_only_when_parts_go_in_from_the_flat_side():
    p = Point(10, 5)                                    # KiCad: right, below the origin
    flat = kicad_to_print(p, "flat")
    ridge = kicad_to_print(p, "ridge")
    assert (flat.x, flat.y) == (-10, -5)                # seen from the back: x mirrored, y up
    assert (ridge.x, ridge.y) == (10, -5)


def test_coupon_is_watertight_with_every_hole(tmp_path):
    from tapetrace.coupon import build_coupon
    from tapetrace.solid import build, mesh_checks
    cfg = Config()
    layers, info = build_coupon(cfg)
    m = mesh_checks(build(layers, cfg.base_h, cfg.ridge_h, cfg.text.depth))
    assert m["watertight"] and m["status"].endswith("NoError")
    assert m["genus"] == info["holes"]
    assert info["warnings"] == []
    assert m["size"][0] <= cfg.printer.bed_x and m["size"][1] <= cfg.printer.bed_y
