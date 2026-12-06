"""Pure admission checks for busy jobs and promised listener capacity."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction


@dataclass(frozen=True)
class HostCapacity:
    cores: Fraction
    memory_floor_mib: int


@dataclass(frozen=True)
class LaneCapacity:
    cores: Fraction
    memory_mib: int = 0
    reserve_cores: Fraction = Fraction(0)
    reserve_jobs: int = 0
    priority: int = 0
    listener_reserve_jobs: int = 0

    def unused_reserve(self, cores: Fraction, jobs: int) -> Fraction:
        reserved_jobs = max(self.reserve_jobs, self.listener_reserve_jobs)
        return max(Fraction(0), self.reserve_cores - cores, (reserved_jobs - jobs) * self.cores)


@dataclass(frozen=True)
class CapacityConfig:
    hosts: Mapping[str, HostCapacity]
    lanes: Mapping[str, LaneCapacity]


@dataclass(frozen=True)
class BusyUsage:
    cores: int | float | Fraction
    jobs: int


@dataclass(frozen=True)
class HostUsage:
    available_memory_mib: int
    busy: Mapping[str, BusyUsage] = field(default_factory=dict)
    idle: Mapping[str, int] = field(default_factory=dict)
    unattributed_cores: int | float | Fraction = 0


@dataclass(frozen=True)
class Fit:
    fits: bool
    reason: str


def _count(value: int, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def _cores(value: int | float | Fraction) -> Fraction:
    if type(value) not in (int, float, Fraction):
        raise ValueError("busy cores must be a finite nonnegative number")
    cores = Fraction(str(value))
    if cores < 0:
        raise ValueError("busy cores must be nonnegative")
    return cores


def _check_names(config: CapacityConfig, host: str, lanes) -> None:
    if host not in config.hosts:
        raise ValueError(f"host {host} has no capacity table")
    if unknown := set(lanes) - config.lanes.keys():
        raise ValueError(f"lane {min(unknown)} has no capacity table")


def _remaining(config: CapacityConfig, host: str, lane: str, usage: HostUsage):
    """Yield progressively tighter CPU limits, followed by the memory limit."""
    _check_names(config, host, usage.busy.keys() | usage.idle.keys() | {lane})
    budget = config.hosts[host]
    free_memory = _count(usage.available_memory_mib, "available memory") - budget.memory_floor_mib
    free_cores = budget.cores - _cores(usage.unattributed_cores)
    reserves = {}
    lane_cost = config.lanes[lane]
    reserved_listener_cores = 0
    for name in sorted(usage.busy.keys() | usage.idle.keys() | config.lanes.keys()):
        cost = config.lanes[name]
        busy = usage.busy.get(name, BusyUsage(0, 0))
        idle = _count(usage.idle.get(name, 0), f"{name} idle listeners")
        cores = _cores(busy.cores) + idle * cost.cores
        jobs = _count(busy.jobs, f"{name} busy jobs") + idle
        free_cores -= cores
        free_memory -= idle * cost.memory_mib
        if name != lane:
            reserves[name] = cost.unused_reserve(cores, jobs)
        else:
            reserved_listener_cores = max(0, cost.listener_reserve_jobs - jobs) * cost.cores

    # Honor the explicit listener minimum even if a snapshot exceeds the
    # ordinary CPU limits. Keep charging its promises to all other lanes.
    yield "core-budget", max(free_cores, reserved_listener_cores), lane_cost.cores
    for name, reserve in reserves.items():
        if reserve > 0:
            free_cores -= reserve
            yield f"reserve:{name}", max(free_cores, reserved_listener_cores), lane_cost.cores
    yield "memory-floor", free_memory, lane_cost.memory_mib


def fit(config: CapacityConfig, host: str, lane: str, usage: HostUsage) -> Fit:
    """Check one new job or listener in addition to the current commitments."""
    for reason, free, cost in _remaining(config, host, lane, usage):
        if free < cost:
            return Fit(False, reason)
    return Fit(True, "fits")


def listener_limits(
    config: CapacityConfig,
    host: str,
    usage: HostUsage,
    desired: Mapping[str, int],
) -> dict[str, int]:
    """Allocate desired idle listener totals together, in descending priority."""
    _check_names(config, host, desired.keys())
    idle = dict(usage.idle)
    ordered = sorted(desired, key=lambda lane: (-config.lanes[lane].priority, lane))
    for lane in ordered:
        current = idle.get(lane, 0)
        remaining = _remaining(config, host, lane, replace(usage, idle=idle))
        additional = max(0, _count(desired[lane], f"{lane} desired listeners") - current)
        for _, free, cost in remaining:
            if cost:
                additional = min(additional, max(0, free // cost))
            elif free < 0:
                additional = 0
        idle[lane] = current + additional
    return idle
