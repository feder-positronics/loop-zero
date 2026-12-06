# Runner router

Install the standalone package with Python 3.14 or newer. The CLI uses the
active GitHub CLI credentials for github.com. That account needs access to
repository Actions variables and permission to comment if auditing is enabled.

```sh
pip install ./integrations/runner-router
```

In the consumer repository, put `runners.toml` next to `workflow.toml`.

```toml
[lanes.final-qa]
variable = "FINAL_QA_RUNNER"
default = "local"

[lanes.final-qa.backends]
local = { value = "", labels = ["self-hosted", "final-qa"] }
blacksmith = { value = "blacksmith", labels = ["blacksmith-8vcpu-ubuntu-2404"] }

[audit]
issue = 15838
```

Each lane has a default backend with an empty value. Switching to it deletes
the repository variable. Other backends have distinct non-empty values.
Labels are for display. Omit `[audit]` to skip issue comments.

For this final-QA lane, the workflow uses local labels when the variable is
unset or empty and Blacksmith labels for any non-empty value. Use the same
expression on every job governed by the lane.

```yaml
runs-on: ${{ fromJSON(vars.FINAL_QA_RUNNER && '["blacksmith-8vcpu-ubuntu-2404"]' || '["self-hosted","final-qa"]') }}
```

A switch affects new jobs. Jobs already queued keep their runner assignment.

```sh
lz-runners status
lz-runners set final-qa blacksmith --reason "Local runners are under maintenance" --dry-run
lz-runners set final-qa blacksmith --reason "Local runners are under maintenance"
lz-runners set final-qa local --reason "Local runners are back"
```

Both commands accept `--config PATH` and `--repo OWNER/NAME`. By default they
read `runners.toml` from the current directory and use the GitHub repository
identified by its `origin` remote. A real switch verifies the resulting value
before attempting an audit comment. A comment failure prints a warning after
the switch succeeds.

Use `status --json` for a list of lane records. A missing variable has a
`null` value and timestamp. Status shows the current variable's GitHub
`updated_at` timestamp, including when its value is unrecognized. An
unrecognized value has a `null` backend and no labels. The `default` flag is
true when the resolved backend is the configured default.

To show paid spend, replace the `blacksmith` line in the example with:

```toml
blacksmith = { value = "blacksmith", labels = ["blacksmith-8vcpu-ubuntu-2404"], spend = { path = "~/.cache/intelflo-scratch/blacksmith-spend.jsonl", daily_cap_usd = 3 } }
```

Set `daily_cap_usd` to the meter's configured daily cap. Relative paths are
relative to `runners.toml`. Use a trusted configuration and a readable local
meter file. The router displays the latest record for the current UTC day
using the meter's `day`, `cost_usd` and `estimated` fields. Missing, stale or
unavailable readings display as unavailable. Configured spend is shown even
when the lane uses another backend. JSON status includes a `spend` object keyed
by backend when at least one source is configured.

## Backend plugins

The package registers `local`, `blacksmith` and `github` in the
`loopzero_runner_router.backends` entry-point group. These names are reserved
and always use the selected lane's configured labels. To add a backend, install a package
that registers its backend name in the same group. The entry point is a
callable `labels(lane, backend)` returning a list of strings. It is loaded when
`status` displays that backend. A backend without a plugin shows its configured
labels, and two plugins for one custom backend name are an error. Install
plugins from sources you trust.

## Host capacity

Add a host table and a capacity table under each lane that can run on a
managed host. These tables can share a file with the routing settings above.
This example budgets 32 of danio-3's 36 cores (about 89%) and keeps 32 GiB of
available memory. Each job's memory estimate includes its tmpfs usage.

```toml
[hosts.danio-3]
cores = 32
memory_floor_mib = 32768

[lanes.merge-queue.capacity]
cores = 2
reserve_jobs = 1
priority = 30

[lanes.merge-queue-unit.capacity]
cores = 8
memory_mib = 10240
reserve_cores = 8
priority = 20

[lanes.final-qa.capacity]
cores = 3.7
memory_mib = 8909
reserve_jobs = 3
priority = 10

[lanes.secret-free.capacity]
cores = 2
memory_mib = 8192

[lanes.light.capacity]
cores = 0.5
memory_mib = 205

[lanes.loopzero-check.capacity]
cores = 1
memory_mib = 3072
```

The two merge-queue lanes protect about 10 cores across two jobs. The unit
job uses the measured eight-core estimate. The short merge-queue job uses
a provisional two-core charge. The secret-free PR job uses a two-core
planning charge within the sampled range of 1–3.6 cores.

Host and lane core budgets accept fractional cores. A lane requires a
positive core cost. Lane memory, reserve and priority fields default to
zero. Reserves apply on each configured host. A job reserve protects that
many jobs' worth of CPU at the lane's configured cost. When both reserve
fields are set, the larger unused core allowance applies. The deployed
`listener_reserve_jobs` setting also contributes a job-count reserve. A lane
can admit a listener for each complete unused reserve place even when
ordinary CPU or idle memory promises exhaust the budget. The measured
available memory must still cover the listener cost above the host floor.
Busy jobs and idle listeners consume reserve places. The job hook still
governs job startup. The reader rejects
a host budget that cannot cover the combined reserves on an idle host.

Use `config.read_capacity_config(path)` to load a policy for
`capacity.fit(config, host, lane, usage)`. Supply busy core charges and job
counts by lane, any unattributed busy cores, already-online idle listener
counts by lane, and sampled available memory in MiB. Busy jobs are already
reflected in that memory sample. Each idle listener spends one job's CPU and memory charge and can
use its lane's reserve. Ordinary admission leaves the other lanes'
unused CPU reserves and the host's memory floor free. The fit result supplies
a boolean and a reason. Use `capacity.admission_steps` to inspect the effective
free and requested amounts compared at each step.

`capacity.listener_limits(config, host, usage, desired)` returns joint
idle listener totals by lane, including existing idle listeners. Pass
desired totals for lanes eligible for new listeners. Higher priority lanes
get first choice of capacity, with lane name breaking ties. The helper
leaves existing listeners accounted for even if they exceed a desired
total or the latest capacity snapshot. A manager can use the difference
between returned and existing counts to decide how many listeners to start.

### JIT listener admission

`listener.decide(path, host, lane, read_usage)` loads the capacity policy and
checks one new listener. The usage callback receives the parsed policy and
returns `HostUsage`. A verdict of `config-unavailable` or `usage-unavailable`
allows registration and tells the caller to log degraded admission.

The Linux JIT adapter in `listener.leases` serializes snapshots and commitments
among managers sharing one private lease directory. Keep the returned lease
open from admission through worker cleanup. A busy slot bearing the same
broker identity replaces that listener's idle commitment. Busy managed jobs
charge the greater of their held core charge and their configured lane cost.
Unclassified work charges its observed cores against the host budget. If the
policy declares the adapter's configured background lane, those cores and jobs
also count toward that lane's reserve.
