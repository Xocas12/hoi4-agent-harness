# Workflow: feature (leaf)

For changes whose files are all `leaf` in docs/agentic/architecture-map.md (tactics/, micro/,
campaign/, eval/, domain helpers, GUIs, scripts). Script: `.claude/workflows/feature-leaf.js`
(run as `/feature-leaf <task>`). A loop is enough for a one-file fix (loops.md #2); use this
graph when the task needs a plan, a test and a separate review.

## Nodes

| Node | Runs it | Input | Output |
|---|---|---|---|
| plan | `planner` agent | task text, architecture-map.md | `docs/agentic/runs/<id>/plan.md`, scope leaf/core |
| scope gate | script | plan scope | continue if leaf; else stop: use core-change.md |
| implement | `implementer` agent | plan.md (+ review `Fix next` on retries) | edited files, touched tests green |
| verify + review | `reviewer` agent (runs verify-code, read-only hook) | diff, plan.md, baseline.md | PASS/FAIL + `Fix next`, a lessons.md line on FAIL |
| refresh graph | main session after the run | changed files | `graphify update .` (no tokens) |
| done | main session | review PASS | Xocas reads the diff; commit/PR only when asked |

Verify and review are one node on purpose: the reviewer runs the checks itself, so the maker
never grades its own output.

## Edges

- plan -> scope gate -> implement -> review (fixed order)
- review FAIL -> implement, with `Fix next`; at most 3 implement-review rounds
- 3rd FAIL -> stop, return the last review; nothing is committed
- planner `BLOCKED:` (needs a paid model, the game, or core) -> stop and ask
- review PASS -> refresh graph -> done

```mermaid
flowchart LR
  T[task] --> P[plan: planner]
  P --> G{scope leaf?}
  G -- core or BLOCKED --> X[stop: core-change.md / ask Xocas]
  G -- leaf --> I[implement: implementer]
  I --> R[verify + review: reviewer]
  R -- FAIL, round < 3 --> I
  R -- FAIL, round 3 --> F[stop and report]
  R -- PASS --> U[graphify update .]
  U --> D[done: Xocas reads diff]
```

## Caps

- 3 implement-review rounds (script counter), planner `maxTurns: 20`, implementer 40, reviewer 30.
- One full pytest run at a time on this PC (the reviewer runs it; the implementer runs only
  touched tests). Local baseline is ~20 min for the full suite vs 2 min on CI: see baseline.md.
