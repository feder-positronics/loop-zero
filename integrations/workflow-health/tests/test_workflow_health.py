import base64
import json
from datetime import UTC, datetime, timedelta
from subprocess import CompletedProcess
from threading import Barrier

import pytest

from loopzero_workflow_health import cli, delivery
from loopzero_workflow_health.config import parse
from loopzero_workflow_health.delivery import collect, lease
from loopzero_workflow_health.github import GitHub, GitHubError, instant, timestamp

NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)
CONFIG = """\
[[scheduled]]
workflow = "release-parity-check.yml"
branch = "main"
max_age_hours = 8
failure_threshold = 2

[delivery]
candidate_workflow = "ci.yml"
candidate_branch_prefix = "mergify/merge-queue/"
policy_workflows = ["eligibility.yml"]
excluded_pr_authors = ["mergify[bot]"]
"""


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def run_record(age, conclusion="success"):
    return {
        "id": age, "created_at": timestamp(NOW - timedelta(hours=age)),
        "conclusion": conclusion, "html_url": f"https://github.com/acme/demo/actions/runs/{age}",
    }


class GitHubStub:
    def __init__(self):
        self.runs = []
        self.issues = []
        self.writes = []
        self.config = CONFIG
        self.fail_scheduled = False

    def request(self, path="", *, method="GET", params=None, payload=None):
        if method != "GET":
            return self.write(method, path, payload)
        if path == "":
            return {"default_branch": "trunk"}
        if path == "contents/health.toml":
            assert params == {"ref": "trunk"}
            return {"encoding": "base64", "type": "file",
                    "content": base64.b64encode(self.config.encode()).decode()}
        if path == "actions/workflows/release-parity-check.yml/runs":
            assert params == {"branch": "main", "event": "schedule", "status": "completed",
                              "per_page": 2}
            if self.fail_scheduled:
                raise GitHubError("scheduled query failed")
            return {"workflow_runs": self.runs}
        if path == "actions/runs" or path.startswith("actions/workflows/"):
            return {"total_count": 0, "workflow_runs": []}
        if path == "pulls":
            return []
        if path == "issues":
            assert params["state"] == "open"
            if getattr(self, "lagging", False) and self.issues:
                self.lagging = False
                return []
            return [issue for issue in self.issues if issue["state"] == "open"]
        pytest.fail(f"unexpected call {method} {path}")

    def write(self, method, path, payload):
        self.writes.append((method, path))
        if path == "issues" and method == "POST":
            self.issues.append({
                "number": len(self.issues) + 1, "state": "open", "user": {"type": "Bot"}, **payload,
            })
            return self.issues[-1]
        if path.startswith("issues/") and method == "PATCH":
            assert set(payload) == {"body"}
            issue = self.issues[int(path.split("/")[1]) - 1]
            issue.update(payload)
            return issue
        pytest.fail(f"unexpected call {method} {path}")


@pytest.fixture
def invocation(tmp_path, monkeypatch):
    client = GitHubStub()
    monkeypatch.setattr(cli, "GitHub", lambda _repo: client)
    monkeypatch.setattr(cli, "datetime", Clock)
    monkeypatch.setenv("HOME", str(tmp_path))
    output = tmp_path / "readings.json"
    call = ["run", "--repo", "acme/demo", "--readings", str(output)]
    return client, output, call


def test_stale_rerun_reuses_issue_and_updates_changed_evidence(invocation):
    client, output, call = invocation
    client.lagging = True
    client.runs = [run_record(10)]
    assert cli.main(call) == 0
    assert client.writes == [("POST", "issues")]
    reading = json.loads(output.read_text())
    assert reading["generated_at"] == "2026-12-04T12:00:00Z"
    assert reading["scheduled"][0]["status"] == "stale"
    assert reading["scheduled"][0]["age_hours"] == 10
    assert reading["scheduled"][0]["latest_run"]["id"] == 10
    assert client.issues[0]["body"].startswith("<!-- loopzero:workflow-health:")
    assert cli.main(call) == 0
    assert client.writes == [("POST", "issues")]

    client.runs = [run_record(9)]
    assert cli.main(call) == 0
    assert client.writes[-1] == ("PATCH", "issues/1")
    assert "/actions/runs/9" in client.issues[0]["body"]
    client.runs = [run_record(1)]
    assert cli.main(call) == 0
    assert "**ok**" in client.issues[0]["body"]
    assert client.issues[0]["state"] == "open"
    assert len(client.issues) == 1


@pytest.mark.parametrize(("association", "template"), [("NONE", "{}"), ("MEMBER", "Example:\n```\n{}```")])
def test_outside_author_or_quoted_marker_cannot_claim_issue(invocation, association, template):
    client, _, call = invocation
    assert cli.main(call) == 0
    body = template.format(client.issues[0]["body"])
    client.issues[0].update(user={"type": "User"}, author_association=association, body=body)
    assert cli.main(call) == 0
    assert client.writes == [("POST", "issues"), ("POST", "issues")]
    assert client.issues[0]["body"] == body


@pytest.mark.parametrize(
    ("runs", "status", "issue_count"),
    [
        ([run_record(1)], "ok", 0),
        ([run_record(1, "failure"), run_record(2)], "ok", 0),
        ([run_record(1, "failure"), run_record(2, "cancelled")], "failing", 1),
        ([], "stale", 1),
        ([run_record(8)], "ok", 0),
    ],
    ids=["success", "isolated-failure", "threshold", "never-ran", "age-boundary"],
)
def test_watch_status(invocation, runs, status, issue_count):
    client, output, call = invocation
    client.runs = runs
    assert cli.main(call) == 0
    row = json.loads(output.read_text())["scheduled"][0]
    assert row["status"] == status
    assert row["conclusion"] == (runs[0]["conclusion"] if runs else None)
    assert len(client.issues) == issue_count


def test_dry_run_uses_local_config_and_writes_readings(invocation):
    client, output, call = invocation
    client.config = ""
    output.write_text("previous reading")
    config = output.with_name("override.toml")
    config.write_text(CONFIG)
    assert cli.main([*call, "--config", str(config), "--dry-run"]) == 0
    assert json.loads(output.read_text())["scheduled"][0]["status"] == "stale"
    assert client.writes == []


@pytest.mark.parametrize(
    ("wrong", "error"),
    [
        ("failure_threshold = true", "scheduled[0].failure_threshold must be"),
        ("max_age_hours = nan", "scheduled[0].max_age_hours must be"),
        ('workflow = "../ci.yml"', "scheduled[0].workflow has an invalid value"),
        ("failure_threshold = 2\nextra = 1", "scheduled[0] has unknown key extra"),
    ],
)
def test_bad_config(invocation, capsys, wrong, error):
    client, output, call = invocation
    field = wrong.partition(" = ")[0]
    original = next(row for row in CONFIG.splitlines() if row.startswith(f"{field} = "))
    client.config = CONFIG.replace(original, wrong)
    assert cli.main(call) == 1
    assert error in capsys.readouterr().err
    assert not output.exists()
    assert client.writes == []


def test_scheduled_api_failure_preserves_previous_reading(invocation):
    client, output, call = invocation
    client.fail_scheduled = True
    output.write_text("previous reading")
    assert cli.main(call) == 1
    assert output.read_text() == "previous reading"
    assert client.writes == []


def test_merge_latency_uses_earliest_ready_across_pages_or_creation():
    def request(path, *, params):
        if path == "issues/2/events":
            return [{"event": "labeled"}]
        assert path == "issues/1/events"
        if params["page"] == 1:
            return [{"event": "ready_for_review", "created_at": timestamp(NOW - timedelta(hours=2))},
                    *[{"event": "labeled"} for _ in range(99)]]
        assert params["page"] == 2
        return [{"event": "ready_for_review", "created_at": timestamp(NOW - timedelta(hours=4))}]

    pull = {"created_at": timestamp(NOW - timedelta(hours=9)), "merged_at": timestamp(NOW)}
    assert delivery.merged_latencies(request, {1: pull, 2: pull}) == [4, 9]


class DeliveryStub:
    def request(self, path, *, params):
        if path == "actions/runs":
            assert params["per_page"] == params["page"] == 1
            return {"total_count": 4}
        if path.startswith("actions/workflows/"):
            rows = {
                "ci.yml": [{**run_record(3), "head_branch": "mergify/merge-queue/main/pr-1"},
                           {**run_record(4, "failure"), "head_branch": "mergify/merge-queue/main/pr-2"}],
                "eligibility.yml": [run_record(5)],
            }[path.split("/")[2]]
            return {"total_count": len(rows), "workflow_runs": rows}
        if path == "pulls":
            return [
                {"number": number, "created_at": timestamp(NOW - timedelta(hours=20)),
                 "merged_at": timestamp(NOW - timedelta(hours=3)),
                 "updated_at": timestamp(NOW), "user": {"login": author}}
                for number, author in [(1, "dev"), (2, "dev"), (3, "mergify[bot]")]
            ]
        if path.endswith("/events"):
            ready_ago = 5 if path == "issues/1/events" else 7
            return [{"event": "ready_for_review",
                     "created_at": timestamp(NOW - timedelta(hours=ready_ago))}]
        if path.endswith("/jobs"):
            assert params["filter"] == "all"
            label = {
                "actions/runs/3/jobs": "blacksmith-4vcpu-ubuntu-2404-arm",
                "actions/runs/4/jobs": "self-hosted",
                "actions/runs/5/jobs": "ubuntu-slim",
            }[path]
            return {"total_count": 1, "jobs": [
                {"id": 1, "conclusion": "success", "runner_id": 42, "labels": [label],
                 "started_at": timestamp(NOW - timedelta(seconds=70)),
                 "completed_at": timestamp(NOW)},
            ]}
        if path == "actions/variables":
            return {"variables": [{"name": "LEASE", "value": '{"expires_at":"2026-12-04T11:00:00Z"}'}]}
        pytest.fail(f"unexpected call {path}")


def assert_merge_figures(report):
    assert report["candidate_first_pass_rate"] == 0.5
    assert report["workflow_runs_per_merge"] == 2
    assert report["merge_latency_p50_hours"] == 3


def test_delivery_figures():
    settings = parse(CONFIG + 'lease_variable = "LEASE"\n').delivery
    report = collect(DeliveryStub(), "acme/demo", settings, NOW)
    assert report["complete"] is True
    assert report["coverage_start"] == "2026-12-03T10:00:01Z"
    assert report["coverage_end"] == "2026-12-04T10:00:00Z"
    assert report["status"] == "below target"
    assert report["cost_per_merge_usd"] == 0.007
    assert_merge_figures(report)
    assert report["merge_latency_p90_hours"] == 3.8
    assert report["self_hosted_jobs"] == 1
    assert report["self_hosted_minutes"] == 1.167
    assert report["github_rest_requests"] == 10
    assert report["production_lease"]["lease"] == "expired"


def test_lease_found_on_later_variables_page():
    def variables(path, params=None):
        assert path == "actions/variables" and params["per_page"] == 30
        if params["page"] == 1:
            return {"variables": [{"name": f"OTHER_{index}", "value": "x"} for index in range(30)]}
        return DeliveryStub().request(path, params=params)

    settings = parse(CONFIG + 'lease_variable = "LEASE"\n').delivery
    observed = lease(variables, settings, NOW - timedelta(hours=2))
    assert observed["lease"] == "active"


def test_delivery_budget_caps_requests():
    settings = parse(CONFIG + "request_budget = 1\n").delivery
    report = collect(DeliveryStub(), "acme/demo", settings, NOW)
    assert report["github_rest_requests"] == 1
    assert report["complete"] is False
    assert report["incomplete_reasons"] == ["request_budget_exceeded"]
    assert report["cost_per_merge_usd"] is None


@pytest.mark.parametrize(("workflow", "age", "unknown"), [
    ("ci.yml", 3, set()),
    ("ci.yml", 5, {"candidate_first_pass_rate", "cost_per_merge_usd"}),
    ("eligibility.yml", 5, {"cost_per_merge_usd"}),
])
def test_unfinished_runs_only_affect_their_own_figures(workflow, age, unknown):
    pending = {
        **run_record(age, None), "id": 99, "path": f".github/workflows/{workflow}",
        "head_branch": "mergify/merge-queue/main/pr-99",
    }

    class Unfinished(DeliveryStub):
        def request(self, path, *, params):
            if path == "actions/runs/99":
                return pending
            response = super().request(path, params=params)
            if path in {"actions/runs", f"actions/workflows/{workflow}/runs"}:
                response["total_count"] += 1
            if path == f"actions/workflows/{workflow}/runs":
                response["workflow_runs"].append(pending)
            return response

    report = collect(Unfinished(), "acme/demo", parse(CONFIG).delivery, NOW)
    assert report["complete"] is (not unknown)
    assert {key for key, status in report["metric_status"].items() if status == "unknown"} == unknown
    assert {key for key, reasons in report["metric_incomplete_reasons"].items() if reasons} == unknown
    assert report["workflow_runs_per_merge"] == 2.5
    assert report["merge_latency_p90_hours"] == 3.8


@pytest.mark.parametrize("branch", ["feature", "mergify/merge-queue/main/pr-3", None])
def test_failed_run_refresh_only_affects_possible_candidates(branch):
    class FailedRefresh(DeliveryStub):
        def request(self, path, *, params):
            if path == "actions/runs/3":
                raise GitHubError("run unavailable")
            response = super().request(path, params=params)
            if path == "actions/workflows/ci.yml/runs":
                response["workflow_runs"][0].update(conclusion=None, head_branch=branch)
            return response

    report = collect(FailedRefresh(), "acme/demo", parse(CONFIG).delivery, NOW)
    assert report["cost_per_merge_usd"] is None
    assert report["candidate_first_pass_rate"] == (0 if branch == "feature" else None)


def test_delivery_job_budget_does_not_hide_measured_figures():
    overlap = Barrier(2, timeout=5)

    class ConcurrentJobs(DeliveryStub):
        def request(self, path, *, params):
            if path in {"actions/runs/3/jobs", "actions/runs/4/jobs"}:
                overlap.wait()
            assert path != "actions/runs/5/jobs"
            return super().request(path, params=params)

    report = collect(ConcurrentJobs(), "acme/demo", parse(CONFIG + "request_budget = 8\n").delivery, NOW)
    assert report["github_rest_requests"] == 8
    assert_merge_figures(report)
    assert report["cost_per_merge_usd"] is None
    assert report["metric_incomplete_reasons"]["cost_per_merge_usd"] == ["request_budget_exceeded"]


def test_delivery_counts_large_repository_without_loading_run_pages():
    class BusyRepository(DeliveryStub):
        def request(self, path, *, params):
            if path != "actions/runs":
                return super().request(path, params=params)
            assert params["page"] == params["per_page"] == 1
            start, end = params["created"].split("..")
            # Model one run every six seconds and a capped search count.
            first = (int(instant(start).timestamp()) - 1) // 6
            last = int(instant(end).timestamp()) // 6
            return {"total_count": min(1000, last - first)}

    report = collect(BusyRepository(), "acme/demo", parse(CONFIG).delivery, NOW)
    assert report["complete"]
    assert report["workflow_runs"] == 14400
    assert report["workflow_runs_per_merge"] == 7200
    assert report["github_rest_requests"] == 39


@pytest.mark.parametrize("failures", [1, 2])
def test_delivery_retries_secondary_limit(monkeypatch, failures):
    replies = iter(range(failures + 1))
    sleeps = []
    def gh(command, **_kwargs):
        path, _, query = command[-1].removeprefix("repos/acme/demo/").partition("?")
        if path == "actions/runs/3/jobs" and next(replies) < failures:
            return CompletedProcess(command, 1, "HTTP/2.0 403 Forbidden\nRetry-After: 80\n\n",
                                    "gh: secondary rate limit (HTTP 403)\n")
        params = dict(item.split("=") for item in query.split("&"))
        params.update(per_page=int(params["per_page"]), page=int(params["page"]))
        body = DeliveryStub().request(path, params=params)
        return CompletedProcess(command, 0, "HTTP/2.0 200 OK\n\n" + json.dumps(body), "")

    monkeypatch.setattr("loopzero_workflow_health.github.subprocess.run", gh)
    monkeypatch.setattr(delivery, "sleep", sleeps.append)
    report = collect(GitHub("acme/demo"), "acme/demo", parse(CONFIG).delivery, NOW)
    assert sleeps == [60]
    assert report["github_rest_requests"] == 11 - failures
    assert report["cost_per_merge_usd"] == (0.007 if failures == 1 else None)
    assert report["metric_incomplete_reasons"]["cost_per_merge_usd"] == (
        [] if failures == 1 else ["GET actions/runs/3/jobs failed (HTTP 403)"]
    )
    assert_merge_figures(report)
    assert report["merge_latency_p90_hours"] == 3.8
