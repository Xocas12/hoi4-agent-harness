---
name: verify-cost
description: Measure the cost drivers of hoi4-agent-harness offline (brief size in tokens and wake rate, peacetime vs wartime) with the scripted model on the mock, and compare them with the recorded baseline. Returns PASS or FAIL. Use for changes to observation/, agent/policy.py, agent/budget.py, prompts or guidance, anything that could make a real run cost more.
---

# verify-cost

Real dollars come from brief tokens x wakes. Both are measurable with the `scripted` provider
and the mock, so this check spends nothing. It does NOT measure billed tokens or cache hits:
`measure` prints `--` for those on a scripted run, and they need a paid run, which is a
NO-GO without asking the user first (see docs/agentic/loops.md).

## Commands (one Bash call, keys stripped)

```bash
cd <repo root>
unset HOI4_ADAPTER HOI4_LLM_PROVIDER ANTHROPIC_API_KEY OPENAI_API_KEY GOOGLE_API_KEY GEMINI_API_KEY
B=.venv/Scripts          # Linux: .venv/bin
OUT=runs/verify-cost-$(date +%Y%m%d-%H%M%S)
$B/hoi4-harness measure --campaign peacetime_1936_1939 --provider scripted --run-dir $OUT/peace
$B/hoi4-harness measure --campaign wartime_1939_1941  --provider scripted --run-dir $OUT/war
```

## Rubric

Compare with the numbers in docs/agentic/baseline.md ("verify-cost").

| # | Criterion | PASS when |
|---|---|---|
| 1 | Runs | both commands exit 0 and print the table |
| 2 | Prefix | `prefix` (system prompt, the biggest number) <= baseline + 5% |
| 3 | Turn message | `turn msg` per phase <= baseline + 10% |
| 4 | Brief size | `brief mean` per phase <= baseline + 10%, `max` <= baseline max + 20% |
| 5 | Wake rate | `wakes/mo` per phase <= baseline + 10% |
| 6 | Scripted only | footer says the run was scripted and `grep -rho '"provider": "[^"]*"' $OUT \| sort -u` prints only `scripted`; anything else is a hard FAIL and a stop |

The scripted mock is deterministic (two runs on 2026-12-02 gave identical tables), so any
change in these numbers comes from the diff, not noise.

A rise that the change intends (a richer brief on purpose) is PASS only if the report gives
the new numbers and the user's OK is recorded in the PR. Then update the baseline.

## Output

```
verify-cost: PASS|FAIL
peacetime brief mean 2,140 (baseline 2,100, +1.9%) PASS | wakes/mo 4.3 (4.3) PASS
wartime   brief mean 3,050 (baseline 2,600, +17%)  FAIL
Fix next: wartime brief grew 17%; the delta brief in observation/<file>.py:<line> now repeats <section>.
```
