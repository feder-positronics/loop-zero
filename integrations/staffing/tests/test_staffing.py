import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loopzero_staffing import persist, read_staffing

REPO = "example/consumer"


@pytest.fixture
def sources(tmp_path):
    config = tmp_path / "staffing.toml"
    config.write_text('[staffing]\ncoordinator = "Lean"\n', encoding="utf-8")
    fill = tmp_path / "fill.jsonl"
    row = {
        "ts": "2026-12-05T05:30:00Z",
        "binding": "waiting_prs",
        "repo_live_runs": {REPO: {"codex-main": 20}},
        "limits": {
            "accounts": {"per_account": {"codex-main": {"live": 22, "used_pct": 40}}},
            "waiting_prs": {"waiting": 70, "cap": 70, "free": 0},
        },
    }
    fill.write_text(json.dumps(row) + '\n{"limits": {}}\n', encoding="utf-8")
    health = tmp_path / "readings.json"
    health.write_text(json.dumps({
        "repo": REPO, "generated_at": row["ts"], "delivery": {"status": "within target"},
    }), encoding="utf-8")
    caps = tmp_path / "limits.json"
    caps.write_text('{"accounts":{"codex-main":{"value":25}}}', encoding="utf-8")
    return config, fill, health, caps


def test_target_reload_and_source_evidence(sources):
    first = read_staffing(REPO, *sources)
    assert first["target"]["min"] == 30
    assert first["status"] == "below"
    assert first["running"] == 20
    assert first["census"]["by_provider_account"]["codex"]["codex-main"] == {
        "live": 22, "cap": 25, "cap_source": "fallback", "used_pct": 40,
    }
    assert first["census"]["unassigned"] == 2
    assert first["census"]["caps_fallback"]["age_seconds"] >= 0
    assert first["census"]["binding_category"] == "merge_queue_depth"
    sources[0].write_text("[staffing]\nmin = 18\nmax = 25\n", encoding="utf-8")
    second = read_staffing(REPO, *sources, previous=first)
    assert second["target"]["min"] == 18
    assert second["status"] == "within"
    sources[0].write_text('[staffing]\ncoordinator="Lean"\n', encoding="utf-8")
    resample(sources[1], 20)
    streak = read_staffing(REPO, *sources, previous=second)
    resample(sources[1], 25)
    older = read_staffing(REPO, *sources, previous=streak)  # both samples predate the within reading
    assert older["notice"] is None and older["notice_state"] == {"census_at": "2026-12-05T05:30:00Z"}


def resample(fill, minute):
    lines = fill.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["ts"] = f"2026-12-05T05:{minute:02d}:00Z"
    fill.write_text("\n".join([json.dumps(row), *lines[1:]]) + "\n", encoding="utf-8")


@pytest.mark.parametrize(("bounds", "direction"), [("", "below"), ("min=0\nmax=10\n", "above")])
def test_one_notice_per_excursion(sources, bounds, direction):
    sources[0].write_text(f'[staffing]\ncoordinator="Lean"\n{bounds}', encoding="utf-8")
    first = read_staffing(REPO, *sources)
    repeat = read_staffing(REPO, *sources, previous=first)
    assert repeat["notice"] is None  # same fill sample is not a second reading
    resample(sources[1], 45)
    second = read_staffing(REPO, *sources, previous=repeat)
    resample(sources[1], 40)
    older = read_staffing(REPO, *sources, previous=second)
    assert older["notice"] is None  # an older sample never counts
    resample(sources[1], 59)
    third = read_staffing(REPO, *sources, previous=older)
    assert first["notice"] is None
    assert second["notice"]["coordinator"] == "Lean"
    assert second["notice"]["status"] == direction
    assert third["pending_notices"] == [second["notice"]] and third["notice"] is None


def test_missing_census_and_invalid_config(sources):
    sources[0].write_text("[staffing]\nmin = true\n", encoding="utf-8")
    sources[1].unlink()
    result = read_staffing(REPO, *sources)
    assert result["status"] == "unknown"
    assert result["target"]["max"] == 45
    assert result["running"] is None
    assert set(result["unreadable"]) == {"config", "census"}


def test_unknown_repo_is_not_inferred_from_unassigned_runs(sources):
    result = read_staffing("example/other", *sources)
    assert result["running"] is None
    assert "repo_count" in result["unreadable"]
    assert "workflow_health" in result["unreadable"]


def test_unreadable_census_breaks_pending_streak(sources):
    first = read_staffing(REPO, *sources)
    fill = sources[1]
    content = fill.read_text(encoding="utf-8")
    fill.unlink()
    missing = read_staffing(REPO, *sources, previous=first)
    assert missing["unreadable"]["census"]
    fill.write_text(content, encoding="utf-8")
    recovered = read_staffing(REPO, *sources, previous=missing)
    assert recovered["notice"] is None


def test_unknown_staffing_key_and_incomplete_delivery(sources):
    sources[0].write_text("[staffing]\nmni = 10\n", encoding="utf-8")
    sources[2].write_text(json.dumps({
        "repo": REPO, "generated_at": "2026-12-05T05:30:00Z",
        "delivery": {"status": "unknown", "complete": False, "incomplete_reasons": ["unfinished_runs"]},
    }), encoding="utf-8")
    result = read_staffing(REPO, *sources)
    assert "mni" not in result["target"] and result["status"] == "unknown"
    assert result["unreadable"]["workflow_health_delivery"] == "unfinished_runs"
    assert "config" in result["unreadable"]


def test_misspelled_staffing_table_makes_assessment_unknown(sources):
    sources[0].write_text("[stafing]\nmin = 0\nmax = 25\n", encoding="utf-8")
    result = read_staffing(REPO, *sources)
    assert result["running"] == 20
    assert result["status"] == "unknown"
    assert "stafing" in result["unreadable"]["config"]


def test_malformed_delivery_reasons_preserve_census(sources):
    sources[2].write_text(json.dumps({
        "repo": REPO, "generated_at": "2026-12-05T05:30:00Z",
        "delivery": {"complete": False, "incomplete_reasons": 1},
    }), encoding="utf-8")
    result = read_staffing(REPO, *sources)
    assert result["running"] == 20
    assert result["status"] == "below"
    assert result["workflow_health"] is None
    assert "incomplete_reasons" in result["unreadable"]["workflow_health"]


@pytest.mark.parametrize("caps", ['"value":"25"}}}', '"value":25}},"updated":"yesterday"}', '"value":25}},"updated":17}'])
def test_malformed_fallback_cap_is_reported(sources, caps):
    sources[3].write_text('{"accounts":{"codex-main":{' + caps, encoding="utf-8")
    result = read_staffing(REPO, *sources)
    assert result["census"]["by_provider_account"]["codex"]["codex-main"]["cap"] is None
    assert set(result["unreadable"]) == ({"caps"} if "updated" in caps else {"caps.codex-main"})
    if "updated" in caps:
        assert result["census"]["caps_fallback"] is None


def test_older_within_sample_does_not_reset_a_sent_excursion(sources):
    first = read_staffing(REPO, *sources)
    resample(sources[1], 45)
    second = read_staffing(REPO, *sources, previous=first)
    assert second["notice"] is not None
    resample(sources[1], 40)
    sources[0].write_text('[staffing]\ncoordinator="Lean"\nmin=0\n', encoding="utf-8")
    older = read_staffing(REPO, *sources, previous=second)
    assert older["status"] == "within"
    assert older["notice_state"] == second["notice_state"]
    sources[0].write_text('[staffing]\ncoordinator="Lean"\n', encoding="utf-8")
    resample(sources[1], 50)
    later = read_staffing(REPO, *sources, previous=older)
    assert later["notice"] is None


@pytest.mark.parametrize("census_at", [7, "not a time", "2026-12-05T05:30:00"])
def test_bad_previous_census_time_is_reported_not_fatal(sources, tmp_path, census_at):
    config, fill, health, caps = sources
    output = tmp_path / "staffing.json"
    notice = dict(repo=REPO, coordinator="Lean", status="below", running=20, target=dict(min=30, max=45))
    output.write_text(json.dumps({
        "repo": REPO, "pending_notices": [notice], "notice_state": {"direction": "below", "sent": True, "census_at": census_at},
    }), encoding="utf-8")
    args = Namespace(repo=REPO, config=config, fill=fill, health=health, caps=caps, output=output)
    result = persist(args)
    assert result["pending_notices"] == [notice]
    assert "previous" in result["unreadable"]
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == "below"

@pytest.mark.parametrize("saved", [{}, {"repo": "other/repo", "notice_state": 5},
                                    {"repo": REPO, "notice_state": {}, "pending_notices": 1}])
def test_bad_previous_reading_recovers(sources, tmp_path, saved):
    config, fill, health, caps = sources
    output = tmp_path / "staffing.json"
    output.write_text(json.dumps(saved))
    result = persist(Namespace(repo=REPO, config=config, fill=fill, health=health, caps=caps, output=output))
    assert "previous" in result["unreadable"] and result["pending_notices"] == []
