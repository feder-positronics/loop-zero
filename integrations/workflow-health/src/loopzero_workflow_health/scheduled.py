"""Scheduled workflow readings and issue evidence."""

import hashlib
import re
from time import sleep
from datetime import datetime

from .config import Scheduled
from .github import GitHubError, instant, objects, pages


def observe(github, watch: Scheduled, now: datetime) -> dict:
    response = github.request(
        f"actions/workflows/{watch.workflow}/runs",
        params={"branch": watch.branch, "event": "schedule", "status": "completed",
                "per_page": watch.failure_threshold},
    )
    runs = objects(response["workflow_runs"], watch.workflow)
    latest = runs[0] if runs else None
    age = (now - instant(latest["created_at"])).total_seconds() / 3600 if latest else None
    conclusions = [run["conclusion"] for run in runs[:watch.failure_threshold]]
    if any(not isinstance(item, str) or not re.fullmatch(r"[a-z_]+", item) for item in conclusions):
        raise GitHubError(f"{watch.workflow} returned a completed run without a conclusion")
    failures = next(
        (index for index, value in enumerate(conclusions) if value == "success"), len(conclusions),
    )
    status = "ok"
    if age is None or age > watch.max_age_hours:
        status = "stale"
    elif failures >= watch.failure_threshold:
        status = "failing"
    return {
        "workflow": watch.workflow,
        "branch": watch.branch,
        "max_age_hours": watch.max_age_hours,
        "failure_threshold": watch.failure_threshold,
        "consecutive_failures": failures,
        "status": status,
        "age_hours": round(age, 4) if age is not None else None,
        "conclusion": conclusions[0] if latest else None,
        "latest_run": {key: latest[key] for key in ("id", "created_at", "html_url")} if latest else None,
    }


def marker(workflow: str) -> str:
    identity = hashlib.sha256(workflow.encode()).hexdigest()
    return f"<!-- loopzero:workflow-health:{identity} -->"


def issue_body(repo: str, row: dict) -> str:
    latest = row["latest_run"]
    evidence = "No completed scheduled run was found."
    if latest:
        run_id = int(latest["id"])
        evidence = (
            f"Latest completed run: https://github.com/{repo}/actions/runs/{run_id}\n"
            f"Created at: `{instant(latest['created_at']).isoformat()}`\n"
            f"Conclusion: `{row['conclusion']}`"
        )
    return (
        f"{marker(row['workflow'])}\n\n"
        f"Scheduled workflow `{row['workflow']}` on `{row['branch']}` is **{row['status']}**.\n\n"
        f"{evidence}\n\n"
        f"Maximum run age: {row['max_age_hours']} hours\n"
        f"Consecutive unsuccessful runs: {row['consecutive_failures']} "
        f"(threshold {row['failure_threshold']})\n"
    )


def eligible_issue(issue: dict) -> bool:
    # Public issue authors can copy a marker. Only accept repository writers
    # and GitHub's verified bot accounts, including installation-token writers.
    association = issue.get("author_association")
    return "pull_request" not in issue and (
        association in {"OWNER", "MEMBER", "COLLABORATOR"}
        or (issue.get("user") or {}).get("type") == "Bot"
    )


def find_open(github, by_marker):
    existing = {}
    for batch in pages(github.request, "issues", state="open"):
        for issue in batch:
            if not eligible_issue(issue):
                continue
            markers = set((issue.get("body") or "").splitlines()) & by_marker.keys()
            if len(markers) > 1:
                raise GitHubError("An open issue contains multiple workflow health markers")
            for identity in markers:
                if identity in existing:
                    raise GitHubError(f"Multiple open issues match {by_marker[identity]['workflow']}")
                existing[identity] = issue
    return existing


def publish(github, repo: str, readings: list[dict]) -> None:
    if not readings:
        return
    by_marker = {marker(row["workflow"]): row for row in readings}
    existing = find_open(github, by_marker)
    for identity, row in by_marker.items():
        body = issue_body(repo, row)
        if issue := existing.get(identity):
            if issue["body"] != body:
                github.request(f"issues/{int(issue['number'])}", method="PATCH",
                               payload={"body": body})
        elif row["status"] != "ok":
            title = f"Scheduled workflow {row['workflow']} needs attention"
            created = github.request("issues", method="POST", payload={"title": title, "body": body})
            # An immediate second publisher can see a pre-creation issue list.
            for delay in (0, 1, 2, 4, 8, 16, 32):
                sleep(delay)
                visible = find_open(github, {identity: row}).get(identity)
                if visible and visible["number"] == created["number"]:
                    break
            else:
                raise GitHubError(f"Created issue {created['number']} is not visible in open issues")
