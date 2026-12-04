"""Repository-scoped GitHub REST calls over the active gh credentials."""

import json
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode


class GitHubError(RuntimeError):
    pass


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
        command = ["gh", "api", "--hostname", "github.com", "--method", method, endpoint]
        if payload is not None:
            command.extend(["--input", "-"])
        try:
            result = subprocess.run(
                command, input=json.dumps(payload) if payload is not None else "",
                capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitHubError(f"{method} {path or 'repository'} failed via gh") from exc
        if result.returncode:
            status = re.search(r"\(HTTP (\d{3})\)\s*$", result.stderr)
            detail = f"HTTP {status[1]}" if status else f"gh exit {result.returncode}"
            raise GitHubError(f"{method} {path or 'repository'} failed ({detail})")
        try:
            return json.loads(result.stdout)
        except ValueError as exc:
            raise GitHubError(f"{method} {path or 'repository'} returned invalid JSON") from exc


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
