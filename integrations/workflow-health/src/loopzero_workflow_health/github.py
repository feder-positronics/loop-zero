"""Repository-scoped GitHub REST calls over the active gh credentials."""

import json
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.parser import Parser
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode


class GitHubError(RuntimeError):
    retry_after = None


def timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def instant(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("GitHub timestamp has no timezone")
    return parsed.astimezone(UTC)


@dataclass(frozen=True)
class GitHub:
    repo: str

    def request(self, path="", *, method="GET", params=None, payload=None):
        endpoint = f"repos/{self.repo}"
        if path:
            endpoint += f"/{path}"
        if params:
            endpoint += "?" + urlencode(params)
        command = ["gh", "api", "--hostname", "github.com", "--include", "--method", method, endpoint]
        if payload is not None:
            command.extend(["--input", "-"])
        try:
            result = subprocess.run(
                command, input=json.dumps(payload) if payload is not None else "",
                capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitHubError(f"{method} {path or 'repository'} failed via gh") from exc
        headers, _, body = result.stdout.partition("\n\n")
        if result.returncode:
            status = re.search(r"\(HTTP (\d{3})\)\s*$", result.stderr)
            detail = f"HTTP {status[1]}" if status else f"gh exit {result.returncode}"
            error = GitHubError(f"{method} {path or 'repository'} failed ({detail})")
            retry = Parser().parsestr(headers.partition("\n")[2]).get("Retry-After", "")
            code = int(status[1]) if status else 0
            if code == 429 or 500 <= code < 600 or (
                code == 403 and (retry or "secondary rate limit" in result.stderr.lower())
            ):
                error.retry_after = retry_delay(retry)
            raise error
        try:
            return json.loads(body)
        except ValueError as exc:
            raise GitHubError(f"{method} {path or 'repository'} returned invalid JSON") from exc


def retry_delay(value: str) -> float:
    if value.isascii() and value.isdecimal():
        return min(int((value.lstrip("0") or "0")[:3]), 60)
    if value:
        try:
            delay = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
            return max(0, min(delay, 60))
        except (ValueError, TypeError, OverflowError):
            pass
    return 1


def objects(payload, path: str) -> list[dict]:
    if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
        raise GitHubError(f"GitHub returned an invalid list for {path}")
    return payload


def pages(request, path: str, *, key=None, per_page=100, **params) -> Iterator[list[dict]]:
    page = 1
    while True:
        response = request(path, params={**params, "per_page": per_page, "page": page})
        rows = objects(response.get(key) if key and isinstance(response, dict) else response, path)
        yield rows
        if len(rows) < per_page:
            return
        page += 1
