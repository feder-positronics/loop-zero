"""Admission before registering a JIT listener."""

from collections import Counter
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from subprocess import SubprocessError

from ..capacity import BusyUsage, CapacityConfig, Fit, HostUsage, fit
from ..config import read_capacity_config


def decide(
    path: Path, host: str, lane: str, read_usage: Callable[[CapacityConfig], HostUsage],
) -> Fit:
    """Check a registration, reporting degraded policy or usage to the caller."""
    try:
        config = read_capacity_config(path)
        if host not in config.hosts or lane not in config.lanes:
            raise ValueError("unconfigured listener")
    except (ValueError, RecursionError):
        return Fit(True, "config-unavailable")
    try:
        return fit(config, host, lane, read_usage(config))
    except (OSError, SubprocessError, ValueError, TypeError, KeyError, RecursionError):
        return Fit(True, "usage-unavailable")


def usage(config, snapshot, leases, aliases, background):
    """Count pending listeners until a sampled busy slot accounts for their broker."""
    idle = Counter()
    busy = Counter()
    jobs = Counter()
    busy_identities = set()
    memory = snapshot["memory_mib"]
    for row in snapshot["slots"]:
        lane = aliases.get(row["label"], background)
        if lane not in config.lanes:
            lane = background  # a stale alias must not fail every admission
        charge = Fraction(str(row["cores"]))
        if charge <= 0:
            raise ValueError("invalid busy charge")
        identity = row["identity"]
        if identity:
            busy_identities.add(identity)
        busy[lane] += max(charge, config.lanes[lane].cores) if lane != background else charge
        jobs[lane] += 1
    for lane, identity in leases:
        # A lease from before a policy edit must not fail every admission.
        if lane in config.lanes and identity not in busy_identities:
            idle[lane] += 1
    unattributed_cores = busy.pop(background, 0) if background not in config.lanes else 0
    return HostUsage(
        memory, {lane: BusyUsage(cores, jobs[lane]) for lane, cores in busy.items()},
        idle, unattributed_cores=unattributed_cores,
    )
