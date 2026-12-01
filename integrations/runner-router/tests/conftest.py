"""Make the uninstalled package and its entry points importable for root pytest."""

import sys
import tempfile
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pytest_configure():
    try:
        distribution("loopzero-runner-router")
        return  # an installed wheel is tested as installed
    except PackageNotFoundError:
        pass
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    info = Path(tempfile.mkdtemp(prefix="router-dist-")) / "loopzero_runner_router-0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Name: {project['name']}\nVersion: {project['version']}\n")
    groups = project["entry-points"].items()
    (info / "entry_points.txt").write_text("".join(
        f"[{group}]\n" + "".join(f"{name} = {target}\n" for name, target in table.items())
        for group, table in groups
    ))
    sys.path[:0] = [str(ROOT / "src"), str(info.parent)]
