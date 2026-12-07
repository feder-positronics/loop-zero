import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loopzero_wait_register import cli
from loopzero_wait_register.cli import read_register, reopen_overdue
from loopzero_wait_register.github import APP_BOT_ID, REPOS, GitHub, GitHubError
from loopzero_wait_register.register import latest_wait, parse_wait, status

CREATED = datetime.fromisoformat("2026-12-01T06:00Z")
NOW = datetime.fromisoformat("2026-12-07T06:00Z")
LINE = "Wait: check=nightly report; due=2026-12-07T06:00Z; pass=record results; owner=Watch; fail=reopen"
ISSUE = {"number": 123, "title": "Wait for nightly", "html_url": "https://github.com/x/y/issues/123",
         "state": "closed", "labels": [{"name": "waiting"}, {"name": "p1"}]}


def comment(number, body, *, login="maintainer"):
    return {
        "id": number, "body": body, "created_at": "2026-12-01T06:00Z",
        "html_url": f"{ISSUE['html_url']}#issuecomment-{number}", "user": {"login": login},
    }


def trusted(item):
    return item["user"]["login"] == "maintainer"


def test_parse_valid_wait():
    wait = parse_wait([LINE], CREATED, "comment-url")
    assert wait.fields == {
        "due": "2026-12-07T06:00Z", "check": "nightly report",
        "pass": "record results", "owner": "Watch", "fail": "reopen",
    }
    assert wait.comment_url == "comment-url"
    assert wait.invalid_reason is None


@pytest.mark.parametrize(("lines", "reason"), [
    ([LINE.removesuffix("; fail=reopen")], "missing fail"),
    ([LINE.replace("12-07T06:00Z", "12-08T06:01Z")], "due is more than 7 days after the comment"),
    ([LINE.replace("06:00Z", "06:00-03:00")], "due must be an ISO-8601 UTC timestamp"),
    ([LINE.replace("fail=reopen", "fail=ignore")], "fail must be reopen"),
    ([LINE, LINE], "expected exactly one Wait line"),
])
def test_parse_invalid_wait(lines, reason):
    assert parse_wait(lines, CREATED, "url").invalid_reason == reason


def test_newest_trusted_line_wins_even_if_invalid():
    older = comment(1, LINE)
    malformed = comment(2, "Context\nWait: owner=Watch")
    stranger = comment(3, LINE, login="stranger")
    result = comment(4, "Wait result: pass")
    wait = latest_wait([malformed, stranger, older, result], trusted)
    assert wait.comment_url == malformed["html_url"]
    assert wait.invalid_reason == "missing due, check, pass, fail"
    assert latest_wait([stranger], trusted).invalid_reason == "no trusted Wait line"


@pytest.mark.parametrize(("line", "issue_state", "expected"), [
    (LINE.replace("12-07", "12-08"), "closed", "waiting"),
    (LINE, "closed", "overdue"),
    ("Wait: owner=Watch", "closed", "invalid"),
    ("Wait: owner=Watch", "open", "reopened"),
])
def test_status(line, issue_state, expected):
    assert status(parse_wait([line], CREATED, "url"), issue_state, NOW) == expected


def test_authority_uses_repository_permission_and_app_id(monkeypatch):
    github = GitHub()
    permissions = {"writer": "write", "member": "read"}
    monkeypatch.setattr(github, "request", lambda path, **_: (
        {"permission": permissions[path.split("/")[-2]]}, False,
    ))
    assert github.trusted(REPOS[0], comment(1, LINE, login="writer"))
    assert not github.trusted(REPOS[0], {
        **comment(2, LINE, login="member"), "author_association": "MEMBER",
    })
    assert github.trusted(REPOS[0], {"user": {"type": "Bot", "id": APP_BOT_ID}})
    assert not github.trusted(REPOS[0], {"user": {"type": "Bot", "id": 12345}})


class MemoryGitHub:
    def __init__(self):
        self.by_number = {}
        self.posts = []

    def add(self, number, line, *, state="closed"):
        self.by_number[number] = (
            {**ISSUE, "number": number, "state": state}, [comment(1, line)],
        )

    def issues(self, repo):
        return [issue for issue, _ in self.by_number.values()] if repo == REPOS[0] else []

    def issue(self, _repo, number):
        return self.by_number[number][0]

    def comments(self, _repo, number):
        return self.by_number[number][1]

    def trusted(self, _repo, item):
        return trusted(item)

    def comment(self, repo, number, body):
        self.posts.append(body)
        comments = self.comments(repo, number)
        comments.append(comment(max(item["id"] for item in comments) + 1, body))

    def reopen(self, repo, number):
        self.issue(repo, number)["state"] = "open"


def test_list_actionable_first_then_due():
    github = MemoryGitHub()
    github.add(1, LINE.replace("12-07", "12-08"))
    github.add(2, LINE)
    github.add(3, LINE.replace("12-07", "12-06"), state="open")
    github.add(4, "Wait: owner=Watch")
    github.add(5, LINE.replace("12-07T06:00", "12-07T12:00"))
    entries = read_register(github, NOW)
    assert [(entry["number"], entry["status"]) for entry in entries] == [
        (3, "reopened"), (2, "overdue"), (4, "invalid"), (5, "waiting"), (1, "waiting"),
    ]
    assert entries[1] == {
        "repo": REPOS[0], "number": 2, "title": ISSUE["title"], "url": ISSUE["html_url"],
        "priority": "p1", "owner": "Watch", "due": "2026-12-07T06:00Z",
        "check": "nightly report", "pass": "record results", "fail": "reopen",
        "status": "overdue", "issue_state": "closed", "wait_comment_url": comment(1, LINE)["html_url"],
        "invalid_reason": None, "checked_at": "2026-12-07T06:00Z",
    }


@pytest.mark.parametrize(("line", "notice"), [
    (LINE, "Wait overdue since 2026-12-07T06:00Z (owner Watch): nightly report not reported. Reopened as actionable."),
    ("Wait: owner=Watch", "Wait line invalid: missing due, check, pass, fail"),
])
def test_reopen_dry_run_and_retry_after_failed_patch(monkeypatch, capsys, line, notice):
    github = MemoryGitHub()
    github.add(123, line)
    entries = read_register(github, NOW)
    reopen_overdue(github, entries, NOW, dry_run=True)
    assert capsys.readouterr().out == f"Would reopen {REPOS[0]}#123: {notice}\n"
    assert github.posts == []
    assert github.issue(REPOS[0], 123)["state"] == "closed"

    def fail_patch(*_):
        raise GitHubError("temporary PATCH failure")

    with monkeypatch.context() as patch:
        patch.setattr(github, "reopen", fail_patch)
        with pytest.raises(GitHubError, match="temporary PATCH failure"):
            reopen_overdue(github, entries, NOW, dry_run=False)
    reopen_overdue(github, entries, NOW, dry_run=False)
    # A human can close the issue again without changing the due.
    github.issue(REPOS[0], 123)["state"] = "closed"
    reopen_overdue(github, read_register(github, NOW), NOW, dry_run=False)
    assert github.posts == [notice]
    assert github.issue(REPOS[0], 123)["state"] == "open"
    assert github.issue(REPOS[0], 123)["labels"] == ISSUE["labels"]
    github.issue(REPOS[0], 123)["state"] = "closed"
    github.comments(REPOS[0], 123).append(comment(3, line.replace("Watch", "Ops")))
    reopen_overdue(github, entries, NOW, dry_run=False)
    assert github.posts == [notice, notice.replace("owner Watch", "owner Ops")]
    assert github.issue(REPOS[0], 123)["state"] == "open"


def test_reopen_continues_past_a_failing_issue():
    github = MemoryGitHub()
    github.add(1, LINE)
    github.add(2, LINE)
    reopen = github.reopen

    def fail_first(repo, number):
        if number == 1:
            raise GitHubError("HTTP 502")
        reopen(repo, number)

    github.reopen = fail_first
    with pytest.raises(GitHubError, match=r"#1: HTTP 502"):
        reopen_overdue(github, read_register(github, NOW), NOW, dry_run=False)
    assert github.issue(REPOS[0], 2)["state"] == "open"


def test_reopen_command_continues_past_an_unreadable_issue(monkeypatch, capsys):
    github = MemoryGitHub()
    github.add(1, LINE)
    github.add(2, LINE)
    comments = github.comments

    def fail_first(repo, number):
        if number == 1:
            raise GitHubError("HTTP 502")
        return comments(repo, number)

    github.comments = fail_first
    monkeypatch.setattr(cli, "GitHub", lambda: github)
    monkeypatch.setattr(cli, "datetime", type("Clock", (), {"now": staticmethod(lambda _tz: NOW)}))
    assert cli.main(["reopen-overdue"]) == 1
    assert github.issue(REPOS[0], 2)["state"] == "open"
    assert "#1: HTTP 502" in capsys.readouterr().err


def test_reopen_keeps_waits_read_before_a_page_failure():
    github = MemoryGitHub()
    github.add(1, LINE)
    github.add(2, LINE)

    def issues(repo):
        if repo == REPOS[0]:
            yield github.by_number[1][0]
            raise GitHubError("HTTP 502")
        if repo == REPOS[1]:
            yield github.by_number[2][0]

    github.issues = issues
    failed = []
    with pytest.raises(GitHubError, match=rf"{REPOS[0]}: HTTP 502"):
        reopen_overdue(github, read_register(github, NOW, failed), NOW, dry_run=False, failed=failed)
    assert github.issue(REPOS[0], 1)["state"] == "open"
    assert github.issue(REPOS[1], 2)["state"] == "open"
