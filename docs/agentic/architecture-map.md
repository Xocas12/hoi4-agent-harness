# Architecture map

Source: graphify god nodes (GameState 476 edges, ActionCall 447, HarnessConfig 351, MockAdapter 174,
HOI4Env 174, ActionResult 168) plus docs/architecture.md. Paths are under `src/hoi4_harness/`.
`core` = many modules depend on it; humans review. `leaf` = nothing central depends on it; agents may iterate.

## Core

| Module | Reason |
|---|---|
| `types.py` | GameState, ActionCall, ActionResult, Observation: the top 3 god nodes, used everywhere. |
| `config.py` | HarnessConfig (351 edges) is threaded through every runner and builder. |
| `env.py` | HOI4Env: validation, confirm gate, action cap; rules that must not depend on the model. |
| `actions/` | Catalog, registry, validate: the entire action vocabulary the agent may use. |
| `adapters/base.py`, `adapters/mock.py`, `adapters/composite.py` | GameAdapter contract and the mock that most tests build on. |
| `identifiers.py`, `playset_files.py` | Playset id checks that gate every action. |
| `agent/loop.py`, `agent/policy.py`, `agent/budget.py` | Turn loop, wake rule (the cost model), hard spend ceilings. |
| `agent/llm/` | Provider-neutral Msg/ToolCall dialect; every model call goes through it. |
| `agent/memory.py`, `agent/resume.py` | Journal and crash-resume reconstruction from transcripts. |
| `observation/` | State to prompt text, full or delta; brief size drives cost. |
| `play_session.py`, `responder.py`, `baked.py`, `tools.py` | The play-ai session, the in-game responder, the baked plan's install and the model's tool host: every live game runs through them (#690). |
| `cmdchannel.py`, `world_file.py` | The command DLL's link into the running game and the world file every page reads: a mistake here posts a wrong order or misreads the game (#690). |

Count: 12 core groups.

## Leaf

| Module | Reason |
|---|---|
| `adapters/` (rest: logtail, savegame, screen, input_driver, ocr, ui_scripts, headless, channels...) | Game bridges, each swappable behind GameAdapter. Input driver touches the live game: check by hand. |
| `agent/advisor.py`, `hybrid.py`, `prompts*`, `errors.py` | Optional agent modes and prompt text. |
| `campaign/` | Campaign runner, saves, the game launch; consumers of the core. |
| `tactics/`, `micro/` | Combat controllers and trained micro model; self-contained benches. |
| `eval/`, `bench.py`, `calibration.py`, `memory_probe.py` | Scenario scoring and measurement. |
| `rival/`, `coop.py`, `handover.py`, `mailbox`-style `inbox.py`, `chat*.py` | Multiplayer and co-op layers. |
| `modcontext/`, `modgen.py`, `bridge_check.py` | Mod bridge tooling. |
| `auto/`, `guidance/`, `skills.py`, `briefing.py`, `review.py`, `replay.py` | Guidance, automation and reporting features. |
| Domain helpers: `armies, battles, airsup, economy, supply, techtree, regions, mapdata, mapcamera, world*, losses, intel, targets, missions, ...` | Game-domain logic feeding briefs or reflexes. |
| `fake*.py` | Test doubles (FakeGame is a hub inside tests, not product code). |
| `*_gui.py`, `setup_*.py`, `settings_*.py`, `cli.py`, `home.py` | UI and entry points. |
| `scripts/`, `bench/`, `examples/`, `tests/` | One-off scripts, benches, tests. |

Leaf groups: 12 listed rows (all remaining modules, except those named under Core: `world_file.py` is core although `world*` matches it).

Caveat: `cli.py` (main, build_parser, build_env) is a high-degree hub in the graph but is an entry point, so treated as leaf; revisit if build_env gains callers.
