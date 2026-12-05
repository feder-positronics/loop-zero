# Staffing readings

Configure each consumer repository in its default-branch `health.toml`:

```toml
[staffing]
min = 30
max = 45
coordinator = "Lean"
```

Omitted bounds default to 30 and 45. A missing or invalid file produces an
unknown assessment and displays the default bounds. Set the coordinator to
enable notices. The reader reloads the supplied file every run. Fetch the
consumer's default-branch file before each scheduled invocation and pass the
local copy as `--config`.

Install with `uv tool install ./integrations/staffing` from the repository root.
Run `loopzero-staffing --repo OWNER/REPO --config PATH --fill PATH --caps PATH
--health PATH` to print a read-only JSON snapshot. Add `--output PATH` to
atomically persist a reading and use it as the previous reading on the next
invocation. Create the parent directory and use a separate output per repo.
Forward the non-null `notice` from the current invocation. The output file
also carries notice state across invocations. Delivery retries and feed
publication belong to the caller.

Fill evidence uses the latest line with limits, which can survive a failed
fill run. The reading reports its timestamp and age. Account totals cover the
whole census. The fill producer provides an IntelFlo subtotal and may supply
explicit repository names on run records. Agents left over from those counts
are unassigned. A repository with incomplete attribution has unknown staffing.
The quotas shown use computed caps where available, and optional fallback
caps have the age of the supplied file. Binding comes from fill, with
`waiting_prs` representing the fill queue-depth limit. Workflow-health delivery
is independent evidence and carries its own generation timestamp and age.
Either source may lag indefinitely when its producer stops.
