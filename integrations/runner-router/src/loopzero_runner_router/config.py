"""Read the consumer's runner lane configuration."""

import math
import re
import tomllib
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .capacity import CapacityConfig, HostCapacity, LaneCapacity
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
        # Capacity-only lanes share this file but carry no routing settings.
        lanes = {
            name: _read_lane(raw, path.parent) for name, raw in data["lanes"].items()
            if raw.keys() - {"capacity"}
        }
        variable_owners = {}
        for name, lane in lanes.items():
            if lane.variable in variable_owners:
                owner = variable_owners[lane.variable]
                raise ValueError(f"lanes {owner!r} and {name!r} share Actions variable {lane.variable}")
            variable_owners[lane.variable] = name
        issue = data.get("audit", {}).get("issue")
        if "audit" in data and (type(issue) is not int or issue < 1):
            raise ValueError("audit.issue must be a positive integer")
    except (OSError, KeyError, TypeError, AttributeError, ValueError, RuntimeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return lanes, issue


def _capacity_table(raw: object, name: str, fields: set[str] | None = None) -> dict:
    if not isinstance(raw, dict):
        raise ValueError(f"{name} must be a table")
    if fields is not None and (unknown := raw.keys() - fields):
        raise ValueError(f"{name}.{min(unknown)} is unknown")
    return raw


def _capacity_int(raw: object, name: str) -> int:
    if type(raw) is not int or raw < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return raw


def _capacity_cores(raw: object, name: str, *, reserve: bool = False) -> Fraction:
    if type(raw) not in (int, float) or (type(raw) is float and not math.isfinite(raw)):
        raise ValueError(f"{name} must be a finite core count")
    if raw < 0 or (raw == 0 and not reserve):
        requirement = "nonnegative" if reserve else "positive"
        raise ValueError(f"{name} must be {requirement}")
    return Fraction(str(raw))


def _read_host_capacity(raw: object, name: str) -> HostCapacity:
    table = _capacity_table(raw, name, {"cores", "memory_floor_mib"})
    return HostCapacity(
        _capacity_cores(table.get("cores"), f"{name}.cores"),
        _capacity_int(table.get("memory_floor_mib"), f"{name}.memory_floor_mib"),
    )


def _read_lane_capacity(raw: object, name: str) -> LaneCapacity:
    table = _capacity_table(
        raw, name, {
            "cores", "memory_mib", "reserve_cores", "reserve_jobs", "priority",
            "listener_reserve_jobs",
        },
    )
    return LaneCapacity(
        cores=_capacity_cores(table.get("cores"), f"{name}.cores"),
        memory_mib=_capacity_int(table.get("memory_mib", 0), f"{name}.memory_mib"),
        reserve_cores=_capacity_cores(
            table.get("reserve_cores", 0), f"{name}.reserve_cores", reserve=True,
        ),
        reserve_jobs=_capacity_int(table.get("reserve_jobs", 0), f"{name}.reserve_jobs"),
        priority=_capacity_int(table.get("priority", 0), f"{name}.priority"),
        listener_reserve_jobs=_capacity_int(
            table.get("listener_reserve_jobs", 0), f"{name}.listener_reserve_jobs",
        ),
    )


def read_capacity_config(path: Path) -> CapacityConfig:
    """Read the capacity policy from the same TOML file used for routing."""
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
        hosts = {
            name: _read_host_capacity(raw, f"hosts.{name}")
            for name, raw in _capacity_table(data.get("hosts"), "hosts").items()
        }
        lanes = {}
        for name, raw in _capacity_table(data.get("lanes"), "lanes").items():
            lane = _capacity_table(raw, f"lanes.{name}")
            if "capacity" in lane:
                lanes[name] = _read_lane_capacity(lane["capacity"], f"lanes.{name}.capacity")
        if not hosts or not lanes:
            raise ValueError("capacity requires at least one host and one lane with capacity")

        reserved = sum(lane.unused_reserve(Fraction(0), 0) for lane in lanes.values())
        for name, budget in hosts.items():
            if reserved > budget.cores:
                raise ValueError(f"hosts.{name}.cores cannot cover {reserved} reserved cores")
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return CapacityConfig(hosts, lanes)
