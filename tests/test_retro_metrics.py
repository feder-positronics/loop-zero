import json
import subprocess

import pytest

from scripts import retro_metrics

REPO = "example/sample"
SINCE = "2026-05-28T00:00:00Z"
END = "2026-05-29T00:00:00Z"
RECENT = "2026-05-28T23:00:00Z"


def issue(number, created, closed=None, reason=None):
    return {"number": number, "created_at": created, "closed_at": closed, "state_reason": reason}


@pytest.fixture
def sources(tmp_path, monkeypatch, request):
    commit_rows, commit_total, commit_date, overrides = getattr(request, "param", (1, 1, RECENT, {}))
    reopened = issue(5, "2026-05-02T12:00:00Z")
    rows = {
        "pulls": [dict(issue(n, created, closed), merged_at=closed)
                  for n, created, closed in [(1, "2026-05-19T06:00:00Z", SINCE), (2, SINCE, END)]],
        "issues/1/timeline": [dict(event=kind, created_at=when) for kind, when in [
            ("closed", "2026-05-20T00:00:00Z"), ("reopened", "2026-05-27T12:00:00Z"), ("closed", SINCE)]],
        **{f"issues/{n}/timeline": [dict(event="closed", created_at=when)] for n, when in [(2, END), (6, SINCE)]},
        "outcomes": [issue(6, "2026-05-24T00:00:00Z", SINCE, "completed"),
                     issue(7, "2026-05-10T00:00:00Z", SINCE, "not_planned"), reopened],
        "issues/7/timeline": [dict(event=kind, created_at=f"2026-05-{day}T00:00:00Z")
                              for kind, day in [("closed", 14), ("reopened", 20), ("closed", 28)]],
        "orders": [issue(8, "2026-05-27T00:00:00Z", END, "completed")],
        "issues/8/timeline": [dict(event=kind, created_at=when)
                              for kind, when in [("closed", SINCE), ("reopened", RECENT), ("closed", END)]],
        "orders_open": [issue(9, "2026-01-01T00:00:00Z"), issue(10, "2026-05-01T00:00:00Z"), reopened],
        "issues/9/timeline": [dict(event=kind, created_at=when) for kind, when in [("closed", SINCE), ("reopened", END)]],
        "issues/10/timeline": [dict(event="labeled", created_at="2026-05-30T00:00:00Z", label={"name": "orders"})],
        "p0": [issue(4, "2026-05-06T12:00:00Z"), reopened],
        "issues/4/timeline": [dict(event=event, created_at=time, label={"name": label}) for event, time, label in [
            ("unlabeled", "2026-05-08T00:00:00Z", "other"),
            ("labeled", "2026-05-09T00:00:00Z", "P0"),
            ("unlabeled", "2026-05-15T00:00:00Z", "P0"),
            ("commented", "2026-05-28T06:00:00Z", None),
            ("labeled", "2026-05-28T23:45:00Z", "P0"), ("commented", END, None),
        ]],
        "issues/5/timeline": [dict(event=kind, created_at=f"2026-05-{day}T00:00:00Z")
                              for kind, day in [("closed", 10), ("reopened", 20)]] + [{
            "event": "cross-referenced", "created_at": "2026-05-26T01:00:00Z",
            "source": {"issue": {"created_at": "2026-05-26T00:00:00Z",
                                 "pull_request": {"url": f"https://api.github.com/repos/{REPO}/pulls/3"}}},
        }],
        "pulls/3": {"commits": commit_total},
        "pulls/3/commits": [{"commit": {"committer": {"date": commit_date}}}] * commit_rows,
        **{path: [] for path in ("issues/3/comments", "pulls/3/reviews", "pulls/3/comments")},
        **overrides,
    }
    calls = []

    def collect(argv, *, input, **kwargs):
        calls.append(argv)
        if argv[0] == "host-adapter":
            request = json.loads(input)
            assert request["repo"] == REPO
            assert len(request["windows"]) == 5
            data = {
                "custom_window": {"owner_messages": 0, "tokens_by_role": {"builder": 31}, "spend": 1.25},
                "owners": {"coordinator": False},
            }
        else:
            path, _, query = argv[4].removeprefix(f"repos/{REPO}/").partition("?")
            assert argv[:4] == ["gh", "api", "--method", "GET"]
            if path == "issues":
                path = query.split("labels=")[1].split("&")[0]
                if path == "orders" and "state=open" in query:
                    path = "orders_open"
            if (data := rows.get(path)) is None:
                raise subprocess.CalledProcessError(1, argv)
            if isinstance(data, list):
                offset = (int(query.rsplit("=", 1)[1]) - 1) * 100
                data = data[offset:offset + 100]
        return subprocess.CompletedProcess(argv, 0, json.dumps(data), "")

    monkeypatch.setattr(retro_metrics.subprocess, "run", collect)
    ledger = tmp_path / "receipts.jsonl"
    base = {"event": "job", "command_class": "loopzero-check"}
    outcomes = [("ok", 0, when) for when in ("2026-04-30T00:00:00Z", SINCE, SINCE, END)]
    outcomes += [("fail", 1, "2026-05-28T01:00:00Z"), ("cancelled", 143, "2026-05-28T02:00:00Z")]
    ledger.write_text("".join(json.dumps(dict(base, outcome=outcome, exit_code=code, end_utc=end)) + "\n"
                              for outcome, code, end in outcomes))
    return rows, calls, ["--repo", REPO, "--since", SINCE, "--until", END,
                   "--label-outcome", "outcomes", "--label-order", "orders", "--label-p0", "p0",
                   "--frozen-inputs", str(tmp_path), "--check-receipts", str(ledger)]


@pytest.fixture
def record(sources, capsys):
    _, calls, args = sources

    def run(*options, host=False, replay=True):
        command = [*args, *options]
        adapter = ["--host-command", "host-adapter"] if host else []
        assert retro_metrics.main([*command, "--record", *adapter]) == 0
        live, count = capsys.readouterr(), len(calls)
        if replay:
            assert retro_metrics.main(command) == 0
            assert capsys.readouterr() == live and len(calls) == count
        return json.loads(live.out), live.err

    return run


@pytest.mark.parametrize(("reason_fields", "accepted", "latency"), [
    ({"state_reason": "completed"}, 1, 24), ({"state_reason": "not_planned"}, 0, "UNKNOWN"), ({}, "UNKNOWN", "UNKNOWN")])
def test_report_and_replay_historical_closures(sources, record, reason_fields, accepted, latency):
    rows, calls, _ = sources
    rows["issues/8/timeline"][0].update(reason_fields)
    report, stderr = record(host=True)
    expected = dict(merges=1, prs_closed_unmerged=0, open_to_merge_median_hours=210, outcomes_closed=1, orders_accepted=accepted,
                    order_to_acceptance_median_hours=latency, order_to_acceptance_p90_hours=latency,
                    checks_passed=1, checks_failed=1, open_p0=2, oldest_open_p0_hours=636,
                    owner_messages=0, tokens_by_role={"builder": 31}, spend=1.25)
    assert {key: report["custom_window"][key] for key in expected} == expected
    assert [week["prs_closed_unmerged"] for week in report["trend_4_weeks"]] == [0, 0, 1, 0]
    assert [week["outcomes_closed"] for week in report["trend_4_weeks"]] == [0, 2, 0, 1]
    assert [week["open_p0"] for week in report["trend_4_weeks"]] == [1, 1, 1, 2]
    assert report["trend_4_weeks"][0]["since"] == "2026-05-01T00:00:00Z"
    assert report["previous_7_days"]["until"] == report["last_7_days"]["since"]
    assert sum(call == ["host-adapter"] for call in calls) == 1 and len(calls) == 15
    assert "Previous 7d" in stderr
    sample = report["weekly_sample"]
    assert sample["pool_sizes"]["slowest_accepted"] == accepted
    if accepted == 1:
        assert [(item["kind"], item["number"]) for item in sample["items"]] == [
            ("merged_control", 1), ("slowest_accepted", 8), ("oldest_open_order", 5)]
        assert sample["shortfall"] == 3


def test_weekly_sample_reserves_controls_and_deduplicates_stalled_order():
    start, end = map(retro_metrics.timestamp, (SINCE, END))
    pulls = [{"number": number, "merged_at": SINCE} for number in range(10, 15)]
    orders = [issue(number, f"2026-05-{20 + number}T00:00:00Z") for number in range(1, 6)]
    orders += [issue(number, f"2026-05-{32 - number}T00:00:00Z", SINCE, "completed") for number in range(6, 9)]
    closures = [(row, [start] if row["closed_at"] else []) for row in orders]
    alerts = [{"kind": "stalled_p0", "issue": 1, "hours": 48}]
    sample = retro_metrics.weekly_sample(REPO, start, end, pulls, closures, orders, alerts)
    assert sample == retro_metrics.weekly_sample(
        REPO, start, end, pulls[::-1], closures[::-1], orders[::-1], alerts)
    assert sample["shortfall"] == 0
    assert all(item["kind"] == "merged_control" for item in sample["items"][:2])
    assert [item["number"] for item in sample["items"][2:]] == [8, 7, 1, 2, 3, 4]


@pytest.mark.parametrize("alerts", [False, True])
def test_stall_and_dead_owner_modes_record_and_replay(record, alerts):
    options = (["--alerts", "--owner", "coordinator", "--band", "merges", "2", "3"] if alerts
               else ["--dead-owner", "coordinator"])
    report, stderr = record("--stall-hours", "12", *options, host=alerts)
    findings = [item for item in report["alerts"] if item["kind"] != "unknown"]
    if alerts:
        assert stderr == "" and findings == [
            {"kind": "outside_band", "metric": "merges", "value": 1, "min": 2, "max": 3},
            {"kind": "stalled_p0", "issue": 4, "last_activity": "2026-05-28T06:00:00Z", "hours": 18},
            {"kind": "dead_owner", "owner": "coordinator"},
        ]
    else:
        assert not findings and {"kind": "stalled_p0", "number": 4} in report["weekly_sample"]["items"]


@pytest.mark.parametrize("sources", [(0, None, SINCE, {
    "p0": [issue(1, SINCE)], "orders_open": [], "orders": None, "issues/1/timeline": None,
})], indirect=True)
def test_missing_and_failed_sources_do_not_report_zero(sources, record, capsys, tmp_path):
    _, calls, args = sources
    assert retro_metrics.main(args) == 1 and calls == []
    assert not (missing := capsys.readouterr()).out and "no readable snapshot" in missing.err and "--record" in missing.err
    args[args.index("--check-receipts") + 1] = "/no-such-receipt-test-file"
    report, _ = record("--stall-hours", "1", replay=False)
    assert all(report["weekly_sample"]["pool_sizes"][kind] == "UNKNOWN" for kind in ("stalled_p0", "oldest_open_order"))
    assert any(a.get("source") == "p0/#1/state" for a in report["alerts"])
    for key in ("orders_accepted", "checks_passed", "checks_failed", "open_p0", "prs_closed_unmerged",
                *retro_metrics.HOST_KEYS):
        assert report["custom_window"][key] == "UNKNOWN"
        assert any(a["source"] == f"custom_window/{key}" for a in report["alerts"])
    assert [report[window]["outcomes_closed"] for window in ("custom_window", "previous_7_days")] == [1, 0]
    assert retro_metrics.main([*args, "--record", "--frozen-inputs", str(tmp_path / "inputs.json/child")]) == 1
    assert "inputs.json/child" in capsys.readouterr().err


def test_invalid_band_is_usage_error(capsys):
    with pytest.raises(SystemExit) as exc:
        retro_metrics.main(["--repo", REPO, "--until", END, "--band", "merges", "3", "2"])
    assert exc.value.code == 2
    assert "ordered limits" in capsys.readouterr().err


@pytest.mark.parametrize(("sources", "detail_reads", "verdict"), [
    ((101, None, SINCE, {}), 0, "stalled"), ((250, 250, SINCE, {}), 1, "stalled"),
    ((250, 251, SINCE, {}), 1, "unknown"), ((250, None, SINCE, {}), 1, "unknown"),
    ((1, 1, SINCE, {"pulls/3/reviews": [{"state": "CHANGES_REQUESTED", "submitted_at": RECENT}]}), 0, "active"),
    ((1, 1, SINCE, {"pulls/3/comments": [{"created_at": RECENT}]}), 0, "active"),
    ((1, 1, SINCE, {"pulls/3/reviews": None}), 0, "unknown"),
    ((1, 1, SINCE, {"pulls/3/comments": None}), 0, "unknown"),
], indirect=["sources"])
def test_stalled_issue_checks_linked_pr_activity(sources, detail_reads, verdict, record):
    _, calls, _ = sources
    report, _ = record("--alerts", "--stall-hours", "24")
    alerts = report["alerts"]
    assert any(a["kind"] == "stalled_p0" and a["issue"] == 5 for a in alerts) == (verdict == "stalled")
    assert any(a.get("source") == "p0/#5/activity" for a in alerts) == (verdict == "unknown")
    assert sum(call[-1] == f"repos/{REPO}/pulls/3" for call in calls) == detail_reads
