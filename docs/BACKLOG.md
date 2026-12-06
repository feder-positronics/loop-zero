# A readable backlog

A convention for repositories that use Loop Zero, so a human owner can see in
ten seconds how much work is left and what comes next.
The convention uses existing commands, configuration, and work state.

## For the owner

GitHub issues hold work with a finish condition. Give each work issue one kind.

- **Problem:** something is broken, or a required proof is still missing.
- **Goal:** a defined thing to build or decide, with a clear finish.

**To do = problems + goals + unclassified work.** Include unlabeled and
conflicting records in unclassified work. Held, blocked, and waiting work
still counts. During migration, exclude a legacy duty only when it has a duty
label and no work-kind label.

The existing status page or pinned **"Work still to do"** summary shows that
number, the split into problems, goals, and unclassified work, links to the live
issue lists and operations view, and the opened and closed totals for the last
seven days. It shows when it was last refreshed. If a refresh fails, show the
collection failure and date the last available view.

**"Next up"** lists at most about eight verified, unheld picks for the next
batch, with the full count alongside.

## Where standing duties live

| Record | Home |
| --- | --- |
| Standing order | The owning role card or runbook in version control |
| Ranked candidate list | The owner's operations view or doc. A candidate becomes a goal issue only when someone commissions it. |
| Dated review or reminder | A dated line on the issue or design it belongs to, or a one-time scheduled task. Never a new issue. |
| Cadence and trigger | The existing scheduler or workflow, linked to the instruction |
| Latest result and evidence | The existing status or operations view, linked to run history |
| Routine observations and historical results | Workflow run history or existing operational logs |
| Actionable failure, decision, or missing proof | A GitHub issue with an owner and observable closure evidence |

When migrating an issue-backed duty, switch its writer and verify a run at the
replacement destination. Verify that readers can reach the history and that
alerts still reach their owner. Link the replacement from the old issue, then
close it. For mixed records, keep the actionable outcome open with its
closing test and move recurring observations to their operational home.

## For agents

- **Create:** apply the closing test: before opening any issue, write the observable state that closes it.
  If you can't, leave it out of the issue backlog. Title words like “living”,
  “standing”, “ongoing”, “tracker”, “keep”, “always” or “from now on” can signal
  work without a finish. Give each work issue one kind and a plain title under
  [Reporting](../core/CONTRACT.md#reporting). Search for an open issue in the
  same failure family first and add the evidence there when one exists.
- **Automated reporters:** publish routine results to their operations source.
  When evidence calls for action, reuse one open issue per failure family.
  Distinct failures, especially security or privacy defects, get their own
  issue. A confirmed recurrence reopens the corresponding closed issue.
- **Fix issues:** close when the fix is merged and the first post-merge check,
  job or QA retest passes. A confirmed recurrence reopens the issue.
- **Waits:** open means actionable. If only a dated check remains and it is due
  within seven days, close as completed, add `waiting`, keep `p0` or `p1`, and
  post one [`Wait:` line](../integrations/wait-register/README.md#record-a-wait).
  A result comment removes `waiting` and a failure reopens the issue. For longer
  or undated waits, close with a reopen trigger in the comment and omit `waiting`.
- **Work and close:** follow [delivery roles](DELEGATION.md) for ownership and
  closure, and the contract for [holds](../core/CONTRACT.md#merge-authority)
  and [review findings](../core/CONTRACT.md#findings). Age, a count target or an
  unrelated green job never sets a hold or closes an issue.
- **Summary:** the existing collector or delivery sweep refreshes the summary
  through the REST API. In the existing classification report, list unclassified
  issues and name open issues that fail the closing test. Reuse the current
  operations surfaces and GitHub work state. Add no gate, ledger, or second work state.
- **Counting:** when asked for a count, state the repository's counting rule
  and account for every open issue as counted work (including unclassified
  records) or a legacy duty. List unclassified records by name.

## Consumer choices

Each repository names its work-kind labels, any legacy duty label, its
operations location, its role cards and runbooks, and the collector or sweep step that writes the summary
in its own `AGENTS.md` or linked guide. Loop Zero uses a separate PR
`hold` label for merge authority.
