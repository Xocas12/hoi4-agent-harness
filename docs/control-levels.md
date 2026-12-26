# Control levels: how much the LLM takes over from the game's AI (#641)

In `play-ai` an LLM country is an AI country (`is_ai = yes`). The game's AI runs it, vanilla or
an AI overhaul such as Expert AI, and the LLM takes over from that AI domain by domain. The
control profile says how far, per domain. It is set in one place, `--control`, and is
`src/hoi4_harness/control_profile.py`.

## Levels

| level | what the LLM does | what the AI does |
|---|---|---|
| `ai` | nothing: no tool, an order is refused, no patched copy is written | decides alone |
| `steer` | standing weights and targets (ai_strategy, focus weights, minimums, front orders) | decides within them |
| `decide` | the choice itself: exact orders carried by the mod as an effect, and the decision desk asks at each decision point | carries the choice out; where the mod has no exact gate (production factories, answers to requests) it still weighs it |
| `command` | as `decide`, carried by the command DLL as the UI's own command | nothing in that choice |

`command` needs `--command-dll`. Without it the domain stays on the mod's route, and the start
log says so.

## Domains

Only the levels a domain can honour are accepted. Anything else is refused with the levels it has.

| domain | ai | steer | decide | command |
|---|---|---|---|---|
| `strategy` | AI picks whom to court, contain, attack | `set_ai_directive`, `clear_ai_directives` | - | - |
| `focus` | AI picks every focus | `set_focus_path` (weights) | desk picks each focus; the pick gate makes it exact | - (CSetNationalFocusCommand not built) |
| `events` | AI answers | `answer_events` ahead in the plan | desk asks each expected window; exact | EventRoute (DLL); its layout is unconfirmed, so it posts only with `unproven=events` |
| `diplomacy` | AI runs it | `diplomacy_steer`, faction rules, peace aims, licences | exact acts (guarantee, embargo, recalls, faction) and the desk answers requests (steered) | DiplomacyRoute (DLL); unconfirmed, posts only with `unproven=diplomacy` |
| `politics` | AI runs laws, advisors, decisions | `steer_spending` | laws, advisors, decisions, buttons, occupation law | - |
| `research` | AI picks every technology | `steer_research` (first when a slot frees) | - (no exact research pick exists) | - |
| `doctrines` | AI picks grand and subdoctrines | - (no per-doctrine weight is offered yet) | `set_doctrine`: the doctrine taken, its experience charged | - (CUnlockGrandDoctrineCommand / CUnlockSubDoctrineCommand exist in 1.20, no route is built) |
| `production` | AI runs lines and market | `production_target`, `steer_production`, `steer_market` | also `add_production_line` and the desk's factory split (still weighed) | ProductionRoute (DLL): the lines are edited |
| `construction` | AI builds | building targets | `queue_construction`, `queue_province_building` | - |
| `templates` | AI designs templates | `steer_army` | `design_division_template`, `edit_template` | - |
| `projects` | AI runs special projects, designs, MIOs | which project next, MIO points | prototype options, `design_equipment`, MIO traits | - |
| `intelligence` | AI runs the agency | missions, operations, upgrades, ciphers | - | - |
| `navy` | AI runs the fleets | where and how they fight | - | - |
| `air` | AI runs wings and raids | missions by region, raids by country | - | - |
| `fronts` | AI draws plans and moves armies | `front_intent`, `set_front_order`, `set_ai_posture` | - | - |
| `micro` | no unit order | - | - | a front intent's move or pull back also orders the divisions one by one (DLL), with the front steering beside it; needs `fronts=steer` |
| `timing` | no clock tool (the harness holds the clock while the LLM decides, or the person owns it) | - | - | `game_clock` (DLL; only when the harness owns the clock) |

A `-` is a level the code cannot honour today.

## Presets

| preset | what the LLM owns |
|---|---|
| `advisor` | `strategy=steer`; every other domain is the AI's |
| `general` | `strategy=steer`, `fronts=steer` |
| `standard` | what play-ai did before profiles (the default): the five desk kinds at `decide`, every order tool offered, no command route, `micro=ai`, `timing=command` |
| `commander` | every domain at the highest level it has, `micro=command` included |

## Setting it

```
hoi4-harness play-ai --control general
hoi4-harness play-ai --control general,micro=command,production=decide
hoi4-harness play-ai --control-file profiles/my-control.json --control timing=ai
HOI4_CONTROL=advisor hoi4-harness play-ai ...
```

The file is JSON: `{"preset": "general", "levels": {"micro": "command"}, "unproven": ["events"],
"unpaired": false}`. A preset name first sets every level; each `domain=level` changes one.
Order: the file, then `--control` over it (`HOI4_CONTROL` when neither is given), then the old
flags. The resolved profile is printed at the start, written to `<run>/control.json` and passed to
every responder as `baked --control`.

The old flags still work and are folded in:

- `--decide kind=llm` raises the kind's domain to `decide`; `kind=game_ai` lowers it to `steer`
  (the plan's steering still applies, as it did). Kinds: focus, events, diplomacy, production,
  prototypes (the `projects` domain). `HOI4_DECISIONS` is read when no profile is given.
- `--command-route WORD` sets the word's domain to `command`: `production`, `events`,
  `diplomacy`, `fronts` (`micro`); `events-unproven` and `diplomacy-unproven` add `unproven`,
  `fronts-unpaired` adds `unpaired` (the pairing check's control arm).

`tests/test_641_control_profile.py` pins that the desk settings and route words a profile gives
are what the old flags gave.

## What the LLM sees

The planner's tools follow the profile: a domain at `ai` has no tool, `add_rule` lists only the
kinds the LLM owns, and an order in a domain it does not own is refused by the tool host with the
level it would need. `front_intent` follows `fronts`, `game_clock` follows `timing`. The system
prompt carries a "Who runs what" block: each domain the LLM owns with what its level does, and the
list the AI runs alone.

## Not covered

- A plan written under an earlier profile keeps its rules. Rules in a domain now at `ai` still
  run until the LLM drops them; the tool host only refuses new ones.
- One profile per session: every LLM country in a game gets the same one.
