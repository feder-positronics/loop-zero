"""Read the consumer's runner lane configuration."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Backend:
    value: str
    labels: list[str]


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


def _read_backend(data: dict) -> Backend:
    value = data["value"]
    labels = data.get("labels", [])
    if not isinstance(value, str):
        raise ValueError("backend value must be a string")
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        raise ValueError("backend labels must be a list of strings")
    return Backend(value, labels)


def _read_lane(data: dict) -> Lane:
    variable = data["variable"]
    default = data["default"]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable):
        raise ValueError("invalid Actions variable name")
    backends = {name: _read_backend(raw) for name, raw in data["backends"].items()}
    if default not in backends or backends[default].value != "":
        raise ValueError("default must name a backend with an empty value")
    if len({backend.value for backend in backends.values()}) != len(backends):
        raise ValueError("backend values must be unique within a lane")
    return Lane(variable.upper(), default, backends)


def read_config(path: Path) -> tuple[dict[str, Lane], int | None]:
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
        lanes = {name: _read_lane(raw) for name, raw in data["lanes"].items()}
        issue = data.get("audit", {}).get("issue")
        if issue is not None and (type(issue) is not int or issue < 1):
            raise ValueError("audit.issue must be a positive integer")
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return lanes, issue
