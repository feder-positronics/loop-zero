"""Collect the daily delivery dashboard figures from GitHub REST evidence."""

import json
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta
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

    def request(self, path, *, params=None):
        if self.used == self.limit:
            raise RequestLimit
        self.used += 1
        return self.github.request(path, params=params)


def count(response: dict) -> int:
    total = response["total_count"]
    if type(total) is not int or total < 0:
        raise GitHubError("GitHub collection returned invalid total_count")
    return total


def all_runs(request, start, end, truncated, reasons):
    path = "actions/runs"
    params = {"created": f"{timestamp(start)}..{timestamp(end)}", "per_page": 100}
    first = request(path, params={**params, "page": 1})
    total = count(first)
    if total >= 1000 and end - start >= timedelta(minutes=15):
        midpoint = start + timedelta(seconds=int((end - start).total_seconds()) // 2)
        return (
            all_runs(request, start, midpoint, truncated, reasons)
            + all_runs(request, midpoint + timedelta(seconds=1), end, truncated, reasons)
        )
    if total >= 1000:
        truncated.append(params["created"])
        reasons.add("truncated_metadata")
    rows = objects(first["workflow_runs"], path).copy()
    for page in range(2, math.ceil(min(total, 1000) / 100) + 1):
        more = request(path, params={**params, "page": page})
        rows.extend(objects(more["workflow_runs"], path))
    if len({row["id"] for row in rows}) != total:
        reasons.add("metadata_count_mismatch")
    return rows


def merged_latencies(request, start, end, excluded):
    merged = {}
    for batch in pages(request, "pulls", state="closed", sort="updated", direction="desc"):
        for pull in batch:
            if (pull.get("merged_at") and start <= instant(pull["merged_at"]) <= end
                    and (pull.get("user") or {}).get("login") not in excluded):
                merged[pull["number"]] = pull
        if batch and min(instant(pull["updated_at"]) for pull in batch) < start:
            break
    latencies = []
    for number, pull in merged.items():
        events = pages(request, f"issues/{int(number)}/timeline")
        ready = (
            instant(event["created_at"])
            for batch in events for event in batch if event.get("event") == "ready_for_review"
        )
        ready_at = min(ready, default=instant(pull["created_at"]))
        latencies.append((instant(pull["merged_at"]) - ready_at).total_seconds() / 3600)
    return sorted(latencies)


def percentile(values, fraction):
    if not values:
        return None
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


def workflow_groups(request, repo, runs, end, config, reasons):
    groups = defaultdict(list)
    names = {config.candidate_workflow, *config.policy_workflows}
    open_heads = {}
    obsolete = 0
    for run in runs:
        workflow = run["path"].rsplit("/", 1)[-1].split("@", 1)[0]
        if workflow not in names:
            continue
        if not run.get("conclusion"):
            run = request(f"actions/runs/{int(run['id'])}")
        if stale_pr_run(request, repo, run, end, open_heads):
            obsolete += 1
        else:
            if not run.get("conclusion"):
                reasons.add("unfinished_runs")
            groups[workflow].append(run)
    return groups, obsolete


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
    sampled = ordered
    if size > limit:
        sampled = [ordered[i * (size - 1) // (limit - 1)] for i in range(limit)]
    scale = size / len(sampled) if sampled else 1
    cost = minutes = job_count = candidates = successes = 0
    for run in sampled:
        if run.get("conclusion") in (None, "skipped") and not candidate:
            continue
        jobs = jobs_for_run(request, run, reasons) if run.get("conclusion") else ()
        if candidate and run["head_branch"].startswith(config.candidate_branch_prefix):
            candidates += 1
            successes += run.get("conclusion") == "success"
        for job in jobs:
            job_cost, job_minutes, self_hosted = job_usage(job, reasons)
            cost += job_cost
            minutes += job_minutes
            job_count += self_hosted
    return cost * scale, minutes * scale, job_count * scale, candidates, successes, (
        scale > 1 and job_count > 0
    )


def figures(request, repo, config, start, end, report, reasons):
    runs = all_runs(request, start, end, report["truncated_windows"], reasons)
    unique = {run["id"]: run for run in runs}
    latencies = merged_latencies(request, start, end, config.excluded_pr_authors)
    groups, obsolete = workflow_groups(request, repo, unique.values(), end, config, reasons)
    usage = [
        group_usage(
            request, rows, config, candidate=workflow == config.candidate_workflow, reasons=reasons,
        )
        for workflow, rows in groups.items()
    ]
    merges = len(latencies)
    cost = sum(row[0] for row in usage)
    candidates = sum(row[3] for row in usage)
    successes = sum(row[4] for row in usage)
    report.update(
        merged_prs=merges, candidate_runs=candidates, workflow_runs=len(unique),
        unstarted_stale_runs=obsolete,
        self_hosted_minutes=round(sum(row[1] for row in usage), 3),
        self_hosted_jobs=round(sum(row[2] for row in usage), 2),
        self_hosted_jobs_estimated=any(row[5] for row in usage),
        candidate_first_pass_rate=successes / candidates if candidates else None,
        cost_per_merge_usd=round(cost / merges, 5) if merges else None,
        workflow_runs_per_merge=round(len(unique) / merges, 3) if merges else None,
        merge_latency_p50_hours=percentile(latencies, 0.50),
        merge_latency_p90_hours=percentile(latencies, 0.90),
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
    reasons = set()
    report = {
        "coverage_start": timestamp(start), "coverage_end": timestamp(end),
        "truncated_windows": [], **dict.fromkeys(METRICS),
    }
    # The lease costs one request and must not be lost when the figures use up the budget.
    production_lease = lease(budget.request, config, now)
    try:
        figures(budget.request, repo, config, start, end, report, reasons)
    except RequestLimit:
        reasons.add("request_budget_exceeded")
    except GitHubError as exc:
        reasons.add(str(exc))
    except (ValueError, KeyError, TypeError, AttributeError):
        reasons.add("invalid_delivery_evidence")

    report["request_budget"] = budget.limit
    report["complete"] = not reasons
    report["incomplete_reasons"] = sorted(reasons)
    assessments = dict.fromkeys(METRICS, "unknown")
    if reasons or any(report[key] is None for key in METRICS):
        report["status"] = "unknown"
        report.update(dict.fromkeys(METRICS))
    else:
        assessments = dict.fromkeys(METRICS, "observed")
        for key, below in (
            ("candidate_first_pass_rate", report["candidate_first_pass_rate"] < config.min_first_pass_rate),
            ("cost_per_merge_usd", report["cost_per_merge_usd"] > config.max_cost_per_merge_usd),
        ):
            assessments[key] = "below target" if below else "within target"
        report["status"] = "below target" if "below target" in assessments.values() else "within target"
    report["metric_status"] = assessments
    report["production_lease"] = production_lease
    report["github_rest_requests"] = budget.used
    return report
