# hoi4-agent-harness

Provider-neutral harness that lets an LLM play Hearts of Iron IV. The harness owns the
clock (pause, read, decide, apply, advance), a reflex layer handles non-decisions, and the
model wakes only at decision points. Python 3.10+, no runtime deps (vendor SDKs load lazily).
Details: README.md and docs/architecture.md.

## Commands

- Install: `pip install -e ".[dev]"`
- Lint: `ruff check src tests`
- Test: `pytest -q` (offline; `tests/live/` needs a game or key). Run tests on this PC, targeted, and leave the full suite to CI. Never use the x280 for this repo, tests included.
- Offline run (no key, no game): `hoi4-harness play --turns 20`
- Health check: `hoi4-harness doctor`; cost measurement: `hoi4-harness measure`
- CI (.github/workflows/ci.yml): ruff, pytest on py3.10 and 3.12, plus offline smoke runs.

## Rules

- Core modules (listed in docs/agentic/architecture-map.md: types, config, env, actions, adapter base/mock/composite, identifiers, agent loop/policy/budget/llm/memory/resume, observation) need a plan (plan mode) and review before editing.
- Leaf modules may be changed autonomously if `ruff` and `pytest` pass.
- Never import a vendor SDK outside `agent/llm/`.
- Do not run the game or paid-model runs without being asked.
- Never send clicks, keys or focus changes to any window, the game included. See docs/no-input.md.
- No em dashes, no emojis.

## Agentic docs

Workflows, loops and lessons live in `docs/agentic/`.

- Checks: `.claude/skills/verify-code` (leaf done), `verify-offline-run` and `verify-cost` (core).
  All offline; strip model keys in the same Bash call (this PC exports `ANTHROPIC_API_KEY`).
- Agents: `planner`, `implementer`, `reviewer` in `.claude/agents/`. The reviewer never edits
  code; a hook (`.claude/hooks/check_only.py`) enforces it.
- Leaf features: `/feature-leaf` (`.claude/workflows/feature-leaf.js`), max 3 review rounds.
  Core: docs/agentic/workflows/core-change.md, two human gates.
- Baseline numbers: docs/agentic/baseline.md. The full suite takes ~20 min on this PC (2 min on CI):
  run it once, at the end, and run only touched tests while iterating.
