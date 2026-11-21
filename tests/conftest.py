import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))          # fixtures package

DOWNLOADS = ROOT / "data" / "downloads"
VERSIONS = ["6.0.0", "7.0.0", "8.0.0", "9.0.0", "10.0.0"]


def demo(version: str, name: str) -> Path:
    p = DOWNLOADS / version / name
    if not p.exists():
        pytest.skip(f"{p} missing; run tests/fetch_test_data.sh")
    return p


@pytest.fixture
def write_board(tmp_path):
    def _write(name: str) -> Path:
        from fixtures import boards
        p = tmp_path / f"{name}.kicad_pcb"
        p.write_text(getattr(boards, name)())
        return p
    return _write
