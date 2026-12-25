---
name: verify-offline-run
description: Play the harness end to end with no game and no API key (scripted model, mock adapter), as CI's agent-smoke job does, and judge the transcripts with .github/scripts/check_run.py. Returns PASS or FAIL. Use for core changes (loop, env, actions, adapters, observation, policy, budget) and before merging anything that changes how a turn runs.
---

# verify-offline-run

Mirrors the `agent-smoke` job in `.github/workflows/ci.yml`. Costs nothing: the provider is
`scripted` and the adapter is the mock, both pinned on the command line. `--live` here only
lets the mock take irreversible actions; it does not attach to the game. Never change
`--adapter` or `--provider` in this skill: this PC has HOI4 installed and a key set.

## Commands (one Bash call; keys stripped in the same call)

```bash
cd <repo root>
unset HOI4_ADAPTER HOI4_LLM_PROVIDER ANTHROPIC_API_KEY OPENAI_API_KEY GOOGLE_API_KEY GEMINI_API_KEY
B=.venv/Scripts          # Linux: .venv/bin
OUT=runs/verify-$(date +%Y%m%d-%H%M%S)
$B/hoi4-harness doctor
for pack in none unconstrained minimal doctrine historical coach hybrid; do
  $B/hoi4-harness prompt --guidance "$pack" > /dev/null || echo "PROMPT FAIL $pack"
done
$B/hoi4-harness play --adapter mock --provider scripted --turns 30 --run-dir $OUT/direct
HOI4_OPERATIONAL_CONTROL=ai $B/hoi4-harness play --adapter mock --provider scripted --guidance hybrid --turns 30 --live --allow-all --run-dir $OUT/hybrid
$B/hoi4-harness eval --run-dir $OUT/eval
$B/python .github/scripts/check_run.py $OUT/direct $OUT/hybrid $OUT/eval
```

`runs/` is gitignored. Delete old `runs/verify-*` folders when done.

## Rubric

| # | Criterion | PASS when |
|---|---|---|
| 1 | doctor | exits 0 |
| 2 | prompt | every guidance pack prints, no `PROMPT FAIL` line |
| 3 | play | both `play` commands exit 0 |
| 4 | eval | exits 0 |
| 5 | transcripts | `check_run.py` exits 0: each run has `run_end`, >= 3 successful actions, <= 50% rejected, the clock advanced, >= 1 turn |
| 6 | runtime | whole block <= 2x the baseline in docs/agentic/baseline.md |
| 7 | spend | `grep -rho '"provider": "[^"]*"' $OUT \| sort -u` prints only `"provider": "scripted"`, and every `run_end` has `spend.usd` 0.0. Anything else is a hard FAIL and a stop |

## Output

```
verify-offline-run: PASS|FAIL
doctor PASS | prompt PASS (7/7) | play PASS | eval PASS | check_run FAIL
check_run: runs/.../direct/transcript.jsonl: only 1 successful actions (expected >= 3)
Fix next: <what in the diff most likely made the agent stop acting, with file:line>
```
