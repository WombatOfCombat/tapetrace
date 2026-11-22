"""The offline page: one self-contained HTML file (settings, profile/command export, results viewer).

For systems without the app. It carries a snapshot of the settings schema and defaults, so it
matches the tapetrace version that wrote it. It makes no network requests.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import Config
from .assets import app_page


def offline_state() -> dict:
    return {"schema": Config.model_json_schema(), "defaults": json.loads(Config().model_dump_json()),
            "gui": json.loads(Config().gui.model_dump_json()), "static": True, "boards": [], "job": None}


def build(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(app_page({"static": True, "token": "", "state": offline_state()}, inline=True), encoding="utf-8")
    return p
