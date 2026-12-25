# Workflow: change to core

For any task that touches a `core` path (types, config, env, actions/, adapters base/mock/
composite, identifiers, playset_files, agent loop/policy/budget/llm/memory/resume,
observation/). Two human gates. Not a single dynamic workflow: workflows take no mid-run input,
so each gate ends one step and Xocas starts the next.

## Nodes

| Node | Runs it | Input | Output |
|---|---|---|---|
| plan | main session in plan mode, or `planner` | task, architecture-map.md | plan.md with core paths, tests, risks, cost impact |
| human approval | Xocas | plan.md | "approved" (or edits) in the conversation |
| implement | `implementer` (told the plan is approved) | plan.md | edited files, touched tests green |
| verify + review | `reviewer` | diff, plan.md, baseline.md | verify-code + verify-offline-run (+ verify-cost when observation/, policy, budget, prompts change) |
| human review | Xocas | diff + review report | merge decision |
| refresh graph | main session | changed files | `graphify update .`; update architecture-map.md if a module's role changed |

## Edges

- plan -> human approval (wait; no implementation before "approved")
- approval rejected -> plan (max 2 re-plans, then stop and talk)
- approved -> implement -> review
- review FAIL -> implement, max 3 rounds; 3rd FAIL -> stop and report
- review PASS -> human review -> (merge by Xocas) -> refresh graph
- Any step that needs a paid model, `tests/live/` or the game -> stop and ask

```mermaid
flowchart LR
  T[task] --> P[plan: plan mode / planner]
  P --> H1{Xocas approves?}
  H1 -- no, re-plan < 2 --> P
  H1 -- no, 2nd time --> S[stop and discuss]
  H1 -- yes --> I[implement: implementer]
  I --> R[review: verify-code + offline-run + cost]
  R -- FAIL, round < 3 --> I
  R -- FAIL, round 3 --> F[stop and report]
  R -- PASS --> H2{Xocas reviews diff}
  H2 -- changes --> I
  H2 -- merge --> U[graphify update . + map]
```

## Caps

- 2 re-plans, 3 implement-review rounds per approved plan.
- verify-offline-run and verify-cost are required here, not optional.
- No cost check with a real model unless Xocas asks for one in this run.
