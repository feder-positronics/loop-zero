import json
import os
import signal
import sys
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Lock

import pytest

from loopzero import cli, sandbox
from loopzero.types import CheckResult, Config
from tests.conftest import git
from tests.test_sandbox import bwrap_log, make_config  # noqa: F401 - shared sandbox fixture

pytestmark = pytest.mark.usefixtures("bwrap_log")

SHARDS = tuple(
    '"$INTELFLO_CHECK_PYTHON" -I scripts/util/check_scope.py product '
    '"$INTELFLO_CHECK_PYTHON" -I scripts/util/check_runtime.py exec '
    f'bash scripts/util/check-heavy.sh integration-affected {part}'
    for part in ("1", "2", "3", "4", "retry")
)
BEFORE = tuple(f"echo before-{i}" for i in range(13))
AFTER = tuple(f"echo after-{i}" for i in range(9))


def intelflo_config(repo: Path) -> Config:
    return make_config(
        repo="feder-positronics/intelflo", checks=(*BEFORE, *SHARDS, *AFTER),
        trusted_base_revision=git(repo, "rev-parse", "HEAD").strip(), scratch=(".test-runs",),
        env_allowlist=("PATH", "HOME", sandbox.CPU_GRANT_ENV), inputs={"*": (".",)},
    )


def shard_plan(config: Config, argv: list[str], worktree: Path) -> Path:
    scratch = next(
        Path(argv[i + 1])
        for i, value in enumerate(argv)
        if value == "--bind" and argv[i + 2] == str(worktree / ".test-runs")
    )
    return scratch / f"integration-selection-{config.trusted_base_revision}" / "selection.json"


def publish_plan(path: Path, partitions: list[list[str]]) -> None:
    path.parent.mkdir(parents=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(["\n".join(test for part in partitions for test in part), partitions, "timings"]))
    temporary.replace(path)


def test_canary_preserves_ordered_results_and_waits_for_retry(git_repo, monkeypatch):
    config = intelflo_config(git_repo)
    git(git_repo, "config", "status.showUntrackedFiles", "no")
    planned = [[f"tests/integration/test_{i}.py"] for i in range(1, 5)]
    started_third = Event()
    locked = Lock()
    running = set()
    finished = set()
    snapshots = []
    levels = []

    def run(config, worktree, prefix, command, timeout, *, cancellation=None, worker_cores=None):
        if command not in SHARDS:
            return CheckResult(command, 0, 0.1, command)
        partition = command.rsplit(" ", 1)[-1]
        plan = shard_plan(config, prefix, worktree)
        if partition == "retry":
            assert finished == {"1", "2", "3", "4"}
            return CheckResult(command, 0, 0.1, "retry barrier")
        parallel = worker_cores is not None
        if parallel:
            assert worker_cores == 2
        if partition == "1":
            publish_plan(plan, planned)
        assert json.loads(plan.read_text())[1:] == [planned, "timings"]
        with locked:
            running.add(partition)
            levels.append(len(running))
        if parallel and partition == "1":
            assert started_third.wait(5), "the second worker did not refill while shard 1 was running"
        if partition == "3":
            started_third.set()
        with locked:
            running.remove(partition)
            finished.add(partition)
        return CheckResult(command, 0, 0.1, planned[int(partition) - 1][0] + "::test_case")

    monkeypatch.setattr(sandbox, "_run_one", run)
    monkeypatch.setenv(sandbox.CPU_GRANT_ENV, "2")
    serial = sandbox.run_checks(config, git_repo)
    assert levels == [1, 1, 1, 1]
    levels.clear()
    finished.clear()
    started_third.clear()
    monkeypatch.setenv(sandbox.CPU_GRANT_ENV, "4")
    parallel = sandbox.run_checks(config, git_repo, checkpoint=snapshots.append)

    assert len(parallel.results) == 27 and max(levels) == 2
    assert parallel.settings_sha256 == serial.settings_sha256
    assert parallel.head == serial.head
    assert cli._check_report_problem(git_repo, parallel, config, parallel.head) is None
    assert [(r.command, r.exit_code, r.tail) for r in parallel.results] == [
        (r.command, r.exit_code, r.tail) for r in serial.results
    ]
    assert len(snapshots) == 27
    for report in snapshots[13:17]:
        assert report.results[-1] == sandbox.INCOMPLETE_CHECK
        assert all(result.input_key is None for result in report.results[13:17])


@pytest.mark.parametrize("exit_code", [1, sandbox.TIMEOUT_EXIT])
def test_failed_canary_keeps_first_failure_and_resume_serial(
    git_repo, monkeypatch, exit_code,
):
    config = intelflo_config(git_repo)
    git(git_repo, "config", "status.showUntrackedFiles", "no")
    monkeypatch.setenv(sandbox.CPU_GRANT_ENV, "4")
    active = Event()
    stopped = Event()
    planned = [["test_one.py"], ["test_two.py"], [], []]
    started = []
    fail = True

    class Cancellation:
        def stop(self):
            stopped.set()

    def run(config, worktree, prefix, command, timeout, *, cancellation=None, worker_cores=None):
        started.append(command)
        if command == SHARDS[0]:
            publish_plan(shard_plan(config, prefix, worktree), planned)
            if fail:
                assert active.wait(5)
                return CheckResult(command, exit_code, 0.1, "shard 1 failed")
        if command == SHARDS[1] and fail:
            active.set()
            assert stopped.wait(5), "failed first stage did not cancel its sibling"
        if not fail:
            assert cancellation is None
        return CheckResult(command, 0, 0.1, "ok")

    monkeypatch.setattr(sandbox._proc, "ProcessCancellation", Cancellation)
    monkeypatch.setattr(sandbox, "_run_one", run)
    report = sandbox.run_checks(config, git_repo)
    assert [(r.command, r.exit_code) for r in report.results] == [
        *((command, 0) for command in BEFORE), (SHARDS[0], exit_code)
    ]
    assert set(started) == {*BEFORE, *SHARDS[:2]}
    assert stopped.is_set()

    fail = False
    # An interrupted group leaves earlier stages reusable but runs scratch-dependent shards serially.
    scratch_checkpoint = sandbox.CheckReport(
        report.head, False, (*report.results[:13], sandbox.INCOMPLETE_CHECK), report.settings_sha256,
    )
    cli._save_report(git_repo, scratch_checkpoint)
    resumed = sandbox.run_checks(config, git_repo)
    assert resumed.ok and len(resumed.results) == 27


def test_single_shard_stays_serial(git_repo, monkeypatch):
    config = intelflo_config(git_repo)
    git(git_repo, "config", "status.showUntrackedFiles", "no")
    monkeypatch.setenv(sandbox.CPU_GRANT_ENV, "4")
    commands = []

    def run(config, worktree, prefix, command, timeout, *, cancellation=None, worker_cores=None):
        commands.append(command)
        if command == SHARDS[0]:
            publish_plan(shard_plan(config, prefix, worktree), [["one.py"], [], [], []])
        else:
            assert cancellation is None
        return CheckResult(command, 0, 0.1, "ok")

    monkeypatch.setattr(sandbox, "_run_one", run)
    report = sandbox.run_checks(config, git_repo)
    assert report.ok and tuple(commands) == config.checks


def test_interrupted_checkpoint_reaps_active_shard(git_repo, monkeypatch):
    config = intelflo_config(git_repo)
    git(git_repo, "config", "status.showUntrackedFiles", "no")
    monkeypatch.setenv(sandbox.CPU_GRANT_ENV, "4")
    ready = Event()
    pids = []
    exits = []

    class ObservedCancellation(sandbox._proc.ProcessCancellation):
        @contextmanager
        def track(self, process):
            with super().track(process):
                pids.append(process.pid)
                ready.set()
                yield

    def run(config, worktree, prefix, command, timeout, *, cancellation=None, worker_cores=None):
        if command == SHARDS[0]:
            publish_plan(shard_plan(config, prefix, worktree), [["one.py"], ["two.py"], [], []])
            assert ready.wait(5)
        if command == SHARDS[1]:
            child = sandbox._proc.run(
                [sys.executable, "-c", "import signal; signal.pause()"],
                cwd=worktree, env_allowlist=(), timeout=10, cancellation=cancellation,
            )
            exits.append(child.exit_code)
        return CheckResult(command, 0, 0.1, "ok")

    def checkpoint(report):
        if report.results[13].tail == "ok":
            raise KeyboardInterrupt

    monkeypatch.setattr(sandbox._proc, "ProcessCancellation", ObservedCancellation)
    monkeypatch.setattr(sandbox, "_run_one", run)
    with pytest.raises(KeyboardInterrupt):
        sandbox.run_checks(config, git_repo, checkpoint=checkpoint)

    assert exits == [-signal.SIGKILL]
    with pytest.raises(ProcessLookupError):
        os.kill(pids[0], 0)
