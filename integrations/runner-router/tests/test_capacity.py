from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from loopzero_runner_router.capacity import BusyUsage, Fit, HostUsage, fit, listener_limits
from loopzero_runner_router.config import read_capacity_config, read_config

DANIO = Path(__file__).with_name("capacity-example.toml").read_text()


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "runners.toml"
    path.write_text(DANIO)
    return read_capacity_config(path)


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("cores = 32", "cores = true", r"hosts\.danio-3\.cores"),
        ("cores = 32", "cores = 20", "cannot cover"),
        ("memory_floor_mib = 32768", "memory_floor_mib = -1", "memory_floor_mib"),
        ("cores = 3.7", "cores = inf", r"final-qa\.capacity\.cores"),
        ("cores = 3.7", "cores = 0", "must be positive"),
        ("cores = 3.7", "", r"final-qa\.capacity\.cores"),
        ("reserve_jobs = 3", "reserve_jobs = 1.5", "reserve_jobs"),
        ("reserve_jobs = 3", "listener_reserve_jobs = -1", "listener_reserve_jobs"),
        ("reserve_cores = 8", "reserve_cores = -1", "reserve_cores"),
        ("priority = 30", 'priority = "high"', "priority"),
        ("memory_mib = 8192", "memory_mib = 2.5", "memory_mib"),
        ("memory_mib = 8192", "memory_mb = 8192", r"memory_mb is unknown"),
    ],
)
def test_capacity_config_errors_name_the_field(tmp_path, old, new, error):
    path = tmp_path / "runners.toml"
    path.write_text(DANIO.replace(old, new))
    with pytest.raises(ValueError, match=error) as exc_info:
        read_capacity_config(path)
    assert str(exc_info.value).startswith(f"{path}:")


def test_capacity_settings_are_loaded(config):
    qa = config.lanes["final-qa"]
    assert (qa.cores, qa.memory_mib, qa.reserve_jobs, qa.priority) == (
        Fraction("3.7"), 8909, 3, 10,
    )
    assert config.hosts["danio-3"].memory_floor_mib == 32768


@pytest.mark.parametrize(
    ("lane", "memory", "light_state", "expected", "limit"),
    [
        ("light", 40000, "absent", Fit(True, "fits"), 1),
        ("merge-queue", 40000, "absent", Fit(True, "fits"), 1),
        ("merge-queue-unit", 40000, "absent", Fit(True, "fits"), 1),
        ("final-qa", 40000, "absent", Fit(True, "fits"), 3),
        ("secret-free", 40000, "absent", Fit(False, "core-budget"), 4),
        ("light", 40000, "idle", Fit(False, "core-budget"), 1),
        ("light", 40000, "busy", Fit(False, "core-budget"), 0),
        ("light", 17144, "absent", Fit(False, "memory-floor"), 0),
    ],
)
def test_reserved_listener_replay_on_loaded_danio(lane, memory, light_state, expected, limit):
    # Busy work and ordinary idle listeners exhaust the CPU and memory promises.
    busy = {"background": BusyUsage(28, 8)}
    if light_state == "busy":
        busy["light"] = BusyUsage(2, 1)
    idle = {"secret-free": 4, "light": int(light_state == "idle")}
    usage = HostUsage(memory, busy, idle)
    config = read_capacity_config(Path(__file__).with_name("danio-capacity.toml"))
    assert fit(config, "danio-3", lane, usage) == expected
    assert listener_limits(config, "danio-3", usage, {lane: 8})[lane] == limit


@pytest.mark.parametrize(
    ("cores", "expected"), [(30, Fit(True, "fits")), (30.1, Fit(False, "core-budget"))],
)
def test_core_budget_boundary(config, cores, expected):
    usage = HostUsage(95000, {
        "final-qa": BusyUsage(11.1, 3),
        "merge-queue-unit": BusyUsage(8, 1),
        "merge-queue": BusyUsage(2, 1),
        "secret-free": BusyUsage(Fraction(str(cores)) - Fraction("21.1"), 5),
    })
    assert fit(config, "danio-3", "secret-free", usage) == expected


@pytest.mark.parametrize(
    ("protected_lane", "busy"),
    [
        ("merge-queue", {"final-qa": BusyUsage(11.1, 3), "merge-queue-unit": BusyUsage(8, 1)}),
        ("merge-queue-unit", {"final-qa": BusyUsage(11.1, 3), "merge-queue": BusyUsage(2, 1)}),
        ("final-qa", {"merge-queue": BusyUsage(2, 1), "merge-queue-unit": BusyUsage(8, 1)}),
    ],
)
def test_only_the_protected_lane_can_use_unused_reserve(config, protected_lane, busy):
    config.lanes["light"] = replace(config.lanes["light"], listener_reserve_jobs=1)
    usage = HostUsage(95000, busy | {"secret-free": BusyUsage(10, 5)})
    assert fit(config, "danio-3", "secret-free", usage) == Fit(False, f"reserve:{protected_lane}")
    assert fit(config, "danio-3", protected_lane, usage).fits


@pytest.mark.parametrize("memory", [32768 + 2 * 8192, 32768 + 2 * 8192 - 1])
def test_idle_listener_memory_is_charged_against_available_memory(config, memory):
    usage = HostUsage(memory, {"secret-free": BusyUsage(2, 1)}, {"secret-free": 1})
    assert fit(config, "danio-3", "secret-free", usage) == (
        Fit(True, "fits") if memory == 49152 else Fit(False, "memory-floor")
    )


@pytest.mark.parametrize(
    ("priority", "light", "secret_free"), [(1, 1, 1), (0, 5, 0)],
)
def test_listeners_share_capacity_in_priority_then_name_order(config, priority, light, secret_free):
    config = replace(config, lanes=config.lanes | {
        "secret-free": replace(config.lanes["secret-free"], priority=priority),
    })
    usage = HostUsage(95000, {"secret-free": BusyUsage(8, 4)}, {"light": 1})
    desired = {"light": 10, "secret-free": 1, "final-qa": 3, "merge-queue": 1}
    admitted = listener_limits(config, "danio-3", usage, desired)
    assert admitted == {"light": light, "secret-free": secret_free, "final-qa": 3, "merge-queue": 1}
    assert fit(config, "danio-3", "light", replace(usage, idle=admitted)) == Fit(
        False, "reserve:merge-queue-unit",
    )


def test_incident_shape_keeps_merge_queue_capacity_with_five_busy_pr_jobs(config):
    # Five busy PR jobs are the incident snapshot. Extra listeners represent
    # prospective demand at that snapshot, not additional observed jobs.
    usage = HostUsage(43000, {"secret-free": BusyUsage(10, 5)})
    lane = config.lanes["merge-queue"]
    without_reserve = replace(config, lanes=config.lanes | {
        "merge-queue": replace(lane, reserve_jobs=0),
    })
    demand = {"secret-free": 5}

    unprotected = listener_limits(without_reserve, "danio-3", usage, demand)
    assert unprotected == {"secret-free": 1}
    assert fit(without_reserve, "danio-3", "merge-queue", replace(usage, idle=unprotected)) == Fit(
        False, "reserve:merge-queue-unit",
    )
    protected = listener_limits(config, "danio-3", usage, demand)
    assert protected == {"secret-free": 0}
    assert fit(config, "danio-3", "merge-queue", replace(usage, idle=protected)).fits


def test_listener_limits_cap_memory_even_when_cores_are_available(config):
    usage = HostUsage(32768 + 2 * 205, idle={"light": 1})
    assert listener_limits(config, "danio-3", usage, {"light": 99}) == {"light": 2}
    assert fit(config, "danio-3", "light", replace(usage, idle={"light": 2})) == Fit(
        False, "memory-floor",
    )


def test_routing_and_capacity_share_one_file(tmp_path):
    path = tmp_path / "runners.toml"
    routing = """
[lanes.final-qa]
variable = "FINAL_QA_RUNNER"
default = "local"
[lanes.final-qa.backends.local]
value = ""
labels = ["self-hosted"]
"""
    path.write_text(DANIO + routing)
    lanes, audit = read_config(path)
    assert (list(lanes), audit) == (["final-qa"], None)
    assert read_capacity_config(path).lanes["final-qa"].reserve_jobs == 3
    path.write_text(DANIO + routing + routing.replace("final-qa", "other").replace("FINAL_QA_RUNNER", "final_qa_runner"))
    with pytest.raises(ValueError, match=r"'final-qa' and 'other'.*FINAL_QA_RUNNER"):
        read_config(path)


@pytest.mark.parametrize(("host", "lane", "error"), [("other", "light", "host other"), ("danio-3", "gpu", "lane gpu")])
def test_unknown_host_or_lane_is_named(config, host, lane, error):
    usage = HostUsage(65536, {}, {})
    with pytest.raises(ValueError, match=error):
        fit(config, host, lane, usage)
    with pytest.raises(ValueError, match=error):
        listener_limits(config, host, usage, {lane: 1})
