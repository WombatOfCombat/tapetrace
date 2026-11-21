"""tapetrace command line."""
from __future__ import annotations

import argparse
import json
import os
import sys

from .config import load_config, schema_json


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-c", "--config", help="TOML settings file")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="override one setting, e.g. --set copper.trace_width=2.0 (repeatable)")


def cmd_coupon(args) -> int:
    from .coupon import build_coupon
    from .export.svg import write_svg
    from .solid import build, mesh_checks, write_stl

    cfg = load_config(args.config, args.set)
    os.makedirs(args.out, exist_ok=True)
    layers, info = build_coupon(cfg)
    solid = build(layers, cfg.base_h, cfg.ridge_h, cfg.text.depth)
    write_stl(solid, os.path.join(args.out, "coupon.stl"))
    from shapely.ops import unary_union
    all_ridges = unary_union([layers.ridges, *[g for g, _ in layers.ridge_heights]])
    write_svg(os.path.join(args.out, "coupon.svg"),
              [(layers.plate, 'fill="#d8d2c4"'),
               (all_ridges, 'fill="#c87533"'),
               (layers.engrave_top, 'fill="#6b6457"'),
               (layers.holes, 'fill="#ffffff"')],
              layers.plate.bounds, title="tapetrace coupon (ridge side)")
    checks = mesh_checks(solid, info["holes"])
    report = {"coupon": info, "mesh": checks, "notes": cfg.rounding_notes()}
    with open(os.path.join(args.out, "coupon_report.json"), "w") as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report, indent=2))
    return 0


def cmd_schema(args) -> int:
    print(schema_json())
    return 0


def cmd_convert(args) -> int:
    from .pipeline import run
    cfg = load_config(args.config, args.set)
    return run(args.board, args.out, cfg)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tapetrace", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("convert", help="KiCad board -> printable tape board")
    p.add_argument("board", help=".kicad_pcb file")
    p.add_argument("-o", "--out", default="out", help="output directory")
    _common(p)
    p.set_defaults(fn=cmd_convert)
    p = sub.add_parser("coupon", help="calibration coupon")
    p.add_argument("-o", "--out", default="out", help="output directory")
    _common(p)
    p.set_defaults(fn=cmd_coupon)
    p = sub.add_parser("schema", help="print the settings JSON Schema")
    p.set_defaults(fn=cmd_schema)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
