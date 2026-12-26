import json
import subprocess

import pytest

from scripts import retro_metrics

REPO = "example/sample"
CUTOFF, SINCE = "2026-05-22T00:00:00Z", "2026-05-28T00:00:00Z"
END = "2026-05-29T00:00:00Z"
RECENT = "2026-05-28T23:00:00Z"


def issue(number, created, closed=None, reason=None):
    return {"number": number, "created_at": created, "closed_at": closed, "state_reason": reason}


def lifecycle(*dates):
    return [dict(event=k, created_at=t) for k, t in zip(("closed", "reopened", "closed"), dates, strict=False)]


@pytest.fixture
def sources(tmp_path, monkeypatch, request, capsys):
    commit_rows, commit_total, commit_date, overrides = getattr(request, "param", (1, 1, RECENT, {}))
    reopened = issue(5, "2026-05-02T12:00:00Z")
    linked = "2026-05-26T01:00:00Z"
    pr = dict(url=f"https://api.github.com/repos/{REPO}/pulls/3", merged_at=overrides.get("merged_at"))
    rows = {
        "pulls": [dict(issue(n, created, closed), merged_at=closed)
                  for n, created, closed in [(1, "2026-05-19T06:00:00Z", SINCE), (2, SINCE, END)]],
        "issues/1/timeline": lifecycle("2026-05-20T00:00:00Z", "2026-05-27T12:00:00Z", SINCE),
        **{f"issues/{n}/timeline": lifecycle(when) for n, when in [(2, END), (6, SINCE)]},
        "outcomes": [issue(6, "2026-05-24T00:00:00Z", SINCE, "completed"),
                     issue(7, "2026-05-10T00:00:00Z", SINCE, "not_planned"), reopened],
        "issues/7/timeline": lifecycle("2026-05-14T00:00:00Z", "2026-05-20T00:00:00Z", SINCE),
        "orders": [], "orders_open": [issue(9, "2026-01-01T00:00:00Z"), issue(10, "2026-05-01T00:00:00Z"), reopened],
        "issues/9/timeline": lifecycle(SINCE, END),
        "issues/10/timeline": [dict(event="labeled", created_at="2026-05-30T00:00:00Z", label={"name": "orders"})],
        "p0": [issue(4, "2026-05-06T12:00:00Z"), reopened],
        "issues/4/timeline": [dict(event=event, created_at=time, label={"name": label}) for event, time, label in [
            ("unlabeled", "2026-05-08T00:00:00Z", "other"), ("labeled", "2026-05-09T00:00:00Z", "P0"),
            ("unlabeled", "2026-05-15T00:00:00Z", "P0"), ("commented", "2026-05-28T06:00:00Z", None),
            ("labeled", "2026-05-28T23:45:00Z", "P0"), ("commented", END, None),
        ]],
        "issues/5/timeline": [*lifecycle("2026-05-10T00:00:00Z", "2026-05-20T00:00:00Z"),
            dict(event="cross-referenced", created_at=linked, source={"issue": dict(created_at=linked, pull_request=pr)})],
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
            assert request["repo"] == REPO and len(request["windows"]) == 5
            window = dict(owner_messages=0, tokens_by_role={"builder": 31}, spend=1.25)
            data = dict(custom_window=window, owners={"coordinator": False})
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
    args = ["--repo", REPO, "--since", SINCE, "--until", END,
            "--label-outcome", "outcomes", "--label-order", "orders", "--label-p0", "p0",
            "--frozen-inputs", str(tmp_path), "--check-receipts", str(ledger)]

    def record(*options, host=False):
        adapter = ["--host-command", "host-adapter"] if host else []
        assert retro_metrics.main([*args, *options, "--record", *adapter]) == 0
        live, count = capsys.readouterr(), len(calls)
        assert retro_metrics.main([*args, *options]) == 0
        assert capsys.readouterr() == live and len(calls) == count
        return json.loads(live.out), live.err

    return rows, calls, args, record


def test_single_close_without_reason_is_uncertain(sources):
    rows, _, _, record = sources
    rows["orders"] = rows["outcomes"] = [issue(11, "2026-05-20T00:00:00Z", SINCE)]
    rows["issues/11/timeline"] = lifecycle(SINCE)
    report, _ = record()
    assert report["custom_window"]["outcomes_closed"] == retro_metrics.UNKNOWN
    assert report["custom_window"]["orders_accepted"] == retro_metrics.UNKNOWN


def test_skip_irrelevant_histories_and_replay_legacy_failures(sources, tmp_path, capsys):
    rows, calls, args, record = sources
    rows["pulls"].append(dict(issue(11, old := "2025-01-01T00:00:00Z"), merged_at=None, updated_at=old))
    rows["p0"] += [issue(12, CUTOFF, SINCE), rows["outcomes"][0]]
    rows["issues/6/timeline"] = None
    report, _ = record()
    assert len(calls) == 12 and report["custom_window"]["open_p0"] == 2
    assert report["custom_window"]["prs_closed_unmerged"] == 0
    assert not any(f"issues/{n}/timeline" in call[4] for call in calls for n in (11, 12))
    legacy = json.loads((path := tmp_path / "inputs.json").read_text())
    del legacy["p0_window_filter"]
    path.write_text(json.dumps(legacy))
    assert retro_metrics.main(args) == 0
    replay = json.loads(capsys.readouterr().out)
    assert replay["custom_window"]["open_p0"] == "UNKNOWN" and any(a.get("source") == "p0/#6/state" for a in replay["alerts"])


def test_outcome_closures_report_decided_count_and_undecidable_alert(sources):
    rows, _, _, record = sources
    undecidable = issue(11, "2026-05-20T00:00:00Z", RECENT)
    rows["outcomes"].append(undecidable)
    rows["issues/11/timeline"] = lifecycle(RECENT)

    def check_closures(expected):
        report, _ = record()
        assert report["custom_window"]["outcomes_closed"] == expected
        source = "custom_window/outcomes_closed"
        assert [alert for alert in report["alerts"] if alert.get("source") == source] == [
            {"kind": "unknown", "source": source, "reason": "1 undecidable completion"}
        ]

    check_closures(1)
    banded, _ = record("--alerts", "--band", "outcomes_closed", "5", "9")
    assert not [alert for alert in banded["alerts"] if alert.get("metric") == "outcomes_closed"]
    banded, _ = record("--alerts", "--band", "outcomes_closed", "0", "0")
    assert [alert for alert in banded["alerts"] if alert.get("metric") == "outcomes_closed"] == [
        {"kind": "outside_band", "metric": "outcomes_closed", "value": 1, "min": 0, "max": 0}
    ]

    rows["outcomes"] = [undecidable]
    check_closures(retro_metrics.UNKNOWN)


@pytest.mark.parametrize(("first_close", "reason_fields", "closed", "counts", "latency", "outcomes"), [
    (SINCE, {"state_reason": "completed"}, END, [0, 0, 0, 1], 24, [0, 2, 0, 2]),
    (SINCE, {"state_reason": "not_planned"}, END, [0, 0, 0, 0], "UNKNOWN", [0, 2, 0, 1]),
    (SINCE, {}, END, [0, 0, 0, 0], "UNKNOWN", [0, 2, 0, 1]),
    (SINCE, {}, "2026-05-28T12:00:00Z", [0, 0, 0, 1], 36, [0, 2, 0, 2]),
    ("2026-03-10T00:00:00Z", {}, SINCE, [0, 0, 0, 1], 1920, [0, 2, 0, 2]),
    ("2026-05-15T00:00:00Z", {}, SINCE, [0, 0, 0, 1], 1920, [0, 2, 0, 2]),
])
def test_report_and_replay_historical_closures(sources, first_close, reason_fields, closed, counts, latency, outcomes):
    rows, calls, _, record = sources
    created = "2026-05-27T00:00:00Z" if first_close == SINCE else "2026-03-09T00:00:00Z"
    rows["p0"].append(issue(13, "2026-05-21T00:00:00Z", CUTOFF))
    rows["issues/13/timeline"] = lifecycle(CUTOFF)
    rows["orders"] = [issue(8, created, closed, "completed")]
    rows["outcomes"].extend(rows["orders"])
    rows["outcomes"][0]["state_reason"] = None
    for number in (5, 6, 7):
        rows[f"issues/{number}/timeline"][0]["state_reason"] = "completed"
    rows["issues/8/timeline"] = lifecycle(first_close, first_close[:10] + "T12:00:00Z", closed)
    rows["issues/8/timeline"][0].update(reason_fields)
    report, stderr = record("--stall-hours", "12", "--dead-owner", "coordinator", host=True)
    expected = dict(merges=1, prs_closed_unmerged=0, open_to_merge_median_hours=210,
                    outcomes_closed=outcomes[-1], orders_accepted=counts[-1],
                    order_to_acceptance_median_hours=latency, order_to_acceptance_p90_hours=latency,
                    checks_passed=1, checks_failed=1, open_p0=2, oldest_open_p0_hours=636,
                    owner_messages=0, tokens_by_role={"builder": 31}, spend=1.25)
    assert {key: report["custom_window"][key] for key in expected} == expected
    assert [week["prs_closed_unmerged"] for week in report["trend_4_weeks"]] == [0, 0, 1, 0]
    assert [week["outcomes_closed"] for week in report["trend_4_weeks"]] == outcomes
    assert [week["open_p0"] for week in report["trend_4_weeks"]] == [1, 1, 2, 2]
    assert [week["orders_accepted"] for week in report["trend_4_weeks"]] == counts
    assert report["trend_4_weeks"][0]["since"] == "2026-05-01T00:00:00Z"
    assert report["previous_7_days"]["until"] == report["last_7_days"]["since"]
    assert sum(call == ["host-adapter"] for call in calls) == 1 and len(calls) == 20
    assert "Previous 7d" in stderr
    sample = report["weekly_sample"]
    assert sample["pool_sizes"]["slowest_accepted"] == counts[-1]
    assert all(item["kind"] == "unknown" for item in report["alerts"])
    assert any(a["source"] == "previous_7_days/outcomes_closed" for a in report["alerts"]) == (outcomes[-2] == "UNKNOWN")
    if latency != "UNKNOWN":
        assert [(item["kind"], item["number"]) for item in sample["items"]] == [
            ("merged_control", 1), ("slowest_accepted", 8), ("stalled_p0", 4), ("oldest_open_order", 5)]
        assert sample["shortfall"] == 2


def test_weekly_sample_reserves_controls_and_deduplicates_stalled_order():
    start, end = map(retro_metrics.timestamp, (SINCE, END))
    pulls = [{"number": number, "merged_at": SINCE} for number in range(10, 15)]
    orders = [issue(number, f"2026-05-{20 + number}T00:00:00Z") for number in range(1, 6)]
    accepted = [(48, 6), (72, 7), (96, 8)]
    alerts = [{"kind": "stalled_p0", "issue": 1, "hours": 48}]
    sample = retro_metrics.weekly_sample(REPO, start, end, pulls, accepted, orders, alerts)
    assert sample == retro_metrics.weekly_sample(
        REPO, start, end, pulls[::-1], accepted[::-1], orders[::-1], alerts)
    assert sample["shortfall"] == 0
    assert all(item["kind"] == "merged_control" for item in sample["items"][:2])
    assert [item["number"] for item in sample["items"][2:]] == [8, 7, 1, 2, 3, 4]


@pytest.mark.parametrize("sources", [(0, None, SINCE, {
    "p0": [issue(1, SINCE)], "orders_open": [], "orders": None, "issues/1/timeline": None,
})], indirect=True)
def test_command_failures_and_missing_sources_do_not_report_zero(sources, capsys, tmp_path):
    _, calls, args, record = sources
    with pytest.raises(SystemExit, check=lambda error: error.code == 2):
        retro_metrics.main([*args, "--band", "merges", "3", "2"])
    assert "ordered limits" in capsys.readouterr().err
    assert retro_metrics.main(args) == 1 and calls == []
    assert not (missing := capsys.readouterr()).out and "no readable snapshot" in missing.err and "--record" in missing.err
    report, _ = record("--stall-hours", "1", "--check-receipts", "/no-such-receipt-test-file")
    assert all(report["weekly_sample"]["pool_sizes"][kind] == "UNKNOWN" for kind in ("stalled_p0", "oldest_open_order"))
    assert any(a.get("source") == "p0/#1/state" for a in report["alerts"])
    for key in ("orders_accepted", "checks_passed", "checks_failed", "open_p0", "prs_closed_unmerged",
                *retro_metrics.HOST_KEYS):
        assert report["custom_window"][key] == "UNKNOWN"
        assert any(a["source"] == f"custom_window/{key}" for a in report["alerts"])
    assert [report[window]["outcomes_closed"] for window in ("custom_window", "previous_7_days")] == [1, 0]
    assert retro_metrics.main([*args, "--record", "--frozen-inputs", str(tmp_path / "inputs.json/child")]) == 1
    assert "inputs.json/child" in capsys.readouterr().err


@pytest.mark.parametrize(("sources", "detail_reads", "verdict"), [
    ((101, None, SINCE, {}), 0, "stalled"), ((250, 250, SINCE, {}), 1, "stalled"),
    ((250, 251, SINCE, {}), 1, "unknown"), ((250, None, SINCE, {}), 1, "unknown"),
    ((1, 1, SINCE, {"pulls/3/reviews": [{"state": "CHANGES_REQUESTED", "submitted_at": RECENT}]}), 0, "active"),
    ((1, 1, SINCE, {"pulls/3/comments": [{"created_at": RECENT}]}), 0, "active"),
    ((1, 1, SINCE, {"pulls/3/reviews": None}), 0, "unknown"),
    ((1, 1, SINCE, {"pulls/3/comments": None}), 0, "unknown"),
    ((1, 1, SINCE, {"merged_at": RECENT}), 0, "active"),
    ((1, 1, SINCE, {"merged_at": "2026-05-29T01:00:00Z"}), 0, "stalled"),
], indirect=["sources"])
def test_stalled_issue_checks_linked_pr_activity(sources, detail_reads, verdict):
    _, calls, _, record = sources
    report, stderr = record(
        "--stall-hours", "12", "--alerts", "--owner", "coordinator", "--band", "merges", "2", "3", host=True)
    alerts = report["alerts"]
    assert stderr == "" and [a for a in alerts if a["kind"] != "unknown" and a.get("issue") != 5] == [
        {"kind": "outside_band", "metric": "merges", "value": 1, "min": 2, "max": 3},
        {"kind": "stalled_p0", "issue": 4, "last_activity": "2026-05-28T06:00:00Z", "hours": 18},
        {"kind": "dead_owner", "owner": "coordinator"},
    ]
    assert any(a["kind"] == "stalled_p0" and a["issue"] == 5 for a in alerts) == (verdict == "stalled")
    assert any(a.get("source") == "p0/#5/activity" for a in alerts) == (verdict == "unknown")
    assert sum(call[-1] == f"repos/{REPO}/pulls/3" for call in calls) == detail_reads
    weekly, _ = record("--stall-hours", "24")
    pool = weekly["weekly_sample"]["pool_sizes"]["stalled_p0"]
    assert pool == {"active": 0, "stalled": 1, "unknown": "UNKNOWN"}[verdict]
