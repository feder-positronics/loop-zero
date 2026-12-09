"""Run checks in bwrap, with best-effort resource limits from prlimit."""

from __future__ import annotations

import ast
import errno
import hashlib
import json
import math
import os
import re
import resource
import shutil
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import asdict, replace
from os.path import commonpath
from pathlib import Path

from . import _proc, installed_version
from . import config as config_mod
from .types import CheckReport, CheckResult, Config, LoopZeroError, is_check_exit_code
from .worktree import GitError, WorktreeError, git, read_local_state

GIT_TIMEOUT = 60.0
DEFAULT_TIMEOUT = 3600.0
TIMEOUT_EXIT = 124
CHECK_SHELL = ("/bin/bash", "--posix", "-o", "pipefail", "-c")
CHECK_TAIL_BYTES = 16 * 1024
FIRST_HEARTBEAT_DELAY = 30.0
HEARTBEAT_INTERVAL = 300.0
SANDBOX_HOME = "/tmp/home"
CPU_GRANT_ENV = "HEAVY_SLOT_GRANTED_CORES"
INTELFLO_SHARD_FIRST = 14
INTELFLO_SHARD_LAST = 17
INTELFLO_SHARD_COMMAND = (
    '"$INTELFLO_CHECK_PYTHON" -I scripts/util/check_scope.py product '
    '"$INTELFLO_CHECK_PYTHON" -I scripts/util/check_runtime.py exec '
    'bash scripts/util/check-heavy.sh integration-affected'
)
SCRATCH_INDEPENDENT = ":(scratch-independent)"
_VOLATILE_ENV = {"PATH", "LANG", "LC_ALL", "TERM", CPU_GRANT_ENV}
# Only these system directories are exposed read-only by default; home tool paths
# require explicit `[checks] ro_paths`. Host homes, sockets and processes stay hidden.
SYSTEM_RO = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/opt")
# Writable binds are consumer-trusted shared caches (checks can poison them).
# Scratch binds are per-run empty directories for venvs/caches, preserving read-only source.
# Precedence inside the sandbox: SANDBOX_ENV defaults < allowlisted host vars < Config.env.
SANDBOX_ENV = {
    "PYTHONDONTWRITEBYTECODE": "1",
    "RUFF_CACHE_DIR": "/tmp/ruff-cache",
    "UV_CACHE_DIR": "/tmp/uv-cache",
    "PYTEST_ADDOPTS": "-p no:cacheprovider",
}

_CHECK_CONTEXT_ENV = {*Config.env_allowlist, "TMP", "TEMP", "TMPDIR", "UV_PYTHON_INSTALL_DIR",
                      *(name for name in SANDBOX_ENV if name.endswith("_CACHE_DIR"))}
_CHECK_MODES = {"development", "production", "staging", "testing"}
_CREDENTIAL_ENV = re.compile(
    r"PASSWORD|PASSWD|PASSPHRASE|(?:^|_)(?:PWD|PIN|PAT|AUTH|TOKEN|SECRET|CREDENTIALS?|COOKIE|"
    r"(?:API|ACCESS|PRIVATE)_KEY)(?:_|$)", re.IGNORECASE,
)


class SandboxUnavailable(LoopZeroError):
    """bubblewrap is missing or cannot create a sandbox on this host."""


@contextmanager
def _private_directories(*prefixes: str) -> Iterator[tuple[Path, ...]]:
    with _proc.unwind_on_sigterm(), ExitStack() as stack:
        try:
            with _proc.defer_sigterm():
                paths = tuple(Path(stack.enter_context(tempfile.TemporaryDirectory(prefix=prefix))) for prefix in prefixes)
            yield paths
        finally:
            # Keep the stack's own exit as a fallback if SIGTERM arrives before deferral.
            with _proc.defer_sigterm():
                stack.close()


@contextmanager
def private_review_home():
    with _private_directories("loopzero-review-home-") as (home,):
        yield home


def run_checks(config: Config, worktree: Path, *, timeout: float = DEFAULT_TIMEOUT,  # noqa: C901 - runner, reuse and cleanup paths
               progress: Callable[[str], None] | None = None,
               status: Callable[[str], None] | None = None,
               checkpoint: Callable[[CheckReport], None] | None = None,
               workflow: str | Path = "workflow.toml") -> CheckReport:
    """Run until a check fails, reporting commands via progress and stage metadata via status."""
    worktree = worktree.resolve()
    if shutil.which("bwrap") is None:
        raise SandboxUnavailable("bwrap binary missing: bwrap not found on PATH\nsudo apt install bubblewrap")
    head = _git(config, worktree, "rev-parse", "HEAD").strip()
    dirty = bool(_git(config, worktree, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none").strip())
    tracked_diff = _tracked_diff(config, worktree) if dirty else ()
    base = _check_base(config, worktree)
    settings_sha256 = settings_fingerprint(config)
    previous, resuming = (_previous(config, worktree, settings_sha256, head)
                          if config.inputs and base and not dirty else ({}, False))
    common_dir, git_dir = ((worktree / _git(config, worktree, "rev-parse", flag, paths=True)).resolve()
                           for flag in ("--git-common-dir", "--git-dir"))
    _validate_scratch(config.scratch, worktree, common_dir, git_dir)
    with _private_directories("loopzero-home-", "loopzero-scratch-") as (home, scratch_root), ExitStack() as active:
        private_parent = Path(commonpath((home, scratch_root)))
        for exposed in (*config.sandbox_ro, *config.writable):
            if private_parent.is_relative_to(Path(exposed).resolve()):
                raise SandboxUnavailable(
                    f"sandbox path {exposed!r} would expose private check directories; set TMPDIR outside it"
                )
        scratch = {entry: scratch_root / entry for entry in config.scratch}
        for entry, source in scratch.items():
            source.mkdir(parents=True, exist_ok=True)
            # Mount points must exist before bwrap binds the source read-only.
            (worktree / entry).mkdir(parents=True, exist_ok=True)
        prefix = bwrap_argv(config, worktree, home, common_dir, git_dir, scratch)
        probe(config, worktree, prefix)
        _preflight_alternates(config, worktree, prefix, common_dir)
        missing, preparations = check_preflight(config, worktree)
        results = [missing] if missing else []
        commands = () if missing else (*preparations, *config.checks)
        digests: InputDigests = {}
        last_run = _scratch_reuse_boundary(config, worktree, commands, base, previous, resuming, digests)
        scratch_writers: set[int] = set()
        group: Iterator[tuple[CheckResult, bool]] = iter(())
        for ordinal, command in enumerate(_current_commands(config, worktree, commands, settings_sha256), 1):
            check_ordinal = ordinal - len(preparations)
            if progress:
                progress(command)
            key = _input_key(config, worktree, command, "" if dirty else base or None,
                             status=status, workflow=workflow, digests=digests)
            old = previous.get((check_ordinal, command))
            if key and old and old.input_key == key and (
                ordinal > last_run or SCRATCH_INDEPENDENT in config.inputs.get(command, ())
            ):
                result = old
                status and status(f"reused {(old.reused_from or head)[:8]}")
            else:
                track_scratch = checkpoint is not None and bool(key) and bool(scratch) and check_ordinal > 0
                before = _scratch_snapshot(scratch.values()) if track_scratch else None
                if check_ordinal == INTELFLO_SHARD_FIRST and not resuming and not dirty and (
                    not previous or last_run >= len(preparations) + INTELFLO_SHARD_LAST
                ) and (plan := _intelflo_canary_plan(config, scratch, head)) is not None:
                    group = _run_intelflo_shards(config, worktree, prefix, timeout, plan, ordinal, len(commands),
                                                 settings_sha256, status)
                    active.callback(group.close)
                overlapped = False
                if (parallel := next(group, None)) is None:
                    with _stage_status(status, ordinal, len(commands)):
                        result = _run_one(config, worktree, prefix, command, timeout)
                else:
                    result, overlapped = parallel
                result = replace(result, input_key=key)
                if track_scratch and not result.exit_code and (
                    overlapped or before is None or before != _scratch_snapshot(scratch.values())
                ):
                    scratch_writers.add(check_ordinal)
            if check_ordinal > 0 or result.exit_code:
                results.append(result)
                if checkpoint is not None and (result.exit_code or result.input_key):
                    saved = tuple(results)
                    if not result.exit_code:
                        # Preserve positions for the cached suffix, leaving scratch writers unkeyed.
                        remaining = enumerate(config.checks[check_ordinal:], check_ordinal + 1)
                        unvisited = (
                            (previous.get((i, c)) if i + len(preparations) > last_run else None)
                            or CheckResult(c, 0, 0.0, "") for i, c in remaining
                        )
                        saved = tuple(replace(r, input_key=None) if i in scratch_writers else r
                                      for i, r in enumerate((*saved, *unvisited), 1))
                        saved += (INCOMPLETE_CHECK,)
                    checkpoint(CheckReport(head, dirty, saved, settings_sha256))
            if status:
                status(f"stage {ordinal}/{len(commands)}: exit {result.exit_code} ({result.duration_s:.1f}s)")
            if result.exit_code != 0:
                break
    final_head = _git(config, worktree, "rev-parse", "HEAD").strip()
    final_dirty = bool(_git(config, worktree, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none").strip())
    if (final_head, final_dirty) != (head, dirty) or (dirty and tracked_diff != _tracked_diff(config, worktree)):
        results.append(CheckResult("<worktree changed during run>", 1, 0.0, (
                    f"HEAD before: {head}; HEAD after: {final_head}; "
                    f"dirty before: {dirty}; dirty after: {final_dirty}"
        )))
        dirty = True
    return CheckReport(head, dirty, tuple(results), settings_sha256, base)


def _intelflo_canary_plan(config: Config, scratch: dict[str, Path], head: str) -> Path | None:
    if (config.repo.casefold() != "feder-positronics/intelflo" or not config.trusted_base_revision
            or config.network or len(config.checks) != 27 or ".test-runs" not in scratch
            or CPU_GRANT_ENV not in config.env_allowlist or CPU_GRANT_ENV in dict(config.env)):
        return None
    expected = tuple(f"{INTELFLO_SHARD_COMMAND} {part}" for part in ("1", "2", "3", "4", "retry"))
    if config.checks[INTELFLO_SHARD_FIRST - 1:INTELFLO_SHARD_LAST + 1] != expected or any(
        SCRATCH_INDEPENDENT in config.inputs.get(command, ()) for command in expected[:4]
    ):
        return None
    try:
        cores = float(os.environ.get(CPU_GRANT_ENV, ""))
    except ValueError:
        return None
    if not math.isfinite(cores) or cores < 4:
        return None
    plan = scratch[".test-runs"] / f"integration-selection-{head}" / "selection.json"
    return plan if _multiple_intelflo_shards(plan) is None else None


def _multiple_intelflo_shards(plan: Path) -> bool | None:
    """Wait for the first stage's atomic publication without following scratch symlinks."""
    try:
        directory = os.open(plan.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open(plan.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    return False
                data = stream.read(1024 * 1024 + 1)
        finally:
            os.close(directory)
    except FileNotFoundError:
        return None
    except OSError:
        return False
    if len(data) > 1024 * 1024:
        return False
    try:
        selection, shards, snapshot = json.loads(data)
    except (ValueError, TypeError, RecursionError):
        return False
    if selection == "ALL" and shards == [] and snapshot is None:
        return True
    return (isinstance(selection, str) and isinstance(snapshot, str)
            and isinstance(shards, list) and len(shards) == 4 and all(isinstance(part, list) for part in shards)
            and sum(bool(part) for part in shards) >= 2)


def _await_intelflo_plan(plan: Path, first: Future[CheckResult]) -> bool:
    while (multiple := _multiple_intelflo_shards(plan)) is None and not first.done():
        wait((first,), timeout=0.25)
    return bool(multiple)


def _run_intelflo_shards(
    config: Config, worktree: Path, prefix: list[str], timeout: float, plan: Path,
    start: int, total: int, settings: str, status: Callable[[str], None] | None,
) -> Iterator[tuple[CheckResult, bool]]:
    commands = config.checks[INTELFLO_SHARD_FIRST - 1:INTELFLO_SHARD_LAST]
    stages = iter(enumerate(_current_commands(config, worktree, commands, settings), start))
    cancellation = _proc.ProcessCancellation()

    def run(ordinal: int, command: str) -> CheckResult:
        with _stage_status(status, ordinal, total):
            return _run_one(config, worktree, prefix, command, timeout, cancellation=cancellation, worker_cores=2)

    with ThreadPoolExecutor(max_workers=2) as workers:
        try:
            first = workers.submit(run, *next(stages))
            if not _await_intelflo_plan(plan, first) or (first.done() and first.result().exit_code):
                yield first.result(), False
                return

            if status:
                status(f"stages {start}-{start + len(commands) - 1}/{total}: integration canary, two concurrent shards")
            running = {first: start}
            finished = {}
            next_result = start
            failed = False
            while True:
                while len(running) < 2 and not failed and (stage := next(stages, None)) is not None:
                    ordinal, command = stage
                    running[workers.submit(run, ordinal, command)] = ordinal
                if not running:
                    return
                completed, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in completed:
                    finished[running.pop(future)] = future
                    failed |= future.exception() is not None or future.result().exit_code != 0
                while next_result in finished:
                    result = finished.pop(next_result).result()
                    yield result, True
                    next_result += 1
                    if result.exit_code:
                        return
        finally:
            cancellation.stop()


def _scratch_reuse_boundary(config: Config, worktree: Path, commands: tuple[str, ...], base: str,
                            previous: dict[tuple[int, str], CheckResult], resuming: bool, digests: InputDigests) -> int:
    if config.scratch and previous:
        preparation_count = len(commands) - len(config.checks)
        for ordinal, command in reversed(list(enumerate(commands, 1))):
            try:
                key = _input_key(config, worktree, command, base, digests=digests)
            except (SandboxUnavailable, _proc.ProcTimeout, OSError, ValueError):
                # Retry the lookup in stage order so earlier failures win.
                return ordinal
            old = previous.get((ordinal - preparation_count, command))
            # A checkpoint can contain unvisited keyed stages with stale or missing results.
            if not key or (not resuming and (old is None or old.input_key != key)):
                return ordinal
    return 0


def _current_commands(config: Config, worktree: Path, commands: tuple[str, ...],
                      settings: str | None) -> Iterator[str]:
    previous = config
    for command in commands:
        if config.trusted_base_revision:
            # A failed local read does not establish that the pinned plan changed.
            latest = previous
            with suppress(config_mod.ConfigError, _proc.ProcTimeout):
                latest = config_mod.load_trusted(worktree, previous=previous)
            if (latest.trusted_base_revision != previous.trusted_base_revision
                    and (latest.checks != config.checks or settings_fingerprint(latest) != settings)):
                raise config_mod.ConfigError("trusted check plan changed during the run. "
                                             "Run loopzero check again with the current workflow.")
            previous = latest
        yield command


INCOMPLETE_CHECK_COMMAND = "<checks incomplete>"
INCOMPLETE_CHECK = CheckResult(INCOMPLETE_CHECK_COMMAND, 1, 0.0, "")


def _file_stamp(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _scratch_snapshot(paths: Iterable[Path]) -> dict[Path, tuple[int, ...]] | None:
    """Track observable changes without reading files or following symlinks."""
    pending = list(paths)
    snapshot = {}
    try:
        while pending:
            path = pending.pop()
            info = path.lstat()
            snapshot[path] = _file_stamp(info)
            if stat.S_ISDIR(info.st_mode):
                pending.extend(path.iterdir())
    except OSError:
        return None
    return snapshot


def _previous(config: Config, worktree: Path, settings_sha256: str,
              head: str) -> tuple[dict[tuple[int, str], CheckResult], bool]:
    try:
        data = json.loads(read_local_state(worktree, "checks.json"))
        if data["dirty"] is not False or not isinstance(data["head"], str) or data.get("settings_sha256") != settings_sha256:
            return {}, False
        previous, resuming = {}, False
        for ordinal, result in enumerate(data["results"], 1):
            command, key = result.get("command"), result.get("input_key")
            code, tail = result.get("exit_code"), result.get("tail", "")
            resuming |= command == INCOMPLETE_CHECK_COMMAND and code == 1 and data["head"] == head
            if (isinstance(command, str) and isinstance(key, str) and key
                    and is_check_exit_code(code) and code == 0 and isinstance(tail, str)):
                source = result.get("reused_from")
                tail = _proc.redact(tail, _check_secrets(config), *_proc.SECRET_PATTERNS)
                previous[ordinal, command] = CheckResult(
                    command, 0, 0.0, _check_tail(tail), key, source if isinstance(source, str) else data["head"])
        return previous, resuming
    except (OSError, WorktreeError, ValueError, KeyError, TypeError, AttributeError):
        return {}, False


def _check_base(config: Config, worktree: Path, *, pinned: bool = True) -> str:
    with suppress(config_mod.ConfigError, WorktreeError, _proc.ProcTimeout, OSError):
        if pinned and config.trusted_base_revision:
            return config.trusted_base_revision
        return config_mod.base_revision(worktree, config.base_branch)
    return ""


def _execution_settings(config: Config, base: str | None) -> dict:
    allowlist = [name for name in Config.env_allowlist if name in config.env_allowlist]
    allowlist.extend(sorted((set(config.env_allowlist) - set(allowlist)) & os.environ.keys()))
    return {"network": config.network, "env_allowlist": allowlist, "sandbox_ro": config.sandbox_ro,
            "writable": config.writable, "scratch": config.scratch, "env": config.env, "limits": asdict(config.limits),
            "local_shell": CHECK_SHELL, "check_runner": ["redacted-tail-v1"],
            "environment": check_environment(config), **({"base": base} if base is not None else {})}


def settings_fingerprint(config: Config) -> str:
    # A keyed stage with no paths is distinct from an unkeyed stage.
    inputs = {
        command: (tuple(dict.fromkeys(paths)), SCRATCH_INDEPENDENT in config.inputs.get(command, ()))
        for command in config.checks if (paths := _input_paths(config, command)) is not None
    }
    settings = _execution_settings(config, config.base_branch if inputs else None)
    if inputs and len(config.checks) != len(set(config.checks)):
        settings["check_runner"].append("stage-occurrences-v1")
    settings["env_allowlist"] = sorted(set(config.env_allowlist))
    settings["environment"] = SANDBOX_ENV | dict(config.env) | {"HOME": SANDBOX_HOME}
    settings["check_runner"].append("declared-environment-v1")
    return hashlib.sha256(json.dumps([settings, inputs], sort_keys=True).encode()).hexdigest()


def _input_blobs(config: Config, worktree: Path, paths: tuple[str, ...]) -> str:
    # Empty pathspecs must not accidentally mean the whole tree.
    if not paths:
        return ""
    empty = _git(config, worktree, "hash-object", "-t", "tree", "/dev/null").strip()
    return _git(config, worktree, "-c", "core.quotePath=true", "diff-tree", "--no-commit-id",
                "--raw", "-r", "--no-abbrev", empty, "HEAD", "--", *paths)


type InputDigests = dict[str, tuple[tuple[int, ...], str]]


def _read_input_digest(path: str, info: os.stat_result, digests: InputDigests | None) -> str:
    stamp = _file_stamp(info)
    if digests is not None and (cached := digests.get(path)) and cached[0] == stamp:
        return cached[1]
    with Path(path).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digests is not None and _file_stamp(os.fstat(stream.fileno())) == stamp:
            digests[path] = (stamp, digest)
    return digest


def check_inputs_match(config: Config, worktree: Path, report: CheckReport, *, bytes_only: bool = False,
                       digests: InputDigests | None = None) -> bool:
    # Whole-receipt reuse needs stage keys when additional host values might differ.
    inherited = set(config.env_allowlist).difference(_VOLATILE_ENV, dict(config.env), {"HOME"})
    base = None if bytes_only else _check_base(config, worktree, pinned=False)
    if not bytes_only and (not base or base != report.base or base != (config.trusted_base_revision or base)):
        return False
    prefixes: dict[tuple[str, ...], str | None] | None = {} if bytes_only else None
    return all((not r.input_key if bytes_only and key == "" else
                r.input_key and key and (r.input_key.startswith(key) if bytes_only else r.input_key == key))
               for r in report.results if (not bytes_only and inherited) or _input_paths(config, r.command) is not None
               for key in (_input_key(config, worktree, r.command, base, prefixes=prefixes, digests=digests),))


def _input_paths(config: Config, command: str) -> tuple[str, ...] | None:
    wildcard = config.inputs.get("*", ())
    explicit = config.inputs.get(command)
    if command == "*" or explicit is None:
        return wildcard if explicit is not None or "." in wildcard else None
    return (*(path for path in explicit if path != SCRATCH_INDEPENDENT), *wildcard)


def _input_key(config: Config, worktree: Path, command: str, base: str | None, *,
               status: Callable[[str], None] | None = None,
               workflow: str | Path = "workflow.toml",
               prefixes: dict[tuple[str, ...], str | None] | None = None,
               digests: InputDigests | None = None) -> str | None:
    if (paths := _input_paths(config, command)) is None or (base == "" and status is None):
        return None
    if prefixes is not None and paths in prefixes:
        return prefixes[paths]
    try:
        blobs = _input_blobs(config, worktree, paths)
    except (SandboxUnavailable, _proc.ProcTimeout, OSError, ValueError) as exc:
        if not base or (isinstance(exc, OSError) and exc.errno == errno.E2BIG):
            return None
        raise
    key = _hash_inputs(config, worktree, command, base, blobs, paths, digests=digests) if base != "" or not blobs else None
    if prefixes is not None:
        prefixes[paths] = key
    if key == "" and status:
        entries = {name: config.inputs[name] for name in (command, "*") if name in config.inputs}
        status(f"{workflow}: checks.inputs matched no files: {entries!r}. Running fresh.")
    return key if base != "" and (base is None or key) else None


def _hash_inputs(config: Config, worktree: Path, command: str, base: str | None,
                 blobs: str, paths: tuple[str, ...], *, digests: InputDigests | None = None) -> str | None:
    expanded = set()
    parents = set()
    try:
        root = worktree.resolve()
        root_name = os.fspath(root)
        excluded = [path for path in paths if re.match(r":(?:/?[!^]|\((?:[^),]+,)*exclude[,)])", path)]
        names = {os.path.relpath(root / re.sub(r"^:(?:/|\((?:top|literal)(?:,(?:top|literal))*\))", "", path), root)
                 for path in paths if path not in excluded}
        explicit_files = sorted(f":(literal){name}" for name in names
                                if (root / name).exists(follow_symlinks=False)
                                and not (root / name).is_dir(follow_symlinks=False))
        excluded.extend(f":(exclude,literal){path}" for path in (".loopzero", *config.scratch))
        ignored = (_git(config, root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard",
                        "--", *explicit_files, *excluded) if explicit_files else "")
        pending = [(None, name) for name in ignored.split("\0")[:-1] if name in names]
        contents = [[name for _, name in pending]] if pending else []
        pending.extend(line.split("\t", 1) for line in reversed(blobs.splitlines()))
        while pending:
            metadata, name = pending.pop()
            relative = os.fsdecode(ast.literal_eval("b" + name)) if metadata and name.startswith('"') else name
            filename = os.path.join(root_name, relative)
            parent = os.path.dirname(filename)
            if (digests is None or parent not in parents) and os.path.realpath(parent, strict=True) != parent:
                return None
            parents.add(parent)
            info = os.lstat(filename)
            mode, file_mode = metadata.split()[1] if metadata else None, info.st_mode
            if (mode == "160000" and stat.S_ISDIR(file_mode) and os.path.exists(os.path.join(filename, ".git"))
                    and _git(config, Path(filename), "rev-parse", "HEAD").strip() == metadata.split()[3]
                    and not _git(config, Path(filename), "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none").strip()):
                continue
            if mode == "160000" and stat.S_ISDIR(file_mode) and not any(Path(filename).iterdir()):
                contents.append(("uninitialized submodule", name))
            elif mode == "120000" and stat.S_ISLNK(file_mode):
                contents.append(hashlib.sha256(os.fsencode(os.readlink(filename))).hexdigest())
                path = Path(filename).resolve()
                relative_target = path.relative_to(root)  # External targets cannot be keyed.
                if path in expanded:
                    continue
                expanded.add(path)
                checkout = next((p for p in reversed(path.parents)
                                 if p.is_relative_to(root) and p != root and (p / ".git").exists()), path)
                linked = _input_blobs(config, root, (f":(literal){checkout.relative_to(root)}",))
                contents.append(linked)
                pending.extend(line.split("\t", 1) for line in reversed(linked.splitlines()))
                # Git may omit a generated target that the check still reads.
                if not linked and path.is_file(follow_symlinks=False):
                    pending.append((None, str(relative_target)))
            elif mode not in {None, "100644", "100755"} or not stat.S_ISREG(file_mode):
                return None
            else:
                digest = _read_input_digest(filename, info, digests)
                contents.append((file_mode & 0o111, digest) if mode is None else digest)
    except (OSError, ValueError, SyntaxError, RuntimeError, SandboxUnavailable, _proc.ProcTimeout):
        return None
    # An empty key certifies that the lookup found no input files.
    prefix = (hashlib.sha256(json.dumps([blobs, contents]).encode()).hexdigest() + ":"
              if blobs or contents else "")
    stage = [command, installed_version(), _execution_settings(config, base), blobs, contents] if prefix and base is not None else None
    return prefix + hashlib.sha256(json.dumps(stage, sort_keys=True).encode()).hexdigest() if stage is not None else prefix


@contextmanager
def _stage_status(status: Callable[[str], None] | None, ordinal: int, total: int):
    stopped = threading.Event()
    started = time.monotonic()

    def heartbeat():
        delay = FIRST_HEARTBEAT_DELAY
        while not stopped.wait(delay):
            status(f"stage {ordinal}/{total}: running "
                   f"({time.monotonic() - started:.1f}s elapsed)")
            delay = HEARTBEAT_INTERVAL

    reporter = threading.Thread(target=heartbeat, daemon=True) if status else None
    if reporter:
        reporter.start()
    try:
        yield
    except _proc.Terminated:
        reporter = None
        raise
    finally:
        stopped.set()
        if reporter:
            reporter.join()


def _preflight_alternates(config: Config, worktree: Path, prefix: list[str], common_dir: Path) -> None:
    if not {"GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"} & _proc.build_env(config.env_allowlist).keys():
        try:
            (common_dir / "objects/info/alternates").lstat()
        except FileNotFoundError:
            return
        except OSError:
            pass
    # Git resolves relative and transitive paths; probe actual mounts without broadening visibility.
    output = _git(config, worktree, "-c", "core.quotepath=true", "count-objects", "-v")
    for alternate in re.findall(r"^alternate: (.*)$", output, re.MULTILINE):
        if alternate.startswith('"'):
            alternate = os.fsdecode(ast.literal_eval("b" + alternate))
        remedy = (f"Git object alternate {alternate!r} is not readable in the check sandbox. "
                  f"Run `git repack -a -d` here, delete {common_dir / 'objects/info/alternates'}, "
                  "then rerun loopzero check. "
                  "Transfer this task branch to a standalone clone without --shared/--reference, "
                  "restore .loopzero/task.md, and rerun loopzero check at the same commit.")
        command = ("/bin/sh", "-c", 'test -d "$1" && test -r "$1" && test -x "$1"', "loopzero-alternate", alternate)
        try:
            result = _run_bwrap(config, worktree, prefix, command, timeout=GIT_TIMEOUT)
        except _proc.ProcTimeout:
            raise SandboxUnavailable(f"Git alternate visibility probe timed out. {remedy}") from None
        if result.exit_code != 0:
            raise SandboxUnavailable(remedy)


def check_preflight(config: Config, worktree: Path) -> tuple[CheckResult | None, tuple[str, ...]]:
    # Recognize a deliberately small argv grammar, never interpret shell syntax.
    preparations: dict[str, None] = {}
    for command in config.checks:
        if not re.fullmatch(r"[A-Za-z0-9_./=-]+(?: +[A-Za-z0-9_./=-]+)*", command):
            continue
        words = command.split()
        python = len(words) > 1 and re.fullmatch(r"python(?:3(?:\.\d+)?)?", words[0])
        script = words[1] if python else words[0]
        path = Path(script)
        target = worktree / path
        if "=" in words[0] or any(path.is_relative_to(Path(entry)) for entry in config.scratch):
            continue
        if (not path.is_absolute() and "/" in script and ".." not in path.parts
                and not any(target.resolve().is_relative_to(Path(root)) for root in config.writable)
                and not (target.is_file() or (python and target.is_dir()))):
            tail = _check_tail(
                f"Check preflight: repo-local file {script!r} is absent from this task tree. "
                "If trusted-base checks advanced, integrate the current configured base "
                "into this task branch (resolve conflicts), then rerun loopzero check; "
                "otherwise restore the required file.")
            return CheckResult(command, 1, 0.0, tail), ()
        match = re.fullmatch(r"uv run((?: --group [A-Za-z0-9_-]+)*) [A-Za-z0-9_./][A-Za-z0-9_./-]*(?: [A-Za-z0-9_./=-]+)*", command)
        if match and not config.network and (worktree / "pyproject.toml").is_file():
            groups = sorted(set(match[1].split()[1::2]))
            preparations["".join(f" --group {group}" for group in groups)] = None
    return None, tuple(f"uv sync --offline --locked{flags}{' --inexact' if i else ''}" for i, flags in enumerate(preparations))


def _validate_scratch(
    entries: tuple[str, ...], worktree: Path, common_dir: Path, git_dir: Path
) -> None:
    """Reject scratch destinations that could escape or alter Git metadata."""
    for entry in entries:
        parts = Path(entry).parts
        if not parts or entry in ("", ".") or Path(entry).is_absolute() or ".." in parts:
            raise SandboxUnavailable(f"unsafe scratch destination {entry!r}. Use a relative path inside the worktree in `checks.scratch`.")
        destination = worktree.joinpath(*parts)
        if parts[0] == ".git" or any(destination.is_relative_to(path) for path in (common_dir, git_dir)):
            raise SandboxUnavailable(f"scratch destination touches Git metadata: {entry!r}. Choose a scratch path outside Git metadata in `checks.scratch`.")
        components = (destination, *destination.parents[:len(parts) - 1])
        if any(path.is_symlink() for path in reversed(components)):
            raise SandboxUnavailable(f"scratch destination has symlink component: {entry!r}. Choose a path with no symlink components in `checks.scratch`.")


def _cap_limit(requested: int, resource_limit: int) -> int:
    hard = resource.getrlimit(resource_limit)[1]
    return requested if hard == resource.RLIM_INFINITY else min(requested, hard)


def _private_check_value(name: str, value: str) -> bool:
    normalized = value.strip()
    if name in _CHECK_CONTEXT_ENV or value == SANDBOX_ENV.get(name) or len(normalized) < 6:
        return False
    mode = name == "ENV" or name.endswith(("_ENV", "_ENVIRONMENT", "_MODE"))
    return bool(_CREDENTIAL_ENV.search(name)) or not (mode and normalized.casefold() in _CHECK_MODES)


def _check_secrets(config: Config) -> list[str]:
    """Forwarded host values to hide, longest first; committed [checks] env is public."""
    return _proc.secret_forms(value for name, value in _proc.build_env(config.env_allowlist).items()
                              if _private_check_value(name, value))


def _check_tail(text: str) -> str:
    encoded = text.rstrip("\n").encode("utf-8", errors="replace")[-CHECK_TAIL_BYTES:]
    return _proc.tail(encoded.decode("utf-8", errors="ignore"))


def _run_one(
    config: Config, worktree: Path, prefix: list[str], command: str, timeout: float, *,
    cancellation: _proc.ProcessCancellation | None = None, worker_cores: int | None = None,
) -> CheckResult:
    try:
        limits = config.limits
        argv = (
            "prlimit", f"--as={_cap_limit(limits.memory_mb * 1024 * 1024, resource.RLIMIT_AS)}",
            f"--fsize={_cap_limit(limits.file_mb * 1024 * 1024, resource.RLIMIT_FSIZE)}",
            "--", *CHECK_SHELL, command,
        )
        done = _run_bwrap(config, worktree, prefix, argv, timeout=timeout, tail_chars=CHECK_TAIL_BYTES,
                          cancellation=cancellation, worker_cores=worker_cores)
    except _proc.ProcTimeout as exc:
        tail = _proc.redact(exc.stdout, _check_secrets(config), *_proc.SECRET_PATTERNS)
        return CheckResult(command, TIMEOUT_EXIT, timeout, _check_tail(f"{tail}\n[loopzero] timed out after {timeout:g}s"))
    return CheckResult(command, done.exit_code, done.duration_s, _check_tail(done.stdout))


def probe(config: Config, worktree: Path, prefix: list[str]) -> None:
    """Raise `SandboxUnavailable` unless bwrap can build the exact sandbox we will use."""
    try:
        probe = _run_bwrap(config, worktree, prefix, ("true",), timeout=GIT_TIMEOUT)
    except _proc.ToolMissing as exc:
        message = ("bwrap was found but cannot be started: PATH is not in checks.env_allowlist; add PATH to it"
                   if "PATH" not in config.env_allowlist else
                   f"bwrap binary missing while starting the namespace probe: {exc}\nsudo apt install bubblewrap")
        raise SandboxUnavailable(message) from exc
    except _proc.ProcTimeout:
        raise SandboxUnavailable(f"bwrap namespace creation timed out after {GIT_TIMEOUT:g}s. Retry once, then ask the host operator to check bubblewrap if it still times out.") from None
    if probe.exit_code != 0:
        remedy = "\nAsk the host operator to check bubblewrap before retrying."
        if re.search("permission|user namespace|userns", probe.stderr.lower()):
            remedy = ("\nRun outside the enclosing agent sandbox or ask the host operator "
                      "to allow user namespaces for bwrap.")
        detail = _proc.tail(probe.stderr, 1)
        raise SandboxUnavailable(f"bwrap namespace creation failed: exit {probe.exit_code}"
                                 f"{f': {detail}' if detail else ''}{remedy}")


def check_environment(config: Config) -> dict[str, str]:
    return SANDBOX_ENV | _proc.build_env(config.env_allowlist, dict(config.env)) | {"HOME": SANDBOX_HOME}


def _run_bwrap(
    config: Config, worktree: Path, prefix: list[str], command: Sequence[str],
    *, timeout: float, tail_chars: int | None = None,
    cancellation: _proc.ProcessCancellation | None = None, worker_cores: int | None = None,
) -> _proc.Completed:
    if not prefix or prefix[-1] != "--":
        raise ValueError("sandbox prefix must end at the command separator")
    # Keep the environment option stream out of the launcher argv.
    with tempfile.TemporaryFile() as options:
        environment = check_environment(config)
        if worker_cores is not None:
            environment[CPU_GRANT_ENV] = str(worker_cores)
        for name, value in environment.items():
            if "\0" in value:
                raise ValueError("embedded null byte in check environment")
            options.write(os.fsencode(f"--setenv\0{name}\0{value}\0"))
        options.seek(0)
        fd = options.fileno()
        return _proc.run(
            [*prefix[:-1], "--args", str(fd), "--", *command],
            cwd=worktree, env_allowlist=("PATH",) if "PATH" in config.env_allowlist else (),
            timeout=timeout, merge_output=tail_chars is not None, tail_chars=tail_chars, pass_fds=(fd,),
            tail_secrets=_check_secrets(config) if tail_chars is not None else None,
            cancellation=cancellation,
        )


def bwrap_argv(  # noqa: C901 - one bind rule per sandbox mount class
    config: Config,
    worktree: Path,
    home: Path,
    common_dir: Path,
    git_dir: Path,
    scratch: dict[str, Path] | None = None,
    *,
    clearenv: bool = True,
    writable_binds: tuple[tuple[Path, Path], ...] = (),
) -> list[str]:
    """Build mounts and environment options before the command separator.

    Reviewers inherit their filtered environment and apply sandbox defaults.
    """
    argv = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all"]
    if config.network:
        argv.append("--share-net")
    argv += ["--cap-drop", "ALL"]
    for path in SYSTEM_RO:
        if Path(path).exists():
            argv += ["--ro-bind", path, path]
    argv += ["--dev", "/dev", "--proc", "/proc"]
    argv += ["--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", "/var/run"]
    # Restore resolv.conf (or its parent for masked symlinks) over the private tmpfs.
    if config.network:
        resolv_conf = Path("/etc/resolv.conf")
        resolved = resolv_conf.resolve()
        source, destination = resolved, resolv_conf
        if resolv_conf.is_symlink() and (resolved.is_relative_to("/tmp") or resolved.is_relative_to("/run")):
            source = destination = resolved.parent
        argv += ["--ro-bind", str(source), str(destination)]
    for flag, paths in (("--ro-bind-try", config.sandbox_ro), ("--bind-try", config.writable)):
        for path in paths:
            argv += [flag, path, path]
    for source, destination in ((home, SANDBOX_HOME), *writable_binds):
        argv += ["--bind", str(source), str(destination)]
    # Read-only tree/Git binds follow tmpfs so paths under /tmp stay visible.
    binds = [worktree]
    for path in (common_dir, git_dir):
        if not any(path.is_relative_to(seen) for seen in binds):
            binds.append(path)
    for path in binds:
        argv += ["--ro-bind", str(path), str(path)]
    for entry, source in (scratch or {}).items():
        argv += ["--bind", str(source), str(worktree / entry)]
    argv += ["--chdir", str(worktree), *(["--clearenv"] if clearenv else [])]
    if not clearenv:
        for key, value in check_environment(config).items():
            argv += ["--setenv", key, value]
    return [*argv, "--"]


def _tracked_diff(config: Config, worktree: Path) -> tuple[str, ...]:
    args = ("diff", "--binary", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none")
    return tuple(hashlib.sha256(_git(config, worktree, *args, *staged).encode()).hexdigest()
                 for staged in (("--cached",), ()))


def _git(config: Config, worktree: Path, *args: str, paths: bool = False) -> str:
    try:
        return git(worktree, *args, env_allowlist=config.env_allowlist, timeout=GIT_TIMEOUT, paths=paths, raw=True)
    except GitError as exc:
        raise SandboxUnavailable(f"{' '.join(exc.command)} failed in {worktree}: {_git_reason(exc.tail)}") from None


def _git_reason(tail: str) -> str:
    if "ambiguous argument 'HEAD'" in tail:
        return "this branch has no commit yet; make the first commit before running checks"
    return next((line for line in tail.splitlines() if line.startswith("fatal:")), _proc.tail(tail, 1))
