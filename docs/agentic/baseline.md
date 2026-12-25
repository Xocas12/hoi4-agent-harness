# Baseline

Measured 2026-12-02 on `origin/main` at 5c0504b, Windows 11, Python 3.12.10, ruff 0.17.6,
pytest 9.2.0, fresh `.venv` in a worktree under C:/dev. Model keys unset for the offline runs;
`HOI4_LIVE_*` unset, so `tests/live/` skips. Nothing called a paid model.

## verify-code

| Check | Result | Time |
|---|---|---|
| `ruff check src tests` | PASS, 0 findings (512 .py files) | 0.2 s cold |
| `pytest -q` | PASS: 3974 passed, 37 skipped, 0 failed | 1189 s (19:49) |
| LLM SDK boundary grep | PASS, no lines | <1 s |
| core scope diff | n/a on main (empty) | <1 s |

CI on the same commit (run 46348495351, ubuntu, py3.12): 3908 passed, 103 skipped in 128 s.
Locally 66 more tests run (Windows-only paths) and the suite is ~9x slower. Rubric limits:
passed >= 3974, skipped <= 37, wall time <= 1784 s (1.5x).

## verify-offline-run

All PASS in 11 s total: doctor 0, 7/7 guidance prompts, direct and hybrid play 30 turns each
(41 ok / 0 rejected, 1936-01-01 -> 1936-07-29), eval 7 scenarios, `check_run.py` exit 0.
Only rejections: eval/recovery 5 of 59. Provider `scripted` in every record, `spend.usd` 0.0
in all 9 `run_end` records. Rubric limit: <= 22 s.

## verify-cost (scripted, mock; deterministic)

| Campaign / phase | wakes/mo | brief mean | median | max | prefix | turn msg |
|---|---|---|---|---|---|---|
| peacetime_1936_1939 / peacetime | 4.4 | 57 | 46 | 147 | 2102 | 286 |
| wartime_1939_1941 / peacetime | 4.3 | 66 | 54 | 123 | 2102 | 236 |
| wartime_1939_1941 / wartime | 4.4 | 74 | 57 | 257 | 2102 | 322 |

3 s for both campaigns. Billed tokens and cache hits are `--` on a scripted run; measuring them
needs a paid run (NO-GO without asking).

## Agent tooling

`python .claude/hooks/test_check_only.py`: PASS (9 allowed, 16 blocked, 3 scope cases).
`.claude/workflows/feature-leaf.js`: parses under node; control flow simulated with stub
agents (pass on round 2; stop after 3 FAILs; core routed out). Not run for real yet.
