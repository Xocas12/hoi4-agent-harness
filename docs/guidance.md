# Guidance: how much to tell the model

The system prompt has two halves and only one of them is fixed.

**Mechanics** are fixed: what the tools are, what a turn is, what "unknown" in a
report means, what to do when an action is rejected. Remove that and the model
cannot operate the harness.

**Guidance** — how to actually play — is a file you swap. It is the most
interesting variable in this project. A model given no doctrine and a model given
a prescriptive checklist are two different experiments, and the harness should
not quietly decide which one you are running.

```bash
hoi4-harness prompt --guidance none            # see exactly what gets sent
hoi4-harness play   --guidance unconstrained
hoi4-harness play   --guidance ./my-doctrine.md
hoi4-harness play   --system-prompt ./whole-thing.txt   # replace everything
```

## Built-in packs

| Pack | What it says |
|---|---|
| `none` | Nothing. Form your own view of the game. |
| `unconstrained` | Play to win by any in-game means. Ahistorical, opportunistic, exploit-friendly. Explicitly not scored on restraint. |
| `minimal` | Three load-bearing mechanics facts, no strategy. |
| `doctrine` | Opinionated general advice. The default. |
| `historical` | Stay close to what the country actually did. |
| `coach` | A prescriptive numbered checklist, for smaller or weaker models. |
| `world-conquest` | The unattended campaign ([campaign.md](campaign.md)): the game's AI executes, the model is the grand strategist. Says who does what, how to sequence wars, how to pace the wakes. |
| `world-conquest-llm` | The independent campaign (`--control llm`, [campaign.md](campaign.md)): the model plays the country itself, nothing moves its divisions, so it says what the tool list gives and what to plan around. |
| `world-conquest-llm-hands` | The same campaign when the harness has the mouse (`campaign_input = "mouse"`, the default in llm mode): research and armies (orders, delegation) are in the tool list, each when its prerequisites hold. Picked automatically; falls back to `world-conquest-llm` when no mouse tool is live. |
| `rival` | Rival mode ([rival.md](rival.md)): the game's AI runs a country a person is not playing, the model steers it. Says to set slow standing orders because they run only in the person's pauses, and what the model can and cannot know. |
| `strategy` | A short index of the play guide below. Combine it: `--guidance rival+strategy`. |

They live in [`src/hoi4_harness/guidance/`](../src/hoi4_harness/guidance/) as plain
markdown. Copy one, edit it, point `--guidance` at it.

## The play guide: four levels, read when wanted

`strategy` used to put the whole guide in every prompt. It is now an index that says what each of
four levels covers, and the model opens what it wants:

| Level | What it holds |
|---|---|
| `basic` | how the systems work, five habits, what loses the game |
| `intermediate` | supply, air, divisions, battle plans, trade, research, energy |
| `advanced` | navy, intelligence, projects, industrial organisations, occupation, factions, designers |
| `expert` | doctrine mastery, ending wars, the game AI's weak spots, what changed since 1.17 |

It is reference. It gives no orders and no persona, it does not say what any country should do, and
the model may ignore it.

- **Reading it.** With tools: `read_guide` with `level`, `section`, both or neither
  ([action-schema.md](action-schema.md)). In `play-ai`: `look view=guide`, with `id` a level, a
  section title or `level:section`. With no level it lists the sections of the default one.
- **Default level.** `intermediate`. Change it with `guide_level` in a profile, `HOI4_GUIDE_LEVEL`,
  `--guide-level`, or in the settings window. It sets where a reader starts; every level stays open.
- **Numbers.** In the level files a verified number is written `{{35%|FACT_ID}}`, and `FACT_ID` is a
  row of [meta-verification-1.20.2.md](meta-verification-1.20.2.md) with its file and line. A line
  with any other number ends in `[opinion: whose]`. `tests/test_1032_guide_levels.py` checks both.
  After a patch run `python scripts/meta_verification.py --write`, read the diff, and fix the levels
  the tests name.
- **Mods.** Every number, opinion and country playbook is vanilla 1.20.2.1's and says so in the text
  the model reads. What a modded game gets is decided from what its mods override
  (`guidance/scope.py`), never from their names:

  | Playset | How it is recognised | What the model gets |
  |---|---|---|
  | vanilla | no mod but the bridge | everything |
  | small mod | anything between the two | everything, with a line that names the folders the mods change and says the playset's files win. A country's playbook only when no mod has its own start or focus tree for that country |
  | total conversion | two or more of `history/states`, `history/countries`, `common/national_focus` and `common/ideas` dropped by `replace_path`, or with half of the game's own files overridden | how the engine works, without numbers, opinions or playbooks. A section that describes files the mod changes (`[[files common/doctrines]]` under its title) is left out too, and the prompt says which |

  The same goes for the other built-in packs (`[[only vanilla modded]]` ... `[[/only]]`), the
  briefing, the `hoi4-strategy` skill and the economy check in the brief. Of 107 Workshop mods
  measured on 2026-12-27, 16 came out as conversions, KaiserreduX, Kaiserreich, The New Order, Old
  World Blues, Millennium Dawn and The Road to 56 among them. A mod known only by name is treated as
  a conversion.

  The other play-ai texts (system prompts, tool descriptions, `reference/`) go through
  `playset_text.py`, by the same three kinds: a vanilla sentence is left out in a conversion and
  marked as the base game's with a small mod, and a price or time from `common/defines` is the
  playset's own. A vanilla game's texts are not touched. A new sentence that states a vanilla fact
  goes into its `FACTS` table; `tests/test_1159_play_ai_vanilla_facts.py` fails when an entry no
  longer matches the text it is for.
- **DLC.** Text between `[[dlc Name]]` and `[[/dlc]]` is left out when the running game lacks that
  DLC. When the harness cannot tell, the text stays with a note saying which DLC it needs.
- **Claude Code.** `.claude/skills/hoi4-strategy` is generated from the same files:
  `python -m hoi4_harness.guidance --write-skill`.

Prompt size in characters (system prompt without tool schemas; about four to a token):

| Prompt | Before | After |
|---|---|---|
| the `strategy` pack alone | 71,809 | 2,247 |
| `rival+strategy` | 80,616 | 11,054 |
| `sovereign+strategy` | 77,345 | 7,783 |
| `world-conquest+strategy` | 80,236 | 10,581 |

The `read_guide` tool adds 544 characters of schema. The `play-ai` prompt never held the guide; it
gained one sentence (107 characters) that says where it is. The one-call briefing has no tool to
open a page with, so it still gets all four levels (66,627 characters).

## Choosing one

- **Benchmarking a model's game sense**: `none` or `minimal`. Anything more and
  you are benchmarking the doctrine you wrote.
- **Getting a small local model to play coherently**: `coach`, plus a narrowed
  action list. A 7B model with six actions and a checklist plays; the same model
  with sixteen actions and no scaffold flails.
- **Letting a strong model off the leash**: `unconstrained`, `--no-reflex`,
  `--allow-all`, `--live`. See [`profiles/unleashed.toml`](../profiles/unleashed.toml).
- **A comparison you can publish**: hold guidance fixed across models and say
  which pack you used. Guidance moves scores more than model choice does at the
  small end.

## In-game conduct is not constrained

The guidance layer coaches strategy; it does not police the agent. There is no
ban on ahistorical play, opportunistic wars, puppeting, mechanical exploits, or
anything else the game itself permits — `unconstrained` says so out loud, and the
other packs simply do not raise it.

The constraints that *do* exist are structural, and they are about the harness
being trustworthy rather than the agent being well-behaved:

- **Validation** — a call that does not match the schema is rejected with a
  reason, because a malformed call is a bug, not a strategy.
- **The confirmation gate** — irreversible actions are blocked in dry-run mode,
  and route through `confirm_hook` when live. Answer them yourself with
  `--confirm`, or turn the gate off with `--allow-all`.
- **Budget ceilings** — money, not morals.
