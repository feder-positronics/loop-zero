"""Command line interface for the optional runner router."""

import argparse
import json
import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path

from .backends import labels as config_labels
from .config import Lane, read_config
from .github import GitHubError, Variables, api, repository

BACKEND_GROUP = "loopzero_runner_router.backends"


def _display(value: str | None) -> str:
    return "unset" if value is None else value


def _set(args: argparse.Namespace, lane: Lane, variables: Variables, issue: int | None) -> None:
    value = lane.backends[args.backend].value or None
    change = f"runner lane {args.lane} -> {args.backend} ({lane.variable}={_display(value)})"
    message = f"{change}: {args.reason}"
    if args.dry_run:
        print(f"dry-run for {variables.repo}: {message}")
        return

    variables.write(lane.variable, value)
    if variables.read(lane.variable) != value:
        raise GitHubError(f"read-back mismatch for {lane.variable} after requesting {args.backend}")
    if issue is not None:
        try:
            api("POST", f"repos/{variables.repo}/issues/{issue}/comments", body=message)
        except GitHubError as exc:
            print(f"warning: switch verified but audit comment failed: {exc}", file=sys.stderr)
    print(message)


def _labels(plugins, lane: Lane, backend: str) -> list[str]:
    found = list(plugins.select(name=backend))
    if not found:
        return config_labels(lane, backend)
    if len(found) > 1:
        raise ValueError(f"several installed plugins register backend {backend!r}")
    try:
        result = found[0].load()(lane, backend)
    except Exception as exc:
        raise ValueError(f"backend plugin {backend!r} failed: {exc}") from exc
    if not isinstance(result, list) or not all(isinstance(label, str) for label in result):
        raise ValueError(f"backend plugin {backend!r} returned invalid labels")
    return result


def _status(lanes: dict[str, Lane], variables: Variables, as_json: bool) -> None:
    plugins = entry_points(group=BACKEND_GROUP)
    rows = []
    for name, lane in lanes.items():
        value = variables.read(lane.variable)
        backend = lane.backend_for(value)
        labels = [] if backend is None else _labels(plugins, lane, backend)
        rows.append({
            "lane": name,
            "variable": lane.variable,
            "value": value,
            "backend": backend,
            "default": backend == lane.default,
            "labels": labels,
        })
    if as_json:
        print(json.dumps(rows, indent=2))
        return
    for row in rows:
        default = "default" if row["default"] else "non-default"
        backend = row["backend"] if row["backend"] is not None else "unknown value"
        labels = ", ".join(row["labels"]) or "none"
        print(
            f"{row['lane']}: {row['variable']}={_display(row['value'])} "
            f"-> {backend} ({default}); labels: {labels}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lz-runners")
    commands = parser.add_subparsers(dest="command", required=True)
    set_command = commands.add_parser("set", help="switch a lane to a backend")
    set_command.add_argument("lane")
    set_command.add_argument("backend")
    set_command.add_argument("--reason", required=True)
    set_command.add_argument("--dry-run", action="store_true")
    status = commands.add_parser("status", help="show current runner lanes")
    status.add_argument("--json", action="store_true")
    for command in (set_command, status):
        command.add_argument("--repo", metavar="OWNER/NAME")
        command.add_argument("--config", type=Path, default=Path("runners.toml"))

    args = parser.parse_args(argv)
    try:
        lanes, issue = read_config(args.config)
        if args.command == "set":
            if args.lane not in lanes:
                raise ValueError(f"unknown lane {args.lane!r}")
            lane = lanes[args.lane]
            if args.backend not in lane.backends:
                raise ValueError(f"unknown backend {args.backend!r} for lane {args.lane!r}")
            _set(args, lane, Variables(repository(args.repo)), issue)
        else:
            _status(lanes, Variables(repository(args.repo)), args.json)
    except (GitHubError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"lz-runners: {exc}", file=sys.stderr)
        return 1
    return 0
