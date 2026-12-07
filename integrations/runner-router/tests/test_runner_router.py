import json
import subprocess
from datetime import UTC, datetime
from importlib.metadata import EntryPoint, EntryPoints, distribution, entry_points

import pytest

from loopzero_runner_router.cli import BACKEND_GROUP, main

COLLECTION = "repos/example/consumer/actions/variables"
VARIABLE = f"{COLLECTION}/FINAL_QA_RUNNER"
AUDIT = "repos/example/consumer/issues/15838/comments"
UPDATED = "2026-12-02T03:05:00Z"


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
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"value": self.value, "updated_at": UPDATED}), "",
            )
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
custom = { value = "custom", labels = ["custom-config"] }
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


def test_switch_rejects_shared_variable(cli, tmp_path, capsys):
    run, fake = cli
    cfg = tmp_path / "runners.toml"
    cfg.write_text(cfg.read_text() + """
[lanes.other]
variable = "final_qa_runner"
default = "local"
[lanes.other.backends]
local = { value = "" }
blacksmith = { value = "blacksmith" }
""")
    assert run("set", "final-qa", "blacksmith", "--reason", "Maintenance") == 1
    error = capsys.readouterr().err
    assert "FINAL_QA_RUNNER" in error
    assert "final-qa" in error and "other" in error
    assert fake.calls == []


@pytest.mark.parametrize("audit", ["", "issue_id = 15838", "issue = true", "issue = 0"])
def test_switch_requires_issue_when_audit_is_configured(cli, tmp_path, capsys, audit):
    run, fake = cli
    cfg = tmp_path / "runners.toml"
    cfg.write_text(cfg.read_text().replace("issue = 15838", audit))
    assert run("set", "final-qa", "blacksmith", "--reason", "Maintenance") == 1
    assert "audit.issue must be a positive integer" in capsys.readouterr().err
    assert fake.calls == []


def test_switch_allows_omitted_audit_table(cli, tmp_path):
    run, fake = cli
    cfg = tmp_path / "runners.toml"
    cfg.write_text(cfg.read_text().split("[audit]")[0])
    assert run("set", "final-qa", "blacksmith", "--reason", "Maintenance") == 0
    assert fake.value == "blacksmith"
    assert all(path != AUDIT for _, path, _ in fake.calls)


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
        "updated_at": None if value is None else UPDATED,
    }]
    assert all(method == "GET" for method, _, _ in fake.calls)


def test_status_displays_unknown_value(cli, capsys):
    run, fake = cli
    fake.value = "manual"
    assert run("status") == 0
    output = capsys.readouterr().out
    assert "FINAL_QA_RUNNER=manual -> unknown value" in output
    assert f"updated_at: {UPDATED}" in output


def test_inaccessible_repository_is_not_reported_as_unset(cli, capsys):
    run, fake = cli
    fake.deny_reads = True
    assert run("status") == 1
    output = capsys.readouterr()
    assert "HTTP 404" in output.err
    assert not output.out


def test_installed_backend_entry_points(tmp_path, monkeypatch):
    plugin_dist = tmp_path / "custom_router-0.dist-info"
    plugin_dist.mkdir()
    (plugin_dist / "METADATA").write_text("Name: custom-router\nVersion: 0\n")
    (plugin_dist / "entry_points.txt").write_text(
        f"[{BACKEND_GROUP}]\ncustom = loopzero_runner_router.backends:labels\n",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    assert "custom" in entry_points(group=BACKEND_GROUP).names

    plugins = distribution("loopzero-runner-router").entry_points.select(group=BACKEND_GROUP)
    assert sorted(plugin.name for plugin in plugins) == ["blacksmith", "github", "local"]
    assert all(callable(plugin.load()) for plugin in plugins)


def test_status_uses_config_labels_without_plugin(cli, capsys, monkeypatch):
    run, fake = cli
    fake.value = "custom"
    monkeypatch.setattr("loopzero_runner_router.cli.entry_points", lambda **_: EntryPoints(()))
    assert run("status", "--json") == 0
    assert json.loads(capsys.readouterr().out)[0]["labels"] == ["custom-config"]


def test_builtin_backend_ignores_colliding_plugins(cli, capsys, monkeypatch):
    run, fake = cli
    fake.value = "blacksmith"
    plugins = (*entry_points(group=BACKEND_GROUP), EntryPoint("blacksmith", "missing:labels", BACKEND_GROUP))
    monkeypatch.setattr("loopzero_runner_router.cli.entry_points", lambda **_: EntryPoints(plugins))
    assert run("status", "--json") == 0
    assert json.loads(capsys.readouterr().out)[0]["labels"] == ["blacksmith-8vcpu-ubuntu-2404"]


def test_custom_plugin_supplies_labels(cli, capsys, monkeypatch):
    run, fake = cli
    fake.value = "custom"
    plugin = EntryPoint("custom", "custom_package:labels", BACKEND_GROUP)
    monkeypatch.setattr(EntryPoint, "load", lambda _: lambda lane, backend: [lane.variable, backend])
    monkeypatch.setattr("loopzero_runner_router.cli.entry_points", lambda **_: EntryPoints((plugin,)))
    assert run("status", "--json") == 0
    assert json.loads(capsys.readouterr().out)[0]["labels"] == ["FINAL_QA_RUNNER", "custom"]


def test_broken_plugin_is_a_cli_error(cli, capsys, monkeypatch):
    run, fake = cli
    fake.value = "custom"
    broken = EntryPoint("custom", "missing_module:labels", BACKEND_GROUP)
    monkeypatch.setattr("loopzero_runner_router.cli.entry_points", lambda **_: EntryPoints((broken,)))
    assert run("status") == 1
    assert "backend plugin 'custom' failed" in capsys.readouterr().err


def test_duplicate_backend_plugins_are_a_cli_error(cli, capsys, monkeypatch):
    run, fake = cli
    fake.value = "custom"
    twins = tuple(EntryPoint("custom", f"pkg{n}:labels", BACKEND_GROUP) for n in (1, 2))
    monkeypatch.setattr("loopzero_runner_router.cli.entry_points", lambda **_: EntryPoints(twins))
    assert run("status") == 1
    assert "several installed plugins register backend 'custom'" in capsys.readouterr().err


@pytest.mark.parametrize(("reading", "expected"), [
    ("reading", "$2.25 (estimated)"), ("unavailable", "unavailable"),
    ("stale", "unavailable"), ("missing", "unavailable"),
])
def test_status_shows_paid_spend_for_inactive_backend(cli, capsys, tmp_path, monkeypatch, reading, expected):
    run, _ = cli
    instant = datetime(2026, 12, 2, 0, 5, tzinfo=UTC)
    monkeypatch.setattr("loopzero_runner_router.cli.datetime", type("Clock", (), {"now": instant.astimezone}))
    cfg = tmp_path / "runners.toml"
    cfg.write_text(cfg.read_text().replace(
        '["blacksmith-8vcpu-ubuntu-2404"] }',
        '["blacksmith-8vcpu-ubuntu-2404"], spend = { path = "spend.jsonl", daily_cap_usd = 3 } }',
    ))
    records = [{"day": "2026-12-01", "cost_usd": 9}]
    if reading in ("reading", "unavailable"):
        records.extend([{"day": "2026-12-02", "cost_usd": 1}, {
            "day": "2026-12-02", "cost_usd": 2.25 if reading == "reading" else None, "estimated": True,
        }])
    if reading != "missing":
        (tmp_path / "spend.jsonl").write_text("\n".join(map(json.dumps, records)) + "\n{")
    assert run("status") == 0
    assert f"blacksmith spend (2026-12-02 UTC): {expected} / $3.00 cap" in capsys.readouterr().out
    assert run("status", "--json") == 0
    row = json.loads(capsys.readouterr().out)[0]
    assert row["backend"] == "local"
    assert row["spend"] == {"blacksmith": {
        "day": "2026-12-02", "cost_usd": 2.25 if reading == "reading" else None,
        "daily_cap_usd": 3, "estimated": reading == "reading",
    }}
