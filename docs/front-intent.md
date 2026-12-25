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

The mod route cannot count. It shifts the AI's allocation, over days.

**The command route** adds unit commands for `move` and `pull_back` with a `to_state`
(micro/tactical.py). The controller reads the country's divisions from the newest save, picks the
ones standing at the source (most organisation first for a move, least first for a pull back) and
posts one command each through the command DLL: `CMoveCommand` into a neighbouring state,
`CStrategicRedeploymentCommand` otherwise, or when the injected DLL only takes recipe v2. Handles
are the `{type, id}` pairs the save writes; nothing is read from the game's memory, and a handle
that no longer exists is refused by the command's own check.

The mod-route orders are posted on the command route too. The country is run by the game's AI,
and a division moved against the allocator's wishes is marched back.

The command route is used when a command route was given for `fronts`, a save has been read, and
the intent names a destination. If the DLL then refuses (not ready, signatures unmatched, a layout
the rig has not confirmed), the intent falls back to the mod route and the reason is logged. Today
every unit layout is `status: static`, so a session uses the mod route until the rig confirms
them; `play-ai` passes no command route yet (the session-level DLL attach is #502).

## Limits

- At most 10 unit orders per in-game hour per country.
- At most one order per division per in-game hour.
- An intent orders each division once. Two intents never order the same division.
- An order over a limit waits for a later hour.
- A refusal by the game's own check is recorded as the game's and not asked again that hour.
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
