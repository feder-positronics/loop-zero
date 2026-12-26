# loop-zero architecture

loop-zero gives people and coding agents one repeatable route from an intended
repository change to a verified merge. Its goal is small, reviewable deliveries
with early feedback and clear ownership. It composes Git, GitHub, CI and existing
agent runtimes instead of becoming another task database or agent platform.

This is the current architecture guide. The [delivery contract](../core/CONTRACT.md)
owns operational rules; [setup](../SETUP.md) owns installation; the
[module map](MODULES.md) owns module responsibilities. Configuration keys
belong to the [example workflow](../workflow.example.toml), their validated
[schema](../src/loopzero/config.py) and [types](../src/loopzero/types.py).
[Model preferences](../models.toml) and [delegation guidance](DELEGATION.md)
own model selection. Follow those sources when a detail changes rather than
copying their tables here.

## Philosophy and authority

The smallest useful unit is one task, one branch and one draft PR. A deterministic
check gives an exit-code verdict. A model reviews the authored head, independently
by default, with a fresh same-family fallback and visible disclosure when
independent runners are unavailable.
Readiness combines that evidence with live checks and findings. Merge verifies
what actually landed. CLI checks stay strict, with no waiver file or unsandboxed
fallback. The contract's owner queue route uses GitHub and the queue for
local-receipt exceptions. Merge authority permits merging by default outside
reserved classes.

Git owns commits, branches and ancestry. GitHub owns the live PR narrative,
reviews, finding threads, check statuses and merge state. PR body writers hold
the same-host repository-and-PR lock from the live read through the update.
Review publication holds that lock for its round recheck, POST, read-back, and
body summary. Draft activation, Mergify request and confirmation comments, and
finding replies hold the same PR lock across their live state checks and writes.
A finding retry checks for the caller's matching reply on resolved threads
before acting on an open thread with the same finding ID.
Mergify admission takes the worktree-local lock first to protect receipt
validation, and queue polling holds neither lock. Check coalescing and receipts
retain the worktree-local lock.
CI and branch protection
provide the hosted enforcement. Readiness is a checklist over these sources,
not a tamper-proof security boundary: repository writers can edit PR evidence,
and branch protection remains essential.

**Local `.loopzero/` state and publication recovery.**
- **Task handoff and receipts:** Local `.loopzero/task.md` is working handoff
  context rendered into the PR; the PR body carries hidden task text
  fingerprints so the text and baseline stay together (the delivery contract
  defines the sync rule). The CLI also writes a head-bound checks receipt and
  saved review output in `.loopzero/` for local readiness and reposting,
  rejecting tracked state and symlinks and using the worktree's state directory
  descriptor for receipt I/O.
- **Authoritative history and policy refresh:** GitHub retains authoritative
  delivery history. Local readiness requires its current successful check
  receipt; hosted eligibility evaluates GitHub review evidence using trusted
  base configuration. Local readiness and merge fetch the configured origin base
  before loading its publisher policy, and source-check waiters refresh the
  trusted policy on each poll. A base advance requires a new receipt only when
  it changes the effective check settings. Losing local artifacts may require
  rerunning checks or review and never creates a hosted approval.
- **Lost-POST reconciliation and body blockers:** Saved runner artifacts also
  retain the repository, PR and actual request publisher before publication. A
  lost POST reply triggers a read-only reconciliation bounded by one 30-second
  transport deadline: recovery regenerates the exact review body and finding
  locations, checks the complete review/comment pages and unchanged head, and
  rereads review evidence before returning the saved verdict (pending,
  dismissed, conflicting or changing evidence blocks recovery). When no diff
  line can anchor a blocker, the review body carries it behind a leading marker
  older readers reject; it blocks readiness until an eligible review covers the
  fixes. `review --repost` reconciles before enforcing the remaining publication
  budget, and only an explicit retry after complete absence may publish again.
  The existing self-review rejection fallback to COMMENT remains a separate
  transport rule.

Tests use disposable user and reviewer homes. Credential refresh tests bind
only the synthetic files they create. The generic fake reviewer has no
credential read or write behavior.

Private review receipts and malformed output excerpts live under the task worktree's `.loopzero/` and disappear when guarded merge cleanup removes the worktree. GitHub retains the published review evidence.
Outside the worktree the CLI keeps per-PR write locks in `~/.cache/loopzero/pr-locks`,
runs the optional GitHub App token helper `~/.config/loopzero/app-token` (the
identity that publishes trusted reviews) and reads the Mergify key from
`~/.config/mergify/api-key`; setup describes the
[token helper](../SETUP.md#hosted-review-eligibility) and [key](../SETUP.md#mergify).
The CLI requests read access for the target repository and adds pull request
write access only for PR body edits and review publication. It caches credentials
separately by repository and permission. A standalone viewer lookup requests
installation-wide reads. The helper enforces these limits and assumes a
single-user delivery host. Protect the executable and its full path, including
resolved symlink paths, from writes by other unprivileged local users.

Private agent transcripts and metrics ledgers do not belong in this guide or in
a new persistent store.

## Delivery and feedback

The [console entry point](../src/loopzero/_cli_entry.py) parses arguments before
loading the delivery [commands](../src/loopzero/cli.py), which implement the contract's
[six steps](../core/CONTRACT.md#the-six-steps):

1. `start` creates an isolated worktree and task branch from the configured base.
   A retry can finish an interrupted initialization if the registered task
   worktree is clean, still at the remote base, and missing its task file.
2. Implementation proves the owning behavior at the narrowest public seam;
   focused tests start early. `check` runs deterministic checks in a read-only
   source sandbox. It inventories Git object stores only when alternates may be
   present. Its simple-command preflight catches missing local scripts,
   prepares recognized uv dependency groups offline in that sandbox and prints
   progress before each command, a metadata-only heartbeat after 30 seconds and every
   five minutes thereafter, and exit code/duration immediately after each stage.
   Heartbeats stop on completion or cancellation and never supply a verdict.
   Local stages drain merged child output into a bounded capture window. They
   redact supported credential shapes and forwarded secrets before recording or
   displaying the tail, including on timeout. If the window starts inside an
   oversized record, the stage omits the uncertain prefix. Older check receipts
   require a fresh check because their tails may have been cut before redaction.
   Between stages, a locally observed trusted plan change stops the check
   before it runs more obsolete commands. This read makes no network request.
   Trusted-base commands remain authoritative;
   stale task trees need integration only when prerequisites are missing,
   preserving source-preserving queue eligibility for behind branches.
   [Setup](../SETUP.md) defines the recognized command forms and cache remedy.
3. Branch PR lookup uses GitHub's commit-to-PR endpoint. Review, ready, merge and check refresh start
   with the local HEAD and verify it still matches the PR. Other branch lookups
   resolve the remote head. Lookup matches the source branch and repository,
   then re-reads PR detail. It falls back to listing open PRs if the branch or a
   matching open PR is absent, then checks the newest closed PR when requested. Check refresh
   is open-only. Before pushing
   or writing, `pr` requires a confirmed merge or a complete closed-history read
   through GitHub REST. A confirmed merge into the configured base completes
   that branch even when a newer duplicate exists. If the head commit cannot
   prove completion, the fallback scans closed PRs by source branch across up
   to 100 REST pages.
   Invalid or incomplete history blocks publication. An unfinished branch
   creates or refreshes a draft PR. An open PR must already target the configured
   base before pushing. All effective origin push URLs must target
   the configured repository. A leased rewrite requires the PR head in the task branch's
   local history. The push sends the captured commit to the task branch and disables
   automatic tag following. A new draft starts with task prose.
   The body patch, including saved evidence on a new draft, requires an open PR at the
   captured commit and configured target.
4. `review` requires a matching check receipt before launching a native review
   of the exact authored SHA. A failed receipt requires green required hosted
   checks on that SHA, excluding the review eligibility status that depends on
   the review itself; at least one such hosted check must be configured. On drafts, review also accepts skipped checks and checks
   missing from an uncapped listing. The failed receipt must match a check
   prefix, preparation or preflight failure from the trusted plan.
   The owner queue route still governs queue admission.
   Reposting saved output can recover publication
   without launching a new review. The contract's
   [review budget](../core/CONTRACT.md#review-budget) owns contributor exclusion
   and the PR-wide review budget across head rewrites; truthful all-writer
   trailers decide the reviewer family.
   Immediately before posting, the live PR must be open at the reviewed head against the configured base; otherwise the saved review stays.
   A delta starts at the last reviewed commit and requires it on the current head's first-parent
   history and verifies merged parents against the live configured base. The
   runner receives topic patches in first-parent order and the difference
   between each automatic remerge and its recorded tree. Isolated Git verifies
   the history and builds the patch, excluding unrelated base changes.
   After two ordinary deltas, if the latest was approved, one conflict delta can cover a first-parent
   suffix consisting only of verified base merges with a conflict. Isolated Git
   reconstructs the automatic merges to confirm the conflict. Unresolved
   blocking findings or a recorded fourth round rule out this allowance.
   An empty base-merge delta cannot bypass unresolved blocking findings.
   Without review coverage, readiness also shows outdated unresolved findings.
5. **`ready` (readiness gate and draft activation)**
   - **Six required inputs on the current head:** (1) a clean passing local check
     receipt for that head, commands and settings fingerprint, (2) an eligible
     review at that head or across a verified clean-merge ancestor, (3) zero
     unresolved blocking findings (publisher-opened threads with a head-bound
     marker), (4) target branch matching configured base, (5) acceptable
     mergeability (shared with hosted eligibility), and (6) green required CI.
   - **Fail-fast order:** `ready` and `merge` validate the PR, head and hold
     before checking the local receipt. An invalid receipt stops both commands
     before remote fetches (`status` still collects all diagnostics). Writes
     that advance readiness or merge recheck the receipt before writing.
   - **Receipt vs. stage-reuse boundary:** The settings fingerprint covers
     declared sandbox settings, check inputs and allowlist names (ignoring order
     and duplicates), excluding inherited host values so review and readiness
     can run on another host. A settings change, missing fingerprint, or
     incompatible older receipt requires a fresh check. The saved stage key pairs a
     byte digest with its execution digest; only stage reuse compares the
     execution digest (which binds inherited host values and the exact base
     revision).
   - **Draft activation and wait boundary:** A positive `ready --wait` budget
     covers the first readiness read, a live pre-activation reread (blocking a
     moved head, changed target, closed PR, hold or conflict), and
     post-activation revalidation. Waiting is best-effort observation: short
     grace periods cover CI scheduling and post-review check refresh (constants
     in [cli.py](../src/loopzero/cli.py)), the check blocks throughout, timeouts
     can end waiting sooner, and `merge` rechecks readiness again.

   *Reference details (keyed inputs, review inheritance, CI verdicts and retries):*
   - **Keyed receipt inputs:** Input-keyed receipts bind the configured base
     branch; passing keyed receipts also bind declared file bytes (a keyed
     receipt without its byte digest requires a fresh check; a missing base
     revision still permits the byte digest while disabling stage reuse).
     Configured inputs bind file bytes and symlink text in real worktree
     directories, including tracked bytes reachable through in-worktree
     symlinks, resolved regular targets absent from `HEAD` (even if ignored),
     full tracked trees for root links, and gitlinks plus checkout commit
     verification for initialized submodules.
   - **Review carry-forward:** Local readiness and hosted eligibility carry a
     review forward only across a first-parent chain of verified merges from
     configured base, reconstructing each merge in an isolated Git repo and
     matching its tree. Unavailable history blocks coverage. Ancestor coverage
     counts outdated unresolved blocking threads; a `request_changes` primary
     also needs its findings resolved at the reviewed head.
   - **Required CI verdicts and freshness:** Readiness compares parsed instants
     for verdict freshness (using a valid GitHub response `Date` during waits).
     It keeps the highest run ID per check name, GitHub App and producer
     (Actions workflow when identified, else check suite), combines verdicts by
     required name, and keeps the newest commit status per case-insensitive
     context. A failed verdict overrides a skipped run of the same required name.
   - **Waiters, activation transport and retries:** Source-check waiters check
     policy changes on every poll. Hosted source refresh retries `UNKNOWN`
     mergeability on the same head before leaving it pending. Draft activation
     uses the live REST detail's node ID for the GraphQL mutation, falling back
     to the GitHub CLI activation command when no node ID is present. After a
     transient activation write failure within budget, the waiter resumes if
     GitHub applied the write; one backed-off retry requires known mergeability,
     fresh eligibility and a final PR read matching the snapshot.
6. `merge` recomputes readiness, merges or enters the configured queue, verifies
   the landed SHA and then cleans up the task branch and worktree.

The contract defines exceptions, exact exit codes, budget handling and wait
procedures. CLI readiness needs local check success; that does not prove the integration
tree that a consumer's merge queue will land. Consumer CI must test that tree
when integration can change behavior. Nightly breadth supplies additional
feedback and needs an owner who responds to failures.

## Components and boundaries

```text
person / agent session / T3 workspace
  → loopzero CLI → Git worktree and authored commits
                → sandboxed owning checks
                → native model runner (cross-family preferred; disclosed same-family fallback)
                → GitHub PR, reviews, findings and required checks
                      → trusted hosted eligibility
                      → consumer CI and optional merge queue
                            → verified landed commit
```

**Sandboxing, trusted policy and auth binds.**
- **Check and runner sandboxes:** The [sandbox](../src/loopzero/sandbox.py)
  bounds check writes, credentials, network access and resources, passing
  sandbox environment settings for checks and Bubblewrap probes over a private
  file descriptor (keeping forwarded values out of process arguments).
  [Reviewer runners](../src/loopzero/runners.py) bound source access while
  allowing the network required by model CLIs (see the contract's
  [sandbox rules](../core/CONTRACT.md#sandbox-rules-for-checks)). For a reviewer
  executable installed inside protected native state, the implicit runtime mount
  exposes only the resolved executable read-only (and for Codex its existing
  sibling `codex-code-mode-host` read-only); neighboring history and config stay
  hidden, helper aliases into protected state and explicit state mounts fail
  closed, and explicit runtime paths get no such exception.
- **Trusted workflow pinning:** Every command except `start` uses the workflow
  at one remote-tracking delivery revision selected by the workflow at Git's
  local `origin/HEAD`, disabling Git object replacement during resolution and
  workflow reads. Missing trusted refs or workflows block these commands; an
  explicit `--config` supplies validated policy for bootstrap or operator
  overrides.
- **Auth mounts (route-specific, not full filesystem privacy):** Runners
  validate the complete mount plan against private review state and known
  standard/custom native state roots, keeping existing file-backed auth mounts
  as explicit exceptions. For Claude, any nonempty `ANTHROPIC_API_KEY` or
  `CLAUDE_CODE_OAUTH_TOKEN` (whitespace included) is forwarded unchanged, omits
  host config/global-state binds and uses disposable private state (never
  adopting disk auth after an environment error; native Claude owns route
  precedence and billing); empty or absent values retain the file-backed binds
  of `~/.claude` (or `CLAUDE_CONFIG_DIR`) and `~/.claude.json` with their broad
  config and mixed global-state exposure. Codex keeps its `auth.json` bind under
  `CODEX_HOME` or `~/.codex`, including when `OPENAI_API_KEY` is forwarded.
  File-backed binds preserve in-place writes without guaranteeing host
  replacement visibility or shared-lock coordination. The contract states the
  agent-facing consequences.

**Reviewer policy framing and checkout isolation.**
- **Policy vs. material:** Each reviewer runner separates fixed reviewer policy
  from supplied material inside the existing runner adapters: a fixed ASCII
  paragraph and validated scope enter Claude's `--append-system-prompt` or
  Codex's `developer_instructions` override, while commit identity stays in the
  JSON material header. Explicit UTF-8 stdin carries that header, a newline and
  the Git patch (including carriage returns and final newline); UTF-8 patches
  pass verbatim while other patches escape invalid bytes and literal backslashes
  (the evidence diff digest always binds the original Git bytes). Git forces
  text hunks for every file (overriding `-diff`, `binary` and NUL detection)
  with no external diff command or text conversion. Chunked review summarizes
  only files whose Git header reports a deletion. Unsupported Claude options
  follow existing native failure handling; native defaults and read-only tools
  remain enabled.
- **Blocking PR-controlled instructions:** Neither reviewer loads instructions
  from the reviewed head. Claude runs with `--setting-sources ""`,
  `--restricted` (confining file tools to the checkout so host files and
  auto-memory stay out) and `includeGitInstructions` off (keeping PR-controlled
  branch names and commit subjects out of context). Codex runs with a private
  `HOME`, no MCP servers, `project_doc_max_bytes=0` (no `AGENTS.md` or
  `AGENTS.override.md`) and a `skills.config` entry disabling every skill under
  `.agents/skills` and `.codex/skills` (a skill directory linking outside the
  checkout, or more skills than one argument can disable, fails the attempt
  before launch). Repository conventions reach reviewers only as evidence;
  `delivery.reviewer_ro_paths` mounts reviewer CLI runtime files only.
  Structural transport tests do not prove injection immunity, reviewer quality
  or backend identity.

Reviewer provenance keeps requested, launch-configured and natively reported
model/effort settings apart. Only native evidence becomes a CLI-reported claim:
for Claude, `modelUsage` in each retained result envelope (effort stays
unknown); for Codex, its stderr banner or the matching session rollout captured
in the temporary private HOME; missing, malformed or conflicting evidence stays unknown or
holds. Reviewers can write that evidence, so it stays inside the trusted
publisher boundary below.

<a id="codex-review-runner-evidence"></a>

A structured Codex event reporting that Code Mode cannot spawn its host
invalidates the attempt even if the process exits zero with a parseable verdict.
The runner excludes the attempt from chunk merge, publication and saved-result
replay without consuming review budget. Quoted diagnostics and absence of tool
calls alone do not invalidate a review. The leading-block reader still validates archived
adjudication markers alongside their original evidence.
New Codex publication derives one canonical `codex-evidence` comment, placed
right after the review marker, from the complete validated private native
stream. It binds publisher, repository/PR, head and review kind, the receipt
reference, raw digest, completeness, per-call settings and fatal classification,
and publishes no commands, source contents or private paths. Malformed,
duplicate or oversized projections fail eligibility without truncation or legacy
fallback, and invalid or fatal latest evidence never revives an older approval.
Publication, replay and confirmation regenerate it from complete raw output; the
restricted receipt stays in the task worktree until completion.
The review command locks the worktree’s Git directory from round selection
through publication to reserve the round across overlapping local invocations.

**Merge cleanup and branch reuse.**
- **Scheduled retry:** Managed merge attempts that return queued or land write
  a private version 1 `.loopzero/cleanup.json` with repo, branch, head, base and PR
  number. Removal consumes it with the checkout. A scheduled cleaner can retry
  after independently verifying the merge and idle checkout. This record never
  authorizes deletion. Without a cleaner, resume with `loopzero merge --wait`.
  IntelFlo check output includes the shared tools symlink. Removal unlinks
  that entry only and preserves a real directory at the same path.
- **Remote and tracking refs:** After confirming a merge, cleanup reads the
  remote branch ref and deletes it only when its SHA matches the merged PR head
  (an absent ref completes that step; a moved ref stays in place with a
  warning). The Git push lease checks the expected SHA at deletion time even if
  the ref changes after the REST read, using a temporary bare repository that
  ignores local, global and system Git config so URL rewrites cannot alter its
  destination. After confirmed remote deletion or absence, cleanup deletes the matching `origin/lz/<slug>` tracking ref only if
  it still points to the merged head.
- **Local worktree and branch removal:** Local removal requires a linked
  checkout in the primary repository's managed worktree directory carrying the
  marker written to its task file by `start`. A Git ref lock holds the worktree
  at the final PR head during removal, and cleanup deletes the local branch
  after a merge only if it still points at that head. An already-merged PR can
  resume cleanup from its task worktree; a new task can reuse a merged PR's
  branch name when the remote ref no longer points to the old PR head and the
  merge commit is in the task's recorded base.
- **Ignored paths, nested worktrees, submodules and closed PRs:** After a merge,
  removal allows ignored loop-zero state and known generated artifact
  directories; other ignored paths are reported and keep the worktree in place.
  Cleanup refuses to remove nested worktrees. Git removal uses force only for
  initialized tracked submodules whose Git directories belong to the task
  checkout, and blocks submodule removal on ignored paths or commits reachable
  from local refs or reflogs but absent from remote-tracking refs. On a closed,
  unmerged PR, `merge` keeps both branch refs and reports ignored paths outside
  `.loopzero/` that prevent worktree removal.

**Hosted eligibility, publishers and quota classification.**
- **Trust boundary:** Hosted eligibility trusts the configured publisher's
  projection and live identity, state, head and ordering. It cannot recompute
  private raw output or defeat a coherent forgery by a trusted publisher, and
  native claims do not attest the backend. Legacy, truncated or tool-free
  evidence stays unknown.
- **Quota vs. throttling:** Native runner failures distinguish subscription
  exhaustion from transient throttling: weekly/session-limit text and Claude's
  blocking-limit terminal reason identify quota; HTTP 429 alone does not. This
  classification neither switches accounts nor retries review publication; the
  existing reviewer selector and delivery gates still apply.
- **Modules, holds and CI jobs:** [GitHub transport](../src/loopzero/github.py)
  owns API access and changed-only PR writes; [Hosted dispatch](../src/loopzero/hosted.py)
  and [eligibility](../src/loopzero/eligibility.py) evaluate trusted review
  evidence. Consumer copyable Actions publishers install loop-zero at an
  immutable upstream revision and read configuration from the trusted
  default-branch checkout. In loop-zero itself both jobs install a wheel from
  that checkout with hash-verified build and runtime inputs, so publisher fixes
  take effect when they land. Both jobs install before exposing publisher API
  credentials and invoke the installed module directly in the credentialed step.
  Local readiness and hosted source and candidate eligibility reject PRs with
  merge-authority holds
  (adding or removing a hold refreshes source eligibility even when the head
  stays the same; merge admission rechecks the live hold). Hosted evaluation uses the source
  snapshot already fetched by dispatch or candidate attestation, with the caller
  rechecking verdict-affecting source fields before publication; standalone
  evaluation performs its own PR reads. The size budget runs in the local
  sandbox and in PR, merge-group and main-push CI.

**Candidate attestation, races and signal recovery.**
- **Scope:** [Mergify](MERGIFY.md) describes optional source-preserving queue
  integration, with [candidate validation](../src/loopzero/candidate.py) at that
  boundary. Hosted attestation uses the trusted workflow's base branch for
  candidate and source targets, queue status and integration tree verification.
- **Candidate retries on typed races:** A candidate lineage read finding zero or
  several live batch matches is reread within the current attempt under a shared
  deadline. Separately, candidate attestation restarts as a complete fresh
  attempt inside its bounded window (limits in [candidate.py](../src/loopzero/candidate.py))
  on typed races: concurrent source metadata, queue membership, main-ref drift
  or a landed source still in lineage (a closed source counts as a landing race
  only when its REST payload confirms the merge; a source-policy exception
  counts only when a fresh read confirms a merge at the snapshotted head). Each
  attempt resolves identity, lineage and source policy again; no evidence or
  approval survives a failed attempt, other failures (including source-head
  drift) stop at once, success requires one complete attestation, and policy
  evidence is not atomic across reads.
- **Source PRs and SIGTERM:** Source PRs skip candidate attestation retries but
  keep mergeability polling. A source that lands mid-refresh gets its preceding
  evaluated verdict back only while this run's own pending status (by id) is
  still newest, outside the failure handler; a publish retry for the same merged
  source head also restores the preceding verdict if a refresh marker is still
  newest, and when no preceding verdict exists a failure status records that the
  source merged without one. After GitHub acknowledges a pending status,
  SIGTERM during evaluation triggers a bounded failure write for that SHA; once
  the final write starts, publication recovery owns its verdict.


Agent sessions and T3 runs own interaction, execution and workspace management.
They can invoke loop-zero and use its skills; their successful run or private
review is not a loop-zero delivery verdict. loop-zero owns the delivery sequence
and its evidence. A consumer repository owns its tests, shared databases,
runner capacity, workflow triggers, queue configuration and infrastructure
coordination. An external runtime's resource ownership or event subscriptions
are not features shipped by loop-zero.

The current CLI writes PR bodies only when content changes, excluding volatile
check timing from the generated validation block. Keep refreshes idempotent:
one state transition should not become repeated writes that trigger policy CI.
GitHub reads and the idempotent thread resolution mutation retry transient
failures once after five seconds and honor a secondary limit’s Retry-After
within the read budget. An active waiter can resume a fresh poll after a
verified hourly reset within the original deadline. A bounded draft activation
reconciles an ambiguous GitHub reply by reading the exact PR again. An unchanged,
eligible draft gets one backed-off attempt within the same budget. Queue follow
pins the PR target branch along with its source head. Mergify queue reads retry once after two seconds, subject to Retry-After and the
remaining queue wait budget. Calls without a deadline allow less than five
seconds of backoff. See the
[contract's waiter and polling rules](../core/CONTRACT.md#failure).
The optional host [ai-accounts helper](../SETUP.md#several-subscription-accounts-optional)
selects managed credentials and reports usage. It supplies no delivery evidence
and never replays `loopzero` commands.
The optional runner router lives outside core in `integrations/runner-router`.
It switches consumer runner lanes through repository Actions variables and
can read a configured host spend log for status. The JIT manager uses its
listener admission module to check host capacity before registration. The
manager owns SSH access and the reservation lifetime, and the runner's job
hook enforces host admission at job start. The router supplies no delivery
evidence.

The optional [workflow health integration](../integrations/workflow-health/README.md)
reads consumer configuration and GitHub workflow and delivery records through
its own CLI. It writes local readings for operations views and owns the
evidence in marked scheduled-workflow problem issues. People own issue
closure. Delivery readiness and merge do not consume its readings.

The optional [staffing integration](../integrations/staffing/README.md) reads
consumer targets and host census data through its own CLI. Its local readings
carry notice state. The caller owns scheduling and publication.

## Direction and design constraints

This guide is the current architecture entry point, keeping a small delivery
toolkit with upkeep as part of contribution and review. Early owning tests,
truthful model attribution, independent review by default with a disclosed
same-family fallback, changed-only writes and explicit ownership remain the
design constraints.
The approved execution direction is T3 V2 for coordination, with loop-zero
retaining checks, formal native review under that policy, readiness and verified
merge authority. This boundary is durable; verify runtime compatibility and
deployment status when adopting or updating an external executor.

A new daemon, scheduler, reminder issue or metrics ledger would add state
without improving the current authority boundary and is outside this direction.

## Keeping the guide current

Architecture review is event-driven. When changing commands, configuration,
state authority, sandbox/trust boundaries, review/readiness, queue integration,
module ownership or delivery routines, read this guide and the owning sources
before finishing. Edit the guide in the same PR only when a boundary it
describes moved; when `loopzero check` reports a watched change and the guide
still holds, record why in the trailer below. A reviewer checks that claim against the
diff, challenges misplaced ownership and distinguishes shipped behavior from
proposals and dated observations.

The existing repository coordinator or T3 integration maintainer also follows
[T3 upstream review](T3-UPSTREAM.md): event-triggered reading; its
[trigger list](T3-UPSTREAM.md#owner-and-triggers) is the only home for when. This is maintenance triage,
not a new scheduler or permission to adopt upstream policy. Version-specific
comparisons remain dated evidence; the running tools and instructions must be
reconciled with matching source before changing the integration.

Run `uv run --python 3.14 python scripts/check_architecture_docs.py [BASE]`. It compares the base
(default: merge-base of HEAD and `origin/main`) with the working tree, including
new files, and validates local Markdown links and anchors in this guide, the docs
index, README and AGENTS guidance without network access. The repository's
`workflow.toml` runs the default gate (alongside `tach check` against
[tach.toml](../tach.toml) for module dependency boundaries); PR and merge-group
CI enforce it against the event's base SHA using full checkout history.
Push-to-main CI runs `--links-only`, because squash merging
can drop authored trailers and landed history cannot re-establish the pre-merge
acknowledgement; that mode still rejects broken local links and anchors.
`loopzero check` pins checks to trusted base configuration, so run a new or
changed gate directly until its configuration lands on the base.

The checker watches source-owned contracts, skill routing, the example and actual
workflow, hosted workflow files, itself, and selected CLI/configuration interfaces;
it lists the exact paths and AST selections and ignores formatting and
implementation-only edits outside them. A watched change requires a guide edit
in the same comparison, or a commit trailer in the changed range:

```text
Architecture-Review: unchanged; <concrete reason the guide is still accurate>
```

The reason must be nonblank and at least 20 characters, and real: for example, a
workflow dependency pin that leaves triggers, required checks and trust
boundaries unchanged. Git history holds the acknowledgement; there is no separate
review ledger. Uncommitted watched changes need a guide update or a committed
acknowledgement before the final check. A missing base, unreadable source,
malformed Python or broken local link fails the check. CI does not check external
websites.

Automation proves that review was recorded and links resolve. It cannot prove
semantic freshness, detect every architecture change, or establish that an
acknowledgement is true; contributors and reviewers own that, including changes
outside the watched surfaces. Changes to the architecture boundary require
updating the checker selections as well as the guide. Keep version-specific
external compatibility research in a dated note with verified primary sources,
leaving this guide evergreen.

## Check stages

**Shell and receipt publication.**
- Local stages run in Bash POSIX mode with `pipefail` enabled (a pipeline
  returns its rightmost non-zero status, or `0` if all succeed). The local shell
  is part of the receipt and stage reuse fingerprints.
- The coordinator resolves stages, aggregates them in order, stops on failure,
  and verifies that `HEAD`, clean/dirty state, and staged/unstaged diffs for an
  initially dirty worktree still match their starting values before publishing a
  pass. Only the coordinator writes `checks.json`, holding the task state
  directory lock through execution and receipt publication.
- Check receipt writers recheck `HEAD` and atomically replace `checks.json` from
  a synced sibling temporary file (private review receipts use atomic
  replacement without the check lock). Successful keyed stages checkpoint into
  the same receipt without overwriting a clean pass for the same head, settings
  and commands; a failed stage replaces an existing receipt immediately.
- A clean worktree reuses its passing receipt under the lock when `HEAD`, base,
  settings and declared inputs match (when inherited host values are allowed,
  whole-receipt reuse requires matching execution digests for every stage). Skip
  lines print the receipt's modification time and stored stage output path.

**Affected-test selection.** On a clean worktree, every check command gets
`LOOPZERO_PASSED_HEAD` (recorded as `passed_head` in `checks.json`) only when
the previous local receipt records a clean, complete pass of the same commands
with matching settings at a strict ancestor of HEAD. The base must also match,
or have moved while the merge-base stayed the same. A pass pinned at that
merge-base stops counting once the base moves, because it may excuse failures
inherited from the base. A retry of an
interrupted run at the same head with unchanged commands keeps that ancestor.
This execution-time hint is excluded from stage reuse keys. Consumers may
select tests for `$LOOPZERO_PASSED_HEAD..HEAD` and chain successive passes,
falling back to full selection when unset. Keep secret- or trust-boundary
stages on full selection. Candidate CI runs the full suite before merge.

**Input-keyed stage reuse (`[checks.inputs]`).**
- **Key bindings:** Declared pathspecs opt commands into local passing-result
  reuse. Keys bind committed paths and object IDs, checked-out file bytes,
  command, installed version and pinned source revision, sandbox settings and
  the resolved base SHA (an initialized submodule must be at its recorded
  commit). Receipts using saved stage results bind the current head and check
  settings.
- **When stages run fresh:** Reuse only successful keyed stages from this
  worktree's clean receipt or checkpoint. A stage runs fresh on a dirty tree,
  tracked receipt, unverified matched input, unmatched pathspec (readiness
  accepts its unkeyed pass only if the lookup succeeds and still matches no
  files on the same head), or base advance (readiness can still accept an
  existing passing receipt at the same head if its settings match). With
  explicit `--config`, reuse can fall back to the recorded task base if the
  remote ref is absent; without either base, local stages run fresh.
- **Shared inputs (`"*"`) and consumer ownership:** `"*"` adds shared inputs to
  listed commands; unlisted commands reuse only when `"*"` includes `"."` (the
  whole tree), otherwise staying unkeyed. Consumers own complete declarations:
  declare any file a check depends on that Git status does not report (such as
  ignored generated files) so its changes invalidate a passing receipt.

**Scratch mounts and same-head resume.**
- With scratch mounts, a fresh check reruns the prefix through the last stage
  without a matching saved result. Adding `:(scratch-independent)` to a
  command's own input list (excluded from Git pathspecs) allows reusing a
  matching pass inside that prefix; such a command must run without reading
  scratch and leave no scratch output for other stages. A keyed stage that
  consumes scratch output must declare its producer's determining inputs in its
  own key, or stay unkeyed when those inputs cannot be represented.
- On same-head resume, checkpoints drop the reuse key of any stage whose scratch
  metadata changed or could not be inspected. Preparations rerun on resume;
  files they create are already present in the first check's scratch snapshot so
  unchanged stages remain reusable. A later stage without an input key or with a
  lookup error still forces earlier stages without `:(scratch-independent)` to
  run; lookup errors surface in stage order.

**Remote execution and CI.**
- A worker running the entire check is itself the coordinator and writes a
  receipt with its own effective settings; transferred receipts need the same
  settings fingerprint for local readiness (see
  [check receipts with remote execution](../SETUP.md#check-receipts-with-remote-execution)).
- CI and merge-queue candidates run fresh without a local worktree receipt.
