# Loops

Pick the simplest loop that works. Every loop has a trigger, a stop condition, a hard cap and
a failure rule. On failure: stop and report to Xocas. Never loop forever, never retry with a
paid model, never touch the live game.

## Primitives (checked 2026-12-02 against code.claude.com/docs and this session)

| Primitive | Exists | Notes that matter here |
|---|---|---|
| `/goal <condition>` | yes | After each turn a small fast model judges the condition from the transcript only (it runs no commands). No max-turn flag: a cap is a clause in the condition ("or stop after 8 turns") that the evaluator judges, so it is soft. Hard caps come from agent `maxTurns` and the workflow script's counter. Evaluator tokens are billed on top. Needs hooks enabled and a trusted folder. |
| `/loop [interval] [prompt]` | yes (bundled skill) | Runs while the session stays open. Stop it yourself or let it end. |
| `/schedule` | yes (bundled skill) | Cloud scheduled tasks (formerly routines). Uses plan usage. None created: see "Proposed" below. |
| Dynamic workflows | yes | `.claude/workflows/<name>.js`, run as `/<name>`, watched in `/workflows`. No mid-run user input, so a human gate means ending one workflow and starting the next. |
| Subagents | yes | `.claude/agents/*.md`. `tools` cannot scope Bash to patterns; a frontmatter `PreToolUse` hook does (see `.claude/hooks/check_only.py`). |

Version note: `claude --version` on PATH says 2.1.207, but this session loaded
`workflow-authoring`, which the docs say needs 2.1.248+. The desktop/IDE build is newer than the
npm CLI on PATH. Run `npm i -g @anthropic-ai/claude-code` before relying on the terminal CLI.

## Loops in use

| # | Task | Type | Trigger | Stop condition | Hard cap | On failure |
|---|---|---|---|---|---|---|
| 1 | One-off question or tiny edit | turn-based | a prompt | verify-code PASS (if code changed) | 1 prompt | report the FAIL lines |
| 2 | Fix a failing leaf test or lint error | goal-based | `/goal` (text below) | verify-code PASS | 8 turns in the condition; implementer `maxTurns: 40` | goal clears as impossible or cap hit: stop, post the last verify-code output |
| 3 | Leaf feature | workflow | `/feature-leaf <task>` | reviewer PASS | 3 implement-review rounds (script counter) | return FAIL with the last review; nothing is committed |
| 4 | Core change | workflow + 2 human gates | a prompt naming core paths | reviewer PASS + Xocas approves | 3 rounds per approved plan | stop at the gate; never self-approve |
| 5 | Watch my PR's CI | time-based, local | `/loop 5m` (text below) | all checks green or any red | 12 iterations (1 hour) | on red: stop and report the failing job and its log tail; do not push fixes |
| 6 | Refresh the graph after code changed | step, not a loop | end of loops 2-4 | `graphify update .` exits 0 | 1 run | report, do not retry |

Loop 2 condition (paste as is, fill the brackets):

```
/goal verify-code returns PASS for <test or file>: `ruff check src tests` exits 0 and
`pytest -q` shows 0 failed, run with model keys unset, and the output is shown in this
conversation. Only files under <leaf path> and tests/ change. Stop after 8 turns, or as soon
as the same failure repeats 3 times, and report the last output.
```

Loop 5 prompt:

```
/loop 5m Run `gh pr checks <n>`. If every check passed, say DONE and stop the loop. If any
failed, print the job name and the last 40 log lines (`gh run view --log-failed`), then stop
the loop. Do not edit, push or re-run anything. Stop after 12 iterations regardless.
```

## Proposed cloud schedules (NOT created; need Xocas's OK)

| Name | Cron | Does | Stop / cap | Cost note |
|---|---|---|---|---|
| weekly-offline-health | Mon 06:45 UTC | on `main`: verify-code + verify-offline-run; files one issue if FAIL, nothing if PASS | 1 run, 30 min, no code edits | plan usage only; no API key in the routine |
| weekly-cost-drift | Mon 07:00 UTC | verify-cost on `main`; comment on the open tracking issue only if any number moved > 10% | 1 run, 20 min | plan usage only |

Note: `.github/workflows/live-model.yml` already has its own weekly cron (Mon 06:17 UTC) and
would spend money if a provider key secret were set. On 2026-12-02 `gh secret list` is empty,
so it skips itself. Adding a key secret is a NO-GO without asking.

Both proposed schedules run read-only: they may open or comment on an issue, never push. Neither may set a
provider key, run `tests/live/` or dispatch `live-model.yml`.

## NO-GO without asking every time

- Anything that spends money: `--provider anthropic|openai|google`, `tests/live/` with
  `HOI4_LIVE_PROVIDER_TESTS=1`, dispatching `.github/workflows/live-model.yml`, a real key.
- The live game and the input driver (`--adapter` other than `mock`, `calibration.py`, lobby).
- Creating a cloud schedule.
