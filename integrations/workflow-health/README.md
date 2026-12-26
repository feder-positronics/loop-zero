# Workflow health

Collect scheduled workflow and delivery health readings for a GitHub repository.

## Install and run

Requires Python 3.14+, a Unix host, and `gh` authenticated to github.com.

```sh
uv tool install ./integrations/workflow-health
loopzero-workflow-health run --repo OWNER/NAME --readings /path/to/health.json
```

The CLI reads `health.toml` from the default branch through GitHub REST.
Use `--config PATH` for a local file and `--dry-run` to collect readings
without GitHub writes. Credentials need contents read for remote config,
Actions read, pull requests read, and issues read for PR issue events. Publishing
also needs issues write and a repository owner, member, collaborator, or bot
identity. Lease observation needs read access to repository
Actions variables or the configured environment's variables.

## health.toml

Put the file next to the repository's `workflow.toml`. This example watches
one of IntelFlo's scheduled workflows and uses its delivery workflow families.

```toml
[[scheduled]]
workflow = "release-parity-check.yml"
branch = "main"
max_age_hours = 192
failure_threshold = 1

[delivery]
candidate_workflow = "ci.yml"
candidate_branch_prefix = "mergify/merge-queue/"
policy_workflows = ["eligibility.yml", "pr-lint.yml", "review-event.yml"]
excluded_pr_authors = ["mergify[bot]"]
window_hours = 24
settlement_hours = 2
request_budget = 1500
policy_sample_limit = 50
min_first_pass_rate = 0.85
max_cost_per_merge_usd = 0.06
lease_variable = "RAILWAY_PRODUCTION_LEASE"
# lease_environment = "delivery-monitor"  # Set when the variable lives in this environment
```

Add one `[[scheduled]]` block per workflow filename. A watch counts consecutive
non-success conclusions among completed schedule-triggered runs on its branch.
IntelFlo's canary uses a threshold of one. A run older than the age limit or
an empty run list is stale. Stale takes precedence over failing.

The first four delivery keys are required. The numeric settings show their
defaults. The lease settings are optional. A configured variable contains a
JSON object with a timezone-aware `expires_at` string. Its scope defaults to the
repository. Only the derived lease state and observation time enter the readings.

## Readings and issues

The UTF-8 JSON file is replaced atomically. It contains `repo`,
`generated_at` (UTC), `scheduled` and `delivery`. Each scheduled record has
the workflow and branch, age and failure limits, latest run ID, timestamp and
URL, conclusion, age in hours, consecutive failures up to the configured
threshold, and `status` (`ok`, `stale`, or `failing`). Missing run evidence
from an empty successful list appears as null.

Delivery records include the coverage window, completeness, request count and
budget, any truncated windows and incomplete reasons, merge and candidate
counts, repository-wide run counts, obsolete no-job run count, and self-hosted
job counts and minutes. The five assessed figures are candidate success
fraction, gross CI and policy runner cost per merge in USD, workflow runs per
merge, and p50 and p90 hours from first ready-for-review to merge. Missing
ready-for-review events fall back to PR creation. Workflow runs count each run
record once, using repository-wide counts. Run details are collected for the
configured candidate and policy workflows. Candidate success uses the latest
conclusion, and pricing includes
jobs from all attempts. Pricing uses IntelFlo's GitHub Linux and Blacksmith
label-based gross rates. Policy cost and self-hosted usage extrapolate evenly
spaced samples. The production lease reflects GitHub variable evidence.

Incomplete or undefined assessed figures appear as null with an `unknown`
assessment. The `metric_incomplete_reasons` object records missing evidence for
each affected figure. Runs still unfinished when collected are excluded from
candidate success and runner usage if they started within the settlement period
before the coverage end. Older unfinished runs make cost unknown and also make
candidate success unknown if they match the candidate branch prefix. These
runs still count toward repository-wide runs per merge. The status-page
consumer can retain readings for historical comparisons. Delivery observations
never create issues.

Each actionable workflow gets one open problem issue, keyed by a hidden marker
derived from the workflow filename. The marker is recognized on issues opened
by a repository owner, member, collaborator, or bot account. Future runs refresh
that issue's body when the evidence changes, including recovery. People close issues. A later actionable
reading can open a fresh issue once the previous one is closed. Run one
publisher per repository across hosts. Invocations under the same local account
serialize publication per repository.

`--dry-run` still writes the JSON file. Invalid config and scheduled API errors
exit nonzero before writing readings or issues. Publication errors exit nonzero
after the readings have been written.
