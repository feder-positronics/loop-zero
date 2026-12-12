"""Collect the daily delivery dashboard figures from GitHub REST evidence."""

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta
from operator import gt, lt
from threading import Lock
from time import sleep
from urllib.parse import quote

from .config import Delivery
from .github import GitHubError, instant, objects, pages, timestamp

METRICS = (
    "candidate_first_pass_rate", "cost_per_merge_usd", "workflow_runs_per_merge",
    "merge_latency_p50_hours", "merge_latency_p90_hours",
)
BLACKSMITH = re.compile(r"blacksmith-(\d+)vcpu-ubuntu-\d+(-arm)?")


class RequestLimit(Exception):
    pass


class Budget:
    def __init__(self, github, limit: int):
        self.github = github
        self.limit = limit
        self.used = 0
        self.lock = Lock()

    def request(self, path, *, params=None):
        try:
            return self.attempt(path, params)
        except GitHubError as exc:
            if exc.retry_after is None:
                raise
            sleep(exc.retry_after)
        return self.attempt(path, params)

    def attempt(self, path, params):
        with self.lock:
            if self.used == self.limit:
                raise RequestLimit
            self.used += 1
        return self.github.request(path, params=params)


def count(response: dict) -> int:
    total = response["total_count"]
    if type(total) is not int or total < 0:
        raise GitHubError("GitHub collection returned invalid total_count")
    return total


def run_windows(request, path, start, end, truncated, reasons, *, per_page):
    params = {"created": f"{timestamp(start)}..{timestamp(end)}", "per_page": per_page}
    first = request(path, params={**params, "page": 1})
    total = count(first)
    if total >= 1000 and end - start >= timedelta(minutes=15):
        midpoint = start + timedelta(seconds=int((end - start).total_seconds()) // 2)
        for lower, upper in ((start, midpoint), (midpoint + timedelta(seconds=1), end)):
            yield from run_windows(request, path, lower, upper, truncated, reasons, per_page=per_page)
        return
    if total >= 1000:
        truncated.append(params["created"])
        reasons.add("truncated_metadata")
    yield params, first, total


def workflow_runs(request, path, start, end, truncated, reasons):
    unique = {}
    for params, first, total in run_windows(request, path, start, end, truncated, reasons, per_page=100):
        rows = objects(first["workflow_runs"], path).copy()
        for page in range(2, math.ceil(min(total, 1000) / 100) + 1):
            more = request(path, params={**params, "page": page})
            rows.extend(objects(more["workflow_runs"], path))
        batch = {row["id"]: row for row in rows}
        if len(batch) != total or unique.keys() & batch.keys():
            reasons.add("metadata_count_mismatch")
        unique.update(batch)
    return unique.values()


def merged_pulls(request, start, end, excluded):
    merged = {}
    for batch in pages(request, "pulls", state="closed", sort="updated", direction="desc"):
        for pull in batch:
            if (pull.get("merged_at") and start <= instant(pull["merged_at"]) <= end
                    and (pull.get("user") or {}).get("login") not in excluded):
                merged[pull["number"]] = pull
        if batch and min(instant(pull["updated_at"]) for pull in batch) < start:
            break
    return merged


def parallel(function, items):
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(function, item) for item in items]
    if any(isinstance(future.exception(), RequestLimit) for future in futures):
        raise RequestLimit
    return (future.result() for future in futures)


def merged_latencies(request, merged):
    def latency(item):
        number, pull = item
        events = pages(request, f"issues/{int(number)}/timeline")
        ready = (
            instant(event["created_at"])
            for batch in events for event in batch if event.get("event") == "ready_for_review"
        )
        ready_at = min(ready, default=instant(pull["created_at"]))
        return (instant(pull["merged_at"]) - ready_at).total_seconds() / 3600

    return sorted(parallel(latency, merged.items()))


def percentile(values, fraction):
    position = (len(values) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return round(values[lower] + (values[upper] - values[lower]) * (position - lower), 3)


def stale_pr_run(request, repo, run, end, open_heads):
    if not (
        run.get("status") == "queued" and run.get("created_at") == run.get("updated_at")
        and instant(run["created_at"]) <= end and run.get("run_attempt") == 1
        and run.get("event") in {"pull_request", "pull_request_target"}
        and (run.get("head_repository") or {}).get("full_name", "").lower() == repo.lower()
        and (branch := run.get("head_branch")) and re.fullmatch(r"[a-f0-9]{40}", run["head_sha"])
    ):
        return False
    if branch not in open_heads:
        owner = repo.split("/")[0]
        batches = pages(request, "pulls", state="open", head=f"{owner}:{branch}")
        open_heads[branch] = {pr["head"]["sha"] for batch in batches for pr in batch}
    if run["head_sha"] in open_heads[branch]:
        return False
    response = request(f"actions/runs/{int(run['id'])}/jobs", params={"filter": "all", "per_page": 1})
    return count(response) == 0 and response["jobs"] == []


def settled_runs(request, repo, runs, end, config, candidate, reasons):
    retained = []
    open_heads = {}
    obsolete = 0
    for run in runs:
        branch = run.get("head_branch")
        outside = candidate and branch and not branch.startswith(config.candidate_branch_prefix)
        with evidence(reasons, "cost_per_merge_usd") if outside else nullcontext():
            if not run.get("conclusion"):
                run = request(f"actions/runs/{int(run['id'])}")
            if stale_pr_run(request, repo, run, end, open_heads):
                obsolete += 1
            elif run.get("conclusion"):
                retained.append(run)
            elif instant(run["created_at"]) < end - timedelta(hours=config.settlement_hours):
                reasons["cost_per_merge_usd"].add("unfinished_runs")
                if candidate and run["head_branch"].startswith(config.candidate_branch_prefix):
                    reasons["candidate_first_pass_rate"].add("unfinished_runs")
    return retained, obsolete


def jobs_for_run(request, run, reasons):
    path = f"actions/runs/{int(run['id'])}/jobs"
    jobs = {}
    expected = None
    for page in range(1, 1501):
        response = request(path, params={"filter": "all", "per_page": 100, "page": page})
        total = count(response)
        if expected is not None and total != expected:
            reasons.add("job_count_mismatch")
        expected = total
        batch = objects(response["jobs"], path)
        jobs.update((job["id"], job) for job in batch)
        if len(batch) < 100 or page * 100 >= total:
            break
    if len(jobs) != expected:
        reasons.add("job_count_mismatch")
    return jobs.values()


def hosted_cost(labels, minutes, reasons):
    billed = math.ceil(minutes)
    if "ubuntu-slim" in labels:
        return billed * 0.002
    if "ubuntu-24.04" in labels:
        return billed * 0.006
    for label in labels:
        if match := BLACKSMITH.fullmatch(label):
            weight = 0.625 if match[2] else 1
            return round(billed * int(match[1]) / 2 * weight * 0.004, 5)
    reasons.add("unpriced_runners")
    return 0.0


def job_usage(job, reasons):
    if job.get("conclusion") == "skipped":
        return 0.0, 0.0, 0
    if not job.get("started_at") or not job.get("completed_at") or not job.get("conclusion"):
        reasons.add("incomplete_jobs")
        return 0.0, 0.0, 0
    allocated = job.get("runner_id") or job.get("runner_name") or any(
        step.get("started_at") and step.get("conclusion") != "skipped"
        for step in job.get("steps") or []
    )
    if not allocated:
        return 0.0, 0.0, 0
    minutes = (instant(job["completed_at"]) - instant(job["started_at"])).total_seconds() / 60
    if minutes < 0:
        reasons.add("invalid_job_timing")
        return 0.0, 0.0, 0
    labels = job["labels"]
    if "self-hosted" in labels:
        return 0.0, minutes, 1
    return hosted_cost(labels, minutes, reasons), 0.0, 0


def group_usage(request, runs, config, *, candidate, reasons):
    ordered = sorted(runs, key=lambda run: (instant(run["created_at"]), run["id"]))
    size = len(ordered)
    limit = size if candidate else config.policy_sample_limit
    sampled = ordered if size <= limit else [
        ordered[i * (size - 1) // (limit - 1)] for i in range(limit)
    ]
    scale = size / len(sampled) if sampled else 1
    cost = minutes = job_count = 0

    def fetch(run):
        issues = set()
        return jobs_for_run(request, run, issues), issues

    eligible = (run for run in sampled if candidate or run.get("conclusion") != "skipped")
    for jobs, issues in parallel(fetch, eligible):
        reasons.update(issues)
        for job in jobs:
            job_cost, job_minutes, self_hosted = job_usage(job, reasons)
            cost += job_cost
            minutes += job_minutes
            job_count += self_hosted
    return cost * scale, minutes * scale, job_count * scale, scale > 1 and job_count > 0


@contextmanager
def evidence(reasons, *metrics):
    issues = set()
    try:
        yield issues
    except RequestLimit:
        issues.add("request_budget_exceeded")
    except GitHubError as exc:
        issues.add(str(exc))
    except (ValueError, KeyError, TypeError, AttributeError):
        issues.add("invalid_delivery_evidence")
    for metric in metrics:
        reasons[metric].update(issues)


def figures(request, repo, config, start, end, report, reasons):
    candidate, cost, ratio, p50, p90 = METRICS
    truncated = report["truncated_windows"]
    merges = None
    with evidence(reasons, cost, ratio, p50, p90):
        merged = merged_pulls(request, start, end, config.excluded_pr_authors)
        merges = report["merged_prs"] = len(merged)
    with evidence(reasons, ratio) as issues:
        total = sum(total for _, _, total in run_windows(
            request, "actions/runs", start, end, truncated, issues, per_page=1,
        ))
        report["workflow_runs"] = total
        report[ratio] = round(total / merges, 3) if merges else None

    groups = []
    obsolete = 0
    for workflow in (config.candidate_workflow, *config.policy_workflows):
        is_candidate = workflow == config.candidate_workflow
        affected = (cost, candidate) if is_candidate else (cost,)
        with evidence(reasons, *affected) as issues:
            path = f"actions/workflows/{workflow}/runs"
            runs = workflow_runs(request, path, start, end, truncated, issues)
            rows, stale = settled_runs(request, repo, runs, end, config, is_candidate, reasons)
            obsolete += stale
            groups.append((rows, is_candidate))
            if is_candidate:
                candidates = [row for row in rows if row["head_branch"].startswith(
                    config.candidate_branch_prefix
                )]
                report["candidate_runs"] = len(candidates)
                if candidates:
                    report[candidate] = sum(row["conclusion"] == "success" for row in candidates) / len(candidates)
    report["unstarted_stale_runs"] = obsolete

    if merges:
        with evidence(reasons, p50, p90):
            latencies = merged_latencies(request, merged)
            report[p50] = percentile(latencies, 0.50)
            report[p90] = percentile(latencies, 0.90)
    with evidence(reasons, cost) as issues:
        usage = [
            group_usage(request, rows, config, candidate=is_candidate, reasons=issues)
            for rows, is_candidate in groups
        ]
        report.update(
            cost_per_merge_usd=round(sum(row[0] for row in usage) / merges, 5) if merges else None,
            self_hosted_minutes=round(sum(row[1] for row in usage), 3),
            self_hosted_jobs=round(sum(row[2] for row in usage), 2),
            self_hosted_jobs_estimated=any(row[3] for row in usage),
        )


def lease(request, config: Delivery, now: datetime):
    status = "unknown"
    state = "unknown"
    if config.lease_variable:
        path = "actions/variables"
        if config.lease_environment:
            path = f"environments/{quote(config.lease_environment, safe='')}/variables"
        # GitHub caps variables pages at 30 rows; a larger page size would end paging early.
        try:
            variable = next(
                (row for batch in pages(request, path, key="variables", per_page=30) for row in batch
                 if row["name"] == config.lease_variable.upper()), None,
            )
            state = "free"
            if variable is not None:
                expiry = instant(json.loads(variable["value"])["expires_at"])
                state = "expired" if expiry <= now else "active"
            status = "alert" if state == "expired" else "ok"
        except (GitHubError, RequestLimit, ValueError, TypeError, KeyError):
            state = "unknown"
    return {"lease": state, "status": status, "observed_at": timestamp(now)}


def collect(github, repo: str, config: Delivery, now: datetime) -> dict:
    end = now.replace(microsecond=0) - timedelta(hours=config.settlement_hours)
    start = end - timedelta(hours=config.window_hours) + timedelta(seconds=1)
    budget = Budget(github, config.request_budget)
    reasons = {key: set() for key in METRICS}
    report = {
        "coverage_start": timestamp(start), "coverage_end": timestamp(end),
        "truncated_windows": [], **dict.fromkeys(METRICS),
    }
    production_lease = lease(budget.request, config, now)
    figures(budget.request, repo, config, start, end, report, reasons)

    report["request_budget"] = budget.limit
    report["complete"] = not any(reasons.values())
    report["incomplete_reasons"] = sorted(set().union(*reasons.values()))
    report["metric_incomplete_reasons"] = {key: sorted(issues) for key, issues in reasons.items()}
    for key, issues in reasons.items():
        if issues:
            report[key] = None
    assessments = {key: "observed" if report[key] is not None else "unknown" for key in METRICS}
    for key, target, compare in (
        ("candidate_first_pass_rate", config.min_first_pass_rate, lt),
        ("cost_per_merge_usd", config.max_cost_per_merge_usd, gt),
    ):
        if report[key] is not None:
            assessments[key] = "below target" if compare(report[key], target) else "within target"
    status = assessments.values()
    report["status"] = (
        "unknown" if "unknown" in status else "below target" if "below target" in status else "within target"
    )
    report["metric_status"] = assessments
    report["production_lease"] = production_lease
    report["github_rest_requests"] = budget.used
    return report
