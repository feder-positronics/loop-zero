from concurrent.futures import ThreadPoolExecutor

import pytest

from loopzero_runner_router.capacity import BusyUsage, Fit, HostUsage
from loopzero_runner_router.listener import decide, usage
from loopzero_runner_router.listener.leases import reserve
from loopzero_runner_router.listener.probe import probe_source

POLICY = """
[hosts.danio-3]
cores = 8
memory_floor_mib = 100
[lanes.merge-queue.capacity]
cores = 2
reserve_jobs = 1
[lanes.final-qa.capacity]
cores = 2
reserve_jobs = 1
[lanes.secret-free.capacity]
cores = 2
memory_mib = 20
[lanes.background.capacity]
cores = 1
"""


@pytest.fixture
def policy(tmp_path):
    path = tmp_path / "capacity.toml"
    path.write_text(POLICY)
    return path


@pytest.mark.parametrize(("memory", "busy", "expected"), [
    (120, 2, Fit(True, "fits")),
    (120, 4, Fit(False, "reserve:merge-queue")),
    (119, 2, Fit(False, "memory-floor")),
])
def test_registration_verdict(policy, memory, busy, expected):
    def read_usage(_config):
        return HostUsage(memory, {"secret-free": BusyUsage(busy, 1)})

    assert decide(policy, "danio-3", "secret-free", read_usage) == expected


@pytest.mark.parametrize(("background", "cores", "expected"), [
    (False, 7, Fit(False, "core-budget")), (True, 2, Fit(True, "fits")),
    (False, 3, Fit(False, "reserve:merge-queue")), (True, 3, Fit(False, "reserve:merge-queue")),
])
def test_unclassified_busy_slots(policy, background, cores, expected):
    policy.write_text(POLICY + "reserve_jobs = 1\n" if background else POLICY.split("[lanes.background")[0])
    snapshot = {"memory_mib": 120, "slots": [{"identity": None, "label": "unknown", "cores": cores}]}
    assert decide(policy, "danio-3", "secret-free", lambda c: usage(c, snapshot, [], {}, "background")) == expected

@pytest.mark.parametrize("contents", [None, "invalid", POLICY.replace("cores = 8", "cores = 3")])
def test_unavailable_policy_does_not_read_usage(tmp_path, contents):
    path = tmp_path / "capacity.toml"
    if contents is not None:
        path.write_text(contents)

    def unexpected_probe(_config):
        pytest.fail("unavailable policy should bypass sampling")

    assert decide(path, "danio-3", "secret-free", unexpected_probe) == Fit(
        True, "config-unavailable",
    )


def test_unavailable_usage_allows_registration(policy):
    def unavailable(_config):
        raise OSError("probe failed")

    assert decide(policy, "danio-3", "secret-free", unavailable) == Fit(True, "usage-unavailable")


def test_concurrent_mints_share_one_remaining_promise(policy, tmp_path):
    def attempt(_index):
        return reserve(
            tmp_path / "leases", policy, "danio-3", "secret-free", f"listener-{_index}",
            lambda: {"memory_mib": 120, "slots": []}, {}, "background",
        )

    with ThreadPoolExecutor(2) as executor:
        results = list(executor.map(attempt, range(2)))
    allowed = [lease for verdict, lease in results if verdict.fits]
    try:
        assert len(allowed) == 1
        assert any(verdict == Fit(False, "memory-floor") for verdict, _ in results)
    finally:
        for lease in allowed:
            lease.close()
    verdict, lease = attempt(0)
    assert verdict == Fit(True, "fits")
    lease.close()


@pytest.mark.parametrize("lease_lane", ["secret-free", "other-lane"])
def test_busy_broker_replaces_its_idle_promise(policy, tmp_path, lease_lane):
    policy.write_text(POLICY + "\n[lanes.other-lane.capacity]\ncores = 2\nmemory_mib = 20\n")
    directory = tmp_path / "leases"
    aliases = {"secret-free": "secret-free"}
    snapshot = {"memory_mib": 120, "slots": []}

    def attempt(identity, lane="secret-free"):
        return reserve(
            directory, policy, "danio-3", lane, identity,
            lambda: snapshot, aliases, "background",
        )

    _, first = attempt("first", lease_lane)
    with first:
        snapshot["slots"].append({"identity": "first", "label": "secret-free", "cores": 1})
        verdict, second = attempt("second")
        assert verdict == Fit(True, "fits")
        with second:
            snapshot["memory_mib"] += 20
            verdict, third = attempt("third")
            assert third is None
            assert verdict == Fit(False, "reserve:merge-queue")


def test_remote_probe_reads_live_locks(tmp_path, monkeypatch):
    import fcntl
    import json

    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "heavy-slot"
    root.mkdir()
    held = root / "heavy-remote-1.lock"
    idle = root / "heavy-remote-2.lock"
    idle.touch()
    held.with_suffix(".lock.job.json").write_text(json.dumps({
        "cost": 2, "kind": "jit-job", "label": "secret-free", "capacity_identity": "first",
    }))
    # Execute the same standalone script sent over SSH.
    with held.open("w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        # The probe must find held locks without trying the live slot locks.
        monkeypatch.setattr(fcntl, "flock", lambda *_: pytest.fail("probe took a slot lock"))
        captured = []
        exec(probe_source(r"heavy-tests\.lock"), {"print": captured.append})
    snapshot, = map(json.loads, captured)
    assert snapshot["memory_mib"] > 0
    assert snapshot["slots"] == [{"cores": 2, "label": "secret-free", "identity": "first"}]


def test_disabled_policy_reclaims_finished_leases(tmp_path):
    directory = tmp_path / "leases"
    for _ in range(2):
        verdict, lease = reserve(
            directory, tmp_path / "missing", "danio-3", "secret-free", "listener",
            lambda: pytest.fail("disabled policy should bypass sampling"), {}, "background",
        )
        assert verdict == Fit(True, "config-unavailable")
        lease.close()
    assert len(list(directory.glob("listener-*"))) == 1


def test_degraded_lease_scan_still_leases_and_stale_lanes_are_skipped(policy, tmp_path):
    import fcntl

    directory = tmp_path / "leases"
    directory.mkdir(mode=0o755)
    (directory / "listener-stale").write_text('["removed-lane", "old"]')
    (directory / "listener-broken").write_text("{")
    args = policy, "danio-3", "secret-free"
    sample = lambda: {"memory_mib": 120, "slots": [{"label": "old", "cores": 1, "identity": None}]}  # noqa: E731
    with (directory / "listener-stale").open() as stale, (directory / "listener-broken").open() as broken:
        fcntl.flock(stale, fcntl.LOCK_EX)
        fcntl.flock(broken, fcntl.LOCK_EX)
        verdict, lease = reserve(directory, *args, "next", sample, {}, "background")
        assert (verdict, lease is not None) == (Fit(True, "usage-unavailable"), True)
        lease.close()
        broken.close()
        verdict, lease = reserve(directory, *args, "fresh", sample, {"old": "gone"}, "background")
        assert verdict == Fit(True, "fits")
        lease.close()
    assert directory.stat().st_mode & 0o777 == 0o700
    with pytest.raises(ValueError):
        reserve(directory, *args, None, sample, {}, "background")
