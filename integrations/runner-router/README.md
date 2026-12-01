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
`null` value. An unrecognized value has a `null` backend and no labels. The
`default` flag is true when the resolved backend is the configured default.

## Backend plugins

The package registers `local`, `blacksmith` and `github` in the
`loopzero_runner_router.backends` entry-point group. Each returns the labels
from the selected lane's configuration. To add a backend, install a package
that registers its backend name in the same group. The entry point is a
callable `labels(lane, backend)` returning a list of strings. It is loaded when
`status` displays that backend; a backend without a plugin shows its configured labels, and two plugins
for one backend name are an error. Install plugins from sources you trust.
