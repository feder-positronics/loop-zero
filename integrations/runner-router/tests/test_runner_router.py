import json
import subprocess
from importlib.metadata import EntryPoint, EntryPoints, entry_points

import pytest

from loopzero_runner_router.cli import BACKEND_GROUP, main

COLLECTION = "repos/example/consumer/actions/variables"
VARIABLE = f"{COLLECTION}/FINAL_QA_RUNNER"
AUDIT = "repos/example/consumer/issues/15838/comments"


class FakeGitHub:
    def __init__(self):
        self.value = None
        self.calls = []
        self.keep_old_value = False
        self.fail_audit = False
        self.deny_reads = False

    def run(self, command, **kwargs):
        if command == ["git", "remote", "get-url", "origin"]:
            return subprocess.CompletedProcess(command, 0, "git@github.com:example/consumer.git\n", "")
        assert command[:5] == ["gh", "api", "--hostname", "github.com", "--method"]
        method, path, *flags = command[5:]
        body = json.loads(kwargs["input"]) if flags else None
        assert flags == (["--input", "-"] if body else [])
        self.calls.append((method, path, body))
        if method == "GET" and path == VARIABLE and self.value is not None and not self.deny_reads:
            return subprocess.CompletedProcess(command, 0, json.dumps({"value": self.value}), "")
        if self._missing(method, path):
            return subprocess.CompletedProcess(command, 1, "", "gh: Not Found (HTTP 404)\n")
        if method == "POST" and path == AUDIT and self.fail_audit:
            return subprocess.CompletedProcess(command, 1, "", "gh: Forbidden (HTTP 403)\n")
        if method == "DELETE":
            self.value = None
        if path in (COLLECTION, VARIABLE) and body and not self.keep_old_value:
            self.value = body["value"]
        return subprocess.CompletedProcess(command, 0, "", "")

    def _missing(self, method, path):
        if method == "GET" and self.deny_reads:
            return True
        return path == VARIABLE and method in ("GET", "DELETE") and self.value is None


@pytest.fixture
def cli(tmp_path, monkeypatch):
    cfg = tmp_path / "runners.toml"
    cfg.write_text("""
[lanes.final-qa]
variable = "FINAL_QA_RUNNER"
default = "local"
[lanes.final-qa.backends]
local = { value = "", labels = ["self-hosted", "final-qa"] }
blacksmith = { value = "blacksmith", labels = ["blacksmith-8vcpu-ubuntu-2404"] }
[audit]
issue = 15838
""")
    fake = FakeGitHub()
    monkeypatch.setattr(subprocess, "run", fake.run)

    def run(*args, explicit_repo=True):
        opts = ["--repo", "example/consumer"] if explicit_repo else []
        return main([*args, "--config", str(cfg), *opts])

    return run, fake


@pytest.mark.parametrize(
    ("initial", "method", "path", "body"),
    [
        (None, "POST", COLLECTION, {"name": "FINAL_QA_RUNNER", "value": "blacksmith"}),
        ("old-value", "PATCH", VARIABLE, {"value": "blacksmith"}),
    ],
)
def test_set_writes_and_verifies_before_audit(cli, initial, method, path, body):
    run, fake = cli
    fake.value = initial
    reason = "Maintenance {repo}"
    assert run("set", "final-qa", "blacksmith", "--reason", reason) == 0
    assert fake.value == "blacksmith"
    assert fake.calls[-3:] == [
        (method, path, body),
        ("GET", VARIABLE, None),
        (
            "POST",
            AUDIT,
            {"body": f"runner lane final-qa -> blacksmith (FINAL_QA_RUNNER=blacksmith): {reason}"},
        ),
    ]


@pytest.mark.parametrize("initial", ["blacksmith", "", None])
def test_default_deletes_variable(cli, initial):
    run, fake = cli
    fake.value = initial
    assert run("set", "final-qa", "local", "--reason", "Restored") == 0
    assert fake.value is None
    assert fake.calls[0] == ("DELETE", VARIABLE, None)
    assert fake.calls[-1] == (
        "POST", AUDIT, {"body": "runner lane final-qa -> local (FINAL_QA_RUNNER=unset): Restored"},
    )


def test_read_back_mismatch_fails_without_audit(cli, capsys):
    run, fake = cli
    fake.keep_old_value = True
    assert run("set", "final-qa", "blacksmith", "--reason", "Maintenance") == 1
    assert "read-back mismatch" in capsys.readouterr().err
    assert all(path != AUDIT for _, path, _ in fake.calls)


@pytest.mark.parametrize(
    ("lane", "backend", "error"),
    [("missing", "local", "unknown lane"), ("final-qa", "missing", "unknown backend")],
)
def test_invalid_selection_makes_no_api_call(cli, capsys, lane, backend, error):
    run, fake = cli
    assert run("set", lane, backend, "--reason", "Maintenance") == 1
    assert fake.calls == []
    assert error in capsys.readouterr().err


def test_audit_failure_preserves_success(cli, capsys):
    run, fake = cli
    fake.fail_audit = True
    assert run("set", "final-qa", "blacksmith", "--reason", "Maintenance") == 0
    assert fake.value == "blacksmith"
    assert len([path for _, path, _ in fake.calls if path == AUDIT]) == 1
    assert "warning: switch verified but audit comment failed" in capsys.readouterr().err


def test_dry_run_uses_origin_without_network(cli, capsys):
    run, fake = cli
    assert run("set", "final-qa", "blacksmith", "--reason", "Maintenance", "--dry-run",
               explicit_repo=False) == 0
    assert "dry-run for example/consumer" in capsys.readouterr().out
    assert fake.calls == []


@pytest.mark.parametrize(
    ("value", "backend", "default", "labels"),
    [
        (None, "local", True, ["self-hosted", "final-qa"]),
        ("", "local", True, ["self-hosted", "final-qa"]),
        ("blacksmith", "blacksmith", False, ["blacksmith-8vcpu-ubuntu-2404"]),
        ("manual", None, False, []),
    ],
)
def test_status_json(cli, capsys, value, backend, default, labels):
    run, fake = cli
    fake.value = value
    assert run("status", "--json") == 0
    assert json.loads(capsys.readouterr().out) == [{
        "lane": "final-qa", "variable": "FINAL_QA_RUNNER", "value": value,
        "backend": backend, "default": default, "labels": labels,
    }]
    assert all(method == "GET" for method, _, _ in fake.calls)


def test_status_displays_unknown_value(cli, capsys):
    run, fake = cli
    fake.value = "manual"
    assert run("status") == 0
    assert "FINAL_QA_RUNNER=manual -> unknown value" in capsys.readouterr().out


def test_inaccessible_repository_is_not_reported_as_unset(cli, capsys):
    run, fake = cli
    fake.deny_reads = True
    assert run("status") == 1
    output = capsys.readouterr()
    assert "HTTP 404" in output.err
    assert not output.out


def test_installed_backend_entry_points():
    plugins = entry_points(group=BACKEND_GROUP)
    assert sorted(plugin.name for plugin in plugins) == ["blacksmith", "github", "local"]
    assert all(callable(plugin.load()) for plugin in plugins)


def test_status_uses_config_labels_without_plugin(cli, capsys, monkeypatch):
    run, fake = cli
    fake.value = "blacksmith"
    monkeypatch.setattr("loopzero_runner_router.cli.entry_points", lambda **_: EntryPoints(()))
    assert run("status", "--json") == 0
    assert json.loads(capsys.readouterr().out)[0]["labels"] == ["blacksmith-8vcpu-ubuntu-2404"]


def test_broken_plugin_is_a_cli_error(cli, capsys, monkeypatch):
    run, fake = cli
    fake.value = "blacksmith"
    broken = EntryPoint("blacksmith", "missing_module:labels", BACKEND_GROUP)
    monkeypatch.setattr("loopzero_runner_router.cli.entry_points", lambda **_: EntryPoints((broken,)))
    assert run("status") == 1
    assert "backend plugin 'blacksmith' failed" in capsys.readouterr().err


def test_duplicate_backend_plugins_are_a_cli_error(cli, capsys, monkeypatch):
    run, fake = cli
    fake.value = "blacksmith"
    twins = tuple(EntryPoint("blacksmith", f"pkg{n}:labels", BACKEND_GROUP) for n in (1, 2))
    monkeypatch.setattr("loopzero_runner_router.cli.entry_points", lambda **_: EntryPoints(twins))
    assert run("status") == 1
    assert "several installed plugins register backend 'blacksmith'" in capsys.readouterr().err
