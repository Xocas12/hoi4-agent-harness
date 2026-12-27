# Front intent and the tactical controller (#530)

`set_front_order` says what one stretch of front does. It does not say how many divisions stand
on it, and nothing in the harness moved a division. Rehearsal 8 showed the cost: 36 to 52 German
divisions sat in the Kaluga salient for two years, and the west had 1 to 4 when the Allies landed.

The `front_intent` tool states the operational intent. A controller carries it out.

## The tool

| action | arguments | meaning |
|---|---|---|
| `hold` | `state` | keep the line there, no attacks |
| `attack` | `state`, `pace` (push, exploit, attack, careful, probe) | attack there |
| `pull_back` | `state`, optional `to_state`, optional `divisions` | take divisions off that stretch |
| `reserve` | `state` | form a reserve there |
| `move` | `state`, `to_state`, `divisions` | shift N divisions from one front to another |
| `clear` | `state` | drop the intent; the game's AI takes the stretch back |
| `list` | | the intents standing, and what became of each move |

`state` is where the country's divisions stand on that front. One intent stands per state; a new
one replaces it. The book is `<run_dir>/front_intents.json` and survives a restart. The planner
has the tool when the live channel is on, and its prompt lists the intents standing.

## Two routes

`decisions.routes_for` carries a `fronts` kind beside the five decision kinds.

**The mod route** works everywhere and is the fallback. Each intent becomes `set_front_order`
posts:

| intent | front order |
|---|---|
| hold | `hold` |
| attack | the pace |
| pull_back | `withdraw` |
| reserve | `reserve` |
| move | `thin` at the source and `reinforce` at the destination (a posture standing there is left alone: it asks for divisions already) |
| clear | `clear` |

`withdraw`, `thin` and `reinforce` are new (front_orders.ALLOCATION). They change how many
divisions the AI keeps on a stretch through `front_unit_request`, which takes negative values
(common/ai_strategy/_documentation.md:318; vanilla ENG.txt and CHI.txt use -40 to -100):

| order | front_unit_request | front_control |
|---|---|---|
| `withdraw` | -100 | attack off |
| `thin` | -50 | none |
| `reinforce` | +150 | none |

The mod route cannot count. It shifts the AI's allocation, over days. The three orders attach to
the front the flagged state lies on, so a mod-route `move` only means something between two
fronts: on one front against one enemy the -50 and the +150 land on the same front.

`reinforce` also raises the unit demand of the AI theatre that holds the flagged state, by
`front_orders.DEMAND_VALUE` (10) divisions (#825, `theatre_distribution_demand_increase`, one
generated block per state in `llm_bridge_demand.txt`). The AI hands out its divisions per AI
theatre, at most 25 states each (`NAITheatre` in the defines), so on one long front this
still separates the destination from the source, where `front_unit_request` cannot. The
bench measures whether it keeps moved divisions in place: the hold pass's `arrived` count.

A post the live channel does not take (the game's guard, a mod installed before these orders)
is reported to the model as not in force. The desk keeps no plan rule for it; the model is told
to give it as `set_front_order` in a rule if it wants the plan to carry it.

Clearing or replacing an intent clears the flags it left on other states (a move's `reinforce`
at its destination), unless the plan or another intent has put a posture there since.

**The command route** adds unit commands for `move` and `pull_back` with a `to_state`
(micro/tactical.py). The controller reads the country's divisions from the newest save, picks the
ones standing at the source (most organisation first for a move, least first for a pull back) and
posts one command each through the command DLL: `CMoveCommand` into a neighbouring state,
`CStrategicRedeploymentCommand` otherwise, or when the injected DLL only takes recipe v2. Handles
are the `{type, id}` pairs the save writes; nothing is read from the game's memory, and a handle
that no longer exists is refused by the command's own check.

**Unit orders never go out alone (#540).** The country is run by the game's AI, and a division
moved against the allocator's wishes is marched back: that is what the rig showed (below). So
the mod-route orders of the table are posted on the command route too, when the intent is given
and before its first unit command:

| intent | steering | then |
|---|---|---|
| move N from A to B | `thin` at A, `reinforce` at B | N unit commands |
| pull_back from A to B | `withdraw` at A | its unit commands |

If a steering post is not in the game (the live channel sends it to the plan, the game's guard
refuses it, or it is only queued while the channel is not ready), the intent gives no unit
orders at all: it stays on the mod route, and the `intent` row in
`micro_decisions.jsonl` says which post was lost (`route_why`, and `steering` with each post and
whether it was taken). A posture already standing at a move's destination counts as its steering
there.

The rule is asked again before every pass of the controller, so a book written before it (a
move with no `thin`) or left by the control arm gets its steering before any more unit orders.
A state carries one order, so a later order of the model's on a state a standing move steers (a
`clear` at its destination, a second move out of it) replaces that steering: the newer order
stands, and the older move gives no more unit orders and says so. Replacing or clearing one
intent does not clear a flag another standing move or pull back relies on.

The command route is used when a command route was given for `fronts`, the DLL is in the game
and ready, the redeployment's layout is confirmed, a fresh save names divisions at the source,
and the intent names a destination. Each of those is asked when the intent is given; when one
fails (a save and queued steering are waited for instead, see "Waiting" below) the intent goes
by the mod route from the start, with the reason in the answer to the
model and in the log. If the route goes down later (the game relaunched without the DLL), what
is left of the intent falls back the same way. Both unit commands are `status: confirmed` since
the rig session of 2026-12-25 ([unit-commands.md](unit-commands.md#what-the-rig-showed-2026-12-25)).

`play-ai` gives the route with `--command-route fronts` (it can stand beside `production`:
`--command-route production,fronts`). It needs `--command-dll` and the live channel; without
either a line says so and the intents go by the mod route. The front desk shares the session's
one command link with the clock and the production route, and asks it at every order, so a DLL
that attaches after the game has settled, or again after a relaunch, serves the next intent.

### Waiting for the steering and a fresh save (#639)

In rehearsal 10 no `move` gave a unit order: 3 of 6 in leg 1 had their `thin` and `reinforce`
only queued (a planning turn holds the clock, so the live channel answers "game paused"), and the
rest, all 13 of leg 2, found no save within 10 game days of the game (the world tree's save runs
a median 55 game days behind at speed 5, #637). Neither sends an intent to the mod route now.

- **Queued steering.** A command-route intent whose posts are only queued waits for them
  (`waiting: ["steering"]`). The desk follows each post's queue item: the delivery's listener
  (`FrontDesk.on_settled`), and the `dequeued` / `superseded` rows of `deliver.jsonl` for answers
  given before a restarted process registered it. All live: the unit orders go out at the next
  tick. One refused (the game's guard, a fallback to the plan), dropped from the queue or replaced
  by a later order: the mod route, with the reason.
- **Divisions from a fresh save.** With `--command-route fronts` the route knows the saves folder
  (`<Documents>/save games`, or the folder of `--live-save`). The desk reads the newest whole save
  there that is at most 72 game hours behind the game (240 before the hold), and only the country's `units` block of
  it (`micro/own_units.py`): on a copy of rehearsal 10's 75 MB `autosave-leg1-end.hoi4` that takes
  0.17 to 0.30 s (median 0.19 s over 7 reads, the game running on the same PC), against 1.5 s for
  the save reader's country block and 30 s or more for the world tree's pass, and it names the
  same 137 divisions with the same provinces and organisation. When no save on disk is fresh it
  asks the game for an autosave (`CAutosave` over the session's command link, at most once a
  minute; written within about 2 s, also while paused) and the intent waits
  (`waiting: ["save"]`); the next tick reads it. A read runs on a worker thread and no call waits
  for it more than the tool server's look bound (`tools.LOOK_BOUND_S`, 20 s where the session has
  it).
- **The bound.** An intent waits at most `WAIT_HOURS` (240) game hours or `WAIT_S` (900) wall
  seconds, whichever comes first, then goes to the mod route with what it waited for. 900 s covers
  a planning turn's hold (600 s) and the queue's drain.

Each change is an `intent` row in `micro_decisions.jsonl` with `change`: `given; waits for
steering` (or `save`), `steering live: unit orders go out`, `save read (N division(s) at the
source): unit orders go out`, `to the mod route`. Rows of a waiting intent carry `waiting`, and
`save` (what the save source found) when it waits for a save. `action=list` shows `unit orders
wait for its steering to go live (thin at state A, reinforce at state B queued)` or `... a save
at most 72 game hours old to name its divisions: <what the source found>`.

What that session showed of the controller, run by `scripts/front_intent_probe.py` on ENG in an
observer game:

- The caps held in a game: 15 divisions from state 452 to 447 went as 10 orders in game hour
  1945.03.01.02 with one deferral row, then 5 in the next hour.
- A refusal by the game (no land route out of Gibraltar) came back `guard=1` and was recorded as
  the game's, not retried that hour.
- The orders were taken (each acked `posted=1`; three posted separately had their path and
  `move_priority=player_order` in a save 1.5 game days later) but did not last: after 16 game
  days 1 of the 15 was at the destination, 3 were elsewhere on the AI's own orders and 11 were in
  the source state, sent back or never left. The probe posted
  no mod-route orders, so nothing told the game's allocator to want fewer divisions at the source.
  Whether `thin` plus `reinforce` beside the unit orders keeps them there is not measured yet
  (the pairing check below is how), and neither is the controller against the plain AI (#304).

### The same steering from two intents, and the queue's order (#660)

Two moves into one state both post `reinforce` there. The live queue keeps one item per state
for `set_front_order`, so the second post replaces the first while both are queued. When the two
are the same order, the queue's drop says so (`... still queued (same_as <item>)`, also in
`deliver.jsonl`), and the first intent waits for that item instead of going to the mod route: it
is the same order at the same state, still on its way. A different order at the state (a `clear`,
a `thin`) still sends the older intent to the mod route.

`set_front_order` goes ahead of every other queued order (`live_queue.PRIORITY_ORDERS`), first
in first out among front orders, condition probes last as before. After a load in rehearsal 10
the queue held about 47 items, mostly diplomacy answers, and a front intent's steering waited
304 s, 3.5 game days, behind them, with its unit orders waiting on that steering. This covers the
model's own `set_front_order` posts too: they are front steering as well, and nothing else in the
queue depends on going before a front order.

### Unit orders that do not hold (#660, not changed)

The three divisions i3 marched from state 66 to 86 on 1942-07-24 were in states 65, 68 and 56 on
1942-09-01, none at 86, with `thin` at 66 and `reinforce` at 86 live the whole time. That save has
all three on `move_priority=front_order`, in combat in August, and in other armies than on 07-19
(Army 6 and Army 10 then, Army 15 and Army 7 by September): the game's AI regrouped its armies and
took them back. A `CMoveCommand` is one player order; the division stays in its army, and the
army's front order is what the allocator follows. The steering moves the allocator's wish
between fronts, it does not move a division between armies.

Two leaf changes were weighed and not made:

- Re-ordering a division a later save shows away from the destination. The desk only knows where
  a division stands when it reads a save, and a fresh one every few game days means asking the
  game for a 75 MB autosave about once a minute for the whole hold. Telling "left after it
  arrived" from "still on the way" needs a save while it is there. And a re-order is again one
  player order against the army's front order, which is what took it back the first time.
- Putting the moved divisions under the destination front's army. That is the lever the reading
  points at, and it is `COrderAssignCommand` (an existing army, its handle at +0x40) or
  `COrderGroupCommand` (a new army in a theatre): both `static`, neither posted, and the second
  crashed the game once (#537). It needs the rig steps of #537 first.

Whether the marches of #660 hold is the live measurement of #660 clause (d): at least 10 unit
orders acked `posted=1`, `tactical.outcomes` after 1 and 14 game days, against the mod route alone
and no intent, from the same save.

### Holding: the hold pass (#733)

The rig probe of 2026-12-26 settled the army question. GER was run by the plain AI from the
1942-07-19 save. Two divisions were grouped into a new army with `COrderGroupCommand` (acked
`posted=1`; the next save had Army 14 with both). By day 3.5 the AI had moved them into Army 7
and Army 10 on `front_order`, and Army 14 was gone. Nine other divisions with a redeployment or a
march were all back on the AI's orders by day 3.5. On a country the game's AI runs, a new army is
regrouped as fast as a lone order, so army assignment is not what keeps a division there. An
existing army does no better: `COrderAssignCommand` (#869) put two divisions into the army
fronting the destination, the AI took one out within 1.5 days, and neither moved toward that
front in 7 days, while two divisions only marched there arrived (docs/unit-commands.md).

What a player does instead is order the division back. For `tactical.HOLD_HOURS` (30 game days)
after a move or pull back with a destination, the controller looks at the divisions it ordered,
at most every `HOLD_EVERY_HOURS` (48), in a save newer than its last look. A division outside the
destination state and not marching there (the last province of its `path` is not in that state)
is ordered back: a march when its state touches the destination, otherwise a redeployment to a
province with no battle. That happens at most `MAX_REORDERS` (4) times per division, inside the
same caps. A division that arrived, is on its way, or is gone is left alone. Each look writes
`re-ordered` rows, or a `held` row when every division is where it was sent. `action=list`
counts the orders back. The responder keeps ticking the desk while an intent is in its hold.

Divisions are named from a save at most 72 game hours behind the game (`own_units.FRESH_HOURS`;
it was 240). The game is asked for an autosave when none is that fresh.

The hold can be switched off: the control profile option `nohold=micro` (command-route word
`fronts-nohold`) posts each intent's unit orders once, with no hold pass after them. It exists
for the benchmark's `micro_free` arm (#798), which tells a tug of war with the game's AI apart
from unit orders that hurt by themselves.

**Concentration (#923).** The rig probes of #869 found that the game's AI fights a division
that arrives near its front where it stands: of 10 divisions marched to one province, 7 were 1 to
3 provinces from it after 21 game days, 1 in it, whatever kind of province they came from. So the
lever is how much force reaches a sector, not the province it stands on. The control option
`conc=micro` (command-route word `fronts-conc`) makes the hold pass leave alone a division
standing, or marching to a province, within `tactical.SECTOR_STEPS` (2) provinces of the
destination state, and order back only one that left that sector. `tactical.outcomes` counts
`within_2` beside `arrived`. `nohold=micro` and `conc=micro` both change the hold pass and are
not taken together. The benchmark's `micro_conc` arm runs it and scores `sector_provinces`
(docs/benchmark.md).

### Retreating divisions (#775)

A division that is retreating from a lost battle cannot be given orders, and the save marks it
with `retreat=yes` in its block. The units read takes it (`Unit.retreating`,
`Source.retreating`). A move or pull back orders retreating divisions after the ones standing,
whatever their organisation; one left alone at its source is still ordered. The hold leaves a
retreating stray for its next look, and its `held` row counts them as `retreating`.

Every order row for a division the save shows retreating carries `retreating: true`, and one on
the rails (`strategic_redeployment=yes`) carries `redeploying: true`. The live bench run this came
from (`ger_1942-micro-s1`) had 48 marches refused by the game's check, following the division and
not the province. Only 2 to 5 of GER's 125 divisions were retreating in its saves, so retreat may
not explain them all; the rows now say which ones were retreating or on the rails.

## Limits

- At most 10 unit orders per in-game hour per country.
- At most one order per division per in-game hour.
- The caps are kept in `<run_dir>/micro_budget.json`, so a restart inside an hour does not open a
  second budget. The hour only moves forward: a reading a little behind (a stale tail of game.log)
  is the same hour, and only one more than 48 hours behind counts as a reload. With a log and no
  stamped line in its tail the hour is unknown and nothing is posted.
- An intent orders only the divisions that stood at its source when it was given, each once. Two
  intents never order the same division. The same intent given again changes nothing.
- An order over a limit waits for a later hour.
- A strategic redeployment goes to a province of the destination state with no land battle in
  it, since the game refuses one into a battle (#731), and as a `CMoveCommand` when every
  province there has one.
- A strategic redeployment the game's own check refuses marks its province: the next hour the
  intent's redeployments and hold re-orders go to another quiet province of the state (#810).
  After two refused provinces the intent's orders go as `CMoveCommand` marches (#660;
  [unit-commands.md](unit-commands.md#why-the-redeployment-was-refused-660)). Each refusal counts
  as one of the division's three tries.
- A refusal by the game's own check is recorded as the game's, is not asked again that hour, goes
  behind the divisions not yet tried, and is given up after three refusals.
- A post with no ack counts as given: the game may have run it, so it is not sent twice.
- The save the divisions come from must be at most 3 game days behind the game. With none on
  disk the game is asked for an autosave and the intent waits for it, at most 240 game hours or
  900 s (#639).
- The controller can build two commands, the move and the redeployment. The route also posts the
  autosave when no save is fresh (at most once a minute). There is no pause or speed command.

Every intent, post, deferral, refusal and fallback is a row in `<run_dir>/micro_decisions.jsonl`
with `controller: "tactical"`.

## Does it beat the game's AI

Not known. #304 found that an earlier micro rule played worse than the plain AI, so nothing here
is claimed until it is measured:

- `tactical.outcomes` reads a later save and counts, per intent, the divisions that arrived, are
  on the way, or are back at the source. A move the AI undoes shows there, not in the ack.
  `front_intent action=list` prints it.
- Whether the country does better is the S11 comparison (`front_eval.compare`,
  docs/s11-front-eval.md): the same save run with and without the controller.

## The pairing check (#540, not run yet)

The question: does the mod steering beside the unit orders keep the divisions where they were
sent? Two arms from the same save, the same move, read at the same two moments.

`--command-route fronts-unpaired` is the control arm: the unit orders with no steering, which is
what the 2026-12-25 probe posted. It says so at start-up, and nothing else turns the steering
off. It is not for a session anyone means to play.

`scripts/front_move_eval.py state` states the move without a model. It appends one
`front_intent` call to `<run>/front-intent-probe.jsonl`; the country's responder reads the file
at its next tick, gives the call to its front desk exactly as a tool call, and writes the desk's
answer to `front-intent-probe.out.jsonl`. How far the file was read is kept beside it, so a
restarted responder states nothing twice.

Per arm, in the rig (a throwaway observer game, never a rehearsal that is running):

1. Start from the same text save both times, with the country run by the game's AI and at least
   15 of its divisions in one rear state A, and a second state B it holds on another front.
   Give each arm its own runs folder: the session folder is named for the matchup, so two arms
   under one folder share `front_intents.json`, and the second arm's move would be answered
   "that intent already stands" and post nothing.
   `hoi4-harness play-ai --me HAI --ai ENG --clock harness --live-channel --command-dll <dll>
   --command-route fronts --runs <folder>/paired` (the second arm: `fronts-unpaired` and
   `--runs <folder>/unpaired`). `<session>` below is `<that runs folder>/play-hai-vs-eng`. Wait for the responder's line
   `front intents ENG: unit orders go through the command route, beside the mod steering`
   (the second arm: `WITHOUT the mod steering`) and for `command channel: attached to PID`.
2. Take a named save, `<arm>-0`. Within the first game day:
   `python scripts/front_move_eval.py state --run-dir <session>/eng move state=A to_state=B divisions=15`.
   The answer must say `15 are ordered directly`. If it says `No direct unit orders (...)`, the
   reason is in the brackets and the arm has not started: fix that first. Since #639 an answer
   `Its unit orders wait for ...` is normal (a planning turn holds the clock, or a save was asked
   for); the orders follow at a later tick. If it says
   `that intent already stands`, the run folder is not a fresh one.
3. Check `<session>/eng/micro_decisions.jsonl`: the `intent` row has `route: command`, `paired:
   true` and `steering: [[A, "thin", true], [B, "reinforce", true]]` (the control arm: `paired:
   false`, `steering: []`); then 10 `posted` rows in the first game hour, a `deferred` row, 5 in
   the next, `done`.
4. Save again about 1 game day after the intent (`<arm>-1`) and about 14 game days after
   (`<arm>-14`).
5. `python scripts/front_move_eval.py report --tag ENG --game-dir <install> --run-dir <session>/eng
   --save <arm>-0.hoi4 --save <arm>-1.hoi4 --save <arm>-14.hoi4 --label <arm> --json <arm>.json`.

Then `python scripts/front_move_eval.py compare paired.json unpaired.json --out compare.md`.
Per moment it gives, for each arm, how many of the ordered divisions are at the destination and
how many are back at the source, and the change in the country's division count in the source
state and in the destination state since the first save. Readings are paired when their days
since the intent differ by less than a day, so take the saves of both arms at the same game
dates; a reading with no partner is shown alone. `report` reads the intents standing in the
book when it runs: one that was replaced or cleared since is not in it. The numbers go here whichever way they come out.
A third arm with no `--command-route` at all (the mod route alone) says what the steering does
without any unit order; `report` counts the source and the destination for it too.

What would count: at day 14 the paired arm has clearly more of the 15 at B than the unpaired
arm (which had 1 of 15 on 12-25). If the two arms look alike, the steering does not hold a
moved division and the command route is not worth its unit orders on an AI-run country.

## The rig run (#530 live clauses)

`scripts/front_intent_probe.py` drives the controller against a rig game with the DLL injected:

1. `move` 3 divisions between two rear states: 3 fewer at the source and 3 more at the
   destination in the next save (`outcomes`).
2. `move` 25 divisions with a game log: no in-game hour with more than 10 acks in `llmb_cmd.log`.
3. `set_front_order withdraw` on a front state against a control run: fewer divisions on it
   within 14 game days.
4. An S11 run with the controller against the plain AI.

The layout probes of docs/unit-commands.md come first: this controller posts the same two
commands.
