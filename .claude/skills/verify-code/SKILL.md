---
name: verify-code
description: Check a code change in hoi4-agent-harness against the repo's rubric (ruff, offline pytest, LLM SDK boundary, core/leaf scope) and return PASS or FAIL with actionable feedback. Use after any edit under src/ or tests/, before review, and as the stop condition of every fix loop.
---

# verify-code

Leaf "done" = this skill returns PASS. Core changes also need verify-offline-run (and
verify-cost when the change touches observation/, agent/policy.py, agent/budget.py or prompts).

## Safety first

Every command below is offline. Run them with the model keys removed so nothing can reach
a paid provider by accident (this PC has `ANTHROPIC_API_KEY` set). Each Claude Bash call
is a fresh shell, so put the `unset` in the same call as the command it protects:

```bash
unset HOI4_LLM_PROVIDER ANTHROPIC_API_KEY OPENAI_API_KEY GOOGLE_API_KEY GEMINI_API_KEY; <command>
```

Never run `tests/live/`, `.github/workflows/live-model.yml`, `--provider anthropic|openai|google`,
or anything that drives the game or the input driver.

## Commands (run in order, one at a time)

```bash
cd <repo root>
.venv/Scripts/ruff check src tests                      # 1. lint (Linux: .venv/bin/ruff)
.venv/Scripts/pytest -q -p no:cacheprovider --durations=10   # 2. offline suite
# 3. LLM SDK boundary: must print nothing
grep -rnE "^\s*(import|from) (anthropic|openai|google\.genai|google import genai)\b" src/hoi4_harness \
  | grep -v "src/hoi4_harness/agent/llm/"
# 4. scope: which core paths did this branch touch?
git diff --name-only origin/main...HEAD -- \
  src/hoi4_harness/types.py src/hoi4_harness/config.py src/hoi4_harness/env.py \
  src/hoi4_harness/actions src/hoi4_harness/adapters/base.py src/hoi4_harness/adapters/mock.py \
  src/hoi4_harness/adapters/composite.py src/hoi4_harness/identifiers.py \
  src/hoi4_harness/playset_files.py src/hoi4_harness/agent/loop.py \
  src/hoi4_harness/agent/policy.py src/hoi4_harness/agent/budget.py \
  src/hoi4_harness/agent/llm src/hoi4_harness/agent/memory.py \
  src/hoi4_harness/agent/resume.py src/hoi4_harness/observation
```

Locally, run only the touched tests (`pytest -q tests/test_<area>*.py`): the full suite takes
~20 min on this PC but ~2 min in CI. The full-suite result comes from CI on the pushed branch
(user decision 2026-12-02; the repo is public, so Actions minutes are free):

```bash
gh pr checks <PR> --watch --fail-fast   # the "tests (py3.10)" and "tests (py3.12)" jobs must pass
```

If the change is not pushed yet, PASS is provisional: say "local touched tests green, CI pending".
Run the full suite locally only when CI is unavailable, and say so in the report.

## Rubric

| # | Criterion | PASS when |
|---|---|---|
| 1 | Lint | `ruff check src tests` exits 0 ("All checks passed!") |
| 2 | Tests | 0 failed, 0 errors |
| 3 | Test count | passed >= baseline passed (docs/agentic/baseline.md), unless the diff deletes tests and says why |
| 4 | Skips | skipped <= baseline skipped (a new skip hides a failure) |
| 5 | Runtime | suite wall time <= 1.5x baseline; else report the slowest 10 from `--durations` |
| 6 | SDK boundary | command 3 prints nothing |
| 7 | Scope | command 4 prints nothing for a leaf task. Any output means this is a core change: FAIL for a leaf workflow, route to docs/agentic/workflows/core-change.md |
| 8 | New behaviour is tested | the diff adds or changes at least one test under tests/ that fails without the change (state how you know) |

Rules 1, 2, 6 and 7 are hard. Rules 3, 4, 5 and 8 FAIL unless the report explains the exception.

## Output

```
verify-code: PASS|FAIL
1 lint      PASS  (0 findings)
2 tests     FAIL  2 failed: tests/test_x.py::test_y (AssertionError: ... line 41)
3 count     PASS  N passed (baseline M)
...
Fix next: <one line per FAIL: file, line, what to change>
```

Feedback must name the file and line and the smallest change that would fix it. Do not
say "tests fail"; say which test, the assertion, and the likely cause.
