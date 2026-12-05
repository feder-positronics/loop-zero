import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loopzero_staffing import read_staffing

REPO = "feder-positronics/intelflo"


@pytest.fixture
def sources(tmp_path):
    config = tmp_path / "health.toml"
    config.write_text('[staffing]\ncoordinator = "Lean"\n', encoding="utf-8")
    fill = tmp_path / "fill.jsonl"
    row = {
        "ts": "2026-12-05T05:30:00Z",
        "binding": "waiting_prs",
        "intelflo_live_runs": {"codex-main": 20},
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
        "live": 22, "cap": 25, "used_pct": 40,
    }
    assert first["census"]["unassigned"] == 2
    assert first["census"]["binding_category"] == "merge_queue_depth"
    sources[0].write_text("[staffing]\nmin = 18\nmax = 25\n", encoding="utf-8")
    second = read_staffing(REPO, *sources, previous=first)
    assert second["target"]["min"] == 18
    assert second["status"] == "within"


@pytest.mark.parametrize(("bounds", "direction"), [("", "below"), ("min=0\nmax=10\n", "above")])
def test_one_notice_per_excursion(sources, bounds, direction):
    sources[0].write_text(f'[staffing]\ncoordinator="Lean"\n{bounds}', encoding="utf-8")
    first = read_staffing(REPO, *sources)
    second = read_staffing(REPO, *sources, previous=first)
    third = read_staffing(REPO, *sources, previous=second)
    assert first["notice"] is None
    assert second["notice"]["coordinator"] == "Lean"
    assert second["notice"]["status"] == direction
    assert third["notice"] is None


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
