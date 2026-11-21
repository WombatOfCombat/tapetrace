import itertools
import math

from hypothesis import given, settings
from hypothesis import strategies as st

from tapetrace.adapt.groups import detect_groups, spread_tight
from tapetrace.adapt.place import apply, build_groups, placement_offsets
from tapetrace.config import Config
from tapetrace.ingest.kicad import load_kicad


def _pads(board, refs):
    return [(p.x, p.y) for r in refs for p in board.component(r).pads]


def test_uno_headers_are_one_group_each_row(write_board):
    b = load_kicad(write_board("uno_shield"))
    groups = detect_groups(b, Config())
    assert ["J1", "J2"] in groups and ["J3", "J4"] in groups


@settings(max_examples=25, deadline=None)
@given(scale=st.floats(1.0, 2.5))
def test_rigid_groups_keep_their_exact_geometry(scale):
    from fixtures import boards
    import tempfile, os
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "u.kicad_pcb")
        open(f, "w").write(boards.uno_shield())
        b = load_kicad(f)
    cfg = Config()
    groups = build_groups(b, cfg)
    offs = placement_offsets(groups, cfg, scale)
    moved = apply(b, groups, offs, keep_outline=False)
    for g in groups:
        before = _pads(b, g.refs)
        after = _pads(moved, g.refs)
        for (a, c), (a2, c2) in zip(itertools.combinations(before, 2), itertools.combinations(after, 2)):
            assert abs(math.dist(a, c) - math.dist(a2, c2)) < 1e-6
    # pin 1 of every group lands on the 2.54 grid relative to the anchor
    ax, ay = groups[0].ref_pt
    for g, (dx, dy) in zip(groups, offs):
        x, y = g.ref_pt[0] + dx - ax, g.ref_pt[1] + dy - ay
        assert abs(x / 2.54 - round(x / 2.54)) < 1e-6 and abs(y / 2.54 - round(y / 2.54)) < 1e-6
    # nothing overlaps any more
    shapes = [__import__("shapely").affinity.translate(g.shape, dx, dy) for g, (dx, dy) in zip(groups, offs)]
    for s1, s2 in itertools.combinations(shapes, 2):
        assert s1.intersection(s2).area < 1e-6


def test_tight_to92_gets_spread(tmp_path):
    from fixtures.boards import FP, board_text
    q = FP("Q1", "Package_TO_SOT_THT:TO-92", 10, 10, 0,
           [(1, 0, 0, 0.75, 1.3, "A"), (2, 1.27, -1.27, 0.75, 1.3, "B"), (3, 2.54, 0, 0.75, 1.3, "C")])
    p = tmp_path / "q.kicad_pcb"
    p.write_text(board_text([q], (0, 0, 20, 20)))
    b = load_kicad(p)
    notes = spread_tight(b, Config())
    assert notes and "Q1" in notes[0]
    pads = b.component("Q1").pads
    d = min(math.dist((a.x, a.y), (c.x, c.y)) for a, c in itertools.combinations(pads, 2))
    assert abs(d - 2.54) < 1e-6
