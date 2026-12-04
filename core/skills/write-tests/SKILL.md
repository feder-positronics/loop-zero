---
name: write-tests
description: Add, improve or prune behavior-focused tests during implementation or a test task. Use diagnose for observed failures.
---

# Write Tests

Follow [the contract](../../CONTRACT.md) and repo conventions. Name the behavior and regression risk.
Route observed failures to [diagnose](../diagnose/SKILL.md) and product repairs to
[implement](../implement/SKILL.md). Do not change product behavior just for coverage. Use existing seams.
When a deterministic control needs a missing seam, report it and route it to implement. Do not substitute
a sleep.

- Use the cheapest faithful public boundary. Use unit tests for deterministic logic, integration for
  real storage or adapters, and end-to-end tests for assembled journeys. Cover material success,
  denial, isolation, validation, transitions and failures. Assert observable behavior with an independently
  derived expected result (the oracle). Mock calls, snapshots, internal steps and copied logic alone are insufficient.
- Treat fixture work (startup, seeding, migrations, mounts) as test cost. Use cheap faithful producers or
  model the public data and behavior consumed. Share only expensive read-only setup, never a database
  session, transaction or savepoint across cases. Isolate or roll back mutations per case, including on
  failure, and keep each case's own timeout. When changing a shared test helper or fixture, run or update
  every test that uses it. Measure claimed runtime savings with comparable runs.
- Parametrize repeated cases and keep cheap distinct cases independently selectable and reported. Cover a
  cross-product where the code couples dimensions. Otherwise vary one dimension at a time, keep every
  case named and cite the code showing independence. Group assertions on one shared setup only if it
  saves measurable work and preserves every oracle, lane, case diagnostic and isolation after a failure.
- Delete duplicates, vacuous assertions or tests of retired behavior after comparing setup, inputs, oracles
  and execution lanes. Before deduplication, list distinct assertions. Keep each still-supported one in a
  surviving test, and map it and its execution lane to that test in the PR body. Preserve proofs of past regressions.

## Keep tests deterministic

When writing or changing a test, use the relevant controls in the [mechanics catalogue](flaky-mechanics.md)
and keep fixtures isolated. When auditing existing tests, trace fixtures, helpers, reachable product code
and runner settings. Name what can flip the assertion before flagging it.

When a review asks for an explanation of a non-obvious control, record it once at its owning test,
fixture, helper or suite. Use the catalogue heading codes and describe the implemented control with
`# flaky-risk-reviewed: <MECHANIC>[,<MECHANIC>] - <deterministic control>` above the declaration or outermost
decorator. Use `//` in TypeScript. In review, cite the marker in place of repeating the explanation, trace
its control to every clock, dependency or transition that determines the result and say whether it works.
Re-check when that dependency, test or control changes. Test reruns, skips and longer timeouts are not controls.

## Verify

For a bug fix, observe the intended assertion fail on pre-fix code and pass on the fix. If pre-fix proof
is unavailable, explain the oracle and its limits. Infrastructure failure cannot prove regression detection.
Coverage-only tests may pass existing code. Run focused and affected neighboring tests, including relevant
success, failure, timing and cancellation paths. Record commands, results and limits in task Notes.
