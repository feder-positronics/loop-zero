# Code health

`loopzero-code-health` ranks cleanup candidates from a Git checkout and local
detectors. A run costs $0 and makes no network or model calls. It reads the
working copies of tracked text files and the history reachable from HEAD.

```sh
uv tool install ./integrations/code-health
loopzero-code-health --repo /path/to/checkout --markdown comment.md > current.json
loopzero-code-health --repo /path/to/checkout --previous current.json \
  --markdown comment.md > next.json
```

The command loads `code-health.toml` from the Git root. Use `--config PATH` for
a different file. Use `--audit PATH` with IntelFlo's
`.audit/<YYYY-MM-DD>/health-current.json`. A complete schema 1 audit contributes
its normalized findings for paths still in scope, one estimated line per
occurrence. Save the JSON for the next run and use comparable checkout scope
and detector settings when reading the trend.

## Configuration

All keys are optional. This example includes the default windows and shows
how to scope the checks.

```toml
cadence = "daily"
targets = ["**"]
skip = ["src/active-feature/**"]
normal_review = ["deploy/**", "scripts/production/**"]
module_paths = ["**/*.py", "**/*.tsx", "**/*.ts", "**/*.js", "**/*.jsx"]
churn_days = 30
churn_min_product = 1000
new_module_hours = 24
large_module_days = 30
large_module_lines = 300
stale_days = 180
stale_paths = ["scripts/**", "docs/**", "**/*.toml", "**/*flags*.py"]

[[test_pairs]]
source = "src"
test = "tests/{parent}/test_{name}"
max_ratio = 4

[tools.dead_code]
command = ["vulture", "src"]
exit_codes = [0, 3]
pattern = '(?m)^(?P<path>[^:\r\n]+):\d+: unused '
```

| Key | What it controls |
| --- | --- |
| `cadence` | Report label, default `daily`. The caller owns scheduling. |
| `targets`, `skip`, `normal_review` | Case-sensitive Git-root-relative globs. Use `dir/**` for a subtree. Skip takes precedence. |
| `module_paths` | Globs for module-addition signals. |
| `churn_days`, `churn_min_product` | Include paths whose current lines × commits touching that path meet the threshold. |
| `new_module_hours` | Include modules newly added inside this window, at any size. |
| `large_module_days`, `large_module_lines` | Keep modules at or above the size threshold in the ranking for this longer window. An addition is a new Git path, including a rename destination. |
| `stale_days`, `stale_paths` | Look only at selected paths, empty by default. Flag files with no recent commits and no filename-stem reference in any other tracked text file. This search is approximate. History signals are unavailable in shallow checkouts. |
| `test_pairs` | Associate paths below each `source` directory with a Git-root-relative `test` template. Substitutions `{path}`, `{parent}`, `{name}`, `{stem}` and `{ext}` refer to the source file relative to `source`. A test is a target when its line count exceeds `max_ratio` times its source line count. Both files need to be in scope. |
| `tools.<signal>` | Configure `duplicates`, `dead_code`, `unused_exports` and `unused_dependencies` as needed. Set `command`, `pattern`, optional `exit_codes` (default `[0]`) and optional `timeout_seconds` (default 60). |

Run trusted local commands already installed in the checkout environment.
The plugin executes argument arrays from the Git root, without a shell.
Use a repository-local adapter for tools whose native output needs conversion
or whose findings are on stderr. For example, an adapter for jscpd, Knip or
deptry can print `path<TAB>line-count` for the relevant findings. Set
`pattern = '(?m)^(?P<path>[^\t\r\n]+)\t(?P<lines>[0-9]+)$'` to
consume those records. The Python regex matches standard output and requires
a named `path` group. Its optional `lines` group supplies a positive estimate
per match, with a default of one. Estimates sum within a detector. Paths can
be checkout-relative or absolute paths inside it. Add a finding exit code
only when the tool documents it as a successful scan with findings. An
unconfigured tool, error, timeout or unusable audit is reported as unavailable.
A successful command with no matching output yields zero hits.

## Reading the list

- Estimate 10% of the current file, rounded down with a minimum of one line,
  for churn and module additions. Estimate the excess over the configured
  ratio for tests, and the full file for stale candidates.
- Use the largest estimate for a path, capped at its current line count.
  Rank by estimated deletable lines divided by risk class. Risk is 1 for
  external detector evidence alone, 2 when Git heuristics or audit evidence
  contribute, and 3 for paths marked `normal review`. Ties sort by path.
- Treat estimates as leads for review. In the trend, added, removed and carried
  refer to membership in the ranked list. Check signal availability when
  comparing runs because an unavailable detector can make a target disappear.
- Report repo growth as lines added, removed and net in configured targets
  between the previous report's `head` and the current `HEAD`.

## Daily clean pass

Use the `refine-code` skill on the top targets. Keep behavior unchanged and
tests green. Skip areas with an active p0 builder and send deploy and production
scripts through normal review. Run one builder pass and open at most one batched
PR per repo per day. If yesterday's clean-pass PR has yet to merge, extend it.

Keep one tracking issue per repo. Add the generated daily Markdown comment
with actual lines removed, regressions, seat time and the target-list trend.
Record results at the pass level.

Give each repo one guaranteed builder seat every day, including busy days.
Use clean passes as last-resort fill for idle seats when there is real cleanup
work. Any Local Research item preempts clean-pass work.

In the monthly retro, read the tracking issues and review the measured gains.
If a month of daily passes removes less than about 1,000 net lines and yields
no other measured gain, drop to every other day, then weekly if the result
persists. Revert changes that regress behavior.
