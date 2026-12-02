"""Read the consumer's runner lane configuration."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .spend import SpendSource, valid_usd


@dataclass(frozen=True)
class Backend:
    value: str
    labels: list[str]
    spend: SpendSource | None = None


@dataclass(frozen=True)
class Lane:
    variable: str
    default: str
    backends: dict[str, Backend]

    def backend_for(self, value: str | None) -> str | None:
        return next(
            (name for name, backend in self.backends.items() if backend.value == (value or "")),
            None,
        )


def _read_backend(data: dict, directory: Path) -> Backend:
    value = data["value"]
    labels = data.get("labels", [])
    if not isinstance(value, str):
        raise ValueError("backend value must be a string")
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        raise ValueError("backend labels must be a list of strings")
    if "spend" not in data:
        return Backend(value, labels)
    source = data["spend"]
    path, cap = source["path"], source["daily_cap_usd"]
    if not isinstance(path, str) or not path or not valid_usd(cap):
        raise ValueError("spend requires a path and a finite nonnegative daily_cap_usd")
    return Backend(value, labels, SpendSource(directory / Path(path).expanduser(), cap))


def _read_lane(data: dict, directory: Path) -> Lane:
    variable = data["variable"]
    default = data["default"]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable):
        raise ValueError("invalid Actions variable name")
    backends = {name: _read_backend(raw, directory) for name, raw in data["backends"].items()}
    if default not in backends or backends[default].value != "":
        raise ValueError("default must name a backend with an empty value")
    if len({backend.value for backend in backends.values()}) != len(backends):
        raise ValueError("backend values must be unique within a lane")
    return Lane(variable.upper(), default, backends)


def read_config(path: Path) -> tuple[dict[str, Lane], int | None]:
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
        lanes = {name: _read_lane(raw, path.parent) for name, raw in data["lanes"].items()}
        issue = data.get("audit", {}).get("issue")
        if issue is not None and (type(issue) is not int or issue < 1):
            raise ValueError("audit.issue must be a positive integer")
    except (OSError, KeyError, TypeError, AttributeError, ValueError, RuntimeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return lanes, issue
