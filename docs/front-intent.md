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
| move | `reinforce` at the destination (a posture standing there is left alone: it asks for divisions already), and `thin` at the source when no unit commands go out |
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

The mod-route orders are posted on the command route too. The country is run by the game's AI,
and a division moved against the allocator's wishes is marched back.

The command route is used when a command route was given for `fronts`, a fresh save names
divisions at the source, and the intent names a destination. If the DLL then refuses (not ready, signatures unmatched, a layout
the rig has not confirmed), the intent falls back to the mod route and the reason is logged. Both
unit commands are `status: confirmed` since the rig session of 2026-12-25
([unit-commands.md](unit-commands.md#what-the-rig-showed-2026-12-25)); `play-ai` passes no
command route for `fronts` yet, so a session still carries intents by the mod route alone.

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
  Whether `thin` plus `reinforce` beside the unit orders keeps them there is not measured yet, and
  neither is the controller against the plain AI (#304).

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
- A refusal by the game's own check is recorded as the game's, is not asked again that hour, goes
  behind the divisions not yet tried, and is given up after three refusals.
- A post with no ack counts as given: the game may have run it, so it is not sent twice.
- The save the divisions come from must be at most 10 game days behind the game. An older one
  names no divisions, and the intent goes by the mod route.
- The controller can build two commands, the move and the redeployment. It has no pause or speed
  command.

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
