"""Coarse progress events for front ends.

Off by default: `emit` does nothing until `enable()` is called (CLI `--progress`). Events go to
stderr as one JSON object per line, so stdout and every output file stay exactly as they are.
"""
from __future__ import annotations

import json
import sys
import time

_on = False
_t0 = 0.0


def enable() -> None:
    global _on, _t0
    _on, _t0 = True, time.monotonic()


def emit(stage: str, detail: str = "", frac: float | None = None) -> None:
    """stage: short machine-friendly name; detail: human text; frac: 0..1 within the stage, if known."""
    if not _on:
        return
    ev = {"stage": stage, "detail": detail, "t": round(time.monotonic() - _t0, 2)}
    if frac is not None:
        ev["frac"] = round(max(0.0, min(1.0, frac)), 3)
    sys.stderr.write(json.dumps(ev) + "\n")
    sys.stderr.flush()
