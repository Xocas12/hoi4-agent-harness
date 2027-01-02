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

`command` needs the command DLL. play-ai builds it by default on Windows when it launches the
game (`--no-command-dll` or `HOI4_COMMAND_DLL=off` turns it off, docs/play-ai.md). Without it the
domain stays on the mod's route, and the start log says so.

## Domains

Only the levels a domain can honour are accepted. Anything else is refused with the levels it has.

| domain | ai | steer | decide | command |
|---|---|---|---|---|
| `strategy` | AI picks whom to court, contain, attack | `set_ai_directive`, `clear_ai_directives` | - | - |
| `focus` | AI picks every focus | `set_focus_path` (weights) | desk picks each focus; the pick gate makes it exact | FocusRoute (DLL, #725): the pick posted as `CSetNationalFocusCommand`, the window's own command; its layout is unconfirmed, so it posts only with `unproven=focus` |
| `events` | AI answers | `answer_events` ahead in the plan | desk asks each expected window; exact | EventRoute (DLL); its layout is unconfirmed, so it posts only with `unproven=events` |
| `diplomacy` | AI runs it | `diplomacy_steer`, faction rules, peace aims, licences | exact acts (guarantee, embargo, recalls, faction) and the desk sets standing answers to requests: decisive for a sender the AI runs (#1028), off for a person's requests, whose screen would show them (#1042) | DiplomacyRoute, and `answer_request` for a person's requests ([person-requests.md](person-requests.md), HeldRequestRoute: the DLL holds the AI's answer to the person's requests and the LLM's is posted by the popup's command, #1294) (DLL); each command posts without `unproven=diplomacy` once it was seen live ([live-projects-requests.md](live-projects-requests.md)) |
| `politics` | AI runs laws, advisors, decisions | `steer_spending` | laws, advisors, decisions, buttons, occupation law | - |
| `research` | AI picks every technology | `steer_research` (first when a slot frees) | - | ResearchRoute (DLL, #1089): `set_research` posted as `CSetResearchCommand`, the research screen's own command: a technology in the slot named or the first empty one; no mod route exists; seen live on 2026-12-30 ([research-commands.md](research-commands.md)) |
| `doctrines` | AI picks grand and subdoctrines | `steer_doctrine`: more, much_more, only, forbid or clear on one doctrine's `ai_will_do` (steer_patch kind `doctrine`) | also `set_doctrine`: the doctrine taken at once, its experience charged (cost reductions not applied) | DoctrineRoute (DLL, #725): `set_doctrine` posted as `CUnlockGrandDoctrineCommand` / `CUnlockSubDoctrineCommand`, the officer corps screen's commands, at the screen's cost with reductions; unconfirmed, so it posts only with `unproven=doctrines` |
| `production` | AI runs lines and market | `production_target`, `steer_production`, `steer_market` | also `add_production_line` and the desk's factory split (still weighed) | ProductionRoute (DLL): the lines are edited; with `unproven=production` also `set_line_factories`, `move_line`, `close_line` (#1348, not seen live) |
| `construction` | AI builds | building targets | `queue_construction`, `queue_province_building` | - |
| `templates` | AI designs templates | `steer_army` | `design_division_template`, `edit_template`: in the plan before launch only | TemplateRoute (DLL, #1233): `set_template` posted as the division designer's own save, at its full price ([template commands](template-commands.md)); unconfirmed, so it posts only with `unproven=templates` |
| `trade` | AI buys what is short | - | - | TradeRoute (DLL, #1244): `trade_resource` posted as `CCreateTradeCommand`, the trade screen's own command: buy from a named country, change or end a deal; refused from the save when the screen would refuse; the game's AI trades beside it and may cut a purchase; no mod route exists; unconfirmed, so it posts only with `unproven=trade` ([trade commands](trade-commands.md)) |
| `projects` | AI runs special projects, designs, MIOs | which project next, MIO points | prototype options, `design_equipment`, MIO traits | ProjectRoute (DLL, #1020, #1292, #1295): `start_special_project`, `assign_scientist`, `remove_scientist`, `cancel_special_project`, `recruit_scientist` and `dismantle_facility` posted as the projects screen's own commands at its cost, and `share_facility`, `lend_scientist`, `recall_scientist` (#1328) as the faction screen's, refused from a fresh save with the reason when they cannot pass (skill, points, parents, conditions, facility, political power); from an order that changes a facility until the LLM's start shows in a save the game's AI is held off that country's facilities (#1293: 30 game days at most, prototype rewards still picked); no script effect starts a project, so there is no mod fallback; each order is offered without `unproven=projects` once it was seen live ([live-projects-requests.md](live-projects-requests.md)) |
| `intelligence` | AI runs the agency | missions, operations, upgrades, ciphers | - | SpyRoute (DLL, #1075, #1076, docs/intelligence-commands.md): `run_agency`, `hire_operative`, `dismiss_operative`, `set_operative_mission`, `run_decryption`, `prepare_operation`, `crew_operation`, `launch_operation`, `cancel_operation`, `change_operation` posted as the intelligence screen's own commands, refused from the save when the screen would refuse; the game's AI is held off that country's spies meanwhile (#1074) and the steers are taken away; confirmed command by command in rig runs P8b, P8 and P8R (2026-12-30 and 31), and what no run has shown is not offered |
| `navy` | AI runs the fleets | where and how they fight | - | AirNavyRoute (DLL, #1084): `fleet_order` (mission, sea regions, engagement, repair, home base, move) posted as the navy screen's commands, refused from the save when the screen would refuse; a mission is paired with `naval_mission_priority` and stands against the AI's undo (re-posted at most once per 5-day AI cycle, dropped and reported after 3 undos); unconfirmed, so it posts only with `unproven=navy`, and only the actions that can post are offered (#1248, docs/air-navy-commands.md) |
| `air` | AI runs the air wings | missions by region | - | AirNavyRoute (DLL, #1084): `wing_order` (mission, region, rebase, day or night, aggressiveness, split, disband) posted as the air screen's commands, refused from the save when the screen would refuse; a mission or region is paired with `air_mission` and stands against the AI's undo (re-posted at most once per 4-day AI cycle, dropped and reported after 3 undos); unconfirmed, so it posts only with `unproven=air`, and only the actions that can post are offered (#1248, docs/air-navy-commands.md) |
| `raids` | AI plans, launches and cancels raids and nuclear strikes | `raid_priority`: the AI's raids weighted by target country | - | RaidRoute (DLL, #1023): `plan_raid`, `launch_raid`, `cancel_raid` posted as the raids screen's commands (`CCreateRaidCommand`, `CExecuteRaidCommand`, `CCancelRaidCommand`), refused from the save when the screen would refuse; no mod route exists; confirmed live (#1114, #1218), so it posts under the default profile, and the game's raid AI is held for the country while the harness runs. The game's raid AI still runs beside it (docs/raid-commands.md) |
| `fronts` | AI draws plans and moves armies | `front_intent`, `set_front_order`, `set_ai_posture` | - | - |
| `micro` | no unit order | - | - | a front intent's move or pull back also orders the divisions one by one (DLL), with the front steering beside it; needs `fronts=steer` |
| `timing` | no clock tool (the harness holds the clock while the LLM decides, or the person owns it) | `game_clock` status and `set_speed` only: no pause (#854) | - | `game_clock` (DLL; only when the harness owns the clock and `pause` allows it) |

A `-` is a level the code cannot honour today.

## Presets

| preset | what the LLM owns |
|---|---|
| `advisor` | `strategy=steer`; every other domain is the AI's |
| `general` | `strategy=steer`, `fronts=steer` |
| `standard` | what play-ai did before profiles: the five desk kinds at `decide`, every order tool offered, no command route, `micro=ai`, `timing=command` |
| `commander` | every domain at the highest level it has, `micro=command` included (#814) |

With no `--control`, `--control-file` or `HOI4_CONTROL`, play-ai runs `commander,micro=ai` (#1046):
the LLM keeps every domain, but the game's AI moves single divisions. `front_intent` is still
offered (the fronts stay the LLM's) and its text promises no unit orders. `--control commander`
gives the LLM unit micro as well. A session's profile is written whole, every level named, so a
session started before keeps the micro level it recorded.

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
flags; with none of them, `commander,micro=ai`. The resolved profile is printed at the start, written to `<run>/control.json` and passed to
every responder as `baked --control`.

The old flags still work and are folded in:

- `--decide kind=llm` raises the kind's domain to `decide`; `kind=game_ai` lowers it to `steer`
  (the plan's steering still applies, as it did). Kinds: focus, events, diplomacy, production,
  prototypes (the `projects` domain). `HOI4_DECISIONS` is read when no profile is given.
- `--command-route WORD` sets the word's domain to `command`: `production`, `events`,
  `diplomacy`, `projects`, `fronts` (`micro`); `events-unproven` adds `unproven`
  (`diplomacy-unproven`, `projects-unproven` and `research-unproven` add it for what has not been seen live),
  `fronts-unpaired` adds `unpaired` (the pairing check's control arm).

`tests/test_641_control_profile.py` pins that the desk settings and route words a profile gives
are what the old flags gave.

## The AI filter (#1275, #1459)

`aifilter=navy` and `aifilter=air` (`"aifilter": ["navy"]` in the control file) keep the game's AI
off the fleets and wings the LLM ordered, through the command DLL. The `commander` preset has it
on for both, each while its level is `command`; `aifilter=off` (`"aifilter": false` in the control
file) turns it off, and the other presets leave it off unless it is named. Units the LLM has not
ordered stay with the game's AI, and the ordered ones go back to it on `release`, while the LLM is
offline and when the harness stops. See [ai-filter.md](ai-filter.md).

## Pausing: one setting (#854)

Who may pause the game is one setting, `pause`, beside the levels. It covers both things that can
stop the game: the harness's clock holds while an LLM country decides, and the LLM's own
`game_clock` tool (with `timing`). Say it in the profile (`--control commander,pause=own`,
`HOI4_CONTROL=pause=off`, `"pause": "own"` in the control file) or on the command line
(`play-ai --pause own`, `baked --pause own`; `--clock-hold` is the older name of the same flag and
wins over the profile, as `--pause` does).

| `pause=` | the harness holds the clock | the LLM's `game_clock` |
|---|---|---|
| `auto` (the default) | with a person in the game: never. Unattended: as `urgent` | with a person in the game: not offered. Unattended: as `timing` says |
| `off` | never | status and `set_speed` only (no pause, no resume) |
| `urgent` | only for an urgent alert, capped (20 s) and on a budget (5% of the wall time), [speed5.md](speed5.md) | as `timing` says |
| `own` | as `urgent`, but only for an urgent alert about the country itself: a war on it, a bomb on its own state, a landing in it, its core lost, its capitulation. An ally's or a third country's emergency still gets its urgent turn, with the game running | as `timing` says |
| `all` (`pause`) | every planning turn and desk question; `slow` is the same at speed 1 | as `timing` says |

`timing` then says what the LLM may do where `pause` lets it: `ai` no tool, `steer` status and
`set_speed`, `command` pause and resume too. A person "in the game" is a person tag (`--me`,
`--player`), whoever owns the clock: with `--clock harness` and `--me` (a rehearsal) the default
holds nothing, so a rehearsal that wants the speed-5 holds says `--pause urgent`. Where a person
owns the clock (`--clock player`, the default when a person plays) nothing of the harness can touch
it, whatever `pause` says.

`hoi4-harness control` prints the setting and what it means with and without a person
(`--pause MODE` to try one; `--json` gives `pause` and `pausing`). The start log of each responder
prints the same line for its own game.

## Pace: the speed of a game nobody plays (#1567)

With nobody playing a country, `pace=auto` (the default) lowers the game speed while an LLM country
is behind and raises it again once all keep up. Say it in the same places as `pause`: `--pace
auto|off` on `play-ai` and `baked`, `pace=off` in `--control` or `HOI4_CONTROL`, `"pace": "off"` in
the control file. The setup window has no field for it, as a game started from it always has a
player. `off` never changes the speed.
With a person playing a country, or a clock a person owns, it does nothing whatever it says.

| the countries at war with something to decide | one of them slows the game | the median of them all slows it |
|---|---|---|
| age of the save their picture of the world is from | over 7 game days | over 3 |
| age of the save their pages are from | over 30 | over 10 |
| a planning turn that is wanted and not finished | over 15 | |

The median is taken over the last 2 to 3 minutes. A delay is wall time, so an age in game days grows
with the speed: in war the game goes a step faster only when those ages would stay within the same
limits at the faster speed (#1579).

In peace, or when nothing called for a planning turn in the last 10 game days, only very old
pictures count (over 45 game days, pages 90).

- A war begins at the slowest speed expected to run at 130 game days an hour or more. The rules
  above take over once every country at war has read a newer save and has its pages (10 minutes at
  the longest). In peace a game begins at the speed it was given (#1614).
- One speed below that (speed 1, about 70 game days an hour) is used at that start, and in war for 1
  to 3 minutes when a country's picture is expected to be over 7 game days old before its next one.
  Only while the whole run, holds included, still averages 150 game days an hour by projection; the
  log says when it does not. The totals give the share of the time spent so (#1618).
- It changes the speed (1 to 5) through the command DLL, never with a pause, and does nothing while
  a clock hold stands.
- It goes down to the highest speed expected to be slow enough, but not to one expected to run
  under 130 game days an hour, but for the stretches above. What a speed will give is worked out from the pace of the game being
  played, so a slow PC is slowed less, or not at all. It goes up one step at a time (in
  peace after a minute in which every country kept up), and waits longer after a step that had to
  be taken back.
- A country that is stopped, offline or has capitulated is not waited for, nor is a figure that has
  not moved for 10 running minutes. The log says so.
- A speed set with `hoi4-harness clock speed N`, or by an LLM's `game_clock`, is the new top speed.
  A speed changed in the game by somebody watching is left alone from then on, until
  `hoi4-harness clock speed N`.
- One responder of the session does this; another takes over when it stops, and the last one puts
  the top speed back. The log and `python -m hoi4_harness.speed5` give the pace, the time below the
  top speed with its reasons, for each speed the median and worst ages, and the seat
  file writes that failed.

A soak keeps its `--speed` (`-- --pace auto` turns this on); `--strict` runs the defaults.

## What the LLM sees

The planner's tools follow the profile: a domain at `ai` has no tool, `add_rule` lists only the
kinds the LLM owns, and an order in a domain it does not own is refused by the tool host with the
level it would need. `front_intent` follows `fronts`, `game_clock` follows `timing`. The system
prompt carries a "Who runs what" block: each domain the LLM owns with what its level does, and the
list the AI runs alone.

## AI mods underneath (Expert AI and others)

The AI underneath is whatever the playset loads. An AI mod runs the LLM country too, since it is
`is_ai = yes`. At the start of a session each responder reads `dlc_load.json`, finds the AI mods
(Expert AI, Better AI, Smarter AI by Workshop id; any other whose descriptor name or tags say
"Expert/Better/Smarter/Enhanced AI" or "AI overhaul") and prints, per domain the mod touches, how
it meets the profile (`src/hoi4_harness/ai_mods.py`). `hoi4-harness control --control <spec>
[--user-dir PATH]` prints the same report without starting anything.

The mod reaches a domain in two ways, and they meet the LLM differently:

| mod works by | level `ai` | `steer` | `decide` / `command` |
|---|---|---|---|
| weights (`ai_strategy`, plans, `ai_focuses`, `ai_templates`, `ai_equipment`, `ai_will_do`) | the mod decides; llm_bridge writes no copy there | llm_bridge's `ai_strategy` blocks (scoped to LLM countries by their flags) add to the mod's; directives and postures get the strong weights | the exact route bypasses its weights (pick gate, event gate, effects, DLL) |
| scripts (scripted effects from on_actions, gated on `is_ai = yes`) | the mod decides | its scripts act beside the LLM's weights | **contested**: its scripts still act for the LLM country and may double or undo the LLM's orders; reported as `CONTESTED` |

What llm_bridge does to coexist:

- **No copy where the AI decides.** steer_patch writes patched copies of focus, event, decision,
  continuous focus, ability and scripted diplomatic action files, and strategy plan files. Each
  kind belongs to a domain (focus and continuous: focus; event: events; decision: politics;
  ability: fronts; diplo: diplomacy; doctrine: doctrines; strategy plans: focus at `decide`). A domain at `ai` gets no
  copy, and an install drops a copy written earlier, so the AI mod's own files stand.
- **Layered copies where the LLM steers or decides.** A copy is made from the playset as the game
  loads it, so with the AI mod enabled it is the mod's file plus the gates.
- **Load order.** llm_bridge must load after the AI mod (play-ai puts it last). A report line
  `LOAD ORDER` names an AI mod that loads after it: that mod's files then win over the copies and
  the gates in them do nothing.
- **Strong weights.** With an AI mod underneath and `strategy` or `fronts` steered, the mailbox
  config (`llm_bridge_mb_config`, run daily by every harness country) sets
  `llmb_strong_directives`, so the directive and posture blocks add 10,000
  (`modgen.STRONG_BOOST`) next to the mod's 500 to 50,000. Without an AI mod it is left alone.

Expert AI 5.0 as installed (Workshop 741805475, read only): `supported_version` 1.20.1.0, a
dependency on "Enough On Our Hands 2.0", no `replace_path`. It ships files in 15 of the 17 domains;
its scripts act in focus, diplomacy, politics, research, production, construction, templates,
intelligence, navy and fronts.

### Conflicts that cannot be resolved here

- **Expert AI's scripts have no per-country switch.** Its modules (construction, laws, political
  power and XP spending, attaches, volunteers, lend-lease, research slots, MIO design teams,
  military operations) run for every `is_ai = yes` country from its on_actions
  (`EAI_UPDATE_effects.txt`). The only flags that skip anything are its configuration screen's
  (`EAI_player_is_configuring_this_country` skips its focus setup at start). Turning a module off
  for the LLM country would mean overriding its scripted effect files, which llm_bridge does not do.
  So in a domain where it acts by script, `decide` and `command` are contested: the report says
  so, and the choice is the person's (leave the domain at `steer`, or accept the clash).
- **A whole-file copy shadows the mod's file for every country.** The gates only answer to
  variables an LLM country sets, so other countries weigh as before, but a later update of the mod
  is not seen until the next install rebuilds the copy.
- **Two AI mods** overwrite each other's AI files; the report warns, nothing chooses for you.
- **Its difficulty bonuses** stay off unless someone opens its configuration screen
  ([expert-ai.md](expert-ai.md)).

## Doctrines

1.20 doctrines are a folder (land, sea, air), a grand doctrine per folder, and subdoctrines in
tracks; mastery is earned by the units and no screen spends anything on it (the `add_mastery`
effects are rewards, not a player's choice), so there is nothing to steer or take there.

- `steer_doctrine {doctrine, level}`: the doctrine's `ai_will_do` in llm_bridge's copy of its file
  gets the five steer_patch gates on `llmb_w_doctrine_<row>`. The AI still decides when to spend
  the experience and pays what the screen asks. Live through the `steer_patch.want` op; in a plan
  it sets the same variable. 94 of 101 doctrines in 1.20 carry an `ai_will_do`; the rest (some
  naval subdoctrines) cannot be weighed and say so. `navy_submarine_doctrines.txt` is refused by
  the strict reader (unbalanced braces), so its six doctrines are not numbered.
- `set_doctrine {doctrine}` (#416): taken at once by `set_grand_doctrine` / `set_sub_doctrine`,
  the experience its `xp_cost` names charged, with the screen's conditions as the guard.
- At `command` (#725, needs `--command-dll`), `set_doctrine` goes through DoctrineRoute instead:
  the DLL posts `NDoctrines::CUnlockGrandDoctrineCommand` (grand) or
  `NDoctrines::CUnlockSubDoctrineCommand` (subdoctrine, into the first empty track of its grand
  doctrine that takes it), found by name in the game's own tables, so the engine charges the
  experience the screen shows, reductions included, and its own validity check is the guard.
  Before posting, the route reads the last save and refuses, posting nothing, a doctrine the
  country holds, one whose grand doctrine is not taken, one in a track already filled by its
  exclusive partner, and one the experience does not cover. The engine refusing a post
  (`guard=1`) is reported as such and not retried through the mod. With no DLL ack the order is
  pending; when nothing was sent (no DLL, layout unconfirmed without `unproven=doctrines`) the
  mod's `set_doctrine` carries it as before.
- The scope the engine reads a doctrine's `ai_will_do` in is inferred (the country: the vanilla
  modifiers test `is_major`); the rehearsal checks it.

## Not covered

- A plan written under an earlier profile keeps its rules. Rules in a domain now at `ai` still
  run until the LLM drops them; the tool host only refuses new ones.
- One profile per session: every LLM country in a game gets the same one.
