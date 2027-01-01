# A whole game at speed 5

The goal: an LLM plays a HOI4 1.20 country from the first day to the last with the game at
speed 5, and a person watching never sees it stop for longer than a breath. This page says how
far the project is from that, with the measurement behind each number, and what is being built to
close the gap. Issue #644; the report that prints these numbers for any run is
`hoi4-harness speed5 <run folder>` ([speed5.py](../src/hoi4_harness/speed5.py)).

Evidence: rehearsal 10 S1 (GER, 1939-08-15 to 1941-01-10, 146 wall minutes, main f6fe939,
Sonnet planner, clock held by pausing) and its continuation to 1942 (the playthrough legs), in
`C:/dev/hoi4-rehearse/rehearsal10/`; rehearsal 9 for comparison. All runs used the Claude
subscription, vanilla, one LLM country, on the owner's PC.

Since 12-26 there are live runs of the speed-5 way of playing itself, in
`C:/dev/hoi4-rehearse/speed5/`: `ger-1939b` (the first, half a year, 10.4% held), `ger-paths`
(a short one that tested the soak's own paths) and `ger-1939-42` (GER, 1939-08-15 to 1943-12-01,
62 wall minutes in two legs, main 564b094 plus #772). Section 5 has what they showed.

## 1. What speed 5 means in wall time

| quantity | value | source |
|---|---|---|
| game days per wall second, clock free, 1939-08 to 1941-06 | 0.40 (0.25 to 0.53, p10 to p90 of the gaps between holds) | S1 timeline: 480 game days in 21 free minutes |
| the same, 1941-07 to 1942 (the eastern front) | 0.18 to 0.24 | playthrough leg 2 timeline |
| the same, whole 1936 to 1948 campaigns | 0.28 to 0.50 (1.0 to 1.8 wall minutes a game month) | [cost-and-timing.md](cost-and-timing.md), overnight runs of 11-22 and 11-27 |
| one wall second | about 10 game hours until mid 1941, about 5 after | from the rows above |
| a game year, clock never held | 15 minutes until mid 1941, about 30 after | 365 / 0.40, 365 / 0.20 |
| 1936-01-01 to 1948-01-01 (4,383 days), clock never held | about 4.7 hours | 2,008 days at 0.40 plus 2,375 at 0.20 |
| the same at S1's measured pace (clock held 85.5%) | about 21 hours | 515 game days took 146 minutes |

Speed 5 has no fixed rate: the game runs as fast as one core lets it, and that halves once the
big fronts exist.

## 2. What a country is asked, and how fast

Per game year in S1 (1.41 game years):

| what | per game year | in wall time at speed 5 |
|---|---|---|
| planning turns (something happened, a goal review) | 131 | one every 7 s of free running |
| desk questions answered (focus 33, diplomacy 13, production 13, prototypes 1) | 60 | one every 15 s |
| events that fired for the country | 35, every one taken by the game's AI because no answer stood | one every 26 s |
| urgent alerts (war declared on or by the country, a capitulation, a landing, a core state lost, enemy contact in an empty sector) | about 7 (counted from the wake keys) | one every 2 minutes |

A person at speed 5 meets a choice every three to four seconds of running game and answers
most of them by pausing. A reply that takes one second costs the country 10 game hours; the
planner's median turn (6 s) costs 2.4 game days, its 90th percentile (45 s) 18 days, a goal
review on Opus (101 s) 40 days.

## 3. Where the time goes today

S1, 146.3 wall minutes (`hoi4-harness speed5 C:/dev/hoi4-rehearse/rehearsal10/S1/run`):

| | wall minutes | share |
|---|---|---|
| clock held by the harness | 125.1 | 85.5% |
| of that: paused while a decision is made | 119.2 | 81.5% |
| of that: slowed to speed 1 while orders go out | 5.9 | 4.0% |
| clock free | 21.2 | 14.5% |

The grader's `clock` clause printed 42% for this run. It paired each `begin` with the next `end`
of any hold, and a desk hold begins inside a plan hold; paired by hold name the figure is 85.5%,
and the game's own hours agree (35 of the 515 game days passed inside the 212 holds). Rehearsal 9
was 89.6% by the same count.

Holds by reason (212 holds, 195 once overlapping ones are merged; median 8 s, p90 42 s, longest
684 s, 56 over 20 s):

| reason | holds | minutes | median | longest |
|---|---|---|---|---|
| planning turn: something happened in the game | 148 | 110.1 | 10.8 s | 684 s |
| desk: diplomacy | 15 | 11.0 | 41.5 s | 74 s |
| planning turn: a goal review | 2 | 5.0 | 150 s | 153 s |
| desk: focus | 43 | 3.9 | 5.1 s | 19 s |
| desk: production | 3 | 1.1 | 22.7 s | 24 s |

What woke the 148 planning turns: 150 of the wake keys were a state changing hands (most of them
in East Africa, between Italy and Britain), 28 a country joining a war, 20 production notes, and
plane and ship loss counts. Three were wars Germany declared.

Latency per decision kind and model (`usage.jsonl`, `timeline.jsonl`):

| step | median | p90 | worst |
|---|---|---|---|
| pause lands after its trigger is seen | 0.23 s | 0.55 s | 3.5 s |
| DLL command ack (200 `CPauseGame` in a burst, S2) | 15 ms | 44 ms (p99) | |
| planner turn, Sonnet (183 turns) | 6.1 s | 45 s | 600 s (the deadline, #631) |
| planner turn in a process started for it (18 of 100 turns) | 27 s | 113 s | |
| planner turn in a warm process | 4.1 s | 25 s | |
| first token of a planner turn | 2.0 s | 4.7 s | |
| desk answer (`decide`, Sonnet, 85 turns) | 2.7 s | 8.1 s | 10 s |
| goal review, Opus | 101 s | 113 s | |
| chat, quick, speak (Haiku) | 2 to 3 s | 3 to 6 s | 7 s |
| look during a held turn (a peek at speed 3) | 0.55 s | | 147 peeks, 102 s in all |
| orders applied after the decision | 1.1 s | 3.2 s | 11 s |
| a planning turn by tool calls | 1 call 2.6 s, 4 calls 12 s, 8 or more 35 s | | |

The model is 90% of a planning cycle (build 3%, apply 7%; [cycle_report.py](../src/hoi4_harness/cycle_report.py)).
The diplomacy desk's 41 s is not thinking (its answer takes 2.7 s): it is about a hundred
`diplomacy_steer` orders going out at speed 1 under the hold.

## 4. The decision budget

At 10 game hours a wall second nothing a model does is instant, so the budget sorts choices by
what a late answer costs, not by how hard they are.

| class | choices | how it is answered | clock |
|---|---|---|---|
| Reflex: answered before it is asked | the next focus (asked when the current one starts, a whole focus ahead; `set_focus_path`), event options (`answer_events`, `every_time`), diplomatic requests (the standing accept/refuse table), production targets, the plan's conditional rules (judged live by the harness each tick, [baked-plan.md](baked-plan.md)) | no model call at the moment it matters; the staged answer is delivered by the harness or taken by the game | never held |
| Background: answered while the game runs | every desk question, a state changing hands far away, loss counts, a country joining a war, war justifications, goal reviews, the monthly look | a model turn with the game running; the answer is 2 to 40 game days late, and none of these is lost by being late | not held |
| Short hold: the world just changed under the plan | war declared on or by the country, a capitulation on its side, an enemy landing, a core state lost, enemy divisions in an empty sector, a front collapsing | a model turn under a pause, capped: the clock is let go after the cap whether or not the turn has finished | held, at most 20 s, within the budget |
| The model's own choice | `game_clock` pause, resume and speed | the model asks; the harness does what it is told | not counted against the harness |

## 5. The target

A seamless speed-5 game, as the grader checks it (`scripts/grade_run.py`, clauses `#644a` and
`#644b`):

- the harness holds the clock (paused or slowed) for at most **5% of the wall time**;
- **no single hold is longer than 20 s**, counting the time the game stood under it: wall time
  in which the log's game hour moved on is not counted (the report prints begin to end too).

For the 4.7-hour game of section 1 that is at most 14 minutes of holds. Today it is 85.5% and
684 s: about a hundred times the budget, and four fifths of a full game's 21 hours.

Not holding has a price, and the report prints it: the game hours that pass between a wake and
its orders being applied. Held, that was 2 hours at the median in S1. Unheld it is the model's
turn length times ten: a median of about 2.5 game days, 18 at the 90th percentile.

### The live runs

| | S1 (`pause`) | ger-1939b (`urgent`, first run) | ger-1939-42 (`urgent`, after #759 to #768) |
|---|---|---|---|
| game time | 1939-08 to 1941-01 | 1939-08 to 1940-02 | 1939-08 to 1943-12 |
| wall minutes, legs | 146, 1 | 13.4, 1 | 62.0, 2 |
| clock held, share of wall (`#644a`, at most 5%) | 85.5% | 10.4% | **4.0%** (leg 1 4.97%, leg 2 3.4%) |
| longest hold (`#644b`, at most 20 s) | 684 s | 20 s | **17.4 s** |
| holds | 212 | 5 | 26 (median 4.3 s, p90 10.5 s) |
| clock free, game days a wall second | 0.40 | 0.257 | 0.441 (0.43 to 0.66 until mid 1941, 0.27 to 0.41 after) |
| urgent wake to its orders, game hours (`#759a`, median at most 48) | 5 (n=3) | 1,875 (n=5, longest 2,425) | **3** (n=28, p90 6, longest 7) |
| other wakes to their orders, game hours | 2 (n=191) | 1,664 (n=42) | 608 (n=248, p90 1,208) |
| urgent alerts a rule answered with no hold | | | 7 |
| planning turns a game year | 131 | 13.8 | 14.6 |
| tokens a game year | 26.9 M | 5.4 M | 6.1 M |

The grader passes `#644a`, `#644b` and `#759a` on both legs of ger-1939-42.

How a wake is counted changed between the second and the third column. The report used to
pair each planning turn with the first wake before it and printed a median of 181 game hours
for ger-1939b; a wake that came while a turn was being made was never counted. Counted per wake
(`speed5.reactions`, #759), each to the orders of the first turn that started at or after it,
the same run's urgent wakes waited a median of 1,875 game hours. Three causes, each in its
timeline, and what was built for each:

- One plan job at a time: an urgent wake that came during a background turn waited for it, and
  two holds were spent with nothing to hold for. Urgent alerts now have a lane of their own
  (#761): their own thread, model process, tool host and hold. The 29 urgent turns of
  ger-1939-42 took a median of 2.9 model seconds (p90 9.5) on Haiku, with no extended thinking,
  no file tools and at most six steps; one was cut at its 16 s deadline. The planner follows in
  the background with what the urgent turn did.
- A planning turn does not fit in a 20 s hold (27.7 s for the one that was held, ten model
  steps). The urgent turn above does.
- Four of the five holds were for wars Germany declared itself, with a rule of its plan waiting
  on each. Such an alert is now a reflex (#760): the rule answers it, nothing is held, and the
  planning turn starts in the background at once. Every planning prompt under a paced hold lists
  the reflexes in force and the urgent alerts with nothing staged.

Of the 28 urgent turns, 18 were for enemy divisions seen in a state the last front picture did
not show, 6 for a core state lost or a landing, 1 for a war, and 3 for an operative captured,
for which a stop can do nothing (#780: they no longer hold). Half of them (14) changed nothing
in the plan.

What a wake that is not urgent costs is the gather plus the turn: 30 s (10 s at war, #768) and
a planning turn of 24 s at the median, at 10 game hours a second. A state changing hands is
read by the planner about 25 game days later. That is the open price of this way of playing
(section 9).

The pace. ger-1939b ran free at 0.257 game days a second against S1's 0.40; ger-1939-42 ran the
same save and months at 0.43 to 0.60, so nothing in the harness holds the game back when the
clock is free. The soak now samples the game's and the machine's CPU every poll (`rate.jsonl`,
#762): the game used 4.9 cores throughout, every other process 6.9 to 9.0 of the 16, and the
pace fell with them (0.52 days a second in the third of the samples with the others at 6.5
cores, 0.41 with them at 9.8; r = -0.35 over 164 samples) as well as with the year. ger-1939b
has no such samples, so its figure cannot be taken apart after the fact; a busier machine is the
reading the later runs support. Other sessions run on this PC during every soak.

## 6. Cost and rate limits over 1936 to 1948

S1 used 37.9 M tokens in 296 model turns (34.3 M cache reads, 3.4 M cache writes, 308 k output):
26.9 M tokens and 210 turns a game year, 15.6 M tokens and about 120 turns a wall hour. On the
subscription that is $0 per token; the same tokens at API list prices are $20.33 for S1.

| over 12 game years, at S1's rates | |
|---|---|
| model turns | about 2,500 (1,570 planner, 720 desk, the rest chat and reviews) |
| tokens | about 320 M (290 M cache reads, 2.6 M output) |
| API-equivalent | about $175 (planner 77%, goal reviews on Opus 12%, desk 10%) |

Rate limits: the subscription's limits are not published as token counts, so this is what was
seen, not what is allowed. Across 6.8 hours and 547 turns of rehearsal 10 (S1 and the
playthrough, up to 157 k output tokens and 150 turns in one hour) no turn was refused for a
limit; two turns failed, both at the 600 s deadline. A full game at today's rate is three such
days back to back. The wake rate is the lever: 106 of S1's 184 planning turns changed nothing
in the plan.

## 7. What breaks in a long run

| failure | evidence | state |
|---|---|---|
| The game slows in the war years | 0.40 to 0.20 game days a second from mid 1941 (section 1) | the engine's; the budget is in wall time, so it holds |
| Game memory | 8.3 GB private after 7 hours on DirectX 11 (flat at 7.5 to 7.9 GB over 6 hours on 11-27); OpenGL reached 49 GB in 4.4 hours | DirectX 11 is required ([cost-and-timing.md](cost-and-timing.md)); nothing restarts a play-ai game |
| Save size | 65 MB at 1939, 78 MB at 1942; a world tree build from a save takes 65 to 209 s and its pages run 55 game days behind (#637) | open, #637 |
| Model context | planner context reached 155 k tokens in S1 and 170 k in the playthrough; the process is rebuilt past `max_context_tokens` and each rebuild is a 27 s turn | bounded, at the price of cold turns |
| Run folder growth | 8 MB after 7 hours (memchannel.jsonl 3.2 MB, timeline 1.3 MB, deliver 1.2 MB); game.log 4 MB per session | not a limit for a 21-hour game |
| A planning turn that never ends | two turns hit the 600 s deadline (#631); staged rules were lost | the staged rules are kept since #632; a hold is let go at 900 s |
| Thread leaks | tool-server and live-front threads left running by tests (#604, #607) | fixed; the thread guard fails a leak |
| The game or play-ai dies | play-ai tidies up when the game exits and does not start it again; a responder that exits is restarted three times ([responder_watch.py](../src/hoi4_harness/responder_watch.py)) | `soak run` starts the next leg from the autosave: shown live in ger-paths (the game process was ended at 1939-10-21, leg 2 began from the autosave of 1939-10-01 and reached the end date) |
| The date stands still | a hold nobody ended, a load that came up paused | `soak run` resumes once, then ends the leg: shown live in ger-paths (the game was paused from outside through the command DLL; one nudge, the run went on) |
| A planning turn that waits before its model call | one turn of ger-1939b wrote `plan_start` and called the model 283 s later | not seen again in 72 turns of the later runs (longest 16.7 s); a turn that waits over 20 s there now writes a `plan_stall` row with its thread's frames (#759) |
| Resume | plans, goals, chat and the baked plan are kept per matchup folder and reused on the next start; the game's monthly autosave is the only game state | works by hand; one session folder then holds several sessions (the report leaves the gap out) |
| The command DLL across saves and relaunches | 12 `CAutosave` posts acked in S1 with no crash; the DLL is loaded 60 s after each game start (#535) and attaches per game process | holds within a process; a relaunch loads it again |
| Stale pages under a running clock | 5 STALE PAGE answers in S1 while the clock was held 85% of the time | gets worse unheld; #637 is the fix |

## 8. What is built, and how to run it

Each item is an issue with an Acceptance line and a PR.

- #644: this page, `hoi4-harness speed5`, the grader's `#644a` and `#644b` clauses and the
  corrected `clock` clause.
- #647: `play-ai --clock-hold urgent`. Only a planning turn an urgent alert woke pauses the game,
  for at most `--hold-cap` seconds (20), within `--hold-share` of the wall time (0.05) plus one
  minute; desk questions and every other turn are answered with the game running
  ([pace.py](../src/hoi4_harness/pace.py)). It is the default since ger-1939-42 passed the two
  clauses, with a gather of 30 s unless one is set; `--clock-hold pause` is the old way, and the
  benchmarks (`bench-live`) ask for it so their arms are compared as before.
- #854: pausing is one setting, `--pause` / `pause=` in the control profile
  ([control-levels.md](control-levels.md#pausing-one-setting-854)): `auto`, `off`, `urgent`, `own`,
  `all`. `auto` is `urgent` in an unattended run, so the speed-5 default above is unchanged, and
  holds nothing when a person plays in the game (a person tag, even with `--clock harness`): in
  the owner's game of 12-27 each nuke paused the person's game once per LLM country. `own` holds
  only for an urgent alert about the country itself. A rehearsal with `--me` that wants the
  holds passes `--pause urgent`. The LLM's own `game_clock` follows the same setting and `timing`.
- #652: `play-ai --plan-gather SECONDS`. News that can wait gathers for that long after a
  planning turn, so one turn reads a batch; an urgent alert, a person, a due goal review and a
  turn the model asked for start at once. 30 s is about 12 game days at speed 5.
- #654: `hoi4-harness soak run`. A game from a save to an end date in as many legs as it takes:
  play-ai per leg, the date read from the session (no forced saves), the next leg from the
  autosave when the game exits or its date stands still, `soak.json` and `report.md` per run
  ([soak.py](../src/hoi4_harness/soak.py)).

- #759: the report counts every wake to the orders of the turn that answered it, urgent wakes
  apart, and the grader's `#759a` wants the urgent median at or under 48 game hours. `wake` and
  `plan_start` rows say `urgent`; `decided` rows say how long the turn waited before its model
  call; `plan_stall` rows say where a long wait was.
- #760: reflexes ([reflexes.py](../src/hoi4_harness/reflexes.py)). An urgent alert a rule of the
  plan answers (a war a rule waits on or declared, a capitulation, a landing or contact with a
  standing guard rule) holds nothing and writes a `reflex` row.
- #761: the urgent lane ([urgent_lane.py](../src/hoi4_harness/urgent_lane.py)). Role `urgent`
  in `--role-model` (the chat model unless set); the deadline is the hold cap less 4 s, and what
  the turn staged by then is applied; a refused rule is said back once while the game stands.
- #768: the gather is a third as long while the country is at war (`--plan-gather-war` sets it).
- #762: `soak run --warm-up SECONDS` (240): a leg runs at speed 1 until the live channel is
  ready (91 s and 28 s in ger-1939-42), not through the first game month at speed 5 with every
  order queued. `rate.jsonl` has the pace and CPU samples.
- #776: `soak run --resume` with a later `--end` takes a finished run further from its autosave,
  in the same session (ger-1939-42's second leg).
- #780: an alert no stop can help (an operative captured) holds nothing under a paced hold.
- #1063: v1's full games.
  - `soak run --no-person` runs with nobody in a seat; `--ai` names every LLM country. The save's own player country stays the player's, so the start save needs a small seat.
  - `--playset` loads the mods the rig's launcher enables instead of vanilla. `plan` lists them; `run` refuses when the launcher enables none.
  - `--strict` grades the run against `V1_CRITERIA` in soak.py:
    - no crash: one leg, ended by the end date. Any restart from an autosave fails this, even when the run goes on to the end;
    - the end date reached;
    - LLM online: no responder ended, and no country went 30 min without a timeline row while the date moved;
    - nobody stepped in: no chat line from a person, no other game started;
    - disk.
    A failed criterion makes the status `failed` and the exit code 1. Without `--strict` the verdict is still written, but the status is decided as before.
  - Every `--watch` seconds (60), `watch.jsonl` gets a row:
    - the game's memory;
    - free disk space;
    - per country: live channel readiness and queue, age of the last timeline row, chat output size;
    - the DLL's acks since the leg began;
    - chat lines by sender.
  - Free space under `--disk-floor` GB (10) ends the run, with the game paused, saved and ended by its pid.
  - report.md has the criteria table and a memory, ack, chat and disk summary.

A soak in the rehearsal rig (no input; the game is started by play-ai and driven by the command
DLL; only its own pids are ended):

```
hoi4-harness soak run --rig C:/dev/hoi4-rehearse --name ger-1939 --save R10_S1_1939.hoi4 \
    --ai GER --me HAI --start 1939 --end 1943-12-01 \
    --dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll
hoi4-harness speed5 C:/dev/hoi4-rehearse/speed5/ger-1939/session
python scripts/grade_run.py C:/dev/hoi4-rehearse/speed5/ger-1939/session/play-hai-vs-ger --only "#644,#759,clock"
```

`soak run --resume` goes on from `soak.json`. The run does not start while another game runs
(checked live against a game of another session: the rig's process list named it), and puts its
own game away when one appears during a leg; that second half has only been run against the
fake rig of the tests, since showing it live means starting a second game.

## 9. What is left

- News that is not urgent reaches the planner about 25 game days after it happened (median 608
  game hours in ger-1939-42): the gather plus a planning turn of 24 s, at 10 game hours a
  second. The levers are the planner's turn (19 model steps in a long one; fewer looks, a
  smaller prompt) and more of the plan as rules that fire with no turn.
- Eighteen of 28 urgent turns were for enemy divisions seen in a state the last front picture did not
  show, some of them far from any front of the country (Tlemcen, Macedonia). Which of those
  are worth a stop is the perception's call (`perception.py`).
- The urgent turn answers from its prompt and half of them change nothing. Whether its
  orders are good ones has not been judged; the planner checks them in the turn that follows.
- 1936 to 1939 and the years after 1943 have not been run this way, nor has a game with more
  than one LLM country (each has its own lane, and all share one budget).
- Events nobody answered: all 49 events that fired for Germany in S1 were taken by the game's AI
  (#667). An event that fired once can be answered for the next time (`answer_events` with
  `every_time`) by a background turn; this is desk work (`decisions.py`).
- The world tree's save pages at speed 5 (#637): with the clock running they fall further behind.
- The orders queued before the live channel is ready go out one a game hour in the order they
  were queued (64 at the start of a leg in ger-paths), and a condition probe waits behind them.
- A relaunch between legs loads the command DLL again after its 60 s gate; a leg costs about
  three minutes of start-up. Memory was flat on DirectX 11, so legs are for crashes, not for
  leaks.

### Left alone for a night (#1080)

`soak run --detach` returns at once; the run goes on by itself and writes `soak.out`, `report.md`
(rewritten every watch row) and `watch.jsonl` in its run folder. Leave `--end` out to take the
loaded defines' `END_DATE`. The PC is asked not to sleep, but closing a laptop's lid still does.
With `--strict`, "LLM online" is lost when a country's live channel is down (or takes no order with
some queued) for 120 s of running clock, 360 s before a leg's first attach; drops that recover are
listed in the report.
Stop it by ending the runner's pid (printed at the start), then play-ai and the game.
