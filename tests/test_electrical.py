"""Electrical estimate: IPC-2221 current, resistance, clearances, and the plastic-board warnings."""
from __future__ import annotations

import json

import pytest
from shapely.geometry import Point, box

from tapetrace import electrical as E
from tapetrace.config import load_config
from tapetrace.layout import Layout
from tapetrace.model import Board, Component, Pad


def test_ipc_current_matches_the_published_formula():
    # 10 mil x 1 oz (1.378 mil) external trace, +10 K: 0.048 * 10^0.44 * 13.78^0.725 = 0.88 A
    assert E.ipc_current(0.254, 0.035, 10, 1.0) == pytest.approx(0.884, abs=0.01)
    base = E.ipc_current(1.7, 0.035, 10, 1.0)
    assert E.ipc_current(2.0, 0.035, 10, 1.0) > base          # wider
    assert E.ipc_current(1.7, 0.070, 10, 1.0) > base          # thicker
    assert E.ipc_current(1.7, 0.035, 30, 1.0) > base          # allowed to get hotter
    assert E.ipc_current(1.7, 0.035, 10, 0.5) == pytest.approx(base / 2)
    assert E.ipc_current(1.7, 0.035, 0, 1.0) == 0.0


def test_resistance_and_clearance_tables():
    # 1.7 mm x 35 um copper at 20 C: 1.724e-5 ohm mm / (1.7 * 0.035) = 0.29 mOhm per mm
    assert E.ohm_per_mm(1.7, 0.035, 1.724e-8) == pytest.approx(2.897e-4, rel=1e-3)
    assert E.ohm_per_mm(1.7, 0.035, 1.724e-8, 45) > E.ohm_per_mm(1.7, 0.035, 1.724e-8, 20)
    assert E.required_clearance(12) == 0.1
    assert E.required_clearance(48) == 0.6
    assert E.required_clearance(230) == 1.25
    assert E.required_clearance(400) == 2.5
    assert E.required_clearance(1000) == pytest.approx(5.0)


def _layout(cfg, comps, copper, pad_net):
    board = Board(source="t.kicad_pcb", components=comps)
    return Layout(board=board, mode="reroute", outline=box(0, 0, 50, 50), copper=copper, pad_net=pad_net,
                  pad_xy={}, sides=cfg.process.sides, copper_top={})


def _smd(ref, x1, x2, y, nets, footprint="Resistor_SMD:R_1206"):
    pads = [Pad(str(i + 1), "smd", 0, 0, 0, "rect", (1.2, 1.6), net=n, key=str(i + 1), x=x, y=y)
            for i, (x, n) in enumerate(zip((x1, x2), nets))]
    return Component(ref, footprint, (x1 + x2) / 2, y, 0, "B", pads=pads)


def test_tombstone_hot_parts_fast_nets_and_smd_warnings():
    cfg = load_config(None, ["process.sides=1"])
    r1 = _smd("R1", 10, 13, 10, ["GND", "USB_DP"])
    q1 = Component("Q1", "Package_TO_SOT_THT:TO-220-3_Vertical", 30, 30, 0, "F")
    copper = {"GND": box(0, 0, 11.5, 20),                                  # a big pour around pad 1
              "USB_DP": Point(13, 10).buffer(0.8).union(box(13, 9.2, 40, 10.8))}   # a plain trace from pad 2
    lay = _layout(cfg, [r1, q1], copper, {"R1.1": "GND", "R1.2": "USB_DP"})
    e = E.analyse(lay, cfg, {"thin": [], "min_gap_found": 0.6})
    assert [t["ref"] for t in e["tombstone_risk"]] == ["R1"]
    assert e["hot_parts"] == ["Q1"] and e["fast_nets"] == ["USB_DP"] and e["smd_parts"] == ["R1"]
    text = " ".join(lay.warnings)
    for words in ("tombstoning", "reflow", "Q1", "USB_DP", "heatsink"):
        assert words in text, words
    # balanced pads: no tombstone warning
    lay2 = _layout(cfg, [_smd("R2", 10, 13, 10, ["A", "B"])],
                   {"A": Point(10, 10).buffer(1.0), "B": Point(13, 10).buffer(1.0)}, {"R2.1": "A", "R2.2": "B"})
    assert E.analyse(lay2, cfg, {"thin": []})["tombstone_risk"] == []


def test_settings_that_cannot_work_are_flagged():
    cfg = load_config(None, ["process.sides=1", "electrical.max_temp_rise=40", "electrical.max_voltage=230"])
    lay = _layout(cfg, [], {"N": box(0, 0, 10, 1.7)}, {})
    e = E.analyse(lay, cfg, {"thin": [], "min_gap_found": 0.6})
    text = " ".join(lay.warnings)
    assert "above the plastic" in text                     # 25 + 40 C > 55 C
    assert "230 V needs gaps of at least 1.25 mm" in text and e["voltage"]["ok"] is False


def test_pipeline_reports_capacity_and_overloaded_nets(tmp_path, write_board):
    from tapetrace import pipeline
    src = write_board("nano_carrier")
    cfg = load_config(None, ['electrical.net_currents={"VIN" = 3.0, "5V" = 0.2}', "copper.tape_thickness=0.035"])
    pipeline.run(str(src), str(tmp_path), cfg)
    rep = json.loads((tmp_path / "report.json").read_text())
    e = rep["electrical"]
    assert 1.5 < e["capacity_a"] < e["softening_a"] < 6
    nets = {n["net"]: n for n in e["nets"]}
    assert nets["VIN"]["status"] == "hot" and nets["5V"]["status"] == "ok" and nets["GND"]["power"]
    assert any("net VIN: 3.0 A expected" in w for w in rep["warnings"])
    md = (tmp_path / "report.md").read_text()
    assert "## Electrical estimate (rough)" in md and "| VIN |" in md
    # thicker tape carries more
    cfg2 = load_config(None, ["copper.tape_thickness=0.07", "output.stl=false", "output.preview=false"])
    pipeline.run(str(src), str(tmp_path / "thick"), cfg2)
    e2 = json.loads((tmp_path / "thick" / "report.json").read_text())["electrical"]
    assert e2["capacity_a"] > e["capacity_a"]
