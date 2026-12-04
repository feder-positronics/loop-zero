"""Write workflow health readings and refresh actionable issues."""

import argparse
import base64
import fcntl
import json
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from .config import parse
from .delivery import collect
from .github import GitHub, GitHubError, timestamp
from .scheduled import observe, publish


def repository(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", value):
        raise argparse.ArgumentTypeError("expected OWNER/NAME")
    if value.split("/")[1] in (".", ".."):
        raise argparse.ArgumentTypeError("expected OWNER/NAME")
    return value


def read_config(github, path: Path | None) -> str:
    if path is not None:
        return path.read_text(encoding="utf-8")
    branch = github.request()["default_branch"]
    result = github.request("contents/health.toml", params={"ref": branch})
    if result.get("encoding") != "base64" or result.get("type") != "file":
        raise ValueError("default-branch health.toml must be a base64-encoded file")
    return base64.b64decode("".join(result["content"].split()), validate=True).decode("utf-8")


def write_readings(path: Path, readings: dict) -> None:
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".workflow-health-") as directory:
        temporary = Path(directory) / "readings.json"
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(readings, stream, indent=2, allow_nan=False)
            stream.write("\n")
        temporary.replace(path)


def run(args) -> None:
    github = GitHub(args.repo)
    config = parse(read_config(github, args.config))
    if args.dry_run:
        measure(args, github, config)
        return
    lock_dir = Path.home() / ".cache/loopzero-workflow-health"
    lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (lock_dir / quote(args.repo.lower(), safe="")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        measure(args, github, config)


def measure(args, github, config) -> None:
    now = datetime.now(UTC)
    scheduled = [observe(github, watch, now) for watch in config.scheduled]
    delivery = collect(github, args.repo, config.delivery, now)
    write_readings(args.readings, {
        "generated_at": timestamp(now), "repo": args.repo, "scheduled": scheduled,
        "delivery": delivery,
    })
    if not args.dry_run:
        publish(github, args.repo, scheduled)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True).add_parser("run")
    command.add_argument("--repo", required=True, type=repository)
    command.add_argument("--config", type=Path)
    command.add_argument("--readings", required=True, type=Path)
    command.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        run(args)
    except (GitHubError, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"workflow health: {exc}", file=sys.stderr)
        return 1
    return 0
