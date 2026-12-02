"""GitHub REST operations using the caller's GitHub CLI authentication."""

import json
import re
import subprocess
from dataclasses import dataclass


class GitHubError(RuntimeError):
    pass


def repository(explicit: str | None) -> str:
    if explicit is None:
        remote = subprocess.run(
            ["git", "remote", "get-url", "origin"], capture_output=True, text=True, timeout=10,
        )
        match = re.fullmatch(
            r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)([^/]+/[^/]+)",
            remote.stdout.strip(),
        )
        if remote.returncode or match is None:
            raise ValueError("cannot resolve a github.com origin; pass --repo OWNER/NAME")
        explicit = match[1].removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", explicit):
        raise ValueError("--repo must be OWNER/NAME")
    if explicit.split("/")[1] in (".", ".."):
        raise ValueError("--repo must be OWNER/NAME")
    return explicit


def api(method: str, endpoint: str, *, missing_ok: bool = False, **fields: str) -> str | None:
    command = ["gh", "api", "--hostname", "github.com", "--method", method, endpoint]
    if fields:
        command.extend(["--input", "-"])
    try:
        result = subprocess.run(
            command, input=json.dumps(fields) if fields else "", capture_output=True,
            text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitHubError(f"{method} {endpoint} failed to complete via gh") from exc
    if result.returncode == 0:
        return result.stdout
    status = re.search(r"\(HTTP (\d{3})\)\s*$", result.stderr)
    if missing_ok and status and status[1] == "404":
        return None
    detail = f"HTTP {status[1]}" if status else f"gh exit {result.returncode}"
    raise GitHubError(f"{method} {endpoint} failed ({detail})")


@dataclass(frozen=True)
class Variable:
    value: str | None
    updated_at: str | None


@dataclass(frozen=True)
class Variables:
    repo: str

    @property
    def endpoint(self) -> str:
        return f"repos/{self.repo}/actions/variables"

    def read(self, name: str) -> Variable:
        endpoint = f"{self.endpoint}/{name}"
        response = api("GET", endpoint, missing_ok=True)
        if response is None:
            # GitHub can also return 404 when the repository is inaccessible.
            api("GET", f"{self.endpoint}?per_page=1")
            return Variable(None, None)
        try:
            data = json.loads(response)
            value = data["value"]
            updated_at = data.get("updated_at")
            if isinstance(value, str) and (updated_at is None or isinstance(updated_at, str)):
                return Variable(value, updated_at)
        except (ValueError, KeyError, TypeError):
            pass
        raise GitHubError(f"GET {endpoint} returned an invalid variable")

    def write(self, name: str, value: str | None) -> None:
        endpoint = f"{self.endpoint}/{name}"
        if value is None:
            api("DELETE", endpoint, missing_ok=True)
        elif self.read(name).value is None:
            api("POST", self.endpoint, name=name, value=value)
        else:
            api("PATCH", endpoint, value=value)
