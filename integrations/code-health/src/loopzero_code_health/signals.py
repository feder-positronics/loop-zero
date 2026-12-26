import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

TOOL_SIGNALS = ("duplicates", "dead_code", "unused_exports", "unused_dependencies")
MODULE_PATHS = ["**/*.py", "**/*.tsx", "**/*.ts", "**/*.js", "**/*.jsx"]


def git(root, *args):
    return subprocess.check_output(
        ["git", "-c", "core.fsmonitor=false", *args], cwd=root, timeout=60,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
    )


def matches(path, patterns):
    if not patterns:
        return False
    candidate = PurePosixPath(path)
    return any(candidate.full_match(pattern) for pattern in patterns)


def scan_files(root, include, skip, keep_references):
    files, sizes = {}, {}
    for raw in set(git(root, "ls-files", "-z").split(b"\0")) - {b""}:
        name = os.fsdecode(raw)
        selected = matches(name, include) and not matches(name, skip)
        if not selected and not keep_references:
            continue
        path = root / name
        if not path.is_file() or path.resolve() != path:
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        text = data.decode("utf-8", errors="replace")
        if keep_references:
            files[name] = text
        if selected and text:
            sizes[name] = len(text.splitlines())
    return files, sizes


def history(root, cutoff, churn_since, stale_since):
    churn, added, touched = Counter(), {}, set()
    raw = git(root, "log", f"--since-as-filter=@{cutoff}", "--format=%x00%ct",
              "--name-status", "--no-renames", "--no-show-signature", "-z")
    parts = iter(raw.split(b"\0"))
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            timestamp = int(part)
            continue
        path = os.fsdecode(next(parts))
        if timestamp >= stale_since:
            touched.add(path)
        if timestamp >= churn_since:
            churn[path] += 1
        if part.lstrip(b"\n") == b"A":
            added[path] = max(timestamp, added.get(path, 0))
    return churn, added, touched


def stale_files(paths, files, touched):
    for path in paths - touched:
        stem = re.escape(PurePosixPath(path).stem)
        reference = re.compile(rf"(?<![\w-]){stem}(?![\w-])")
        if not any(other != path and reference.search(text) for other, text in files.items()):
            yield path


def test_outliers(sizes, pairs):
    for pair in pairs:
        source_dir = PurePosixPath(pair["source"])
        for path, lines in sizes.items():
            source = PurePosixPath(path)
            if not source.is_relative_to(source_dir):
                continue
            relative = source.relative_to(source_dir)
            test = pair["test"].format(
                path=relative.as_posix(), parent=relative.parent.as_posix(),
                name=relative.name, stem=relative.stem, ext=relative.suffix,
            )
            test = PurePosixPath(test).as_posix()
            excess = sizes.get(test, 0) - int(lines * pair["max_ratio"])
            if excess > 0 and lines and test != path:
                yield test, excess


def builtin_signals(root, config, files, sizes, now):
    churn_since = now - config.get("churn_days", 30) * 86400
    new_since = now - config.get("new_module_hours", 24) * 3600
    large_since = now - config.get("large_module_days", 30) * 86400
    stale_since = now - config.get("stale_days", 180) * 86400
    stale_paths = {path for path in sizes if matches(path, config.get("stale_paths", []))}
    cutoff = min(churn_since, new_since, large_since, stale_since if stale_paths else now)
    shallow = git(root, "rev-parse", "--is-shallow-repository") == b"true\n"
    churn, added, touched = (
        (Counter(), {}, set()) if shallow else history(root, cutoff, churn_since, stale_since)
    )

    hits = defaultdict(dict)
    for path, lines in sizes.items():
        estimate = max(1, lines // 10)
        if not shallow and lines * churn[path] >= config.get("churn_min_product", 1000):
            hits[path]["size_churn"] = estimate
        if path not in added or not matches(path, config.get("module_paths", MODULE_PATHS)):
            continue
        if added[path] >= new_since:
            hits[path]["new_module"] = estimate
        if added[path] >= large_since and lines >= config.get("large_module_lines", 300):
            hits[path]["large_added_module"] = estimate

    for path, excess in test_outliers(sizes, config.get("test_pairs", [])):
        hits[path]["test_ratio"] = max(excess, hits[path].get("test_ratio", 0))

    if not shallow:
        for path in stale_files(stale_paths, files, touched):
            hits[path]["stale"] = sizes[path]
    status = "unavailable (shallow history)" if shallow else "available"
    availability = dict.fromkeys(("size_churn", "new_module", "large_added_module", "stale"), status)
    return hits, {**availability, "test_ratio": "available"}


def tool_hits(root, tool):
    pattern = re.compile(tool["pattern"])
    if "path" not in pattern.groupindex:
        raise ValueError("tool pattern needs a named path group")
    command = tool["command"]
    if not isinstance(command, list) or not command or not all(
        isinstance(arg, str) and arg for arg in command
    ):
        raise ValueError("tool command must be a non-empty array of strings")
    result = subprocess.run(
        command, cwd=root, capture_output=True, text=True, encoding="utf-8",
        timeout=tool.get("timeout_seconds", 60), check=False,
    )
    if result.returncode not in tool.get("exit_codes", [0]):
        raise ValueError(f"exit {result.returncode}")
    counts = Counter()
    for match in pattern.finditer(result.stdout):
        row = match.groupdict()
        path = Path(row["path"])
        if path.is_absolute():
            if not path.is_relative_to(root):
                continue
            path = path.relative_to(root)
        counts[path.as_posix()] += max(1, int(row.get("lines") or 1))
    return counts


def audit_hits(path):
    audit = json.loads(path.read_text())
    if audit["schema"] != 1 or audit["complete"] is not True:
        raise ValueError("expected complete schema 1 audit")
    if not isinstance(audit["findings"], list):
        raise ValueError("expected findings array")
    return Counter(PurePosixPath(row["path"]).as_posix() for row in audit["findings"])


def merge_hits(hits, sizes, availability, name, collect):
    try:
        counts = collect()
    except (OSError, ValueError, TypeError, KeyError, re.error, subprocess.TimeoutExpired) as exc:
        # Keep detector output and configured arguments out of report text.
        detail = str(exc) if str(exc).startswith("exit ") else type(exc).__name__
        availability[name] = f"unavailable ({detail})"
    else:
        availability[name] = "available"
        for path in counts.keys() & sizes.keys():
            hits[path][name] = counts[path]
