import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import git, git_environment

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/size_budget.sh"


def test_executable_scripts_keep_lf_in_autocrlf_checkout(git_repo, tmp_path):
    paths = ("scripts/size_budget.sh", "scripts/retro_metrics.py")
    for name in (*paths, ".gitattributes"):
        source = SCRIPT.parents[1] / name
        (git_repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, git_repo / name)
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-m", "add scripts")
    checkout = tmp_path / "Windows checkout"
    git(tmp_path, "clone", "-c", "core.autocrlf=true", str(git_repo), str(checkout))

    done = subprocess.run(["scripts/size_budget.sh"], cwd=checkout, env=git_environment(),
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    eol = git(checkout, "ls-files", "--eol", "--", *paths).splitlines()
    assert len(eol) == len(paths)
    assert all(line.split()[1] == "w/lf" for line in eol)


@pytest.mark.parametrize("failure", [None, "deleted", "read", "truncated", "missing"])
def test_size_budget_counts_unicode_and_propagates_read_errors(git_repo, fake_tool, failure):
    source = git_repo / "src/loopzero" / ("a.py" if failure else os.fsdecode(b"\xc3\xa9 space\nname.py"))
    source.parent.mkdir(parents=True)
    source.write_text("one\ntwo\n")
    source.with_name("z.py").write_text("three")
    source.with_name("empty.py").touch()
    source.with_name("blob.py").write_bytes(b"12\n\x00\n\n")
    base = stage_tree(git_repo)
    if failure == "deleted":  # unstaged deletion: skipped, not an error
        source.unlink()
    elif failure:
        reply = {"read": "exit 1", "truncated": "echo 99", "missing": "echo missing"}[failure]
        fake_tool("git", f'if [ "$1" = cat-file ]; then {reply}; exit 0; fi\nexec {shutil.which("git")} "$@"\n')
    done = run_budget(git_repo, base)
    if failure in (None, "deleted"):
        assert done.returncode == 0 and done.stdout.startswith(f"src={4 if failure else 6} (base 6, delta {-2 if failure else 0},")
    else:
        assert done.returncode != 0


def run_budget(repo, base):
    return subprocess.run(["bash", str(SCRIPT), base], cwd=repo, env=git_environment(),
                          capture_output=True, text=True, check=False)


def stage_tree(repo):
    git(repo, "add", ".")
    return git(repo, "write-tree").strip()


@pytest.mark.parametrize("path,cap", [("core/CONTRACT.md", 1500), ("docs/DELEGATION.md", 660),
                                     ("src/loopzero/original.py", 8289)])
@pytest.mark.parametrize("case", ["grow", "hold", "symlink"])
def test_line_budgets(git_repo, path, cap, case):
    doc = git_repo / path
    doc.parent.mkdir(parents=True)
    target = git_repo.parent / "external.md" if case == "symlink" else doc
    target.write_text("line\n" * (cap + 5))
    if case == "symlink":
        doc.symlink_to(target)
    base = stage_tree(git_repo)
    if case == "grow" and doc.suffix == ".py":
        doc.with_name("added.py").write_text("line")
    elif case == "grow":
        doc.write_text("line\n" * (cap + 5) + "line")
    done = run_budget(git_repo, base)
    assert done.returncode == int(case == "grow"), done.stdout + done.stderr
