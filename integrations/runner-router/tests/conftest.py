"""Test the working-tree package and its declared entry points under root pytest.

The shim always wins over any installed copy, so CI never tests a stale wheel.
"""

import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_metadata = tempfile.TemporaryDirectory(prefix="router-dist-")


def pytest_configure():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    info = Path(_metadata.name) / "loopzero_runner_router-0.dist-info"
    info.mkdir(exist_ok=True)
    (info / "METADATA").write_text(f"Name: {project['name']}\nVersion: {project['version']}\n")
    groups = project["entry-points"].items()
    (info / "entry_points.txt").write_text("".join(
        f"[{group}]\n" + "".join(f"{name} = {target}\n" for name, target in table.items())
        for group, table in groups
    ))
    sys.path[:0] = [str(ROOT / "src"), _metadata.name]


def pytest_unconfigure():
    _metadata.cleanup()
