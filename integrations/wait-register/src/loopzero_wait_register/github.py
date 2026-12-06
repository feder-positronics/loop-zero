"""Bounded GitHub REST reads and explicit issue mutations."""

import json
import re
import subprocess
from urllib.parse import quote

REPOS = (
    "feder-positronics/loop-zero",
    "feder-positronics/intelflo",
    "eowca/host-config",
)
APP_BOT_ID = 333291987
PAGE_LIMIT = 10


class GitHubError(Exception):
    pass


class GitHub:
    def __init__(self):
        self.write_permissions = {}

    def request(self, path, *, method="GET", data=None, missing_ok=False):
        command = ["gh", "api", "--hostname", "github.com", "--include", "--method", method, path]
        if data is not None:
            command.extend(["--input", "-"])
        try:
            result = subprocess.run(
                command, input=json.dumps(data) if data is not None else None,
                capture_output=True, text=True, timeout=30, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitHubError(f"{method} {path}: {type(exc).__name__}") from exc
        headers, _, body = result.stdout.partition("\n\n")
        code = re.match(r"HTTP/\S+ (\d{3})", headers)
        if result.returncode:
            if missing_ok and code and code[1] == "404":
                return None, False
            detail = f"HTTP {code[1]}" if code else "gh api failed (check GitHub authentication)"
            raise GitHubError(f"{method} {path}: {detail}")
        try:
            return json.loads(body), 'rel="next"' in headers
        except ValueError as exc:
            raise GitHubError(f"{method} {path}: invalid GitHub response") from exc

    def pages(self, path):
        joiner = "&" if "?" in path else "?"
        for page in range(1, PAGE_LIMIT + 1):
            items, more = self.request(f"{path}{joiner}per_page=100&page={page}")
            yield from items
            if not more:
                return
        raise GitHubError(f"{path}: exceeds {PAGE_LIMIT} pages")

    def issues(self, repo):
        return (
            issue for issue in self.pages(f"repos/{repo}/issues?state=all&labels=waiting")
            if "pull_request" not in issue
        )

    def issue(self, repo, number):
        issue, _ = self.request(f"repos/{repo}/issues/{number}")
        return issue

    def comments(self, repo, number):
        return list(self.pages(f"repos/{repo}/issues/{number}/comments"))

    def can_write(self, repo, login):
        key = (repo, login)
        if key not in self.write_permissions:
            permission, _ = self.request(
                f"repos/{repo}/collaborators/{quote(login, safe='')}/permission", missing_ok=True,
            )
            self.write_permissions[key] = bool(
                permission and permission["permission"] in {"write", "admin"}
            )
        return self.write_permissions[key]

    def trusted(self, repo, comment):
        user = comment.get("user") or {}
        if user.get("type") == "Bot":
            return user.get("id") == APP_BOT_ID
        return bool(user.get("login") and self.can_write(repo, user["login"]))

    def comment(self, repo, number, body):
        self.request(f"repos/{repo}/issues/{number}/comments", method="POST", data={"body": body})

    def reopen(self, repo, number):
        self.request(f"repos/{repo}/issues/{number}", method="PATCH", data={"state": "open"})
