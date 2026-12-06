"""Parse and classify waits independently of GitHub transport."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

KEYS = ("due", "check", "owner", "pass", "fail")
UTC_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|\+00:00)")


@dataclass(frozen=True)
class Wait:
    fields: dict[str, str]
    comment_url: str | None
    invalid_reason: str | None = None

    @property
    def due(self) -> datetime | None:
        value = self.fields.get("due")
        return datetime.fromisoformat(value) if value else None


def timestamp(value: datetime) -> str:
    timespec = "minutes" if not (value.second or value.microsecond) else "auto"
    return value.isoformat(timespec=timespec).replace("+00:00", "Z")


def wait_lines(body: str) -> list[str]:
    return [line for line in body.splitlines() if line.startswith("Wait:")]


def parse_wait(lines: list[str], created_at: datetime, url: str) -> Wait:
    if len(lines) != 1:
        return Wait({}, url, "expected exactly one Wait line")
    values = {}
    for part in lines[0].removeprefix("Wait:").split(";"):
        key, sep, value = (item.strip() for item in part.partition("="))
        if not sep or key not in KEYS or key in values or not value:
            return Wait({}, url, "expected one nonempty value per Wait key")
        values[key] = value
    missing = [key for key in KEYS if key not in values]
    if missing:
        return Wait({}, url, "missing " + ", ".join(missing))
    try:
        if not UTC_TIMESTAMP.fullmatch(values["due"]):
            raise ValueError
        due = datetime.fromisoformat(values["due"])
    except ValueError:
        return Wait({}, url, "due must be an ISO-8601 UTC timestamp")
    values["due"] = timestamp(due)
    if due - created_at > timedelta(days=7):
        return Wait(values, url, "due is more than 7 days after the comment")
    if values["fail"] != "reopen":
        return Wait(values, url, "fail must be reopen")
    return Wait(values, url)


def latest_wait(comments: Iterable[dict], trusted: Callable[[dict], bool]) -> Wait:
    ordered = sorted(comments, key=lambda comment: (comment["created_at"], comment["id"]), reverse=True)
    for comment in ordered:
        lines = wait_lines(comment["body"])
        if lines and trusted(comment):
            return parse_wait(lines, datetime.fromisoformat(comment["created_at"]), comment["html_url"])
    return Wait({}, None, "no trusted Wait line")


def status(wait: Wait, issue_state: str, now: datetime) -> str:
    if issue_state == "open":
        return "reopened"
    if wait.invalid_reason:
        return "invalid"
    if now >= wait.due:
        return "overdue"
    return "waiting"


def make_entry(repo: str, issue: dict, wait: Wait, now: datetime) -> dict:
    labels = {label["name"] for label in issue["labels"]}
    return {
        "repo": repo,
        "number": issue["number"],
        "title": issue["title"],
        "url": issue["html_url"],
        "priority": next((priority for priority in ("p0", "p1") if priority in labels), None),
        **{key: wait.fields.get(key) for key in ("owner", "due", "check", "pass", "fail")},
        "status": status(wait, issue["state"], now),
        "issue_state": issue["state"],
        "wait_comment_url": wait.comment_url,
        "invalid_reason": wait.invalid_reason,
        "checked_at": timestamp(now),
    }


def entry_order(entry: dict) -> tuple:
    due = datetime.fromisoformat(entry["due"]) if entry["due"] else datetime.max.replace(tzinfo=UTC)
    return entry["status"] == "waiting", due, entry["repo"], entry["number"]


def reopen_notice(entry: dict) -> tuple[str, str]:
    if entry["status"] == "invalid":
        notice = f"Wait line invalid: {entry['invalid_reason']}"
        return notice, notice
    prefix = f"Wait overdue since {entry['due']} "
    notice = f"{prefix}(owner {entry['owner']}): {entry['check']} not reported. Reopened as actionable."
    return prefix, notice
