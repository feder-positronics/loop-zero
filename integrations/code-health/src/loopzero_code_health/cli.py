import argparse
import json
import os
import subprocess
import time
import tomllib
from pathlib import Path

from loopzero_code_health.signals import (
    TOOL_SIGNALS,
    audit_hits,
    builtin_signals,
    git,
    matches,
    merge_hits,
    tool_hits,
    tracked_text,
)


def rank(hits, sizes, normal_review):
    targets = []
    for path, signals in hits.items():
        review = matches(path, normal_review)
        risk = 3 if review else 1 if signals.keys() <= set(TOOL_SIGNALS) else 2
        lines = min(sizes[path], max(signals.values()))
        targets.append({
            "path": path, "signals": sorted(signals), "estimated_deletable_lines": lines,
            "risk_class": risk, "score": lines / risk,
            "review": "normal review" if review else "clean pass",
        })
    return sorted(targets, key=lambda target: (-target["score"], target["path"]))


def totals(targets):
    return sum(target["estimated_deletable_lines"] for target in targets)


def trend(targets, previous):
    before = {target["path"] for target in previous}
    after = {target["path"] for target in targets}
    return {
        "added": sorted(after - before), "removed": sorted(before - after),
        "carried": sorted(before & after), "estimated_deletable_lines_delta": (
            totals(targets) - totals(previous)
        ),
    }


def growth(root, since, head, include, skip):
    try:
        numstat = git(
            root, "diff", "--numstat", "--no-renames", "-z", "--end-of-options", since, head, "--",
        )
    except subprocess.SubprocessError:
        return None
    added = removed = 0
    for row in numstat.split(b"\0"):
        fields = row.split(b"\t", 2)
        path = os.fsdecode(fields[-1])
        if len(fields) == 3 and fields[0] != b"-" and matches(path, include) and not matches(path, skip):
            added, removed = added + int(fields[0]), removed + int(fields[1])
    return {"added": added, "removed": removed, "net": added - removed}


def markdown(report):
    targets = report["targets"]
    comparison = report["trend"]
    lines = [
        f"### Code health ({report['cadence']})", "",
        "- Lines removed _____",
        "- Regressions _____",
        "- Seat time _____",
        f"- Target list has {len(targets)} paths and {totals(targets)} estimated deletable lines.",
    ]
    if comparison is None:
        lines.append("- Target trend awaits a previous report.")
    else:
        added, removed, carried = (len(comparison[key]) for key in ("added", "removed", "carried"))
        delta = comparison["estimated_deletable_lines_delta"]
        lines.append(
            f"- Target trend has {added} added, {removed} removed and {carried} carried "
            f"({delta:+} estimated deletable lines)."
        )
    if report["growth"] is None:
        lines.append("- Repo growth is unavailable.")
    else:
        size = report["growth"]
        lines.append(
            f"- Repo growth since the previous report: +{size['added']} -{size['removed']} lines "
            f"(net {size['net']:+})."
        )
    unavailable = [name for name, status in report["signals"].items() if status != "available"]
    if unavailable:
        lines.append(f"- Signals unavailable or unconfigured ({', '.join(unavailable)}).")
    return "\n".join(lines) + "\n"


def measure(root, config, audit, previous):
    files = tracked_text(root)
    include, skip = config.get("targets", ["**"]), config.get("skip", [])
    sizes = {
        path: len(text.splitlines()) for path, text in files.items()
        if text and matches(path, include) and not matches(path, skip)
    }
    hits, availability = builtin_signals(root, config, files, sizes, int(time.time()))
    for name in TOOL_SIGNALS:
        tool = config.get("tools", {}).get(name)
        if tool is None:
            availability[name] = "unavailable (not configured)"
        else:
            merge_hits(hits, sizes, availability, name, lambda tool=tool: tool_hits(root, tool))
    if audit is not None:
        merge_hits(hits, sizes, availability, "intelflo_audit", lambda: audit_hits(audit))

    targets = rank(hits, sizes, config.get("normal_review", []))
    since = (previous or {}).get("head")
    head = git(root, "rev-parse", "HEAD").decode().strip()
    return {
        "cadence": config.get("cadence", "daily"), "targets": targets,
        "head": head, "growth": None if since is None else growth(root, since, head, include, skip),
        "estimated_deletable_lines": totals(targets), "signals": availability,
        "trend": None if previous is None else trend(targets, previous["targets"]),
    }


def main():
    parser = argparse.ArgumentParser(description="Rank cleanup candidates using local evidence.")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Git checkout")
    parser.add_argument("--config", type=Path, help="Defaults to code-health.toml in the Git root")
    parser.add_argument("--audit", type=Path, help="IntelFlo health-current.json")
    parser.add_argument("--previous", type=Path, help="Previous JSON report")
    parser.add_argument("--markdown", type=Path, help="Write the tracking comment here")
    args = parser.parse_args()
    try:
        root = Path(os.fsdecode(git(args.repo, "rev-parse", "--show-toplevel").removesuffix(b"\n")))
        config = tomllib.loads((args.config or root / "code-health.toml").read_text())
        previous = json.loads(args.previous.read_text()) if args.previous else None
        report = measure(root, config, args.audit, previous)
        if args.markdown:
            args.markdown.write_text(markdown(report))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"loopzero-code-health: {exc}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
