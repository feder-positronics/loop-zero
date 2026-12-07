"""Read staffing targets and host staffing evidence."""

import argparse
import fcntl
import json
import math
import tempfile
import tomllib
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_TARGET = {"min": 30, "max": 45, "coordinator": None}
INPUT_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError)


def target(path):
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    unknown = config.keys() - {"staffing"}
    if unknown:
        raise ValueError(f"unknown top-level staffing keys: {', '.join(sorted(unknown))}")
    table = config.get("staffing", {})
    if not isinstance(table, dict) or set(table) - set(DEFAULT_TARGET):
        raise ValueError(f"staffing accepts only {', '.join(DEFAULT_TARGET)}")
    result = {key: table.get(key, default) for key, default in DEFAULT_TARGET.items()}
    low, high, coordinator = result.values()
    if type(low) is not int or type(high) is not int or not 0 <= low <= high:
        raise ValueError("expected integer bounds with 0 <= min <= max")
    if coordinator is not None and (not isinstance(coordinator, str) or not coordinator.strip()):
        raise ValueError("expected a non-empty coordinator")
    return result


def json_file(path):
    with path.open(encoding="utf-8") as stream:
        result = json.load(stream)
    json.dumps(result, allow_nan=False)
    return result


def latest_census(path):
    latest = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("limits"):
                latest = row
    if latest is None:
        raise ValueError("no fill census with limits")
    return latest


def age_seconds(timestamp, now):
    return round(max(0, (now - datetime.fromisoformat(timestamp)).total_seconds()))


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError("expected a nonnegative agent count")
    return value


def account_counts(rows, fallback, unreadable):
    result = {}
    for account, row in rows.items():
        provider = row.get("provider", account.partition("-")[0])
        cap, source = row.get("cap"), "census"
        if cap is None and account in fallback:
            entry = fallback[account]
            cap = entry.get("value") if isinstance(entry, dict) else None
            cap, source = (cap, "fallback") if type(cap) is int and cap >= 0 else (None, None)
            if cap is None:
                unreadable[f"caps.{account}"] = "expected an object with a nonnegative integer value"
        elif cap is None:
            source = None
        used = row.get("used_pct")
        result.setdefault(provider, {})[account] = {
            "live": count(row["live"]),
            "cap": count(cap) if cap is not None else None,
            "cap_source": source,
            "used_pct": used if type(used) is int or (type(used) is float and math.isfinite(used)) else None,
        }
    return result


def repo_counts(row, total):
    counts = Counter(run["repo"].lower() for run in row.get("runs", []) if run.get("repo"))
    for repo, accounts in row.get("repo_live_runs", {}).items():
        counts[repo.lower()] = sum(count(n) for n in accounts.values())
    unassigned = count(total - sum(counts.values()))
    return dict(counts), unassigned


def binding_category(binding):
    return {
        "accounts": "account_quota",
        "account_usage": "account_quota",
        "account_availability": "account_availability",
        "disk": "host_capacity",
        "host_load": "host_capacity",
        "waiting_prs": "merge_queue_depth",
    }.get(binding)


def census(path, caps_path, now, unreadable):
    row = latest_census(path)
    limits = row["limits"]
    rows = limits["accounts"]["per_account"]
    fallback, caps_age = {}, None
    if caps_path and any(account.get("cap") is None for account in rows.values()):
        try:
            accounts = (caps := json_file(caps_path))["accounts"]
            if not isinstance(accounts, dict):
                raise ValueError("expected an account mapping")
            stamp = caps.get("updated") or datetime.fromtimestamp(Path(caps_path).stat().st_mtime, UTC).isoformat()
            caps_age = {"observed_at": stamp, "age_seconds": age_seconds(stamp, now)}
            fallback = accounts
        except INPUT_ERRORS as exc:
            unreadable["caps"] = str(exc)
    accounts = account_counts(rows, fallback, unreadable)
    total = sum(row["live"] for provider in accounts.values() for row in provider.values())
    repos, unassigned = repo_counts(row, total)
    binding = row.get("binding")
    if binding is not None and not isinstance(binding, str):
        raise ValueError("expected a fill binding name")
    queue = limits.get("waiting_prs", {})
    queue_counts = {key: queue.get(key) for key in ("waiting", "cap", "free")}
    if any(value is not None and type(value) is not int for value in queue_counts.values()):
        raise ValueError("expected integer fill queue counts")
    return {
        "observed_at": row["ts"],
        "age_seconds": age_seconds(row["ts"], now),
        "running_total": total,
        "by_repo": repos,
        "unassigned": unassigned,
        "exact_repo_counts": [repo.lower() for repo in row.get("repo_live_runs", {})],
        "by_provider_account": accounts,
        "binding": binding,
        "binding_category": binding_category(binding),
        "merge_queue": queue_counts,
        "caps_fallback": caps_age,
    }


def delivery(path, repo, now):
    row = json_file(path)
    if row["repo"].lower() != repo:
        raise ValueError("workflow-health reading belongs to a different repository")
    found = row.get("delivery")
    if isinstance(found, dict):
        reasons = found.get("incomplete_reasons")
        if reasons is not None and not isinstance(reasons, list):
            raise ValueError("expected incomplete_reasons to be a list")
    return {
        "generated_at": row["generated_at"],
        "age_seconds": age_seconds(row["generated_at"], now),
        "delivery": found,
        "unavailable_reason": row.get("reason"),
    }


def read_source(unreadable, name, reader, *args):
    try:
        return reader(*args)
    except INPUT_ERRORS as exc:
        unreadable[name] = str(exc)
        return None


def classify(live, bounds):
    if live is None or bounds is None:
        return "unknown"
    if live < bounds["min"]:
        return "below"
    if live > bounds["max"]:
        return "above"
    return "within"


def aware_time(value):
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("expected a timezone-aware timestamp")
    return moment


def notice_state(reading, previous):
    previous_state = previous.get("notice_state", {}) if previous.get("repo") == reading["repo"] else {}
    status = reading["status"]
    observed = (reading["census"] or {}).get("observed_at")
    seen = previous_state.get("census_at")
    if observed and seen:
        observed_time, seen_time = aware_time(observed), aware_time(seen)
        if observed_time < seen_time or (
            observed_time == seen_time and previous_state.get("direction") == status
        ):
            return previous_state, None  # an older or repeated fill sample is not a reading
    newest = {"census_at": observed or seen} if observed or seen else {}  # keep the older-sample guard
    if status in ("unknown", "within"):
        if status == "unknown" and previous_state.get("sent"):
            return previous_state, None
        return newest, None
    same = previous_state.get("direction") == status
    sent = same and previous_state.get("sent", False)
    coordinator = reading["target"]["coordinator"]
    notice = None
    if same and not sent and coordinator:
        notice = {key: reading[key] for key in ("repo", "status", "running", "target")}
        notice["coordinator"] = coordinator
        sent = True
    return {"direction": status, "sent": sent, "census_at": observed}, notice


def read_staffing(repo, config, fill, health, caps=None, *, previous=None, now=None):
    """Read sources afresh and use the prior reading to track excursions."""
    now = now or datetime.now(UTC)
    repo = repo.lower()
    unreadable = {}
    bounds = read_source(unreadable, "config", target, config)
    fill_data = read_source(unreadable, "census", census, fill, caps, now, unreadable)
    health_data = read_source(unreadable, "workflow_health", delivery, health, repo, now)
    if health_data is not None:
        found = health_data["delivery"]
        if not isinstance(found, dict):
            unreadable["workflow_health_delivery"] = health_data["unavailable_reason"] or "no delivery data"
        elif found.get("complete") is False or found.get("status") == "unknown":
            reasons = found.get("incomplete_reasons") or ["delivery incomplete"]
            unreadable["workflow_health_delivery"] = ", ".join(map(str, reasons))
    live = None
    if fill_data is not None:
        if not fill_data["unassigned"] or repo in fill_data["exact_repo_counts"]:
            live = fill_data["by_repo"].get(repo, 0)
        if live is None:
            unreadable["repo_count"] = "census has agents without repository attribution"
    result = {
        "repo": repo,
        "generated_at": now.isoformat(),
        "target": bounds if bounds is not None else DEFAULT_TARGET.copy(),
        "running": live,
        "status": classify(live, bounds),
        "census": fill_data,
        "workflow_health": health_data,
        "unreadable": unreadable,
    }
    result["notice_state"], result["notice"] = notice_state(result, previous or {})
    pending = (previous or {}).get("pending_notices", []) if (previous or {}).get("repo") == repo else []
    result["pending_notices"] = list(pending)
    if result["notice"]:
        result["pending_notices"].append(result["notice"])
    return result


def measure(args, previous=None):
    return read_staffing(args.repo, args.config, args.fill, args.health, args.caps, previous=previous)


def previous_reading(path, repo):
    """Recover the excursion state and the outbox independently."""
    previous = {"repo": repo, "pending_notices": []}
    errors = []
    try:
        saved = json_file(path)
        if saved["repo"] != repo:
            raise ValueError("previous staffing reading belongs to a different repository")
        pending = saved.get("pending_notices", [])
        if not isinstance(pending, list):
            errors.append("invalid pending notices")
        else:
            for notice in pending:
                if (isinstance(notice, dict) and notice.get("repo") == repo
                        and isinstance(notice.get("target"), dict)
                        and {"min", "max"} <= notice["target"].keys()
                        and {"coordinator", "status", "running"} <= notice.keys()):
                    previous["pending_notices"].append(notice)
                else:
                    errors.append("invalid pending notice")
        state = saved["notice_state"]
        if state.get("census_at") is not None:
            aware_time(state["census_at"])
        previous["notice_state"] = state
    except FileNotFoundError:
        pass
    except INPUT_ERRORS as exc:
        errors.append(str(exc))
    return previous, errors


def persist(args):
    with args.output.with_name(args.output.name + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous, errors = previous_reading(args.output, args.repo.lower())
        result = measure(args, previous)
        if errors:
            result["unreadable"]["previous"] = ", ".join(errors)
        with tempfile.TemporaryDirectory(dir=args.output.parent) as directory:
            temporary = Path(directory) / "reading.json"
            temporary.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            temporary.replace(args.output)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="consumer OWNER/REPO")
    for option in ("config", "fill", "health"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--caps", type=Path)
    parser.add_argument("--output", type=Path, help="persist and reuse the previous reading")
    args = parser.parse_args()
    result = persist(args) if args.output else measure(args)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0
