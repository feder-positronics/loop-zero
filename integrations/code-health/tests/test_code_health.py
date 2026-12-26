import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


def git(root, *args, env=None):
    return subprocess.check_output(["git", *args], cwd=root, env=env, text=True)


def commit(root, hours_ago, files):
    for name, lines in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(lines)
    git(root, "add", ".")
    date = f"@{int(time.time() - hours_ago * 3600)} +0000"
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    git(root, "-c", "commit.gpgsign=false", "commit", "-qm", str(hours_ago), env=env)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.com")
    commit(root, 200 * 24, {
        "src/old.py": "code\n" * 2,
        "tests/test_old.py": "test\n" * 13,
        "docs/orphan.md": "orphan\n" * 6,
        "docs/keep.md": "keep\n" * 6,
        "reference.txt": "See docs/keep.md.\n",
    })
    return root


def report(repo, config="", *args):
    config_path = repo / "code-health.toml"
    config_path.write_text(config)
    result = subprocess.run(
        [sys.executable, "-m", "loopzero_code_health.cli", "--repo", str(repo), *map(str, args)],
        env={**os.environ, "PYTHONPATH": str(SRC)}, timeout=10, check=True,
        text=True, capture_output=True,
    )
    return json.loads(result.stdout)


def test_git_windows_ratios_stale_skip_and_risk(repo):
    commit(repo, 40 * 24, {"src/too_old.py": "code\n" * 50})
    commit(repo, 3 * 24, {"src/large.py": "code\n" * 50, "src/small.py": "code\n" * 3})
    commit(repo, 12, {"src/fresh.py": "code\n" * 10, "deploy/update.py": "deploy\n" * 30,
                      "src/active/work.py": "busy\n" * 50})
    result = report(repo, """
skip = ["src/active/**"]
normal_review = ["deploy/**"]
large_module_lines = 20
churn_min_product = 40
stale_paths = ["docs/**"]

[[test_pairs]]
source = "src"
test = "tests/{parent}/test_{name}"
max_ratio = 2
""")
    targets = result["targets"]
    assert [row["path"] for row in targets] == [
        "tests/test_old.py", "docs/orphan.md", "src/large.py", "deploy/update.py", "src/fresh.py",
    ]
    assert targets[0]["estimated_deletable_lines"] == 9
    assert targets[0]["signals"] == ["test_ratio"]
    assert targets[1]["signals"] == ["stale"]
    assert targets[2]["signals"] == ["large_added_module", "size_churn"]
    assert targets[3] == {
        "path": "deploy/update.py", "signals": ["large_added_module", "new_module"],
        "estimated_deletable_lines": 3, "risk_class": 3, "score": 1.0, "review": "normal review",
    }
    assert targets[4]["signals"] == ["new_module"]
    assert result["cadence"] == "daily"


def detector(signal, command, exit_codes=(0,)):
    return f"""
[tools.{signal}]
command = {json.dumps(command)}
exit_codes = {json.dumps(exit_codes)}
pattern = '(?m)^(?P<path>[^:]+):(?P<lines>[0-9]+)$'
"""


def test_external_detectors_and_intelflo_audit(repo, tmp_path):
    audit = tmp_path / "health-current.json"
    audit.write_text(json.dumps({
        "schema": 1, "complete": True, "findings": [
            {"path": "docs/orphan.md", "tool": "fs", "rule": "sparse", "symbol": "orphan"},
            {"path": "no-longer-present.py", "tool": "vulture", "rule": "unused", "symbol": "a"},
        ],
    }))
    duplicate = [sys.executable, "-c", "print('tests/test_old.py:4'); raise SystemExit(1)"]
    dead = [sys.executable, "-c", "print('src/old.py:1')"]
    config = "".join([
        detector("duplicates", duplicate, [0, 1]),
        detector("dead_code", dead),
        detector("unused_dependencies", ["missing-code-health-test-binary"]),
        detector("unused_exports", [sys.executable, "-c", "raise SystemExit(7)"]),
    ])
    result = report(repo, config, "--audit", audit)
    outcomes = result["signals"]
    assert outcomes["duplicates"] == outcomes["dead_code"] == outcomes["intelflo_audit"] == "available"
    assert outcomes["unused_dependencies"] == "unavailable (FileNotFoundError)"
    assert outcomes["unused_exports"] == "unavailable (exit 7)"
    assert [(row["path"], row["signals"], row["score"]) for row in result["targets"]] == [
        ("tests/test_old.py", ["duplicates"], 4),
        ("src/old.py", ["dead_code"], 1),
        ("docs/orphan.md", ["intelflo_audit"], 0.5),
    ]


def test_daily_trend_and_markdown(repo, tmp_path):
    commit(repo, 12, {"src/a.py": "code\n" * 10, "src/b.py": "code\n" * 20})
    previous = tmp_path / "before.json"
    previous.write_text(json.dumps(report(repo)))
    commit(repo, 3, {"src/c\t.py": "code\n" * 50, "src/b.py": "code\n" * 5})
    markdown = tmp_path / "comment.md"
    result = report(repo, 'skip = ["src/b.py"]', "--previous", previous, "--markdown", markdown)
    assert result["trend"] == {
        "added": ["src/c\t.py"], "removed": ["src/b.py"], "carried": ["src/a.py"],
        "estimated_deletable_lines_delta": 3,
    }
    assert result["estimated_deletable_lines"] == 6
    assert result["growth"] == {"added": 50, "removed": 0, "net": 50}
    comment = markdown.read_text()
    assert "Code health (daily)" in comment
    assert "1 added, 1 removed and 1 carried (+3 estimated deletable lines)" in comment
    assert "Repo growth since the previous report: +50 -0 lines (net +50)." in comment


@pytest.mark.parametrize("head", ["--stat", "missing-revision"])
def test_unusable_previous_head_reports_unavailable_growth(repo, tmp_path, head):
    previous = tmp_path / "before.json"
    previous.write_text(json.dumps({"head": head, "targets": []}))
    markdown = tmp_path / "comment.md"
    result = report(repo, "", "--previous", previous, "--markdown", markdown)
    assert result["growth"] is None
    assert "Repo growth is unavailable." in markdown.read_text()


def test_configured_module_windows(repo):
    commit(repo, 4 * 24, {"src/large.py": "code\n" * 100})
    commit(repo, 2 * 24, {"src/recent.py": "code\n" * 100})
    commit(repo, 4, {"src/fresh.py": "code\n" * 100})
    result = report(repo, "new_module_hours = 3\nlarge_module_days = 3\nlarge_module_lines = 90")
    assert [row["path"] for row in result["targets"]] == ["src/fresh.py", "src/recent.py"]
    assert all(row["signals"] == ["large_added_module"] for row in result["targets"])


def test_shallow_history_does_not_count_boundary_files_as_added(repo, tmp_path):
    commit(repo, 2, {"src/new.py": "code\n" * 10})
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth=1", repo.as_uri(), str(shallow))
    result = report(shallow, 'stale_paths = ["docs/**"]\nchurn_min_product = 0')
    assert result["targets"] == []
    assert result["signals"]["size_churn"] == "unavailable (shallow history)"
    assert result["signals"]["new_module"] == "unavailable (shallow history)"
    assert result["signals"]["stale"] == "unavailable (shallow history)"


@pytest.mark.parametrize("selection", ['targets = ["docs/**"]', 'skip = ["reference.txt"]'])
def test_stale_check_keeps_excluded_reference(repo, selection):
    result = report(repo, f'{selection}\nstale_paths = ["docs/**"]')
    assert [row["path"] for row in result["targets"]] == ["docs/orphan.md"]


def test_scan_only_opens_selected_regular_files(repo, monkeypatch):
    monkeypatch.syspath_prepend(str(SRC))
    from loopzero_code_health.signals import scan_files

    (repo / "src/link.py").symlink_to(repo / "reference.txt")
    (repo / "src/binary.py").write_bytes(b"x\0y")
    (repo / "src/empty.py").touch()
    (repo / "src/text.py").write_bytes(b"a\r\n\xff\xe2\x80\xa8b")
    git(repo, "add", ".")
    read_bytes = Path.read_bytes

    def selected_only(path):
        assert path.parent == repo / "src" and path.name != "old.py", path
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", selected_only)
    files, sizes = scan_files(repo, ["src/**"], ["**/old.py"], keep_references=False)
    assert files == {}
    assert sizes == {"src/text.py": 3}
