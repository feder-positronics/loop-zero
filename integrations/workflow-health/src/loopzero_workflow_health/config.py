"""Validated consumer health settings."""

import math
import re
import tomllib
from dataclasses import dataclass

WORKFLOW = r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.ya?ml"
VARIABLE = r"[A-Za-z_][A-Za-z0-9_]*"


@dataclass(frozen=True)
class Scheduled:
    workflow: str
    branch: str
    max_age_hours: float
    failure_threshold: int


@dataclass(frozen=True)
class Delivery:
    candidate_workflow: str
    candidate_branch_prefix: str
    policy_workflows: tuple[str, ...]
    excluded_pr_authors: tuple[str, ...]
    window_hours: int = 24
    settlement_hours: int = 2
    request_budget: int = 1500
    policy_sample_limit: int = 50
    min_first_pass_rate: float = 0.85
    max_cost_per_merge_usd: float = 0.06
    lease_variable: str | None = None
    lease_environment: str | None = None


@dataclass(frozen=True)
class Config:
    scheduled: tuple[Scheduled, ...]
    delivery: Delivery


def table(value, path, required, optional=()):
    if not isinstance(value, dict):
        raise ValueError(f"{path} must be a table")
    if unknown := value.keys() - set(required) - set(optional):
        raise ValueError(f"{path} has unknown key {min(unknown)}")
    if missing := set(required) - value.keys():
        raise ValueError(f"{path} is missing {min(missing)}")
    return value


def string(value, path, pattern=r"[^\s\x00-\x1f\x7f]+"):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"{path} has an invalid value")
    return value


def number(value, path, low, high, *, integer=False):
    types = (int,) if integer else (int, float)
    if type(value) not in types or not low <= value <= high or not math.isfinite(value):
        kind = "integer" if integer else "number"
        raise ValueError(f"{path} must be a {kind} between {low} and {high}")
    return value


def entries(value, path, pattern):
    if not isinstance(value, list):
        raise ValueError(f"{path} must be an array of strings")
    result = tuple(string(item, path, pattern) for item in value)
    if len(set(result)) != len(result):
        raise ValueError(f"{path} contains duplicate entries")
    return result


def scheduled(value, index):
    path = f"scheduled[{index}]"
    row = table(value, path, ("workflow", "branch", "max_age_hours", "failure_threshold"))
    branch = string(row["branch"], f"{path}.branch", r"[A-Za-z0-9_./-]+")
    if ".." in branch or any(
        not part or part.startswith(".") or part.endswith((".", ".lock"))
        for part in branch.split("/")
    ):
        raise ValueError(f"{path}.branch must be a valid branch name")
    return Scheduled(
        string(row["workflow"], f"{path}.workflow", WORKFLOW),
        branch,
        number(row["max_age_hours"], f"{path}.max_age_hours", 0.000001, 87600),
        number(row["failure_threshold"], f"{path}.failure_threshold", 1, 100, integer=True),
    )


def delivery(value):
    required = ("candidate_workflow", "candidate_branch_prefix", "policy_workflows",
                "excluded_pr_authors")
    limits = {
        "window_hours": (1, 168, True), "settlement_hours": (0, 168, True),
        "request_budget": (1, 1500, True), "policy_sample_limit": (2, 1000, True),
        "min_first_pass_rate": (0, 1, False), "max_cost_per_merge_usd": (0, 1000000, False),
    }
    row = table(value, "delivery", required, (*limits, "lease_variable", "lease_environment"))
    candidate = string(row["candidate_workflow"], "delivery.candidate_workflow", WORKFLOW)
    policy = entries(row["policy_workflows"], "delivery.policy_workflows", WORKFLOW)
    if candidate in policy:
        raise ValueError("delivery.policy_workflows contains the candidate workflow")
    if "lease_environment" in row and "lease_variable" not in row:
        raise ValueError("delivery.lease_environment requires lease_variable")
    options = {
        key: number(row[key], f"delivery.{key}", low, high, integer=integer)
        for key, (low, high, integer) in limits.items() if key in row
    }
    for key, pattern in (("lease_variable", VARIABLE), ("lease_environment", r"[^\x00-\x1f]+")):
        if key in row:
            options[key] = string(row[key], f"delivery.{key}", pattern)
    return Delivery(
        candidate,
        string(row["candidate_branch_prefix"], "delivery.candidate_branch_prefix"),
        policy,
        entries(row["excluded_pr_authors"], "delivery.excluded_pr_authors", r"[\w\[\]-]+"),
        **options,
    )


def parse(raw: str) -> Config:
    data = table(tomllib.loads(raw), "health.toml", ("delivery",), ("scheduled",))
    rows = data.get("scheduled", [])
    if not isinstance(rows, list):
        raise ValueError("scheduled must be an array of tables")
    watches = tuple(scheduled(row, i) for i, row in enumerate(rows))
    if len({watch.workflow for watch in watches}) != len(watches):
        raise ValueError("scheduled contains a duplicate workflow")
    return Config(watches, delivery(data["delivery"]))
