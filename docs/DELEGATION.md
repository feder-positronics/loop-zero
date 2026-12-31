# Model selection and delegation

Delegate independent, bounded work whose result can be checked. Prefer the
least expensive reliable model; a worker keeps small or tightly coupled work
inline when briefing and integration cost more (owners commission build work,
see [Liveness](#team-practices)). No delegation quota, line threshold
or exception record is required.

## Coordinator rollover

Applies to every owner role: each runs in one permanent T3 thread that resets
its session in place.
- **Reset procedure:** at a delivery milestone or context-hook nudge, overwrite
  the role's one fixed handoff file (never a new file per reset) and send the
  same thread `freshContext: true` with only `"Read <handoff path>"` (another
  owner may send the reset if that thread cannot act). Keep the handoff current
  after consequential decisions for unexpected recovery.
- **State and jobs:** resetting keeps schedules, PR watches, delegate
  completions and thread address — rebind/retarget/settle nothing and send no
  routing notices (state broadcasts still reach every owner). Before resetting,
  start heavy or long-running jobs per [Long-running jobs](#long-running-jobs)
  and name the unit, log and exit file in the handoff.

### Handoff and output caps

Cap the whole handoff at 2,000 characters, holding active links and up to
three numbered first acts: only references needed for the next action, pending results or questions,
binding decision links and the reply target. Link rules and rulings; omit
history and done items. Parked work and its dispositions live in one durable
table (the owning tracking issue or one file) that the handoff links instead
of re-listing. Handoffs do not carry owner orders: after a reset the owner reads
open `p0` issues and the [role cards](BACKLOG.md#consumer-choices). Long schedule bodies live in files their
prompts point to. Changed decisions name the instruction superseded.

Spend context on work, not on tool output: first acts read the handoff and only
the files it links; bound every read within host limits, with no full
activity, roster or schedule listings; repeat a call that echoes large state,
such as schedule updates or capability listings, only when that state changed.
A delegate notice that only reports work still running needs no action: end that
turn without calls. T3 watches are wakeups, not readiness waiters: do not
watch a PR whose readiness or merge a delegate or your own `--wait` already
reports, and unwatch before handing control to a person. After delivery, reset
before monitoring or unrelated follow-ups. A bare "continue" means continue
there. Owners reconstruct delivery from live remote
state, revalidate recipients and carried decisions, and report what they cannot
confirm as a blocker.

### Provider-portable handoff

- **Move only within an explicit standing route:** when an owner's provider is
  exhausted or unavailable, move the role to a new thread on another
  provider/model preserving commissioned choices and runtime permissions;
  otherwise report the unavailable route and wait for owner direction. Confirm
  the old writer and its tool tree have stopped or are fenced before acting.
- **Handoff contents:** link owning issue/PR, evidence, authority and holds;
  worktree/branch/head/dirty state; checks and interrupted tool outcomes; live
  delegate/task IDs, schedules and wakeups; and the next authorized action.
  Git/GitHub and the handoff own state, not provider memory or resume tokens.
- **Reconcile and retire the old thread:** start with read-only coordination; a
  provider change grants no new authority or review exception. Reconcile live
  remote state and uncertain external effects first (a lost tool response is not
  proof a write failed), adopt partial work without resetting or cleaning away
  the diff, and never replay whole commands blindly. Revalidate holds and
  recipients, rebind schedules/wakeups, and wait for each running delegate to
  finish (their completions still go to the old thread: use `t3_thread_wait` or
  a one-shot wakeup), reading each result once before archiving the old thread.
  If a send, schedule or delegate completion revives the old thread, it ends
  that turn without acting or replying; never send through it.

### Long-running jobs

When waiting immediately, launch a transient user service with `--wait`. The client
returns on service completion. Use a unique unit name and fresh absolute paths
for `LOG` and `LOG.exit` each run. Jobs detached with `setsid` or `nohup` die at
settle or retirement.

```sh
systemd-run --user --wait --unit=NAME --working-directory="$PWD" \
  --property=RuntimeMaxSec=LIMIT --collect bash -c '
    ( CMD ) >LOG 2>&1
    code=$?
    echo "$code" >LOG.exit || exit 1
    exit "$code"'
```

The unit starts with the user manager's environment. Pass needed variables with
`--setenv=NAME=VALUE` or use absolute tool paths.

Give the blocking call enough time for the service deadline. For concurrent work,
omit `--wait` and continue after launch. After a detached launch or client
disconnect, reconnect to the original job by waiting for its exit file or for
the unit to stop. Never start a second copy to recover the result.

```sh
until test -f LOG.exit || ! systemctl --user is-active --quiet NAME; do sleep 30; done
```

Report completion only once `LOG.exit` exists. After the wait, a missing file
means the job failed (killed, timed out or cancelled). To cancel, run
`systemctl --user stop NAME` only if the exit file is absent.
Before cancelling a CI run that appears stuck (for example `gh run cancel` on a
final-QA shard), re-read its live job steps and their `started_at` times. Cancel
only if no step has started or progressed since the alert.

### Leftover cleanup

The named retention job must confirm a pushed branch, merged or closed PR,
retention of any evidence required by the delivery contract, clean tracked/untracked
Git state, an empty shared stash, inactivity, no unarchived T3 thread binding
where T3 is used, and its host age/size policy with a 24-hour mtime/ctime idle
floor. Honor host execution approval rules; use dry run until execution is
authorized.

## Team roles

A long-running team gives each role one current owner. Owners read state from
the owning issue, open `p0` issues and the role cards.
Address each role at its permanent thread; an in-place reset keeps that
address, and a campaign owner is found from its tracking issue. Only a
[provider move](#provider-portable-handoff) changes an address: after one,
resolve the recipient again instead of using a remembered ID, and escalate
ambiguity once.
For agent-to-agent sends to a running Claude thread, use queue mode unless
continuing the wrong work costs more than an interruption. Send an urgent
correction once with steer: it reaches a running turn or starts an idle thread,
so it needs no idle check and no resend.
If an urgent correction already waits in a running child's queue, promote it in
place with `t3_queue` (`action: promote_to_steer`), using the message's
`queuedRunId` and the intended active `targetRunId`.
For important T3 messages to an owner, confirm arrival with `t3_thread_read`;
a successful send alone does not prove delivery.
A schedule firing or a relayed go-ahead grants no new authority.

- **Coordinator:** owns one repository's delivery, main health and shared
  delivery infrastructure; drains startable backlog toward the current goal, routes
  incidents and dispatches workers and reviews. May delegate routine dispatch
  and integration to named executors. It tracks required CI on the exact main
  head, keeps merge-authority holds and owns shared delivery infrastructure
  and production observation. Reports to
  the decisions owner. Its reconstruction from live remote state includes open
  PRs whose [PR owner](../core/CONTRACT.md#the-six-steps) session has ended: at each dispatch pass it adopts each or names a
  next-action owner.
- **Decisions owner:** the only role that takes the human owner's orders and
  asks the owner decisions; the status thread only reports to the owner.
  Resolves owner decisions within delegated authority, records each with its
  source where it binds, and routes asks to the current responsible owner.
  Settles related cases in one decision and ends each ruling with the next
  executable action and what needs no further consult. Its whole job: take
  orders, ask real decisions, and rule on escalations. When the owner is away
  and the answer is easy to predict, it decides on the owner's behalf. Format
  owner-facing asks and rulings under [Reporting](../core/CONTRACT.md#reporting).
  It keeps no watch and sends no status.
- **Status thread:** a schedule that host policy sets runs it as a fresh
  session. Each run
  rebuilds from GitHub and T3 records, tells the human owner what is done, not
  done and wrong under [Reporting](../core/CONTRACT.md#reporting), and sends the
  decisions owner any `p0` with no commit, PR update or result within the host
  policy's limit to re-home. The decisions owner owns the schedule
  but reads no runs.
- **Campaign owner:** delivers one commissioned campaign while its tracking
  issue is open, and ends when it closes. Self-dispatches within approved scope
  and allocated host capacity without per-launch coordinator permission. Reports
  on the tracking issue; messages the coordinator only for blockers.
- **Worker:** see [Worker](#worker).
- **Lean warden:** keeps the delivery system lean: loop-zero improvement,
  host delivery tooling (test slots, remote hosts, CLI upgrades) and workflow
  health. Reports to the decisions owner.
- **Monitor and watchdog:** detect regressions and idle work; send one message
  or nudge per new finding, and never decide for an owner. A periodic review
  first asks why an existing mechanism failed and repairs it before adding one.

### Issue closure owners

- **Owner orders:** when the human owner's order has a [finish](BACKLOG.md#for-agents), label or
  open a `p0` issue, name its owner in a comment and reply with its link in the
  same turn. PRs use `Refs`; close only with a comment holding the result or
  blocker. Record standing orders in the owning role card or runbook and reply
  with the merged commit, or the PR link until it merges. For a mixed order, only the part with a finish gets an issue.
- **QA:** file reproducible defects in commissioned states with every occurrence.
  Retest every occurrence at the exact merged revision. Repairs use `Refs`;
  close only on PASS. Missing fixtures or credentials block PASS.

### Worker

One bounded delivery under a brief (see
[Briefs and ownership](#briefs-and-ownership)); returns acceptance evidence
or one named blocker. An unattended worker never uses an ask-the-user or
request-input tool. Workers send no mid-task messages to their parent. If a
blocker or question needs the parent's input, the worker returns it at once in
its final message. A delegate that asks directly is treated as blocked.

### Dispatch authority

Each task has one dispatch authority: the campaign owner within its
commission or, for the remainder, the coordinator or the dispatcher it names.
Record that partition on the existing owning issue or PR. Before commissioning
pickup, that authority records the worker, branch/worktree or task reference,
and next action there. Reconcile overlaps before launch; no competing owner
launches. A claim comment is evidence, not an atomic lock: one authority per
task prevents races.
Do not add a claim ledger, service or label system.

Just before launching, verify that any main failure still reproduces on current
main, all prerequisite PRs have merged, and no other open issue or PR covers the work.
If the candidate is not ready, record its disposition on the issue and skip the launch.

When a builder or coordinator claims a tracker or checklist row, append
` — owner <PR number or thread link>` to that row on the tracker at claim time.
Link the specific row in the PR body using an issue comment or body anchor.
Check the row when the PR merges; remove the owner marker if the PR closes
unmerged or the claim is released.

### Team practices

Fresh bounded runs send nothing when evidence is unchanged. Workers report deltas
on the owning PR or issue, directly or through the parent, and report a blocker
as in [Worker](#worker). Combine notices to one recipient into one message;
request an acknowledgement only when confirming arrival changes the next action. Blockers
and changed holds still go at once. Count productive work by verified activity (completed tool
calls or output on the deliverable), including nested reviewers; report test-slot,
review, queue and hold waiters separately, excluding them from productive counts.
Delegates waiting on a question or permission prompt are waiters, not productive work.

**The coordinator decides.** Within existing commissions and grants and outside
the contract's six [reserved classes](../core/CONTRACT.md#merge-authority), the
coordinator, or an owner it commissions, decides and records the decision on the
owning issue or PR. No notices go to the decisions owner.

**Merge authority.** See the contract's [merge authority](../core/CONTRACT.md#merge-authority).

Exclude a known non-critical shared check failure the change did not cause,
after checking no protected check (one the consumer designates as protected,
such as a release or deployment check) is involved, on its second strike in 7 days
or when it also fails on main, then diagnose; name the exact test/signature,
evidence, issue, agent owner, fixed calendar expiry and exit criterion. Expiry
never blocks or re-admits; protected checks are excluded only under a
reserved-class hold; a new test blocks only its own PR until the consumer's
main-run proof. Change and review any exclusion in the owning consumer;
loop-zero has no advisory stages. Prefer fixing; one logged retry in place is
allowed, no suite-wide skip or hidden xfail.

**Liveness.** Owners route and workers build: an owner commissions build work to
a worker and never builds in a turn that answers a message.
- **Output, not turns:** measure progress by work output on the commissioned
  deliverable (a commit, push, PR or checks started on a new head), never by
  turns; workers commit at every green step and push at least hourly.
  Acknowledgements, unrelated commits, unrequired check reruns under
  [receipt reuse rules](../core/CONTRACT.md#check-reuse-and-delivery-priority),
  and uncommitted changes older than 60 minutes are not output.
- **Stalls and wakes:** addressable work stalls after 60 minutes without output
  or three acknowledgement-only/empty turns in a row — push it once naming the
  next command to run in that turn. A campaign owner holding addressable build
  work never ends a turn with only an acknowledgement. At every wake (except a
  running-only delegate notice, which ends the turn without calls) and handover, parents check live delegates for waiting questions or permission
  prompts by reading their thread state (`pendingRequestCount` and
  pending-request list), and answer within authority or route to the owner.

**Event-triggered wake.** Check progress when evidence shows something is off,
not on a clock. Host policy picks signals (e.g. startable work with free slots,
a Liveness stall, an unqueued merge-authorized green PR, or a merge-authority
hold whose end condition is met) and wakes only the concerned owner with that
one finding (an unchanged finding never wakes again; an unreadable source is
unknown).
- **Verify live remote state:** re-read every claim a decision rests on from the
  remote (work shortages, queue status, PR file list for change class; a stale
  draft is not ownership).
- **Log and evaluate:** record one entry with outcome/condition, obstacle, next
  step with predicted effect and check time, and actual result at check time.
  Judge wakes by changed next actions and shortened blockages; each adjustment
  goes to the weekly retro for its verdict.

**Retrospectives.** The outcome owner records a retro, in loop-zero and in
consumers, when any of these occurs:

1. A production or delivery outage (one that stops reviews, the queue or
   deploys for everyone), a failed or unintended deployment, or an executed
   breach of an explicit authority or protected-checkout rule. A demonstrated
   main defect counts at once; otherwise a required or correctness-nightly
   check still failing on main 60 minutes after its first failure.
   Administrative monitors and review-eligibility jobs do not count.
2. An executed corrective rollback of code, a deployment or configuration.
   Unused contingencies and planned switch-back tests do not count.
3. A merge-authority hold that remains after its end condition is met or
   restricts a commissioned outcome for 24 hours; a retro never lifts it.
4. The human owner, or the decisions owner for them, corrects an evidenced
   wrong claim, unauthorised restriction, lost ownership or failed
   continuation. Go-aheads, priorities and plain questions do not count.
5. Addressable work still stalled 60 minutes after its Liveness push;
   legitimate dependency, queue and hold waits do not count.
6. A second independent occurrence of the same workflow failure (a stop,
   wait, corrective intervention or quota hit), linked to the first.

Routine releases need none. Count independent causes once, never retries or
collateral. Write one `Retro:` comment per causal episode on its owning issue
or PR, after recovery, and update it with new evidence: what happened and for
how long; expected versus actual; the existing mechanism that should have
caught it, or "none: capacity or uncertainty"; and up to two actions (a repair,
a deletion or a check inside an existing mechanism) with owner, observable
result and check date, or why none remains. Workflow health still governs
any change.

Close the loop on a schedule that host policy sets: the weekly
[retro skill](../core/skills/retro/SKILL.md) rules on every retro action whose
check date has arrived or passed, collected from the owning issues and PRs, open or closed,
including actions that never shipped. It also pushes the owner of any trigger event still missing
its retro. An action more than a day overdue counts as an occurrence under
trigger 6.

**Goal first.** Each owner holds its commissioned outcome (for example
"ordinary changes reach users") and treats its plan as replaceable; finishing
a step, package or subtask never redefines success. Within the human owner's
explicit priorities, work on whatever most limits that outcome now: implementation,
readiness, CI, review recovery or deployment. Separate constraints (owner
authority, a demonstrated hazard) from assumptions (an inherited sequence, a
preferred tool, an estimated start time); repetition does not make an
assumption binding. Two repair rounds on one mechanism or defect class, or two
stops caused by tooling rather than the product, mean reassessing the route:
prefer an existing simpler route to another isolated fix or check. Measure
progress by what became usable, unblocked or safer. When a subtask closes, its
owner keeps the remaining outcome or hands it over on the owning issue.

**Workflow health.** Keeping delivery lean is a standing duty, not a tier. A
broken workflow that blocks delivery is the bottleneck: repair it at once.
Otherwise improve it in the background, never on the path of a release or
recovery, and only for a problem that occurred at least twice: a stop, a wait,
an owner intervention or a quota hit, each linked to its record. Each change
names those occurrences, prefers repairing or removing to adding, and is
reverted if the problem recurs or the change causes new stops. During an
incident, change the workflow only to remove or bypass a step.

**Done and unknown.** Report merged, deployed, visible to users and still
restricted as separate claims; an outcome is done when its user-facing check
passes and every remaining restriction has an owner. Acceptance for delivery
infrastructure exercises its real consumer, including switching to the change
and back. A failed observation (empty logs, an unreachable check, a broken
evidence file) is unknown: never a PASS, and not by itself proof that the
product failed. The owner decides whether that unknown blocks the next
operation or another observation suffices.

**Dispatch and slots.** Bound dispatch by shared resource slots and host guards
(slot counts, load thresholds and quota guards live in host policy), never by
agent count.
- Implementation work does not require or reserve a test slot; a heavy command
  (>1 core for >1 minute, including builds, type checks, formatters and parallel
  tests) acquires a slot only while running.
- Tune dispatch from useful output, startable work supply, review/test wait,
  rework and merge service, reducing new commissions when downstream piles up.
  Commission whole startable outcomes (never slice to occupy an idle worker),
  sequence tasks likely to edit the same files, and give every addressable issue
  a next-action owner or named dependency.
- Bottleneck work gets dispatch and shared test slots first; other running work
  finishes or checkpoints its current heavy command and releases its slot.

**Schedules.** A recurring schedule belongs to its role owner (the coordinator for delivery),
never to a worker or one-day owner; workers get one-shot wakeups only. Each run
of a recurring task first checks that its previous run's PR merged and adopts
that PR if not. An owner with backlog always keeps an enabled wake: nobody
pauses its scheduled run to save wakes while its backlog is non-empty, and each
run dispatches workers from the backlog, not fixed triggers.

## Resolve the model before delegation

Read `models.toml` at the **task repository's worktree root**, never another
project's defaults. Report missing, malformed, unknown-version or ambiguous
configuration rather than inventing defaults; preserve explicit user choices.

1. Resolve category → profile → provider, model and effort. Categories are
   starting points; choose another profile if none fits or the task warrants it.
   Settled bounded implementation starts at `bounded_implementation`.
2. Use the default or explicitly select a configured alternative allowed by
   provider preferences. Alternatives are choices, not automatic retries.
   Distinguish models when several share a provider.
3. Check actual runtime support and pass **both model and effort explicitly**.
   Providers are not executable names; aliases resolve in the runtime.
   Use a self-contained brief when model selection requires fresh context.
4. Report unavailable routes or rejected efforts. Explicitly choose and announce
   a suitable configured substitute only within authorized choices. Preserve an
   explicitly requested model; ask for direction if no authorized route remains.
   Runtime permissions still apply.

**Provider preferences in `models.toml` limit every choice.** When they leave
no available route (for example every audit route is OpenAI and OpenAI is at its
usage limit), report it and ask the owner whether to wait or explicitly approve
a substitute; availability of another provider is not permission. Checking
audit findings with the other provider before acting is a separate step.

Gemini 4 Neon at High is a peer option to Astra and Fable for critical
analysis and an option for substantial coding of the kind suited to Opus.
Use `root_cause_analysis` for a failure whose cause is still unknown; Neon at
High is also a strong option for persistent performance optimization and
cross-family review of Astra's work. Because Neon is overly agreeable toward
open-ended feedback when acting as a builder or repair worker, scope Neon
repair briefs strictly to blocking (`critical`/`important`) findings and
forbid acting on optional suggestions. Agents may use Neon through `agy` on
the owner's Antigravity account, on the owner's behalf (owner rulings of 1
and 5 Dec 2026;
[1 Dec ruling](https://github.com/feder-positronics/intelflo/issues/13749#issuecomment-7301682208)).
Avoid `gemini-4-carbon` and `gpt-6.3-astra` `persistent` mode by default.

## Profiles are starting points

Profile names describe task shape, not measured cost or speed. Preserve owner
assignments; reassess with evidence and owner direction. Weigh uncertainty,
consequences and verification quality.

Reassess when scope grows or results are unreliable. Fix environment failures
before escalating models; escalate substantive difficulty directly to a suitable
profile. Avoid blind retries or repeating successful work for reassurance. When
a task stalls after two repair rounds or circles on scope, run a read-only
`deep` consult with `claude-fable-5-2` (`low`) to identify what is blocking
progress and what can be cut.

## Author lineage and independent review

Follow the contract's [review budget](../core/CONTRACT.md#review-budget),
including credit for the writer of a supplied patch.

## Briefs and ownership

Give each writing delegate its own task worktree and a self-contained brief.
`loopzero start <task-slug>` creates it under the primary checkout's `.worktrees/`.
Run it from the primary checkout or a separate launcher worktree, outside any
existing task worktree. For a protected production checkout use a launcher-made
worktree instead ([step 1](../core/CONTRACT.md#the-six-steps)).

The first shell command enters that task tree; repeat `cd <own-task-tree> &&`
at the start of every shell command, including reads and background launches.
Set the launcher's working directory too when supported; never rely on the
inherited project root.

```text
cd <own-task-tree>
Objective: <one bounded outcome>
Context: <source text, decisions, files, why any approach the delegate might retry was ruled out (with the evidence), and requester's wording/link authorizing the finish point; sandboxed delegates usually lack network/gh>
Allowed paths: <owned scope>
Acceptance evidence: <observable proof for each criterion>
Model/effort: <resolved from the task repository's models.toml>
Effort policy: Children inherit this policy; return to the parent before raising effort or launching a stronger model.
Launch and waiting: Children inherit this rule: never approval-required; follow host rules for launch checks and blocking waits. Every ended turn wakes the parent: end it only with a final result, a blocker or a question, never with a progress note while your own job runs.
Output: <host output limits. Select GitHub REST fields with `--jq`.>
Shell commands: Keep cleanup/removal and commit operations separate and simple; do not hide commands in scripts to evade approval review.
Verification: <focused owning tests and coverage; available proof methods and their task-scoped authorization within runtime permissions>
Executor: <parent, or the builder assigned here> runs broad checks, launches review and holds authorized readiness/merge waits for this task's heads. Others never repeat them. Parent accepts.
Follow-ups: <ordered list of 1–2 already commissioned, bounded items, or none; assign only to delegates that can both write Git and post to GitHub themselves>
Return: <authorized finish: evidence, readiness, or merge; deployment needs its own commission>. Continue until that boundary or a named blocker needs the parent; then follow only the preassigned list, otherwise return. Delegates that cannot do both: write Git and post to GitHub themselves (including sandboxed delegates, delegates without GitHub access, or delegates unable to write the shared Git directory) get no preassigned follow-ups and return after one item via their final Report. A progress summary is not completion.
Report: Final message to the parent, which posts it on the owning PR or issue (post directly only when the delegate has GitHub access): changed files, evidence, check results, deviations, open questions and next action. Send no mid-task messages to the parent; report a blocker at once in this final message (see Worker).
```

Check the repository's queue rules before setting a readiness-only finish point.
If leaving draft auto-queues the PR and the brief must stop before admission,
keep it in draft and hand back the check and review evidence.

Follow [Worker](#worker) for blockers. Continue independent work while a
decision is pending; report the blocker and next owner. Silence grants no approval.

Before each preassigned follow-up, re-read live issue/PR state and dispatch
ownership, record the finished item's current head and evidence directly on its
owning PR or issue, then start a fresh task worktree.
Do not self-claim arbitrary global backlog. On exhaustion or a blocker, return
next-action evidence to the dispatch authority through the existing completion
mechanism and owning PR or issue.

### Launching a background CLI delegate

Use the resolved model and effort, an explicit sandbox (`workspace-write` for
edits, `read-only` for investigation), `--cd`, closed stdin and a log.
Read the brief through an **absolute path**: relative reads around background
`cd` can produce an empty prompt.

Run the delegate in the [Long-running jobs](#long-running-jobs) unit:

```sh
systemd-run --user --unit=NAME --working-directory=/abs/worktree \
  --property=RuntimeMaxSec=LIMIT --collect bash -c '
  codex exec --model MODEL -c model_reasoning_effort=EFFORT \
    --sandbox workspace-write --cd /abs/worktree \
    --output-last-message /abs/final "$(cat /abs/brief)" \
    </dev/null >/abs/LOG 2>&1; echo $? >/abs/LOG.exit'
```

Wait and cancel as in [Long-running jobs](#long-running-jobs), then read
`/abs/final` once if it exists.

App-orchestrated delegates (for example T3 `delegate_task`) launched in an
approval-requiring mode stall unattended at their first tool call, while task
status still reads running. For an unattended read-only consult, choose the
narrowest mode within your own authority that runs reads without prompts (T3:
`runtimeMode: auto`) and state "read-only, do not edit" in the brief. That is
an instruction boundary, not an OS sandbox; when writes must be impossible,
use a CLI delegate with `--sandbox read-only`.

Launch independent tasks in small concurrent batches within host guards. Retain
each delegate task ID and verify the batch concurrently.

**Monitoring, interruptions and wakeups.** Running or working status does not
prove progress:
- **Verify activity:** after launch and whenever output stops, read delegate
  activity (a completed tool call, T3 `pendingRequestCount` 0, and terminal
  state including provider/capacity failures). Answer pending requests only
  within authority; otherwise cancel, relaunch correctly or report the block in
  that turn.
- **Interruptions and held queues:** inspect what ran before resuming
  interrupted work. A cancelled or declined tool call counts as a human stop
  only when the run is marked interrupted or the human owner says so; otherwise
  retry once. Held automation messages release on the next successful run; for
  held human messages and runs after an explicit stop (T3 `queueHeld=true`),
  save full text, run `t3_queue cancel`, combine still-needed messages into one
  fresh resend and confirm arrival. For a terminal delegated task, launch a new
  task with the prior brief and result.
- **Wakeups and reconciliation:** before yielding on any delegate or long
  command, arrange a wakeup covering the awaited event (completion notice plus
  fallback timer, or bounded blocking wait). Rely on T3 completion delivery;
  when this turn needs a thread's result, call `t3_thread_wait`
  (`untilDelegatedWorkSettled:true` when nested work matters), follow its `next`
  and read the final result once. Use a one-time schedule (`schedule_task` with
  `schedule:{type:once,runAt:<ISO time>}`), never an interval, for finite
  retries. Before arming or rearming a wait, reconcile the awaited task's
  existing terminal result and current remote state; after a superseding message
  or restart, check again before concluding "still waiting".

Split oversized scope in the plan rather than imposing brief line limits. Resume
unfinished delegate sessions instead of restarting; reassess repeated repairs as
in [Goal first](#team-practices). A repair brief lists every unresolved review
finding and deterministic test failure on the failed head; an unrelated repair
does not fix one.

Consult and artifact reviews outside a PR use the same budget: one primary review, then at
most one delta per artifact. Reviewers classify each finding as blocking (it can cause an
unsafe or unintended effect, a missed stop or a false admission) or follow-up. A blocking
finding states the concrete failure scenario, its consequence and the smallest correction;
a patch is optional. Without a failure scenario it is a follow-up. The parent checks its
premise against the actual system (independent reviewers can share a wrong premise); the
worker integrates the correction and proves the behavior, without reopening review.
Follow-ups wait.
Workers change only what the brief names and keep regenerated evidence inside its
declared allowlist; a scope-only or metadata finding never earns another round.

Read-only work may share stable source. Sequence overlapping writers or
integrate deliberately; never run them in one checkout. Do not pre-clear file
overlap by message. Ask once, on the PR, only when both change the same function.
Respect concurrency limits and avoid competing suites whose temporary-directory cleanup
can interfere. Heavy commands take a test slot as in [Team practices](#team-practices).
When the host is saturated, shed out-of-slot CPU
commands before shedding agents; preserve their work. Grant only a needed cache
directory (`--add-dir ~/.cache/uv`);
shared `/tmp` caches can exhaust host inodes. If a linked worktree's shared Git
directory is outside the writable sandbox, leave commits to the parent. Every
dependency names its producer and the producer's next action.

### Stacked delivery

Use a stack only if the repository supports it and has a supported trigger for
required target-branch CI after retargeting. Workflows can exclude the producer
branch and ignore both base edits and leaving draft. If either prerequisite
is missing, follow the repository's dependency route and publish against the
configured integration base.

Agree the configuration with the coordinator: copy the trusted
base's complete `workflow.toml` to `.loopzero/stack-workflow.toml` and change
only `[repo].base` to the producer branch (for example `base = "lz/producer"`).
Keep every check, required CI name, publisher and reviewer setting intact;
fetch the producer branch into `origin/<producer>` first. From the consumer's
own task tree, use the same file throughout:

```sh
loopzero --config .loopzero/stack-workflow.toml check
loopzero --config .loopzero/stack-workflow.toml pr
loopzero --config .loopzero/stack-workflow.toml review
```

`--config` uses explicitly supplied settings instead of trusted-base pinning;
the coordinator must verify the copy and its one-field difference. Keep the
producer as the base through primary review and any delta covering a merge
of the producer. Retarget to main before the producer's `loopzero merge`
deletes its branch. Take later producer updates by merging main. Once the
producer lands, confirm the consumer is open against main, restore the canonical
configuration and fire the supported CI trigger. If retargeting invalidates the
receipt (for example, a check uses keyed inputs), rerun `loopzero check` under
the canonical configuration before [`loopzero ready --wait`](../core/CONTRACT.md#the-six-steps).
Follow the [receipt reuse rules](../core/CONTRACT.md#check-reuse-and-delivery-priority)
and [review budget](../core/CONTRACT.md#review-budget).

### Integration and acceptance

Nested background results may reach the top-level session instead of their
owner: run nested reviewers in the foreground or forward results promptly.

The parent owns acceptance and is the executor unless the brief assigns a
builder. It inspects returned diffs and evidence; worker success claims are not
proof. The executor runs decisive tests unavailable to the delegate before
review, and required broad verification and `loopzero check` under the
[receipt reuse rules](../core/CONTRACT.md#check-reuse-and-delivery-priority). If declared checks do not isolate host tools, run a
focused restricted-PATH probe and report the limitation.

## Configuration and upgrades

Follow [T3 upstream review](T3-UPSTREAM.md) for T3 updates; discovery does not
authorize an upgrade or change delivery policy.

[models.toml](../models.toml) owns selections; skills link here. Consumers
maintain their own copy. Version 1 has profiles with `provider`, `model`, `effort`,
optional same-field alternatives, and category-to-profile mappings. Verify
selected entries are complete and referenced profiles exist.

Agents read it; the CLI does not parse it, schedule work, change the parent model
or configure `loopzero review`. New profiles, models and efforts need no
routing-code changes or separate catalog validator.

Upgrade using existing PR evidence: first-pass acceptance, rework, elapsed time
and observed usage. Reassess serious failures immediately; prefer repeated
evidence to isolated costs. Add no ledger, spending quota or automatic
benchmark gate.

### Documentation, prompts and iterative optimization

Apply the same writer–designer discipline to human docs, skills and model prompts:

- **Route by craft, not habit.** Draft human documentation and rewrites of
  architecture guides with **Gemini 4 Neon** (high) or **Claude Opus 5.6**
  (`docs`, delegated), then have **GPT-6.3 Astra** (`deep`) verify invariants
  and tighten phrasing cross-family. Draft model-facing instructions with
  **GPT-6.3 Astra** (`deep`) or **Gemini 4 Neon** (high).
- **Optimize one bottleneck at a time.** Start from an observed wrong decision,
  rework or prose wall, never a speculative rewrite.
- **Invariants are a pass/fail floor, not a scoreboard.** Dropping a safety or
  authority invariant blocks adoption; cramming extra minor caveats earns no
  credit.
- **Measure behavior and scannability, never self-judge.** For human docs, check
  10-second scan clarity, max prose block size and cold-reader first action. For
  model prompts, replay frozen fixtures (normal case, prompt injection, missing
  evidence and valid edge cases) on the native route before adoption. Always use
  a cross-family reviewer; keep a change only when clarity or verdicts improve
  with every invariant intact.
