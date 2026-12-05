# Docs

Start with [ARCHITECTURE.md](ARCHITECTURE.md) for the current architecture,
ownership and documentation upkeep routine, then the top-level files for delivery
and setup.

- [../README.md](../README.md) — what loop-zero is, its commands, adoption.
- [../SETUP.md](../SETUP.md) — prerequisites, install from a SHA, connect agent
  skills, configure API keys, verify local setup, and first run.
- [../workflow.example.toml](../workflow.example.toml) — annotated config.
- [../core/CONTRACT.md](../core/CONTRACT.md) — the delivery rules.
- [../core/CREDENTIALS.md](../core/CREDENTIALS.md) — default API-key lookup,
  local storage, rotation, and CI/production boundaries.
- [../core/HANDOFF.md](../core/HANDOFF.md) — task file and PR body template.
- [../core/skills/](../core/skills) — core skills; the [index](../core/skills/README.md#skill-routing) names the
  entry skills.
- [../integrations/](../integrations/) — optional vendor integration skills.
- [MODULES.md](MODULES.md) — contributor module map.
- [DELEGATION.md](DELEGATION.md) — handoffs, team roles, liveness, retros,
  model selection, briefs and delegate verification.
- [WORKFLOW.md](WORKFLOW.md) — plain-language diagrams: idea to merged, review
  budget, who does what.
- [hub/loop-zero-hub.html](hub/loop-zero-hub.html) — offline interactive
  concepts &amp; architecture hub (readiness simulator, review-budget stepper,
  trust layers, roles).

  ![loop-zero interactive concepts and architecture hub preview](hub/loop-zero-hub.png)
- [MERGIFY.md](MERGIFY.md) — optional Mergify queue setup, protection and
  recovery.
- [BACKLOG.md](BACKLOG.md) — readable-backlog convention: two issue kinds and an
  unclassified count, one to-do number, a pinned summary and a short next-up list.
- [CODE-HEALTH.md](CODE-HEALTH.md) — code-health convention: recurring audits,
  new-finding comparison, confidence tiers and commissioned cleanup.
- [T3-UPSTREAM.md](T3-UPSTREAM.md) — event-triggered T3 Code/Orchestrator reading,
  version-aware source verification, ownership and bounded adoption.
- [../models.toml](../models.toml) — current model/effort preferences and category defaults.
