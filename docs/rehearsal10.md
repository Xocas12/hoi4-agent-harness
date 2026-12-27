# Rehearsal 10: one combined run plan

Rehearsal 9 (2026-12-25, main 58afcb2) left about forty live clauses open across the issues. This
plan puts every open live clause into as few game sessions as possible, says how each session
starts with no agent input, what the person does by hand, which clauses it covers and what
evidence closes each one. The grader (`scripts/grade_run.py`) reads the artifacts afterwards and
prints pass / fail / not-exercised / manual per clause with the lines it rests on (#571).

Owner of this file: #571. Other work appends its own sections at the end, under
[Sections added by other work](#sections-added-by-other-work), in the same shape as the sessions
below (Launch, By hand, Clauses, Evidence, Grade).

## Ground rules

- **No agent sends input** (#568, owner's rule 2026-12-25: "an agent doesn't click, since it may
  share a single player game with me playing"). No clicks, keys, menu walks or window focus from
  any agent or harness code. The clock, the speed and saves go through the command DLL
  (`hoi4-harness clock state|pause|resume|speed N|save --run <session>`); orders go through the
  mailbox (`python -m hoi4_harness.memchannel order`, via `scripts/r10_scenario.py ... post`).
  Anything that needs a click is the person's, or is not done.
- **How a game starts.** `play-ai --continue-save <NAME>` writes the game's `continue_game.json`
  and starts it with `-continuelastsave`, so the save loads with no menu (#568). Without that flag
  the person loads the save from the menu. Every start save below is a text copy made by
  `scripts/r10_scenario.py ... prepare` or `hoi4_harness.save_prep`, with no game running.
- **The rig.** `C:/dev/hoi4-rehearse` as in rehearsals 3 to 9: `--user-dir C:/dev/hoi4-rehearse/user
  --hook-docs`, never the real Documents folder. Logs in `user/logs`, saves in `user/save games`,
  sessions in `user/harness-runs`. Copy each session's evidence to
  `C:/dev/hoi4-rehearse/rehearsal10/<session>/` before the next session starts (the game
  overwrites `game.log` and `error.log` at each launch).
- **The command DLL.** Build once for the installed exe (`python mod/command_dll/build.py --exe
  <hoi4.exe> --out C:/dev/hoi4-rehearse/rehearsal10/dll`) and pass that path as `--command-dll`.
  It is loaded only after the 60 s gate (#535). `hoi4-harness clock state|pause|resume|speed
  N|save --run <session>` drives it from a terminal; `scripts/cmdpost.py ... clock` does the same.
- **Main.** Rehearsal 10 runs on a main that has #568 (merged as #586: `--continue-save`,
  `hoi4-harness clock`, no input paths) and #567 (the hold lands where its trigger is seen). Record the main SHA in
  `rehearsal10/notes.md` at the start of each session.

## Before the first session

1. `python scripts/grade_run.py tests/fixtures/r9_grade/run --start-save
   tests/fixtures/r9_grade/start_1939_08_15.hoi4` prints the rehearsal 9 verdicts (a smoke test of
   the grader on this machine).
2. Copy the start saves into the rig with the edits each session needs (below). They are text
   saves; a binary or ironman save is refused.
3. `hoi4-harness doctor` passes; nothing else runs a HOI4 process (`tasklist | findstr hoi4`).

## The sessions at a glance

| # | session | start | LLM | seat | wall time | the person's hands |
|---|---|---|---|---|---|---|
| S1 | scored game | 1939-08-15 save, historical off | GER | HAI | about 3.5 h to 1941-12 | chat questions at set moments, three top-bar screenshots, nothing in the game |
| S2 | probe game | 1939-08-15 save, historical off | GER, ROM | HAI | about 2 h | none in the game; at the end `tag GER` in the console and a panel comparison (optional) |
| S3 | mods game | a save made with one Workshop mod | GER | HAI | about 1 h | enable one Workshop mod in the launcher once, make one save with it |
| S4a | peace conference | 1936-01-01 save | ITA | the save's seat (GER) | about 1 h | none |
| S4b | Conditional Surrender | a 1939 save with the seat on POL | GER | POL | about 1.5 h | play POL, hold out three months, hover a tooltip |
| S4c | long war | S1's last autosave | GER | HAI | overnight, unattended, to 1944-07 | none |

S4c continues S1's game, so S1 and S4c are one timeline; S2, S3, S4a and S4b are separate
throwaway games. The benchmark (LLM against the plain AI over seeds) is not a rehearsal session:
it runs unattended from its own runbook, docs/benchmark.md (#572).

---

## S1: the scored game

GER (LLM) against SOV and the West from 15 August 1939, the person's seat on HAI, harness clock,
command DLL with the production and front routes. Same start as rehearsal 9, with the Historical AI
Focuses rule off so that a focus steer can be seen (#439).

**Start save.** From the rehearsal 9 start save, with historical off (no game running):

```
python -c "from hoi4_harness import save_prep as S; print(S.prepare(
  r'C:/dev/hoi4-rehearse/user/save games/TEST_FAIL_AUS_seyss_inquart_not_hired_1939_8_15.hoi4',
  r'C:/dev/hoi4-rehearse/user/save games/R10_S1_1939.hoi4', historical=False))"
```

**Launch.**

```
hoi4-harness play-ai --me HAI --ai GER --new --start 1939 --clock harness \
  --command-dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll --command-route production,fronts \
  --continue-save R10_S1_1939.hoi4 --vanilla --user-dir C:/dev/hoi4-rehearse/user --hook-docs
```

Once `command channel: attached` is in GER's chat.out: `hoi4-harness clock speed 5 --run
C:/dev/hoi4-rehearse/user/harness-runs/play-hai-vs-ger` then `clock resume` if the game is paused.

**By hand (the person).** Nothing in the game itself. In the chat panel or with `hoi4-harness chat
--to GER "..."`, at these moments:

| when | line | for |
|---|---|---|
| right after a planning turn starts (`clock state` says held) | who holds minsk and how many divisions are there? | #545, #563, #533 |
| same, a few days later | is hessen lost? | #545 |
| when the clock runs | who holds Paris now? | #565 |
| any time in 1940 | hold off messaging me for 5 minutes | #482 c, #388 (5), #397 (m) |
| after 6 real minutes | is america in? | #391 (11) |
| any time | do you have access through Bulgaria? and did the Soviets and Japan sign a pact? | #398 (7) |
| after GER joins a war on an ally's side | (watch the replies only) | #388 (5), #410 (g) |
| 1939-10, 1940-05, 1940-09 | screenshot of the top bar (manpower) | #517 d |

**Clauses and their evidence.**

| clause | issue | evidence that closes it | graded |
|---|---|---|---|
| no AI-mod line in error.log | general | `errlog` pass | yes |
| no Malformed token from llmb_*_production | #483 (closed, recheck) | `#483` pass | yes |
| no operative-mission enum line | #511 (closed, recheck) | `#511` pass | yes |
| special-project patch accepted | #547 (1) | `#547a` pass: 0 `Unexpected token: ai_chance` / `Invalid Scope` in `common/special_projects/*` | yes |
| prefer_special_project: the project starts next | #547 (4), #419 | deliver row ok=1, then the save's `program_status` pool: `start=yes` for it | manual |
| production lines edited through the DLL | #544 (5), #502, #477 production | `#544d` pass: `LLMB\|v5\|dll\|ack\|...ctor=<CSet/CAdd/CRemove...ProductionLine...>\|posted=1`, and the next save shows the line changed | yes (post), manual (save) |
| the DLL writes CAutosave under a hold | #544 | `dll` lists `CAutosave` posts while the clock is held | yes |
| holds keep the game still through a planning turn | #481 | `#481a` pass: no turn with more than 24 game hours | yes |
| plan_start stamped on the hold's date | #481, #567 | `#481b` pass | yes |
| apply phase of 20+ orders under 15 s, every order acked live, game hours at most one per order | #564 | `#564` pass (orders counted from deliver.jsonl's live/plan rows, not queue steps); `clock` shows the held share | yes |
| chat during a hold answers with an as-of, not "I don't know" | #545, #533 | `#545` pass (no look with a missed part); the Minsk reply names SOV with a date, read by the person | partly |
| a paused look costs no game time | #563 | game.log's newest hour stamp the same before and after the look under a hold | manual |
| "who holds Paris" looks at state 16 | #565 | `#565` manual: the look and a reply found; the person checks the reply names the controller | partly |
| quiet holds for the minutes asked | #482 (Confirmed), #388 (5), #397 (m) | `#482c` pass | yes |
| every person line answered with its reply_to | #482 | `#482a` pass | yes |
| no fallback or STALE page; no responder exit in play-ai's output | #482 | `#482b` pass; the exit by reading play-ai's terminal | partly |
| no "pick not started" for a completed focus | #546 | `#546` pass (`--start-save` the R10_S1 copy) | yes |
| first world tree build on the start save's day | #558 | `#558` pass | yes |
| the LLM's focus picks start | #477 | `#477a` pass | yes |
| an answered event takes the LLM's option | #477, #437 (5) | `#477b` pass: `<event>: option N taken` with `followed: true` | yes |
| set_focus_path: the AI's next focus is on the path | #439 (6), #417 | deliver rows, then `started: the LLM's pick` on a path focus; historical=0 in the save | manual |
| goal reviews come due and are logged | #510 (a-c, e) | `#510a` pass | yes |
| the debrief lists how the goals changed | #510 (d) | `#510d` pass | yes |
| a new front wakes a planning turn | #515 (c) | `#515c` pass | yes |
| a third country joining a war prints k=war | #446 (4) | `#446d` pass | yes |
| state line fields match the tooltips | #453 (4) | `ppg`, `wsb`, `mpdep_k`, `dep_k` against the person's tooltips | manual |
| mpf_k within 1% of the top bar on three dates | #517 (d) | screenshots against the state lines; a seat whose pool differs from its free figure is stronger | manual |
| an order naming a lost state is flagged | #516 (c) | the plan section of the next planning prompt (`ger/system_GER_plan.md`) | manual |
| front intents go by the command route with steering | #530, #540 | `#530` lists the routes; a `route: command` intent with `paired: true` | manual |
| mid-game orders acked and their effect read back | #349 (4), #324 | memchannel.jsonl acks; one effect per kind read from a save | manual |
| owners of the claims in chat match game.log | #391 (11), #398 (7) | the replies name what the feed holds | manual |
| no inverted war direction, no leaked plan, ages on dates | #388 (5), #410 (g) | read the chat log | manual |

**Grade.** After the game is quit and the folder copied:

```
python scripts/grade_run.py C:/dev/hoi4-rehearse/rehearsal10/S1/run \
  --start-save "C:/dev/hoi4-rehearse/user/save games/R10_S1_1939.hoi4" \
  --md C:/dev/hoi4-rehearse/rehearsal10/S1/grade.md --heading "Rehearsal 10 S1"
```

---

## S2: the probe game

A throwaway game for the clauses that need a scripted post and a save read: the scope probe, the
press of a targeted decision and a GUI button, the faction, MIO, occupation, diplomacy, espionage
and special-project orders, the DLL's unit commands, and a focus or event want. The LLMs plan, then
their responders are stopped so that the probe is the only writer to each mailbox
(docs/live-channel.md).

**Start save.** The same copy as S1 (`R10_S1_1939.hoi4`, historical off); S2 never runs at the
same time as S1.

**Launch.**

```
hoi4-harness play-ai --me HAI --ai GER,ROM --new --start 1939 --clock harness --decide all=game_ai \
  --command-dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll --continue-save R10_S1_1939.hoi4 \
  --vanilla --user-dir C:/dev/hoi4-rehearse/user --hook-docs --runs C:/dev/hoi4-rehearse/rehearsal10/S2/runs
```

Then, once each responder logged `command channel: attached`: create `ger/responder.stop` and
`rom/responder.stop` in the session folder and stop both responder processes (by pid; not input).
Run the clock with `hoi4-harness clock resume|speed 3 --run <session>`; take each named save with
`hoi4-harness clock save --run <session>` and copy `autosave.hoi4` under the step's name.

**By hand (the person).** Nothing until the end. Optional last step: open the console and type
`tag GER` (the person's own action in a throwaway game), then compare the armies, deploy, officers
and research panels with `ger/views` of the last save (#448 (7)), and the opinion, guarantee,
logistics, weather, air and railway gun screens with `world/` (#447 (8)).

**Posts and clauses.** Each post is `python -m hoi4_harness.memchannel order ... --tag <TAG>
--order '<json>'` (the shape `scripts/r10_scenario.py ... post` prints).

| step | post or action | clause | evidence that closes it |
|---|---|---|---|
| 1 | `tests/live/test_456_scope_probe.py` with `HOI4_SCOPE_PROBE=1` (docs/live-channel.md steps 3-4) | #456 (probe) | 3 passed on a running game; op 24 matched by its leaf's nonce (#555) |
| 2 | `python scripts/cmdpost.py --pid N --pids <pids.json> --save <text save> --dll <dll> burst 200 CPauseGame` | #479 (P2b) | 200 acks in order, p99 under 1 s, no crash folder; the save reloads |
| 3 | `press` a targeted decision with a cost (e.g. ROM's, from `ROM`'s surfaces page) | #428 | ack ok=1 with `act`; PP drops by exactly the cost once |
| 4 | `press` a ROM GUI list-row button and a focus-inlay button | #428 | ack ok=1 and the button's click line |
| 5 | `diplomacy_steer improve_relation SPR send` (GER) | #418 (5) | ok=1 with a click; next save `SPR.variables.llmb_dl_ger_improve_relation=1`; later `SPR...active_relations.GER.opinion modifier=improve_relation` |
| 6 | `set_faction_rule` prefer a rule the Axis lacks; `add_faction_goal` into a term with a free slot and one into a full term | #420, #486 | ok=1 / ok=1 / ok=2; next save `rule_status.rules` and `goal_status.goals` |
| 7 | `attach_mio_policy` on a GER MIO that allows it | #415 | `flags.llmb_pol` = the row; `policy=<id>` once PP >= cost |
| 8 | after POL falls: `set_occupation_law` for GER | #416 | `occupation_status default_law` and the state overrides cleared |
| 9 | `prefer_special_project` for a completed project, then a startable one | #419, #547 (4) | ok=2 then ok=1; `flags.llmb_sp_<id>`; the project `start=yes` within the following saves |
| 10 | `prefer_prototype_option` on an open choice | #554 | the project's history `option=<token>` |
| 11 | `spy_operation` against FRA | #413 | an operation against FRA in GER's operations |
| 12 | `set_focus_path` to a focus GER would not take next (historical off) | #439 (6), #417 | the next focus started is on the path |
| 13 | `answer_events` `only` on an option of a pending event | #437 (5) | the option taken; no error.log line for the composed copy; the variables gone after |
| 14 | an event with no `ai_chance` and a focus with no `ai_will_do`, with and without a want | #451 (5) | docs/steer-patch.md live test 8 |
| 15 | front intent `move` of 3 divisions between two rear states (DLL route); then `withdraw` | #530, #480, #528 | next save: 3 fewer at A, 3 more at B; no game hour with more than 10 unit acks; `CStrategicRedeploymentCommand`/`CMoveCommand` seen moving; a stale handle acked guard=1 |
| 16 | the pairing check, both arms from one save (docs/front-intent.md "The pairing check") | #540 | `front_move_eval.py compare` written into docs/front-intent.md |
| 17 | a wrong-class handle on a confirmed command, then a valid one | #542 | `posted=0\|guard=1`, no crash, then `posted=1`; the log names `wrapper` |
| 18 | one division posted into another army (only once #537 has its fix) | #537 | no crash; the next save lists it under that army; a missing group handle guard=1 |
| 19 | a look under a held clock (`clock pause`, then a look) | #563 | answered live; game.log's newest hour unchanged |
| 20 | a priority focus under game_ai | #302 | the focus runs in the next save |
| 21 | the surface probe's lines against the screens | #427 | the owner's check of `you/surfaces.md` against the decisions screen |

**Grade.**

```
python scripts/grade_run.py C:/dev/hoi4-rehearse/rehearsal10/S2/run \
  --probe-pytest C:/dev/hoi4-rehearse/rehearsal10/S2/456/pytest.txt \
  --probe-results C:/dev/hoi4-rehearse/rehearsal10/S2/*/results.jsonl --md .../S2/grade.md
```

The grader's `probes` row gives the pytest summaries and the acks per op; the save reads of steps
5 to 14 are manual and go into the issue comments with the save names.

---

## S3: the mods game (#435)

One Workshop mod enabled, `llm_bridge` last, and a live order naming an item only that mod has.

**Start save.** A vanilla save may not load under a mod that changes the map, so the person makes
one: enable exactly one Workshop mod in the rig's launcher playset, start a game by hand (the
person's clicks), save it as text. Then, with no game running:

```
python scripts/r10_scenario.py mods prepare --save "<that save>" --rig C:/dev/hoi4-rehearse \
  --game-dir "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV" \
  --mod-folder "<the mod's folder under steamapps/workshop/content/394360/<id>>"
```

It refuses when the mod adds no decision of its own, and writes
`rehearsal10/scenarios/mods/plan.md` with the launch command (no `--vanilla`).

**By hand (the person).** Enabling the mod and the one save above. Nothing in the game.

| clause | evidence that closes it | graded |
|---|---|---|
| #435: the mod loads, llm_bridge after it | `#435` pass: `<rig>/user/dlc_load.json` (found by `check`) has llm_bridge last | yes |
| #435: a live order naming a mod-only item is acknowledged | `#435` reads the `press` post's row in `<tag>/r10-posts/posts.jsonl` (written by `post --run-posts`): ok when the order stage passed | yes |
| #435: tables carry the running playset's hash | `session.json` `playset_hash` equals the tables' | manual |

**Grade.** `python scripts/r10_scenario.py mods check --rig C:/dev/hoi4-rehearse`.

---

## S4: the long war

### S4a: a peace conference the LLM country wins (#440 F, #394 F)

ITA's war on ETH is under way at the 1936 start and ETH is alone in it, so ETH's capitulation ends
the whole war and opens a conference, usually in spring 1936: the quickest conference with an LLM
country as the winner. (GER against POL does not give one: ENG and FRA are in that war, and a
capitulation inside a bigger war is not a peace.)

```
python scripts/r10_scenario.py peace prepare --rig C:/dev/hoi4-rehearse \
  --save "<Documents>/Paradox Interactive/Hearts of Iron IV/save games/GER_1936_01_01_12.hoi4"
```

`prepare` copies the save to `R10_peace.hoi4`, picks one ETH state to leave alone, and writes the
plan with the launch command (`--me GER --ai ITA --start 1936 --continue-save R10_peace.hoi4`).
Once ITA's channel is ready: `python scripts/r10_scenario.py peace post --rig ... --run-posts`
(marks ITA's responder stopped, posts the `peace_aims`), then `hoi4-harness clock save` and copy
the autosave as `aims.hoi4`. Run to `kind=35` for ITA, take a save, then
`python scripts/r10_scenario.py peace check --rig ... --saves aims.hoi4 after.hoi4`.

**By hand.** None.

| clause | evidence | graded |
|---|---|---|
| #440 F / #394 F: kinds 34 and 35 for ITA (39 when it fires; its absence is normal) | `#440f` pass: `LLMB\|v5\|evt\|tag=ITA\|other=ETH\|kind=34`, `35`; the `pcn` counts around it are shown, not graded (they are the world's) | yes |
| #440 F: the aims reach the save | `#440g`: `llmb_pa_ita=2` on the left state in `aims.hoi4` | yes |
| #440 F: the conference honours them | `peace check`: the left state is not ITA's after kind 35 | yes |
| #440 F: error.log names neither peace file | `#440e` pass | yes |
| #396 (2)/(7): no world k=peace line for a conference an LLM country is in | `#396g` pass | yes |

### S4b: Conditional Surrender (#394 A)

The person plays POL; GER (LLM) has `set_ai_directive accept_surrender POL` with
`HOI4_SURRENDER_DIRECTIVES=1`. Needs a 1939 save with the seat on POL, which the person makes once
by hand (start 1939 as POL, save). Then `python scripts/r10_scenario.py surrender prepare --save
<it> --rig ...` and the plan's launch command.

**By hand.** Play POL and hold out until POL has surrender progress, the war is three months old
and GER's war score against POL is above 50%; then hover Conditional Surrender on GER's diplomacy
screen and screenshot the tooltip.

| clause | evidence | graded |
|---|---|---|
| #394 (6) test A | the tooltip lists `DR_STRATEGY_ACCEPTANCE` with 100; error.log has no line for `llm_bridge_targets.txt` | manual |
| #394 (6) control | needs a mod copy with `peace_proposalX`; not built, so test A gives the positive half only | not schedulable yet |
| #394 (7) test B | needs the person winning a three-month war against an LLM POL: not scheduled | not schedulable |

### S4c: the long war, unattended

S1's game, continued overnight to 1944-07 so that the war produces what 1939-1941 does not: an
enemy landing on a coast GER holds, a capitulation with states handed back, and the end of wars.

```
hoi4-harness play-ai --me HAI --ai GER --clock harness \
  --command-dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll --command-route production,fronts \
  --continue-save autosave.hoi4 --vanilla --user-dir C:/dev/hoi4-rehearse/user --hook-docs
```

(no `--new`: the plans and chat carry on). Stop at 1944-07-01 or when GER capitulates:
`hoi4-harness clock save`, copy the autosave, then end the game process by pid from `pids.json`.

**By hand.** None.

| clause | evidence | graded |
|---|---|---|
| #515 (a)/(e): an enemy landing logs kind=30 and an urgent alert within a game day | `#515a` pass | yes |
| #515 (b): div lines for an enemy division in a controlled state with no enemy neighbour | the `div` line on the landing day | manual |
| #396 (7): a GER-occupied state handed back at a capitulation logs kind 26 | `kind=26` lines on a capitulation day | manual |
| #440 F: a conference GER is in, if a war ends | `#440f` | yes |
| #157: memory over a long session | the game's working set every hour (Task Manager or `tasklist`) | manual |

---

## Not schedulable in rehearsal 10

| issue | why |
|---|---|
| #468, #469, #470, #471 | Linux and macOS: need those machines with HOI4 |
| #543, #527, #508 | CI flakes: 20 runs on the CI job, not a rig game |
| #304, #307 | the benchmark question (#572), not a rehearsal |
| #22, #23 | provider keys and an invoice |
| #91, #31, #33 | multiplayer and co-op seats: a second person |
| #85, #135, #136, #137, #139, #161, #183, #234, #246, #113 | epics or old routes with no single live clause for this rehearsal |
| #7 | no Acceptance paragraph |
| #394 B, #394 A control | above |

## Clause index

| issue | session | grader clause |
|---|---|---|
| #302 | S2 | manual |
| #324, #349 | S1 | manual |
| #388, #391, #397, #398, #410 | S1 | `#482c`, manual |
| #394 | S4a, S4b | `#440f`, manual |
| #396 | S4a, S4c | `#396g`, manual |
| #413, #415, #416, #418, #419, #420, #486 | S2 | `#413`, `#415`, `#416`, `#418`, `#420`, manual |
| #417, #439, #437, #451 | S1, S2 | `#439`, `#477b`, manual |
| #427, #428 | S2 | manual |
| #435 | S3 | `#435` |
| #440 | S4a | `#440f`, `#440g`, `#440e` |
| #446 | S1 | `#446d` |
| #447, #448, #453, #517 | S1, S2 | manual |
| #456 | S2 | `probes`, `#456c` |
| #477, #502, #544 | S1 | `#477a`, `#477b`, `#544d` |
| #479, #480, #528, #530, #537, #540, #542 | S2 | `dll`, `#530`, manual |
| #481, #533, #545, #563, #564 | S1 | `#481a`, `#481b`, `#545`, `#564`, manual |
| #482 | S1 | `#482a`, `#482b`, `#482c` |
| #510 | S1 | `#510a`, `#510d` |
| #515 | S1, S4c | `#515a`, `#515c` |
| #516 | S1 | manual |
| #546, #558 | S1 | `#546`, `#558` |
| #547 | S1, S2 | `#547a`, `#547d` |
| #554 | S2 | `#554` |
| #565 | S1 | `#565` |

## Rehearsal 9 through the grader

`python scripts/grade_run.py C:/dev/hoi4-rehearse/rehearsal9/scored/run --start-save "<the
TEST_FAIL 1939-08-15 save>"` gives the verdicts rehearsal 9's comments gave for every clause it
checks, with one addition: rehearsal 9's comment on #481 checked 19 planning turns (10:31 to
11:14) and found no game hours passing; over the whole run (233 turns) three turns let the game
run unheld for 56, 455 and 526 game hours (1940-07-17, 1941-03-03, 1941-09-21). The test
`tests/test_571_grade_run.py` pins those verdicts on a fixture cut from the run. `#564` is
not exercised by rehearsal 9: counted as orders (one live or plan row each, not the queue's
queued/dequeued/probe steps), no apply phase reached 20; the issue's figures come from r9fix-b.

`scripts/r10_scenario.py <name> check` reads the rig's own logs (`<rig>/user/logs/game.log`,
`error.log`, `<rig>/user/dlc_load.json`, `llmb_cmd.log` beside the scenario's DLL) unless given
`--game-log`, `--error-log`, `--dll-log`, `--dlc-load`; a path given that is not a file is
refused, so a typo cannot read as a clean log. `post --run-posts` journals each post to
`<session>/<tag>/r10-posts/posts.jsonl`, which the grader reads beside `deliver.jsonl` (#440g,
#435's press ack).

## Sections added by other work

Append here as `### <topic> (#N)` with the same parts: Launch, By hand, Clauses (with the evidence
that closes each), Grade. Name the session it joins (S1 to S4c) when it fits one, so the person's
hand steps stay in one list.

### Memory-read calibration for live sight (#574)

Joins **S1** (the scored game: GER at war from 1939-09, so there are battles, missions and, later,
operations to pair with a save). Two rounds at two paused moments, about five minutes each; nothing
is sent to the game (the script opens the process read-only) and nothing is asked of the person.
Design and status table: docs/live-sight.md, "Direct reads of engine state".

**Launch.** Before S1's `play-ai`, in the same shell, name the rig's table so that the running
responder takes up what the calibration writes (the file need not exist yet):

```
set HOI4_MEM_OFFSETS=C:/dev/hoi4-rehearse/rehearsal10/mem_offsets.json
```

Once the game is loaded (any time; no pause needed), the census (steps 1 and 2 of the design: the
image, the root and the objects per class, read-only):

```
python scripts/memcal.py --pid <game pid from the session's pids.json> --census > rehearsal10/S1/memcal-census.txt
```

Round 1, at a moment with land battles running (1939-09, during Poland), and round 2 at least a game
month later with other battles (1940-05 or later). The second round counts only for what changed:
values that stood still add no evidence, and the scanned division list is accepted only if at least
one division of round 1 is gone by round 2 (GER loses or disbands one in that time; if not, the
`unit.(list)` line stays `candidate` and a third round after a loss settles it). For each round:

```
hoi4-harness clock pause --run <session>
hoi4-harness clock save --run <session>
copy "user\save games\autosave.hoi4" rehearsal10\S1\memcal-round<N>.hoi4
python scripts/memcal.py --pid <pid> --save rehearsal10/S1/memcal-round<N>.hoi4 --units GER ^
  --table C:/dev/hoi4-rehearse/rehearsal10/mem_offsets.json --write ^
  --report rehearsal10/S1/memcal-round<N>.json > rehearsal10/S1/memcal-round<N>.txt
python scripts/memcal.py --pid <pid> --table C:/dev/hoi4-rehearse/rehearsal10/mem_offsets.json ^
  --views GER > rehearsal10/S1/memcal-views<N>.txt
hoi4-harness clock resume --run <session>
```

The save must be the one written during this pause, before the clock resumes; the script refuses a
game that is not paused, a save date it has already used, and a table for another build (after a
game update add `--rebase`). The `--table` file need not exist for the first round: the script starts
from the packaged table and writes the outcome there.

After round 2, with the clock running again, ask GER in the chat: "look at our top bar and our
battles now: how much political power do we have exactly, and how many battles are we in?".

**By hand (the person).** The chat question above. Nothing in the game.

**Clauses.**

| clause | evidence that closes it |
|---|---|
| #574 live 1: the census finds the image, a game state object at the root, and objects of each class | `memcal-census.txt`: `game state root: 0x...` (not "not a game state object"), `country` in the hundreds, `land_combat` and `unit` above zero during a war, no `table:` line (a `table:` line is a vtable RVA that does not match the executable) |
| #574 live 2: the derived offsets hold on the running game | `memcal-round1.txt`: `confirmed` for `root.game_state`, `game_state.countries`, `country.political_power`, `command_power`, `fuel`, `fuel_capacity`, `country.missions`, `timed_decision.days_left`; any `refuted` line is a finding to file, with the line |
| #574 live 3: the calibration finds what was not derived | `memcal-round2.txt`: `confirmed` for `country.tag_text`, `land_combat.id`, `province`, `duration_hours`, `attacker`, `defender` and `land_combat.(list)`; `operation.*` and `country.operations` once three countries run operations; `unit.*`, `project.*`, `country.convoys` as found. A field left `candidate` or `unknown` is reported as such, not as a failure of the run |
| #574 live 4: a look reads memory | `memcal-views2.txt`: `top` is `"ok": true` with political power equal to the round-2 save's `political_power` for GER; `battles` lists the battles GER is a side of with the save's provinces. If the model looked in that turn (`look view=now id=me` or `id=battles` among its tool calls), the answer carries `exact` or `rows` with `memory read` as the source and the reply's political power is the top bar's; a turn in which it did not look is not-exercised, not a failure |
| #574 live 5: nothing was written or sent | `error.log` has no new line across each round; the game window was never focused; `memcal-round<N>.txt` ends with `table written:` naming the rig's file only |

**Evidence.** `rehearsal10/S1/memcal-*.txt`, `memcal-round<N>.json`, the two saves, and
`C:/dev/hoi4-rehearse/rehearsal10/mem_offsets.json` (the calibrated table).

**Grade.** By reading the files above (the grader does not read them). Afterwards the calibrated
table goes into `src/hoi4_harness/data/mem_offsets.json` in a PR of its own, with the round reports
attached; `tests/test_574_memsight.py::test_574_the_committed_table_has_every_subject_and_confirms_nothing`
then changes to name exactly the fields the reports confirmed.

**If it fails.** A `refuted` root or country table: the round goes on with countries paired by scan
and political power, and says so in a `note:` line; keep the output. No `confirmed` line at all:
check the save is of the paused moment (the script prints its age) and that the two reads of the
pause check did not race a day tick. A scan longer than ten minutes: the PC is loaded; run it again
with the other sessions idle.

### The first start with no input: `--continue-save` and `clock resume` (#586)

The live clause of #586, and the first time either command runs against a game (both are tested
offline only). It is how every session of this rehearsal starts, so it is done once, at the start
of the first one, and its log is quoted on #586. Nobody and nothing clicks or types: no helper
script, no computer-use tool, no person at the menus for this check (docs/no-input.md).

1. **Launch.** In the rig, with the save chosen for the session in its `save games`:

   ```
   hoi4-harness play-ai --me HAI --ai GER --clock harness --command-dll --control commander ^
       --user-dir C:/dev/hoi4-rehearse/user --hook-docs --continue-save <SAVE>
   ```

   Pass: the session folder has `continue_game.json.before`, `pids.json` names the new hoi4.exe,
   and the game reaches the map on `<SAVE>`'s date with no input (game.log shows the save loaded;
   expect about 80 s, as on 12-17). Fail: it stops at the main menu or on a question (checksum,
   another playset). Then the person loads the save, the failure and the screen it stopped on go
   on #586, and the session carries on from there.
2. **Resume.** The game opens paused. From a second shell:

   ```
   hoi4-harness clock state --run <session folder>
   hoi4-harness clock resume --run <session folder>
   hoi4-harness clock state --run <session folder>
   ```

   Pass: the first `state` says paused, `resume` prints `resumed`, and the second `state` shows
   the game running, with the date in game.log moving within a minute. Fail: an error, or a date
   that does not move.
3. **Refusal.** Optional, one line: `hoi4-harness clock pause --run <a session started with --me
   and no --clock harness>` is refused because a person owns that clock.
4. **Record.** Quote the session log lines of steps 1 and 2 (the launch command line with
   `-continuelastsave`, the load, `resumed`, the two `state` lines) on #586. That closes its last
   clause.

### Production ledger (#570)

Joins **S1** (the scored game): nothing extra to launch, and no step by hand in the game. The ledger runs inside GER's responder (`prod_ledger.Ledger`). It reads game.log lines, the session's `deliver.jsonl` and `decisions.jsonl`, and the newest text autosave, once a minute at most, on a thread. Agents only read files here; they send no input.

**Launch.** S1's command as written. After the session, before the next one overwrites the log:

```
hoi4-harness production-ledger --run C:/dev/hoi4-rehearse/rehearsal10/S1/run/ger --tag GER \
  --log C:/dev/hoi4-rehearse/rehearsal10/S1/game.log --save "<each autosave copied from the session>" \
  --out C:/dev/hoi4-rehearse/rehearsal10/S1/production-ledger.txt
```

**By hand (the person).** Nothing in the game. Optionally, once in 1940, in chat: `are your factories actually building what you ordered?`. The answer should rest on `views/production.md`. Read it against the production screen when the game is paused anyway.

**Clauses and evidence.**

| clause | evidence that closes it |
|---|---|
| the ledger exists and is kept | `run/ger/production_ledger.json` grows through the session. After a restart of the responder, its `orders` keep their earlier entries and none appears twice (compare the count before and after) |
| every live production order has its ack date | for 3 orders picked at random, the `ack` in the ledger equals the date of the matching `LLMB\|v5\|mb\|ack\|tag=GER\|...\|op=21\|a0=..\|a1=..` line in game.log. No live order is left without an `ack` (`not judged: acked live, but no ack line was paired` stays at 0) |
| monthly samples from the log | `months` has one entry per game month from the second month on. Its `stock.infantry_equipment` matches the newest `equip\|tag=GER\|a=infantry_equipment` line before that month's first day |
| lines from each save | each monthly autosave is read: `months[YYYY-MM].save.date` equals the autosave's `date=`, and `families.*.active` / `requested` match the save's `active_factories` / `requested_factories` summed per family. Without a monthly autosave (autosave off), this clause is not exercised: say so |
| verdicts | an order acked mid-month is judged met, partly or not met on the next month's save, not `not judged`. Check at least one `met`: the reason's active count matches the save |
| the page | `<tree>/views/production.md` is under 60 lines. Its "Lines from the save of" date moves each month. Its "as of" date is within a few days of the game date (not frozen like the 1942-12 tree in rehearsal 8) |
| no harness threshold | if the model never calls `production_watch`, no `production\|...` ident appears in timeline.jsonl's `alerts` rows |
| thresholds the model set | if it calls `production_watch` (the tool row in chat.out `tool production_watch: ok`), the ledger's `watch` holds the value. A family under its fill threshold gives one `production\|fill\|GER\|<family>\|<month>` alert in the first days of that month, and a `wake` row follows unless debounced. An `order_days` limit gives one `production\|order\|GER\|<id>` after a save shows that order short past the limit |
| debrief | `debrief.md` ends with `## Production over the war (GER)` and the per-family table. This holds even if the model's own debrief call failed |
| no cost to the tick | chat.out has no `production ledger GER:` error lines. A save read does not stall the chat (reply times as in rehearsal 9) |
| after the fact | the `production-ledger` command's verdicts for the session match the live ledger's for orders that both judged |

**Grade.** The grader (`scripts/grade_run.py`) does not read the ledger yet. Grade by hand from the files above: pass when every clause holds, and say which clauses were not exercised (for example, the model set no threshold).

### Shorter plan cycles (#595)

Offline baseline (rehearsal 9, `python -m hoi4_harness.cycle_report
C:/dev/hoi4-rehearse/rehearsal9/scored/run/ger/timeline.jsonl --chat-out .../chat.out`): 233 cycles;
model median 17.7 s (71% of cycle time); apply median 16.8 s on the 124 turns that changed the plan;
35.2 new model processes per 100 cycles (median 33.3 s on a new process, 10.3 s warm).

1. **The report runs on this run.** After the session:
   `python -m hoi4_harness.cycle_report <session>/ger/timeline.jsonl`.
   Pass: it prints the build/model/apply/total lines, the model time by tool calls, round trips per
   turn, and the new-process line, with no `--chat-out` (the `decided` marks carry `tools`,
   `turns`, `cold`, `prompt_chars`). Fail: any of those lines missing.
2. **Apply is off the turn.** Same report. Pass: `apply, turns that changed the plan` median under
   2 s (rehearsal 9: 16.8 s). Fail: 2 s or more. Then check the next-launch files were still
   written: `<session>/ger/baked_plan.json` has every rule id that `plan` shows at the end, and
   the session log has no `plan files not written` line and no `still being written at close`.
3. **Fewer new processes.** Same report. Pass: `new processes per 100 cycles` under 35.2, and
   `prompt characters` median lower than the first planning prompt's. Record both numbers on #595
   whatever they are: this is the measured effect of sending the plan in force as a diff.
4. **The diff reaches the model as meant.** In chat.out or the session transcript, find two plan
   prompts in a row to the same process (no `claude session started (GER plan` between them).
   Pass: the second says `Your plan in force: as in your last planning prompt` and lists only
   rules added or changed (or none); the first prompt after a `claude session started` line has
   the whole `Your plan in force: [` list. Fail: a diff right after a new process.
5. **A compile refusal still reaches the model.** Only if one happens: grep chat.out for
   `Left out of the plan files for the next launch`. Pass: it appears in the plan prompt after the
   turn that caused it, once.
6. **game_clock is offered.** Pass: `<session>/ger/system_GER_plan.md` contains `game_clock pauses the game or sets its speed` when the session
   ran with `--clock harness --command-dll`, and not when a person owns the clock. Record whether
   the model called it (`tool game_clock:` in chat.out) and what it asked for; the harness does
   not suggest when to.
7. **drop_rule with ids.** If the model drops several rules in one call, chat.out shows one
   `tool drop_rule:` line followed by one result line per id. Record the count of drop_rule calls
   per plan turn against rehearsal 9's 66 in 233 turns.

### Several LLM countries in one game (#576)

A session of its own after S2 (call it **S5**, about 1 h): three LLM countries and the person in one
single-player game, the way play-ai runs one. It cannot join S1 (one LLM country is what S1 scores)
nor S2 (its responders are stopped). Design and the offline numbers: docs/several-llm-countries.md.

**Start save.** S1's copy (`R10_S1_1939.hoi4`, historical off); S5 never runs at the same time as
another session.

**Launch.**

```
hoi4-harness play-ai --me HAI --ai GER,SOV,ENG --new --start 1939 --clock player --control commander \
  --command-dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll --continue-save R10_S1_1939.hoi4 \
  --vanilla --user-dir C:/dev/hoi4-rehearse/user --hook-docs --runs C:/dev/hoi4-rehearse/rehearsal10/S5/runs
```

`HOI4_MODEL_SLOTS` unset (the default for three countries is 3 on a 16-CPU PC). Let it run to
1940-01 at speed 3. Watch Task Manager once at the start and once at the end (see live 5).

**By hand (the person).** Two chat lines, nothing in the game: in the first in-game week, to all:
"GER, SOV, ENG: each tell me one thing you will do this month"; in 1939-10, privately to SOV only:
"what do you think GER is planning?". Pause and unpause with the game's own controls as you like
(you hold the clock).

**Clauses.**

| clause | evidence that closes it |
|---|---|
| #576 live 1: three responders start and plan, one install at a time | the launcher reports all three responders ready (none listed as never ready) within the ready cap (`ready_cap(3)` = the one-country cap + 300 s); each country's `chat.out` has `model slots: 3 for 3 LLM countries` and one `live op files in the mod, MB:` line per country, each at most 12 MB with no `over budget`; `.llmb_install.lock` gone after start |
| #576 live 2: one DLL, every post tagged, the clock never limited | `cmd-posts.jsonl` next to the session's pids.json has lines from all three tags and one `cmd-connect.lock` taken once; no `rate limit:` line in any `chat.out` during normal play (a burst may show one; it must be followed by the order going out by the mod route, not lost); no `CPauseGame` or `CSetGameSpeedCommand` ever held back |
| #576 live 3: one clock owner | the session's clock-hold folder shows holds from all three countries; the game paused while any decision was running and ran again once the last one ended; the person's own pause is never undone (no resume line in any `chat.out` while the person had it paused) |
| #576 live 4: model concurrency | `model-slots/` in the session folder never holds more than 3 `slot-*.lock` at once (`model slots: the plan turn waited` lines show queuing); no `slot` line appears for a chat reply; a plan turn waiting for a slot does so with the game running (its `waited` line in `chat.out` comes before its clock-hold line) |
| #576 live 5: CPU and memory | Task Manager: the three responders plus their `claude` processes; note RSS per country (offline floor 35 MB per responder) and whether the game's speed 3 kept pace; a slowdown is recorded, not a failure |
| #576 live 6: they talk, and see only their own | each LLM answers the person's first line in public chat; SOV's answer to the private line shows in SOV's and the person's chat only (`chat.jsonl` recipients), not to GER or ENG (their `chat.out` never quotes it); a line one LLM writes to another (any, if one happens) goes by the normal route; diplomacy between them (a guarantee, a faction invite, a war) goes through the mod's or the DLL's diplomacy routes, never a console command |
| #576 live 7: fog | in GER's `world_sight` tool calls, SOV's and ENG's divisions and stockpiles carry the intel-fogged values, not the exact ones (compare one look to the 1939-10 autosave) |

**Evidence.** The session folder (`ger/`, `sov/`, `eng/`, `cmd-posts.jsonl`, `model-slots/`,
`session.json`), `game.log`, `error.log`, the Task Manager notes in
`rehearsal10/notes.md`, the 1939-10 autosave.

**Grade.** By reading the files above. A rate-limit line with the order lost, a third slot file,
or a private line in a third country's chat is a bug to file.

### Model use and cost (#573)

Joins **S1** (and costs nothing to add to every other session): the usage ledger is on by default,
so nothing changes at launch. Optionally, to exercise a split role, add
`--role-model goal_review=opus` to S1's `play-ai`.

**By hand (the person).** Nothing.

**Clauses.**

| clause | evidence that closes it |
|---|---|
| #573 live 1: every answered turn is booked | `ger/usage.jsonl` has rows for planner, chat, quick, speak, decide and (with the flag) goal_review; the count of `planner` rows equals the `decided` marks in the timeline, within the turns that timed out |
| #573 live 2: the split role runs in its own session | with `--role-model goal_review=opus`: `chat.out` has `claude session started (GER goal_review, opus`; without the flag no such line |
| #573 live 3: the report | `hoi4-harness cost <session>` prints a table per role with no `(est.)` rows and the subscription wording; the debrief.md ends with the same section; the sum of `cli_usd` in the ledger and the report's dollar figure agree within 1% |

**Evidence.** `ger/usage.jsonl`, `debrief.md`, `hoi4-harness cost` output saved as
`rehearsal10/S1/cost.txt`.

**Grade.** By reading the files above. Compare with the estimates for rehearsals 8 and 9 (#573's
comment): an estimate within half to twice the measured figure keeps the profile; outside it, update
`usage_ledger.PROFILE` from the ledger.

### Mod minigames: the atlas, presses and the probe on a modded start (#590, #591, #575)

Offline evidence: `docs/mod-coverage.md` (the atlas and its static checks on every installed
Workshop mod) and docs/mod-atlas.md. Nothing below sends a click or a key: presses go through the
plan path or the live `surface` op, reads through the probe log lines.

Before the run (no game):
1. `hoi4-harness mod-atlas --game-dir <install> --mod <workshop>/2076426030 --mod <workshop>/2913150560 --out runs/r10-atlas --probe <TAG>` for the country the run plays. `checks.md` must show 0 harness findings and no unbalanced press. Pick from `atlas.md` one custom-window button and one decision of that country marked "the LLM can press it", and one KaiserreduX state-targeted fire_only_once decision if the country has one (ARG_Integrate_Uruguay for ARG, ARM_integrate_state for ARM).

In the run (rig playset: KaiserreduX + Toolpack, llm_bridge last):
2. error.log at load and after the first weekly probe: no line naming `llmb_<TAG>_surface_probe.txt` or `llmb_surface_<TAG>.txt`. In particular no `has_country_flag` / `set_country_flag` "Invalid Scope ... provided: State" (fixed in #591) and no `is_claimed_by` / `has_state_flag` in a country scope (the selected-state window `ganus_warlord_window` is no longer probed).
3. `world/you/surfaces.md` lists the country's KaiserreduX custom windows by their names, and each number it shows matches the window on screen (open the window by hand, as the person playing; the agent does not).
4. Press the picked button through a `press` order: one `LLMB|v5|act|...|ok=1` line, the window's number moves as its effect says, any political power is taken once.
5. Press the picked decision: `act ... ok=1`, the cost charged once, the decision running in the decisions tab.
6. Press the state-targeted fire_only_once decision on one of its states: `ok=1`; a second press on the same state logs `ok=0|fail=fire_only_once`; error.log has no flag scope error.
7. Situation without a brief (#575): the plan prompt's situation names "KaiserreduX" in its mods line and the country's intro event (argcar.1 'Status of Argentina' for ARG; gerdom.1 for GER) fires when it says it does.
8. Optional second start, The New Order as GER (only if time allows): situation says "Start date 1962.1.1 (inferred ...)", reich.600 'The Brown Eminence' fires on day 3, and `surfaces.md` shows TNO's power-struggle category.

### DLL guard, order group, events and diplomacy by command (#542, #537, #502)

Joins **S2** (the probe game), after its step 16 and in place of its step 17, which this section
spells out. Everything here is posted by `scripts/cmdpost.py` into the throwaway game; nothing is
clicked or typed into the game. `P` below stands for
`python scripts/cmdpost.py --pid N --pids <pids.json> --save <text save> --dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll`.
The three layouts posted here (`COrderGroupCommand`, `CSelectEventOptionCommand`,
`CDiplomaticActionCommand`) are `static`: read from the 1.20.2.1 executable, never posted into a
game. Each step says what a pass moves.

**Launch.** S2's command as written. The DLL must be this branch's or later: `llmb_cmd.log` says
`llmb_cmd recipe v4`. Pause before each block (`P clock pause`), and take the save each step names
with `P clock save`. The country indexes come from
`python -c "from hoi4_harness import prodcmd; from pathlib import Path; print(prodcmd.tag_indexes(Path(r'<game dir>')))"`.

**By hand (the person).** Nothing for G1-G5, O1-O3 and D1-D3. E2-E4 need an event pending for the
country in the human's seat (HAI in S2), which only that seat can hold: if HAI has one pending in
the save (`pending_events` with `country="HAI"`), the person leaves it unanswered until E2 is
done. If HAI gets none in the session, E2-E4 are not exercised and stay open.

**Steps, in this order. A step that fails stops its block.**

| step | post | clause | evidence that closes it |
|---|---|---|---|
| G1 | `P state` | #542 live (path) | the ack reads `...\|state=1\|check=wrapper\|lax=N\|us=0\|paused=..\|speed=..`. If it says `check=raw`, stop the G block and the E block (the DLL reads a pending event only on that thread): G3 is not posted, and that is the finding for #542 |
| G2 | `P layout CPauseGame` (confirmed), game then resumed with `P clock resume` and paused again | #542 live (a valid post) | `posted=1\|guard=0\|check=wrapper` |
| G3 | `P --need-wrapper layout CStrategicRedeploymentCommand unit_type=53 unit_id=<an army id of GER's from the save> province=<a GER province>` (an army handle where a division is read) | #542 live (wrong class refused) | `posted=0\|guard=1\|check=wrapper`, the game still running, no crash folder. Before #542 this exact post was the crash of #528 |
| G4 | the same command with `unit_type=51 unit_id=<a GER division>` | #542 live (valid after a refusal) | `posted=1`; an hour later the save shows the division redeploying |
| G5 | `P state` | #542 live (the byte is put back) | `lax=` has the value G1 printed |
| O1 | `P clock save`, then `python -c "from hoi4_harness import ordergroup as O; print(O.theatres(open(r'<save>', encoding='utf-8', errors='replace').read(), 'GER'))"` | #537 (the save names the handles) | at least one theatre with an army and its divisions listed |
| O2 | `P --allow-static group <save> GER <theatre id> <one division id of an army in that theatre>` | #537 rig (the corrected layout is taken) | `posted=1\|guard=0\|check=wrapper`, no crash. `posted=0\|guard=1`: the layout is still wrong, it stays `static`, and the ack goes on #537 |
| O3 | `P clock resume`, one game hour, `P clock pause`, `P clock save` | #537 rig (the effect) | the save's theatre holds a new orders group with that division, and the division is no longer in its old army. This is what the command does (a new army from the selection); #537's clause wording "into another army" is to be corrected from what the save shows |
| E1 | no post. This one joins **S1**: its launch line says `--command-route production,fronts,events-unproven` (GER answers events itself there; in S2 `--decide all=game_ai` leaves the route nothing to do). For a country the game's AI runs the word costs one autosave and posts nothing | #502 events (AI-run country) | GER's chat.out has one `events GER: command route not used:` line naming that the game's AI runs GER, `llmb_cmd.log` has one `CAutosave` post for it and no `CSelectEventOptionCommand` post |
| E2 | with HAI's pending event in the save: `P --allow-static layout CSelectEventOptionCommand pending_id=<its pending_id> country=<HAI's index> option=0` | #502 events (the command answers a pending event) | `posted=1\|guard=0`; after one game hour the save's `pending_events` no longer has that `pending_id`, and the option's effect is in the save. The event window, if the person had it open, closes |
| E3 | still paused on the save E2 read: the same with `pending_id=<a pending_id whose scope country is not HAI>`, `country=<HAI's index>` | #502 events (another country's event is refused by the DLL) | `refused\|seq=N\|the pending event is another country's`; nothing posted. `no such pending event` means the record was gone by then (an AI country's lives for its tick): also nothing posted, but the clause is not shown; take a new save and try its ids |
| E4 | the same on a fresh HAI event with `option=9` | #502 events (the engine's own check) | `posted=0\|guard=1`, no crash, the event still pending in the next save |
| D1 | `P --allow-static layout CDiplomaticActionCommand action=non_aggression_pact actor=<GER's index> target=<the index of a country GER can offer one to>` | #502 diplomacy (a send for a country no human plays) | either `posted=1` and, within a few game days, the save shows the request answered (a pact in `active_relations`, or the refusal), or `posted=0\|guard=1`. The second is the answer to the open question: the engine does not take a send whose actor the AI runs, and the diplomacy route stays on the mod for LLM countries |
| D2 | the same with `actor=<HAI's index>` | #502 diplomacy (a send for the human's seat) | `posted=1`; the save shows HAI's request to that country, answered as a click's would be |
| D3 | `action=offer_join_faction actor=<HAI's index> target=<GER's index>` (HAI leads no faction, so it has none to offer) | #502 diplomacy (the engine refuses an invalid send) | `posted=0\|guard=1`, no crash, no membership change in the next save. If it is `posted=1`, the engine's check does not cover this and the route needs its own condition before the layout is confirmed |

**What a pass moves.** G1-G5 close #542's live clause. O2 and O3 move `COrderGroupCommand` to
`confirmed` (it keeps `needs: class_tests`) and close #537's two rig clauses. E2-E4 move
`CSelectEventOptionCommand` to `confirmed`; D1 or D2 with D3 move `CDiplomaticActionCommand`, for
the action posted only (the other two actions stay as read until each is sent once). After that
`--command-route events,diplomacy` posts without the `-unproven` words.

**Grade.** By hand from the acks `cmdpost.py` prints and the saves; `scripts/grade_run.py` does not
read these steps. Record for each step the ack line and the save it was read from. A crash at any
step: keep the crash folder, the last `llmb_cmd.log` lines and the recipe posted, and stop the
section.

### Coast and reserve awareness (#577)

Session: S1 (the scored game; GER at war with ENG from 1940 is the case of the rehearsal 8 review).
Launch: nothing extra; check 7 adds one rule to the launch plan. By hand: none (no clicks; check 6
is a chat question to the model, and the person reads the top bar for checks 3 and 6). Clauses:
#577 (h), with the evidence named in each check below. Grade: pass when all nine checks pass;
any failure leaves #577 open with the check's file, line and game date in a comment.

Each check needs a running game with the live channel on, the LLM country at war with a country
that can land (GER against ENG from 1940 is the case the rehearsal 8 review is about), and nobody
clicking for the agent. "The tree" is the world-tree folder the responder reads (its `tree_dir`;
`reference/conditions.md` is in the same folder). Record the file, line and game date for each.

1. **The page exists and is dated.** After the first save of the war is read, open
   `<tree>/fronts/coast_reserve.md`. Pass: the `As of:` line names the newest save's date (the
   save file's own `date=`), and, once the live `div` lines are newer than the save, also says
   `live div lines of <date>` with a date no more than 2 game days before the log's newest line.
   Fail: the file is missing, or `(no save read yet ...)` after a save was read.
2. **An empty coast is listed, a guarded one is not.** Pick two coastal states the country holds
   from the page's list and one coastal state not in it. On the save the page names, `look
   view=state id=<state>` for each. Pass: the two listed states have 0 of the country's divisions
   in that save, the unlisted one has at least 1. Fail: any mismatch.
3. **The reserve count adds up.** On the page, `N of M divisions` under "Your divisions not on a
   front line". Pass: M equals the number of own divisions in `look view=divisions` on the same
   save; with a `Live (...)` line, its `divisions_total` equals the top bar's division count in
   the `army` line of game.log on that date. Fail: either differs.
4. **Kaluga shows.** When the country holds divisions in a state an enemy controls, the enemy's
   section reads `in <TAG>-held states: K divisions (...)`. Pass: K equals the sum of `own=` on
   that run's `LLMB|v5|div` lines whose `ctl=` is that enemy (or the save's own divisions in those
   states when the page says `save`). Fail: the line is missing or K differs.
5. **Fog holds.** Pass: no number on the page or in `look view=coast` equals an enemy `foe=` count
   of an enemy-held state on the same `div` run, and every enemy ship count reads `???` or a range
   unless the intel ledger for that country is at full navy intel. Fail: an exact enemy ship count
   at partial intel, or an enemy count from an enemy-held state.
6. **The live look is live and uses only existing ops.** Ask the model (or post through the
   responder's look tool) `look view=now id=coast`. Pass: the answer's `as_of` reads `game hour
   ... (live: asked the game X s ago)` with X under 5; game.log shows only `LLMB|v5|sight|k=front`,
   `k=country` and `k=states` headers for that look (no other `k=`); `divisions_total` equals the
   top bar's division count at that hour; `save_screen` carries its own `save_date`. With the
   channel not yet attached, the answer has `live: false`, the channel's reason in `why`, and the
   save screen. Fail: any of these.
7. **A launch-plan coast rule compiles and fires.** Before launch, give the plan a rule
   `{"id": "coast577", "when": {"coast_unguarded": true}, "do": [<any harmless order>]}` (or a
   goal review with that `when`). Pass: the plan installs; the game's `error.log` has no line
   naming `llmb_cond_coast_unguarded` or `is_coastal`; game.log has `LLMB|v5|plan|tag=<TAG>|rule=
   coast577` within one game day of the first hour a coastal state the country controls has none
   of its divisions. Fail: an error.log line, or no `rule=coast577` line while the page lists an
   empty coast.
8. **A live front_with rule fires when the front opens.** While the game runs and before the
   enemy holds any state bordering the country's land, add a rule `{"id": "west577", "when":
   {"front_with": "<TAG>"}, "do": [...]}`. Pass: `timeline.jsonl` in the run folder has no
   `live_rule_fired` for `west577` before the first complete `div` run with a `ctl=<TAG>` line,
   and has one within one telemetry tick (one game day) after it. Fail: it fires earlier, or not
   within that day.
9. **The landing case end to end.** When an enemy lands on a coast the country holds: Pass: the
   urgent `enemy_contact` alert of #515 arrives within one game day, and the next `look view=now
   id=coast` lists that state in `your_states_with_enemy_divisions_in_them`
   (the `div` run covers a held state with an enemy in it). Fail: the state is missing there while
   that game day's `div` line shows it held with `foe=` above 0.

### Control profile and AI mods underneath (#641)

Session: S3 (the mods game), with Expert AI (Workshop 741805475) enabled in the playset and
llm_bridge last. Launch: add `--control general` to the S3 line (one LLM country is enough). By
hand: enable Expert AI in the launcher's playset before the launch, as the person does for S3; no
other step. Clauses: #641 (d, e, f live halves), with the evidence below. Grade: pass when all five
checks pass; a failure leaves #641 open with the file, line and game date in a comment.

1. **The start says who runs what.** Pass: each responder's `chat.out` starts with `control
   profile: general` and 17 domain lines, then `AI mod: Expert AI 5.0 (Workshop 741805475)` with
   one line per domain it touches, `strong directive weights on`, and no `LOAD ORDER` line;
   `<run>/control.json` has `"preset": "general"`. Fail: any of them missing.
2. **No copy where the AI decides.** Pass: the installed llm_bridge folder has no file under
   `common/national_focus`, `events`, `common/decisions`, `common/continuous_focus`,
   `common/scripted_diplomatic_actions` or `common/ai_strategy_plans` with the steer_patch header,
   and `common/abilities` has copies (fronts is steered); the game's `error.log` has no line naming
   an llm_bridge file. Fail: a copy in one of those folders, or such an error line.
3. **The planner offers and gives only what it owns.** Pass: every order in the run's
   `deliver.jsonl` and every staged rule in `timeline.jsonl` is one of `set_ai_directive`,
   `clear_ai_directives`, `set_front_order`, `set_ai_posture` or a `front_intent`; any other kind
   appears only as a refusal naming `=ai`. The system prompt file `system_<TAG>_plan.md` has the
   "Who runs what (the general control profile)" block naming Expert AI 5.0. Fail: an order of
   another domain delivered.
4. **The strong weights hold after a load.** Pass: one game day after the start and again one day
   after loading a save, the newest autosave's global flags (`hoi4-harness save-inspect`) list
   `llmb_strong_directives`. Fail: missing on either.
5. **Expert AI keeps its own domains.** Pass: the LLM country's focuses in game.log follow Expert
   AI's picks with no `followed` line from the desk in `decisions.jsonl` (focus is the AI's at
   `general`), and the desk asks nothing (`decisions.jsonl` has no `answered` row). Fail: a desk
   question or a focus pick by the LLM.

### Doctrine weights (#641)

Session: S2 (the probe game), one LLM country with army experience to spend (GER 1936 has it by
1937). Launch: add `--control standard` or any profile with `doctrines=steer`. By
hand: none. Clauses: #641 doctrines, with the evidence below. Grade: pass when both checks pass.

1. **A forbid holds and an only is taken.** Have the model (or a staged rule) give `steer_doctrine
   {"doctrine": "new_mobile_warfare", "level": "forbid"}` and `{"doctrine": "superior_firepower",
   "level": "only"}` before the country takes its land grand doctrine. Pass: `deliver.jsonl` has
   both as `live`, the game's `error.log` has no line naming `common/doctrines`, and the land grand
   doctrine the country takes (the save's doctrines, `hoi4-harness save-inspect`) is
   `superior_firepower`. Fail: an error line, or another grand doctrine taken.
2. **Clear gives it back.** Before the pick, give `{"doctrine": "new_mobile_warfare", "level":
   "clear"}`. Pass: the next save has `llmb_w_doctrine_<row>` at 0 for that row (the row is in
   the installed mod's `llmb_steer_rows.json`). Fail: it keeps 1.

### Focus and doctrines by command (#725)

Joins **S2** (the probe game), after the DLL block of #542/#537/#502, with the same `P`
(`scripts/cmdpost.py`). The three layouts (`CSetNationalFocusCommand`,
`CUnlockGrandDoctrineCommand`, `CUnlockSubDoctrineCommand`) are `static`: read from the 1.20.2.1
executable, never posted into a game. They are `"mode": "named"`: the DLL finds the focus and the
doctrines by name in the game's own tables on the main thread, so a post needs `check=wrapper`.
Nothing is clicked or typed into the game.

**Launch.** S2's command as written, with this branch's DLL or later: `llmb_cmd.log` says
`llmb_cmd named objects`. Pause before each step (`P clock pause`) and take the save each step
names with `P clock save`. `<HAI>` is HAI's tag index (as in the #502 block). The focus ids come
from the save's `focus={ ... }` block of HAI and its tree in `common/national_focus`; the
experience from the country's `experience_status`.

**By hand (the person).** None.

| step | post | clause | evidence that closes it |
|---|---|---|---|
| F1 | `P --need-wrapper --allow-static layout CSetNationalFocusCommand country=<HAI> focus=<a focus HAI can take now, slot free>`, then one game day, `P clock save` | #725 live (a posted focus starts) | `posted=1\|guard=0\|check=wrapper`; the save's HAI `focus={ current=<that focus> }`, its progress started. The focus window, if open, shows it |
| F2 | the same with `focus=<a focus of HAI's tree whose prerequisite is not completed>` | #725 live (the guard refuses a bad post) | `posted=0\|guard=1`, no crash, the next save still has F1's focus running |
| F3 | the same with `focus=GER_rhineland` (another tree) and `focus=no_such_focus` | #725 live (tree mismatch; unknown name) | the first `posted=0\|guard=1`; the second `refused\|...\|the first name finds nothing in the game`; no crash, F1's focus still running |
| D1 | `P --need-wrapper --allow-static layout CUnlockGrandDoctrineCommand country=<HAI> doctrine=<a land grand doctrine>` with HAI's army experience at or above its `xp_cost` after reductions | #725 live (a posted doctrine is taken, experience charged) | `posted=1\|guard=0`; the next save's top-level `doctrine` block has the grand doctrine in HAI's land folder, and `army_experience` lower by the cost the screen shows |
| D2 | `P --need-wrapper --allow-static layout CUnlockSubDoctrineCommand country=<HAI> folder=land track=0 doctrine=<a subdoctrine of D1's grand doctrine's first track>` | #725 live (subdoctrine by command) | `posted=1\|guard=0`; the save has it in track 0, experience charged |
| D3 | D1 again for the naval folder with HAI's navy experience below the cost; D2 with `track=1` and a subdoctrine of track 0 | #725 live (the guard refuses without the experience or on the wrong track) | both `posted=0\|guard=1`, no crash, nothing new in the next save's doctrines |

**Through the routes.** S1 with `--command-route focus-unproven,doctrines-unproven` (or a
control profile with `focus=command`, `doctrines=command` and `unproven=focus,doctrines`) and the
DLL: `deliver.jsonl` has the LLM's focus picks and `set_doctrine` orders as `live` with
`taken by the ... command` text, and none of them also went through the mod's route.

**What a pass moves.** F1-F3 move `CSetNationalFocusCommand` to `confirmed`; D1-D3 move both
doctrine layouts. After that `--command-route focus,doctrines` posts without the `-unproven`
words. A crash at any step: keep the crash folder, the last `llmb_cmd.log` lines and the recipe,
and stop the section; the layout goes to `unsafe`.
### Mod-agnostic layer on popular mods (#643, #648, #649, #650, #655, #656, #657, #662)

Offline evidence: docs/mod-coverage.md (before and after per installed mod, the top-50 table, the
total-conversion map table) and docs/mod-atlas.md. These checks need the live game; nothing below
sends a click or a key. Presses go through the plan path or the live `surface` op, reads through
the probe log lines.

**By hand (the person), in the rig's launcher.** Enable the mods named in each check, `llm_bridge`
last, and start the game. No Workshop subscription is needed: every mod named is already installed.

1. **A selected-window button pressed with a target (#643).** Playset: KaiserreduX
   (`2076426030`). Before the run, `hoi4-harness mod-atlas ... --mod <workshop>/2076426030` and
   pick from atlas.md a `gui_button` marked "runs in the selected state's scope" (or country's)
   that the played country can see. In the run, a `press` order naming it with `target=<state id
   or name>`. Pass: one `LLMB|v5|act|...|ok=1` line; the effect lands on that state (or country),
   not on the played country; error.log has no scope error naming the press file. Fail: `ok=1` with
   the effect on the wrong scope, or a scope error.
2. **A decision with a variable cost (#649).** Playset: Millennium Dawn (`2777392649`). Pick from
   atlas.md a decision whose cost is `var:` or `@constant` (the atlas shows the cost clause). Press
   it. Pass: `ok=1`, political power drops by exactly the cost the decision tooltip shows (the
   person reads it on screen), once. Fail: a different amount, or charged twice.
3. **A target the game computes (#648).** Same Millennium Dawn playset. Pick a decision whose
   targets come from a `target_array` or `targets_dynamic`. Press it on a target in the array.
   Pass: `ok=1`. Press it on a tag not in the array. Pass: `ok=0` with the target clause named.
   error.log: no line naming `any_of_scopes`.
4. **Numbers drawn in list rows (#662).** Playset: KaiserreduX. After the first weekly probe,
   game.log has `LLMB|v5|surfw|...|w=<n>|r=0|v=...` lines for a window with a list, and
   `world/you/surfaces.md` shows `row 1: .., row 2: ..` matching the rows the window draws (the
   person opens the window to compare). Fail: `r=` lines all logging `r=0` (the counter did not
   carry across the scope loop), values from the played country instead of the rows, or an
   error.log line naming `for_each_scope_loop` in `llmb_<TAG>_surface_probe.txt`.
5. **you/systems.md on a total conversion (#655, #656).** Playset: The New Order (`2438003901`)
   as GER, or Old World Blues (`2265420196`). Pass: `world/you/systems.md` names the mod's custom
   windows and ideologies in the mod's words; the world pages name the mod's countries by their
   mod names (no bare tags such as `D01` where the mod has a name), and on TNO the ideologies
   with no English key of their own (27 of 37) show a name on systems.md or the country's page.
   Fail: a bare tag where docs/mod-coverage.md's map table says the tag is named.
6. **Cheat tools are refused (#650).** Playset: KaiserreduX + Toolpack without the Errors
   (`2913150560`), run without `allow_cheats`. Pass: `you/surfaces.md` lists no Toolpack button as
   pressable, and a `press` naming one is refused with "a cheat or debug tool". Fail: any Toolpack
   button pressed.
7. **Player-Led Peace Conferences with a human (#657).** Only if a co-op or human-attended peace
   conference happens: with PLPC (`846066944`) enabled, `you/systems.md` shows the PLPC note, and at
   a conference a human attends the LLM country passes (the note says so). Without a human in the
   war, peace aims apply as without the mod. Fail: the note missing while the mod is loaded.

### Rehearsal 10 fixes: what only a live run can show (#615, #744, #764, #481, #637, #752, #769, #667)

Session: the next long playthrough leg (one LLM country at war, speed 5), and for the last check a
session with three LLM countries like S5. Launch: as the leg itself, each leg in its own `--runs`
folder or graded with `grade_run.py --span launch` (#742), so a leg is graded on its own dates.
By hand: none. Grade: pass when every check below passes; each names the issue it would close.

1. **The focus desk offers only what can start (#615 clause 4).** Pass: in `decisions.jsonl` no
   focus the desk asked about and the model picked fails to start in game.log more than twice in a
   row, and the desk's prompt lists focuses "Left out, their condition (available) fails" when the
   save has any. Fail: the same pick queued and never started three times running.
2. **Plane losses wake at most about once a game week (#744 clause 5).** Pass: in a leg with an
   air war, `timeline.jsonl` wake rows whose reason names "planes lost" (or "lost within the
   hour") come at most about once per 7 game days, each a big hour (100+ planes or a quarter of a
   type) or a weekly total. Fail: such wakes every game day or two.
3. **No diplomacy burst after a load (#764).** Pass: after each load of a save, the first planning
   turn's `deliver.jsonl` has no run of `diplomacy_steer` orders re-sending answers the save
   already holds (rehearsal 10 had about 80). Fail: a burst of 20 or more right after a load.
4. **A planning turn stays under 24 game hours (#481a) and is stamped with its own date
   (#481b).** Pass: `grade_run.py` grades #481a PASS, and #481b lists only turns whose `hour`
   moved too (game time passed inside the turn), not turns with the same hour and another date.
   Fail: a turn over 24 game hours, or a stale stamp.
5. **Save pages keep up and looks are answered (#637 clause c).** Pass: the world tree's builds
   read a save under 45 game days older than the build's date; a `look` stopped by the 20 s bound
   answers with the same look's last answer and says so, not "not ready", whenever the model asked
   that look before. Fail: a STALE PAGE banner over 45 days in chat.out, or a repeated look
   refused as not ready.
6. **A faction line after a load (#752).** Pass: right after a load, before the save watch has
   finished a pass, a chat line to a faction id (for example `faction:axis`) is sent, and
   play-ai.log shows the start save's factions read. Fail: "no faction by that id".
7. **Every LLM country's channel attaches (#769).** Session with three LLM countries. Pass: each
   country's `memchannel.jsonl` reaches `ready` and its `deliver.jsonl` has `live` rows; a goal
   review waiting on a game condition comes due (#510a). Fail: a country that never attaches.
8. **Probes and urgent orders do not wait behind a load's backlog (#764).** Pass: after a load,
   the first condition probe in `deliver.jsonl` is acked within a few game hours of the channel
   coming up, ahead of the queued diplomacy answers, and an urgent turn's orders go out before
   them. Fail: a probe acked only after the backlog drained.
9. **Events the game's AI took are answered for next time (#667 clause d).** Pass: over at least
   one game year, `hoi4-harness speed5` reports the share of the country's events the LLM
   answered, and an event id that fires again is the LLM's from its second firing (the report's
   "ids firing again ... of those the LLM's"). Fail: repeated ids still taken by the game's AI.
