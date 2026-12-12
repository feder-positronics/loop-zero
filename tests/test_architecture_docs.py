"""Exercise the documentation check as a contributor/CI subprocess in real Git."""
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import git, git_environment

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_architecture_docs.py"


@pytest.fixture
def base(git_repo):
    for name in ("docs/ARCHITECTURE.md", "docs/README.md", "README.md", "AGENTS.md",
                 "core/CONTRACT.md", "workflow.toml", "docs/Design (legacy).md", "docs/code`name`.md"):
        path = git_repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Current\n")
    cli_args = git_repo / "src/loopzero/_cli_args.py"
    cli_args.parent.mkdir(parents=True)
    cli_args.write_text("def build_parser():\n    return 'public'\n\ndef _fix():\n    return 1\n")
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-m", "architecture base")
    return git(git_repo, "rev-parse", "HEAD").strip()


def run(repo, base, *args):
    return subprocess.run([sys.executable, str(SCRIPT), base, *args], cwd=repo, env=git_environment(),
                          text=True, capture_output=True, check=False)


@pytest.mark.parametrize("sync", ["missing", "guide", "trailer", "empty", "short", "squash",
                                  "untracked-non-utf8", "staged-non-utf8", "rename"])
def test_architecture_change_requires_update_or_reasoned_review(git_repo, base, sync):
    if sync.endswith("non-utf8"):
        if sys.platform != "linux":
            pytest.skip("requires raw pathname bytes")
        path = os.fsdecode(b"caf\xe9.txt")
        (git_repo / path).write_text("unrelated file\n")
        if sync == "staged-non-utf8":
            git(git_repo, "add", "--", path)
        assert run(git_repo, base).returncode == 0
    git(git_repo, "checkout", "-b", "authored")
    if sync == "rename":
        git(git_repo, "mv", "workflow.toml", "retired.toml")
        git(git_repo, "commit", "-m", "Move watched contract")
    else:
        (git_repo / "core/CONTRACT.md").write_text("# New authority\n")
    if sync == "guide":
        (git_repo / "docs/ARCHITECTURE.md").write_text("# New authority explained\n")
    if sync in {"trailer", "empty", "short", "squash"}:
        reason = {"empty": "", "short": "Same boundary"}.get(sync, "New wording preserves the documented authority boundary.")
        git(git_repo, "commit", "-am", "Update\n\nArchitecture-Review: unchanged; " + reason)
    if sync == "squash":
        git(git_repo, "checkout", "main")
        git(git_repo, "merge", "--squash", "authored")
        git(git_repo, "commit", "-m", "Squash without the source trailer")
    done = run(git_repo, base)
    assert done.returncode == (0 if sync in {"guide", "trailer"} else 1)
    if done.returncode:
        assert ("Architecture-Review reason must be at least 20 characters" if sync in {"short", "empty"}
                else "without guide update or reasoned Architecture-Review trailer") in done.stderr


@pytest.mark.parametrize("args", [(), ("--links-only",)])
@pytest.mark.parametrize("markdown", ["[ref](absent.md)", "[ref](../README.md#absent)", "[ref](/docs/#absent)",
                                     "[ref](<Design (legacy).md>) [ref](#explicit)", "[ref](../README.md 'title')", "[ref](#absent-heading)",
                                     "~~~md\n[ref](missing.md)\n~~~", "<!-- TODO\n[hidden](missing.md)\n-->",
                                     '[ref](#absent) `<a id="absent"></a>`',
                                     "`[ref](missing.md)`", "`` `[ref](missing.md)` ``", "[`ref`](code`name`.md)",
                                     "API\n===\n\n[ref](#api)\n\nCLI\n---\n\n[ref](#cli)",
                                     "[guide](/docs/ARCHITECTURE.md) [ref](/docs/#current) [ref](/core/#unknown)",
                                     "[ref](README.md?plain=1#L1) [ref](ARCHITECTURE.md?plain=1#L1-L2)",
                                     "[ref](#top) [ref](README.md#ToP)",
                                     "[Guide][guide]\n\n[guide]: absent.md", "[Guide][guide]\n\n[guide]:\n  absent.md",
                                     "[Guide][guide]\n\n[guide]:\n```\n```\nmissing.md",
                                     "## Install [Git](https://git-scm.com)\n\n[ref](#install-git)",
                                     "# Alpha\n# Alpha-1\n# Alpha\n\n[ref](#alpha-2)",
                                     "[![G](https://example.org/badge)](absent.md)", "[![G](https://example.org/badge)](README.md)",
                                     "[![Guide](absent.svg)](README.md)",
                                     "[ref](#absent-installation)\n\n<!--\n## Absent installation\n```\n\n    -->",
                                     "    [Guide](missing.md)\n\nExample\n\n    [Guide](missing.md)\n\n\t[Guide](missing.md)",
                                     "Text\n    [ref](absent.md)", "100. Item\n\n     [ref](absent.md)",
                                     "1. Example\n\n       [ref](missing.md)",
                                     "- Outer\n  - Inner\n\n      [ref](absent.md)",
                                     "1.  Example:\n\n    ```md\n    # Example\n\n    [Guide](guide.md)\n    ```",
                                     "1.  Example:\n\n    ```md\n\n[ref](absent.md)",
                                     "## _Quick_ install\n## __Quick__ start\n## *Quick* tour\n## **Quick** setup\n"
                                     "## snake_case\n## `_literal_`\n[ref](#quick-install) [ref](#quick-start) [ref](#quick-tour) "
                                     "[ref](#quick-setup) [ref](#snake_case) [ref](#_literal_)"])
def test_local_links_even_with_guide_update(git_repo, base, markdown, args):
    git_repo = git_repo.rename(git_repo.with_name(f"{git_repo.name} "))
    (git_repo / "docs/ARCHITECTURE.md").write_text(f'{markdown}\n\n<a id="explicit"></a>\n```md\n# Absent heading\n```\n')
    done = run(git_repo, base, *args)
    assert (done.returncode, "invalid local" in done.stderr) == (int("absent" in markdown), "absent" in markdown)


def test_nested_link_label_after_titled_link(git_repo, base):
    (git_repo / "docs/ARCHITECTURE.md").write_text("[ref](README.md (title))[see [notes]](missing(1).md)")
    done = run(git_repo, base, "--links-only")
    assert done.stderr.strip() == "docs/ARCHITECTURE.md: invalid local link missing(1).md"


def test_interface_comparison_requires_valid_base_and_only_watches_public_changes(git_repo, base):
    path = git_repo / "src/loopzero/_cli_args.py"
    path.write_text(path.read_text().replace("return 1", "return 2"))
    assert run(git_repo, base).returncode == 0
    assert run(git_repo, "not-a-revision").returncode == 1
    path.write_text(path.read_text().replace("'public'", "'changed'"))
    assert run(git_repo, base).returncode == 1


def test_direct_git_timeout(monkeypatch, capsys):
    def stalled_git(argv, *, timeout, **kwargs):
        assert timeout == 60
        raise subprocess.TimeoutExpired(argv, timeout)

    monkeypatch.setattr(subprocess, "run", stalled_git)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--links-only"])
    assert runpy.run_path(str(SCRIPT))["main"]() == 1
    assert "timed out" in capsys.readouterr().err


def test_tach_enforces_module_boundaries(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    tach = Path(sys.executable).with_name("tach")
    assert tach.exists(), f"tach not installed next to {sys.executable}"
    shutil.copy2(repo_root / "tach.toml", tmp_path / "tach.toml")
    shutil.copytree(repo_root / "src", tmp_path / "src")
    subprocess.run([str(tach), "check"], cwd=tmp_path, check=True)
    types_py = tmp_path / "src/loopzero/types.py"
    types_py.write_text("from loopzero import cli\n" + types_py.read_text())
    broken = subprocess.run([str(tach), "check"], cwd=tmp_path,
                            text=True, capture_output=True, check=False)
    assert broken.returncode != 0, "tach check must reject reverse imports into types.py"
    assert "Module 'loopzero.types' cannot depend on 'loopzero.cli'." in broken.stdout + broken.stderr
