import math
import time

import pytest
from conftest import demo

from tapetrace import drc
from tapetrace.config import load_config
from tapetrace.ingest.kicad import load_kicad
from tapetrace.route.router import make_routed


def route(path, *sets):
    """One plate (the single-sided router behaviour these tests pin down)."""
    cfg = load_config(None, ["process.sides=1", *sets])
    return make_routed(load_kicad(path), cfg)[0], cfg


def test_two_pin_nets_route_straight(write_board):
    lay, cfg = route(write_board("two_pin_board"))
    assert lay.jumpers == [] and lay.stats["unrouted_pads"] == 0
    assert drc.check(lay, cfg)["ok"]
    assert lay.stats["trace_length_mm"] == pytest.approx(40.0, abs=0.01)   # two 20 mm verticals


def test_forced_crossing_needs_exactly_one_jumper(write_board):
    lay, cfg = route(write_board("interleaved_board"))
    assert lay.stats["unrouted_pads"] == 0
    assert len(lay.jumpers) == 1
    assert drc.check(lay, cfg)["ok"]


def test_header_fanout_needs_no_jumper(write_board):
    lay, cfg = route(write_board("fanout_board"))
    assert lay.jumpers == [] and lay.stats["unrouted_pads"] == 0
    assert drc.check(lay, cfg)["ok"]


def test_uno_shield_connects_every_net(write_board):
    t = time.time()
    lay, cfg = route(write_board("uno_shield"))
    rep = drc.check(lay, cfg)
    assert rep["ok"], rep["summary"]
    assert time.time() - t < 60


def test_nano_carrier_passes_the_rule_check(write_board):
    lay, cfg = route(write_board("nano_carrier"))
    rep = drc.check(lay, cfg)
    assert rep["ok"], rep["summary"]


def test_jumper_holes_keep_their_distance(write_board):
    lay, cfg = route(write_board("nano_carrier"))
    ends = [e for j in lay.jumpers for e in (j.a, j.b)]
    for i, a in enumerate(ends):
        for b in ends[i + 1:]:
            assert math.dist(a, b) >= cfg.copper.jumper_pad + cfg.printer.min_gap - 1e-6


def test_drc_catches_a_short(write_board):
    from shapely.ops import unary_union
    lay, cfg = route(write_board("two_pin_board"))
    nets = sorted(lay.copper)
    a, b = nets[0], nets[1]
    lay.copper[a] = unary_union([lay.copper[a], lay.copper[b].buffer(0.01)])
    assert drc.check(lay, cfg)["shorts"]


def test_off_grid_metric_parts_route(tmp_path):
    """Parts on a metric grid (off the 2.54 lattice) still get exits."""
    from fixtures.boards import FP, board_text, header
    parts = [header("J1", 10.3, 10.7, ["A", "B", "C", "D"], angle=90),
             FP("R1", "R", 12.1, 30.9, 0, [(1, 0, 0, 0.8, 1.6, "A"), (2, 10, 0, 0.8, 1.6, "C")], (-1, -1, 11, 1)),
             FP("R2", "R", 14.7, 22.2, 0, [(1, 0, 0, 0.8, 1.6, "B"), (2, 10, 0, 0.8, 1.6, "D")], (-1, -1, 11, 1))]
    p = tmp_path / "metric.kicad_pcb"
    p.write_text(board_text(parts, (0, 0, 40, 40)))
    lay, cfg = route(p)
    assert lay.stats["unrouted_pads"] == 0
    assert drc.check(lay, cfg)["ok"]


@pytest.mark.slow
def test_dense_real_board_reports_instead_of_failing():
    lay, cfg = route(demo("10.0.0", "pic_programmer.kicad_pcb"), "route.passes=1")
    rep = drc.check(lay, cfg)
    assert not rep["shorts"] and not rep["gaps"]


@pytest.mark.parametrize("sides", [1, 2])
def test_ripup_undoes_exactly_what_routing_adds(write_board, sides):
    import numpy as np

    from tapetrace.route.router import new_router, setup
    cfg = load_config(None, [f"process.sides={sides}"])
    su = setup(load_kicad(write_board("nano_carrier")), cfg)
    r = new_router(su, cfg)
    order = sorted(n for n in su.nets if len(su.nets[n]) > 1)
    results = {n: r.route_net(n) for n in order}
    snap = r.snapshot()

    def counts():
        return [o.count.copy() for o in r._occs()]
    net = next(n for n in order if results[n].traces)
    r.rip(net)
    after_rip = counts()
    pieces_after_rip = len(r.pieces)
    r.route_net(net)
    assert len(r.pieces) > pieces_after_rip
    r.rip(net)
    assert len(r.pieces) == pieces_after_rip
    for a, b in zip(after_rip, counts()):
        assert np.array_equal(a, b)
    r.restore(snap)
    for a, (b, _) in zip(counts(), snap["occ"]):
        assert np.array_equal(a, b)
