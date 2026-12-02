"""Command line interface for the optional runner router."""

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from importlib.metadata import entry_points
from pathlib import Path

from .backends import labels as config_labels
from .config import Lane, read_config
from .github import GitHubError, Variables, api, repository
from .spend import read_spend

BACKEND_GROUP = "loopzero_runner_router.backends"
BUILTIN_BACKENDS = {"local", "blacksmith", "github"}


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
    if variables.read(lane.variable).value != value:
        raise GitHubError(f"read-back mismatch for {lane.variable} after requesting {args.backend}")
    if issue is not None:
        try:
            api("POST", f"repos/{variables.repo}/issues/{issue}/comments", body=message)
        except GitHubError as exc:
            print(f"warning: switch verified but audit comment failed: {exc}", file=sys.stderr)
    print(message)


def _labels(plugins, lane: Lane, backend: str) -> list[str]:
    if backend in BUILTIN_BACKENDS:
        return config_labels(lane, backend)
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
    day = datetime.now(UTC).date().isoformat()
    readings = {}
    rows = []
    for name, lane in lanes.items():
        variable = variables.read(lane.variable)
        backend = lane.backend_for(variable.value)
        labels = [] if backend is None else _labels(plugins, lane, backend)
        row = {
            "lane": name,
            "variable": lane.variable,
            "value": variable.value,
            "updated_at": variable.updated_at,
            "backend": backend,
            "default": backend == lane.default,
            "labels": labels,
        }
        spend = {}
        for backend_name, config in lane.backends.items():
            if (source := config.spend) is None:
                continue
            if source.path not in readings:
                readings[source.path] = read_spend(source.path, day)
            cost, estimated = readings[source.path]
            spend[backend_name] = {
                "day": day, "cost_usd": cost, "daily_cap_usd": source.daily_cap_usd, "estimated": estimated,
            }
        if spend:
            row["spend"] = spend
        rows.append(row)
    if as_json:
        print(json.dumps(rows, indent=2))
        return
    for row in rows:
        default = "default" if row["default"] else "non-default"
        backend = row["backend"] if row["backend"] is not None else "unknown value"
        labels = ", ".join(row["labels"]) or "none"
        print(
            f"{row['lane']}: {row['variable']}={_display(row['value'])} "
            f"-> {backend} ({default}); labels: {labels}; updated_at: {_display(row['updated_at'])}"
        )
        for name, spend in row.get("spend", {}).items():
            cost = "unavailable" if spend["cost_usd"] is None else f"${spend['cost_usd']:.2f}"
            estimate = " (estimated)" if spend["estimated"] else ""
            print(f"  {name} spend ({spend['day']} UTC): {cost}{estimate} / ${spend['daily_cap_usd']:.2f} cap")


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
