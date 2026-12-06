# Wait register

`lz-waits` reads open and closed issues labeled `waiting` in loop-zero,
IntelFlo, and host-config. Each entry takes its newest Wait line from a
repository writer, admin, or the loopzero App. GitHub holds the register.

```sh
uv tool install ./integrations/wait-register
lz-waits list
lz-waits list --json
lz-waits reopen-overdue --dry-run
lz-waits reopen-overdue
```

The last command posts a notice and reopens closed overdue or invalid issues,
keeping the label. Run one writer at a time. If reopening fails after posting,
a retry finds the existing notice and reuses it.

The CLI uses `gh api` against GitHub.com REST with the configured `gh` login
or a supplied `GH_TOKEN`. Use credentials with access to all three repos,
Issues read access for listing and dry runs, and Issues write access for
reopening. The loopzero App installation token on miki covers loop-zero and
IntelFlo. An access error or a list exceeding ten pages fails the command.

## Record a wait

When the remaining check is due within seven days, close the issue as
completed, add `waiting`, keep its priority label, and post exactly one Wait
line in a comment.

```text
Wait: due=2026-12-07T06:00Z; check=nightly import completes; owner=Watch; pass=record the successful run; fail=reopen
```

Use a UTC due time and plain values without semicolons. On pass, comment
starting with `Wait result: pass` and remove `waiting`. On fail, comment starting
with `Wait result: fail`, remove `waiting`, and reopen. Park longer or undated
waits by closing with a reopen trigger in the comment.
