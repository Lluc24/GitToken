# GitToken: estimates the LLM tokens developers spent through coding agents, from GitHub commits.

## Layout
- Monorepo: backend, frontend, supabase. Read the AGENTS.md of every directory you touch.
- Full rationale, only if a rule is unclear: docs/CODING_RULES.md.

## Rules
- Validate untrusted input once, at the boundary, into typed domain values. Interior code trusts
  its types: no None/isinstance/hasattr checks, no impossible branches.
- Make invalid states unrepresentable: frozen dataclasses, enums, branded types. No raw dicts/JSON
  past the boundary, no Optional after validation.
- Fail loud: never catch to return None or a default, never swallow or log-and-continue. Errors
  propagate to the layer that can act.
- No guard returns: never `if not x: return None` up front. Write `if x:` around the work and put
  the single `return None` last.
- Start simple: make it work in the simplest shape first. Add a layer, queue, table or abstraction
  only when concrete code needs it. Dependencies point inward only. No production data yet: break
  things freely, remove unused code through every layer, keep nothing for compatibility.
- One function, one job. Names say what it is, with units (`retry_delay_seconds`). Booleans are
  predicates. No abbreviations except id, url, db.
- No AI slop: comments default to zero (only why, Pre/Post contracts, references; no narration,
  TODO excuses or commented-out code). Smallest diff that solves the task. No unrequested files,
  abstractions, fallbacks, docs, summaries or emoji.
- Agent files: ≤ 30 lines of ≤ 100 bytes; a `#` title, then `##` Layout, Rules, Workflow only.
- No tests: do not write or add any.

## Workflow
- Before committing: `make check` passes. Never push to main: branch and PR per CONTRIBUTING.md.
  Never commit secrets. PR body: a one-line summary, What, Why; plain English, ≤ 15 lines. UI
  changes add before/after screenshots at xs, sm, md, lg and xl widths, outside the 15 lines.
