# Flaky test mechanics

Trace the first failure to the dependency that can change the result on the same product revision. When
several cases fail in one CI job, check for a shared first error before counting flakes per case ID,
including its parameters. In a 60-day audit, 28 of 34 CI-observed case IDs were absent from the initial
medium/high-risk list. Use failure evidence to confirm suspected causes. Vary only that dependency, such
as case order, worker count, timezone, clock or CPU quota, and check whether the assertion flips. A clean
run leaves the cause unconfirmed.

Past-tense examples failed in CI. Present-tense examples show exposure found by inspection. Do not move
or loosen an assertion on a required product transition. A form showed rejection one render before it
unlocked its controls. Waiting for the controls later would hide that race.

## SLEEP

An assertion runs before the awaited effect, or a test treats a contender as blocked before it starts.
An index test sleeps 10 ms to overlap calls. Look for fixed delays, `sleep(0)` and repeated scheduler
yields. Await an entry signal or observe the waiter. Release it explicitly and join both participants.

## TIME

An hourly limit test returned an acceptance after crossing the hour. Trace each app, runner and service clock
that sets or samples the boundary: wall clocks, monotonic deadlines and bucket calculations. An already-expired
value stays expired as time advances. Flag reads that can cross a boundary. Seed and evaluate from one fixed
instant. Control the clock that owns expiry or rollover and step it across.

A cooldown test read Redis `PTTL` right after `SET PX 1000` and got 999 about once in 450 reads. Faking the app
clock does not control a real service's clock: TTLs, database `now()` and token expiry run on that service's
time and round to its unit. Assert exact configured durations at the write, such as the `PX 1000` sent. For a
live value, assert a two-sided bound such as `0 <= PTTL <= 1000`, which still fails on a missing key or expiry,
never equality with a value the service derives from its own clock.

## LOAD

A single integration item ran 64 database replays and hit the CI watchdog. Check case and suite limits,
cold app or schema builds, nested workers and grouped scenarios. Share only read-only setup and keep separate
runner items and watchdog budgets for scenarios with independent work or mutable sessions.
Drive fixed work or readiness at the existing limit. For a native timeout contract, establish the blocked
operation and assert the engine's outcome and cleanup. Measure throughput or latency in a controlled lane.

## BROWSER_WAIT

Browser and component assertions can see stale DOM, late responses or moving layout. A panel test uses
`networkidle` as readiness for a specific read. Look for generic waits, broad locators, fixed microtask drains
and negative assertions before operations settle. Register the matching response or event wait before acting
and await committed UI. Control transient states with an owned barrier. Await fonts and stable layout for
geometry or captures, with motion controlled.

## FAKE_TIMERS

Virtual timers and pending promises or I/O can finish out of order. A recovery test sets browser time from
the runner clock while a real request is pending. Look for auto-advance, synchronous timer advances around
promises and mixed clocks. Use a fixed start time, release external work explicitly, advance timers and
promises in the needed order and restore real timers on exit.

## MOCK_LEAK

A dialog test inherited a previous mock implementation. Look for module-scoped spies, one-shot returns
and call-history clears that leave implementations active. Install per-case defaults, reset queues and
restore spies in guaranteed teardown.

## ASYNC_LEAK

Fixture-owned background runs survived into cleanup and delayed deletion. Trace tasks, timers and subscriptions
through teardown and failed assertions. Leaks on failure can obscure the first error. Give work an owner,
cancel or release it and await completion before restoring mocks or deleting data.

## SHARED_STATE

Parallel cases can overwrite the same record. A browser test changes rules for a seeded user. A search suite
shared one session and savepoints across 40 cases, and a PDF case failed intermittently. Trace fixture scope,
actor IDs, sessions, global caches and cleanup. Use per-case data or namespaces and worker-private databases
where needed. Give each case its own session and transaction and roll it back. Own cleanup when other
connections can commit.

## TEST_ORDER

A hook test can inherit a status stub and change outcome after a neighbor. Compare isolated and reordered
runs to find the writer. Use per-case setup and restoration as in SHARED_STATE or MOCK_LEAK.

## ORDER

Rows, set members or directory entries arrive in a different order between runs. A test compares SQL
rows by position without `ORDER BY`. Look for indexing, first-item assertions and unordered snapshots.
Compare keyed results or multisets. When ordering is contractual, assert the explicit sort and tie-breaker.

## NETWORK

Availability or credentials can change what runs. Storage tests attempt remote calls when credentials are
present. Look for sockets, DNS, remote URLs, credential-based branches and implicit image pulls in clients
and fixtures. Use fixed responses or an owned local protocol peer and synthetic credentials in required
tests. Run live evaluations separately and report their limits.

## TZ_LOCALE

The same instant can format or bucket differently across runners. A component test expects an exact date
rendered in the runner's timezone. Look for naive dates, default `Intl` settings, locale-sensitive
sorts and date boundaries. Pin inputs, zone and locale. Parametrize daylight-saving and locale behavior if required.

## RANDOM

Generated data can cross a threshold or match an ID expected to differ. A similarity test draws an unseeded
vector. Trace random draws, UUIDs and generated inputs into assertions. Use explicit values for fixed cases.
Record seeds and failing inputs for replay of generated cases.

## COLLISION

Two workers can claim a port or overwrite a path. A harness releases a port probe before its child binds.
Look for probe-and-close, fixed filenames and shared temp roots. Let the service bind an available port and
publish its address or pass it a held socket. Use per-case paths and keep them until children exit.

## PROCESS

Follow launch helpers, fixtures and generated scripts even when the test body has no timing calls. Inspect
the first startup error, exit status and output when a child returns an empty result or hits a watchdog.

- **Sandbox and service capability.** An installed sandbox tool failed a required file bind. Look for
  tool-presence guards and children needing mounts, namespaces, seccomp, cgroups or private services. Probe
  the minimal required operation independently under the same runner identity and topology. For a private
  database, run a real query on the worker's own instance. Report probe failure as `not runnable here` with
  the first safe diagnostic, as a skip with that reason listed in the lane report. Never count it as a
  pass or product failure. Surface behavioral failures after a successful probe.
- **Child handshake and exit.** A parent read an empty PID file and another test raced a disappearing PID.
  Look for sleeps, PID polling and check-then-read of process status. Publish readiness on an owned pipe or
  in an atomic record before releasing the parent. Observe exit, handle disappearance when absence is
  expected and reap the child. Feed bounded streams exact bytes or turns after readiness and assert the outcome.
- **Fresh interpreters and nested runners.** A fresh import hit its subprocess watchdog. Look for cold
  imports, nested suites and worker counts. Keep a narrow fresh-process proof and test nested-runner
  selection on a small fixed suite.
- **Git and checkout state.** A child Git command failed to create a temporary object. The cause stayed
  unresolved. Look for routing variables, checkout scanners and dependencies on untracked files or the current
  branch. Clear inherited Git routing variables such as `GIT_DIR` and `GIT_INDEX_FILE` before launch. Own the repo
  and scratch lifetime, pass explicit refs and test scanners on a fixture tree. Keep a narrow real checkout proof if needed.
