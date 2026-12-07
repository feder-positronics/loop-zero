"""Command line entry point for the wait register."""

import argparse
import json
import sys
from datetime import UTC, datetime

from .github import REPOS, GitHub, GitHubError
from .register import entry_order, latest_wait, make_entry, reopen_notice


def read_entry(github, repo, issue, now):
    comments = github.comments(repo, issue["number"])
    wait = latest_wait(comments, lambda comment: github.trusted(repo, comment))
    return make_entry(repo, issue, wait, now), comments


def read_register(github, now, failed=None):
    """Read every wait. With a failed list, record unreadable repos or issues there and go on."""
    entries = []
    for repo in REPOS:
        try:
            # issues() pages lazily, so a page failure surfaces inside this loop.
            for issue in github.issues(repo):
                try:
                    entries.append(read_entry(github, repo, issue, now)[0])
                except GitHubError as exc:
                    if failed is None:
                        raise
                    failed.append(f"{repo}#{issue['number']}: {exc}")
        except GitHubError as exc:
            if failed is None:
                raise
            failed.append(f"{repo}: {exc}")
    return sorted(entries, key=entry_order)


def safe_line(value):
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in value)


def reopen_overdue(github, entries, now, *, dry_run, failed=None):
    changed, failed = False, list(failed or [])
    for entry in entries:
        if entry["status"] not in {"overdue", "invalid"}:
            continue
        repo, number = entry["repo"], entry["number"]
        issue_ref = f"{repo}#{number}"
        if dry_run:
            print(safe_line(f"Would reopen {issue_ref}: {reopen_notice(entry)[1]}"))
            changed = True
            continue

        try:
            changed |= reopen_one(github, repo, number, now)
        except GitHubError as exc:
            # One failing issue must not strand the waits after it.
            failed.append(f"{issue_ref}: {exc}")
    if failed:
        raise GitHubError("reopen failed for " + "; ".join(failed))
    if not changed:
        print("No closed overdue or invalid waits.")


def reopen_one(github, repo, number, now):
    issue = github.issue(repo, number)
    if issue["state"] != "closed" or not any(label["name"] == "waiting" for label in issue["labels"]):
        return False
    current, comments = read_entry(github, repo, issue, now)
    if current["status"] not in {"overdue", "invalid"}:
        return False
    prefix, notice = reopen_notice(current)
    wait_order = next(
        ((comment["created_at"], comment["id"]) for comment in comments
         if comment["html_url"] == current["wait_comment_url"]),
        None,
    )
    if not any(
        (wait_order is None or (comment["created_at"], comment["id"]) > wait_order)
        and (comment["body"] == notice or (
            current["status"] == "overdue" and comment["body"].startswith(prefix)
        )) and github.trusted(repo, comment)
        for comment in comments
    ):
        # A failed reopen can be retried without posting the notice again.
        github.comment(repo, number, notice)
    github.reopen(repo, number)
    print(f"Reopened {repo}#{number}")
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lz-waits", description="Track dated GitHub issue waits.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list").add_argument("--json", action="store_true")
    commands.add_parser("reopen-overdue").add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    now = datetime.now(UTC)
    github = GitHub()
    try:
        if args.command == "reopen-overdue":
            # One unreadable issue must not stop the timer from reopening the others.
            failed = []
            entries = read_register(github, now, failed)
            reopen_overdue(github, entries, now, dry_run=args.dry_run, failed=failed)
        elif args.json:
            print(json.dumps(read_register(github, now), indent=2))
        else:
            for entry in read_register(github, now):
                print(safe_line(
                    f"{entry['status']:8} {entry['due'] or '-'} "
                    f"{entry['repo']}#{entry['number']} {entry['title']}"
                ))
    except GitHubError as exc:
        print(f"lz-waits: {exc}", file=sys.stderr)
        return 1
    return 0
