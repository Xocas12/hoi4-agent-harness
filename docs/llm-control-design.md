# LLM control: battle plans, unit orders, timing, speed, and the cannot-do rows

The owner wants an LLM country to be able to do, as an opt-in per area, everything the roadmap's
["Not possible faithfully"](roadmap.md#not-possible-faithfully) table says it cannot, plus battle
plans, moving single divisions and armies, exact timing and game speed. The game's own AI stays
the default; the LLM is one option per area. This page is the design and the evidence it rests on.

It does not change what the roadmap table lists as impossible until a route is **built and a live
probe passes**. Everything here is read-only analysis of the 1.20.2.1 executable, offline tests on
a synthetic image, and a plan. No DLL has been built or injected; nothing has run in the game.

Status legend, per item: **built** (merged with offline tests), **designed** (route chosen, not
built), **not possible** (no faithful route found; it stays on the cannot-do page with this
reason).

## The wall, and the one way through it

Everything on the cannot-do table fails for the same reason: no *scripted effect* issues the
order, and the two routes that are already built — scripted effects through `llm_bridge`, and
`add_ai_strategy` weights that bias the AI's own scoring — either have no effect for that order or
only nudge the AI rather than command it. Clicking or typing into the person's game is ruled out
(hard limit 2). So the roadmap calls them impossible.

They are not issued by *effects* because they are not effects. In HOI4 a player order is a
**command object**. Reading hoi4.exe 1.20.2.1 as a file (`hoi4_harness.cmdmap`,
`scripts/hoi4_command_map.py`, 5 s, writes nothing):

- There are **462 classes deriving from `CCommand`** — one per kind of order a player or the AI
  can give. `CMoveCommand`, `COrderNewFrontCommand` (a battle-plan front), `COrderNewFallbackCommand`,
  `COrderAssignCommand` / `COrderExecuteCommand`, `CAddNavalInvasionTargetCommand`,
  `COrderSetParadropTargetCommand`, `CSetGameSpeedCommand`, `CSetMainGarrisonTemplateCommand` /
  `CSetCountryGarrisonTemplateCommand`, `CSetArmyLeaderPreferredTacticCommand`,
  `CSetIndustrialOrganisationTaskCommand` (MIO task/assignment), `CNavyDetachShipsAndRefitCommand`,
  `CNavyRepairNowCommand`, `CStratAirSetMissionCommand` (one wing's mission),
  `CChangeProductionLinePriorityCommand` / `CRemoveProductionLineCommand`,
  `CSetOrderGroupMotorizationCommand` (the army motorization button), `CDiplomaticActionCommand`
  and `CSelectEventOptionCommand` are all there.
- Both the **UI and the game's own AI build the same objects and post them to the same queue.**
  The session's post function is the one whose dropped-command log reads `Dropped command: `. The
  AI posts through a thin wrapper that first asserts
  `PostingCountry.GetCountry().GetAI()->IsCommandsAllowed()` and then calls that same session
  function with the posting country set. **109 of the 462 classes are posted by the AI** (the rest
  are UI-only: renaming, cosmetic, lobby/network). The map attributes each class to `ai`,
  `session` or both (`posted_by` in the map; `tests/test_474_command_map.py`).

This is the route, and it is the "game's own AI plan machinery driven so precisely that it becomes
the LLM's exact command" option the brief named, made literal. **The LLM country is an AI country
from the engine's view** — the person plays a different country in the same single-player game. The
game's AI already issues that country's orders by constructing a `CCommand` and posting it with
`PostingCountry = <that country>`. The LLM route posts the *same* object on the *same* path, with
the LLM's chosen arguments in place of the AI's. Nothing else changes.

### Why this is a faithful human action, not a cheat

The unit-orders audit rejected every *effect* route because each was a cheat: `teleport_armies`
skips the march, the supply and the battle; `set_province_controller` takes ground with no army
(`docs/unit-orders.md` §2). A command object is the opposite. It is exactly what the button press
builds, and posting it runs the command's own `Execute`, which:

- **charges the same cost** — PP, command power, trucks from the stockpile, equipment, time — because
  the cost is charged inside `Execute`, not by the UI;
- **enforces the same requirements** — the command validates against the same game state a player's
  click validates against; an order the player could not give (no war goal, no trucks, a front that
  is not yours) is rejected by the engine, not by us;
- **uses no hidden information** — we supply only ids a player's screen shows (states, provinces,
  armies, order groups), which the harness already reads faithfully through the save and the mod's
  front picture. We never read the command's result back through memory to learn hidden state; we
  verify from the next save and the log, as the existing orders do.

So the faithfulness test (hard limit 1) is met **by using the game's own player/AI command path at
its own price**, and the invisibility test (hard limit 2) is met **by construction**: posting to
the queue is not a click, a keypress or a console line. There is no window focus, no popup, no
console. The person playing the other country sees nothing; their input is untouched.

### The carrier for it: a command-queue DLL, not the console

How does the harness build a `CCommand` and post it? Two carriers were considered.

| Carrier | Verdict |
|---|---|
| Memory mailbox (the live channel) — write scripted ops the mod runs | **Keeps its current job.** It runs *effects*, not commands. It cannot build a `CCommand` or call the post function; it can only do what script can, which is the wall. Unchanged. |
| Console `eval_effect` through a DLL (`docs/dll-channel.md`) | Runs **effects**, same wall. The DLL is the right carrier but the console dispatcher is the wrong entry point for commands. |
| **Command DLL**: a native DLL that constructs the command object and calls the session post function on the game thread | **Chosen.** It is the only thing that can post a `CCommand`. It is `docs/dll-channel.md`'s DLL with a second, higher-value entry point: instead of handing a string to the console dispatcher, it builds the command and posts it the way the UI does. |

The command DLL is `docs/dll-channel.md` extended. Everything that doc already settled carries over:
loaded from a folder outside the install (hard limit 3); injected only into a live `game` PID from
`pids.json`; refuses ironman and binary saves; checks the image's PE timestamp, size and each
target's byte signature at load and **does nothing on any mismatch**; drains a named pipe on the
render thread; logs each action through game.log with an `LLMB|v5|dll|...` marker so the existing
verifier works unchanged. The command map supplies the new signatures it needs: the session post
function (RVA, 24-byte prologue), the AI wrapper, and each command class's vtable and constructor.
`scripts/cmdprobe.py` verifies, against the *running* game and reading only, that the loaded image
still matches the file before anything is posted (live probe P1).

Single-player only (hard limit 5): the DLL posts locally to the one client's command queue; there
is no multiplayer sync packet, no Paradox online service touched. The command queue is in fact the
engine's *multiplayer-determinism* chokepoint, which is why every order both the UI and the AI give
funnels through it — that is what makes it the faithful seam, and it is equally correct in a
single-player game where the queue still orders and executes every command on the game thread.

## The build order

Highest value first, each gated behind its own area flag (opt-in; the AI keeps the area by default).

1. **Command map + running-image probe** — *built* (this PR): `cmdmap.py`, `hoi4_command_map.py`,
   `cmdprobe.py`, `test_474`. Nothing can be posted faithfully until the post function and every
   class's layout are pinned and re-checked against the running image; this is that, read-only.
2. **The command DLL** — *built, runs in the rig* (#479): `mod/command_dll/` (the DLL, `build.py`
   with llvm-mingw, `gen_signatures.py`), `src/hoi4_harness/cmdchannel.py` (inject, pipe, ack, the
   ready gate, `recipe_for`), `cmdmap.post_recipe`, and the confirmed argument layouts in
   `src/hoi4_harness/data/cmd_layouts.json`. Rig 2026-12-25: the signature gate (and its negative),
   `CPauseGame` with its effect on the clock, 200 posts in order with p99 219 ms, a clean save and
   reload, and three production orders read back from later saves; the engine's own validity check
   refuses invalid orders (`guard=1`). How a command is built and posted is in
   `mod/command_dll/README.md`; the evidence is on #479 and #502.
3. **Battle plans and army/division orders** — *designed*, layouts read (#528): the `COrder*` and
   `CMove*` family. `docs/unit-commands.md` has each command's object, constructor and handles
   (all static, none posted yet), and recipe v3 carries the ones v2 could not. The first user of
   them is the front intent tool (#530, `docs/front-intent.md`): the model says hold, attack, pull
   back, reserve or move N divisions, and a controller posts at most 10 unit orders an in-game
   hour, falling back to front orders that steer the AI's allocation.
4. **Exact timing and game speed** — *designed*: `CSetGameSpeedCommand`, and timing as "post at this
   tick".
5. **The cannot-do rows** — *designed* or *not possible*, one section each below.

The harness side is small: each area's orders become catalog actions offered only when that area's
controller is `llm` and the command DLL is configured (a new controller value `command` in
`docs/modular-control.md`, parallel to the existing `llm`/`script`/`game`). The planner emits an
order; a new `cmdchannel.py` (mirroring `memchannel.Session`: `ready()`, `post()`, `deliver()`)
marshals it to a pipe message; the DLL builds and posts the command; the ack and the next save
verify it. No change to the mod, the mailbox, or the AI's defaults.

## Battle plans — designed

Front lines, offensive arrows, fallback lines, naval-invasion and paradrop plans.

- **Candidate routes.** (a) `add_ai_strategy` front_control weights — already built as
  `set_front_order` (`docs/front-control.md` §3); it steers, it does not draw a chosen plan.
  (b) Clicking the battle-plan tools — ruled out (hard limit 2; `docs/unit-orders.md` §7 is the
  click version, fake-game only). (c) **Command objects** — chosen.
- **Chosen route.** The battle-plan editor's own commands, all AI-posted (so faithful for an AI
  country): `COrderNewFrontCommand` (a front against an enemy border), `COrderNewFallbackCommand`,
  `COrderSetPathCommand` (the arrow's path), `COrderAssignCommand` / `COrderUnassignCommand`
  (divisions on the plan), `CAddNavalInvasionTargetCommand` + `COrderSetInvasionSourceCommand`,
  `COrderSetParadropSourceCommand`/`...TargetCommand` (paradrop; these two are UI-posted, see the
  risk), and `COrderExecuteCommand` (activate). Arguments are the order-group id, the army, and
  state/province ids — all on the player's screen and already read from the save
  (`armies.py` reads `orders_group`/`order_instance`). This is drawing the plan the AI would draw,
  with the LLM's states.
- **Faithful / invisible.** Each command is the one the plan editor posts; `Execute` enforces plan
  validity (the front must be yours, the path contiguous) and the plan then executes at the army's
  own pace with the AI moving the divisions — identical to a drawn plan. No cost beyond what a plan
  costs. Posted to the queue: invisible.
- **Risks.** Paradrop source/target commands are UI-posted, not in the AI's 109, so the AI never
  issues them for itself; posting them for an AI country may hit a path the engine does not expect
  (a player-only assumption). Mitigation: behind its own sub-flag, verified last. Order-group ids
  are created by `COrderNewRootCommand` (UI-posted) — the first plan on a fresh army may need the
  root created first; the save reader tells us whether a root exists.
- **Verify.** Offline: `test_474`-style marshalling tests on the synthetic image. Live (rig): draw a
  front on a quiet border, `COrderExecuteCommand`, confirm the next save's `order_instance` has the
  plan with divisions assigned and the front picture shows the shift — reusing `ArmyLedger`.

## Moving single divisions and armies; creating armies — designed

- **Candidate routes.** Effects — none move a unit except cheats (`docs/unit-orders.md` §2, still
  true). Clicks — fake-game only. **Command objects** — chosen.
- **Chosen route.** `CMoveCommand` (march a selection to a province, AI-posted), `CMassMoveCommand`
  (AI-posted), `CCancelMovementCommand`, `CStrategicRedeploymentCommand`, `CTransportUnitCommand`
  for a sea move; for armies, `CArmyGroupCommand`/`COrderGroupCommand` create a group,
  `CAssignToArmyGroupCommand` and `CSetArmyLeaderCommand` populate and lead it, `CMergeArmiesCommand`
  (UI-posted — risk). The unit of selection is a division or a set of divisions in a state/province;
  the harness already identifies these per state from the front picture and the save.
- **Faithful / invisible.** `CMoveCommand` is the right-click march. `Execute` makes the units walk
  at their own speed, cost supply, and fight for a contested province — none of the things
  `teleport_armies` skipped. Selecting "the divisions in state X" is what a box-drag selects; the
  per-division identity the engine needs is resolved inside `Execute` from the order, not peeked at
  by us. Invisible on the queue.
- **Risks.** A selection is a set of unit handles; the command takes them as arguments and we must
  name them by something a player sees. The faithful anchor is **the state/province + the division
  template or count**, exactly what the front picture exposes; "send one of three identical
  divisions" degrades to "send all three" (as the click route already documents). Resolving a unit
  handle from memory to pass it would be peeking — so the marshalling must pass *selection criteria*
  the command resolves itself, or use the mass-move command whose argument is an area. This is the
  single biggest open design question and the DLL skeleton (step 2) is where it is settled live.
- **Verify.** Live (rig): move a division between two rear states, confirm the origin count falls and
  the destination rises in the next save; negative — a move to a state that is not adjacent and has
  no route is rejected by `Execute`, not by us.

## Exact timing of choices — designed

- **Candidate routes.** The harness clock already controls *when the model is woken* and
  `advance_time` controls how far the game runs between wakes (`docs/architecture.md`). What is
  missing is "do this *at* 1939-09-01 06:00", not "next wake".
- **Chosen route.** The command DLL posts a command on a chosen game tick: the pipe message carries a
  target tick, and the DLL holds the command until the hourly tick matches (`CHourlyTickCommand` is
  in the table, so the tick counter is reachable on the game thread). The LLM says "post the focus
  switch at this date"; the DLL posts it then.
- **Faithful / invisible.** A player can act on any tick; posting on a named tick is a subset of
  that. No new power — only the moment is chosen, within what a player could do by waiting. When a
  person plays, the clock is shared and theirs; timing is "when the game reaches tick N", never
  forcing the clock.
- **Risks.** If the game is paused by the person, the tick does not advance and the command waits —
  correct. A tick far in the future ties up a pipe slot; cap the queue depth.
- **Verify.** Live (rig): queue a cheap command for a tick 3 days out; confirm the log ack lands on
  that date's tick and not before.

## Game speed and the clock hold — built (#481), unchanged when a person plays

In rehearsal 8 a planning cycle, from its trigger to its orders being applied, took 30 to 247 game
days: the model thought for 22 to 321 s per turn while the game ran at speed 4 or 5. Every plan was
for a world one to three months gone.

- **Route.** Three commands through the command DLL, each the object the game's own UI posts
  (`clock.py`, `cmd_layouts.json`):
  `CPauseGame(user, 0, 1)` pauses (its third argument is the command's own "only pause" field);
  `CPauseGame(user, 0, 0)` posted *only if the game is paused* resumes (the command is a toggle, so
  the DLL checks the pause state on the render thread at the moment it posts);
  `CSetGameSpeedCommand(speed)`, 0 to 4, sets the speed. Every ack carries `paused=` and `speed=`
  as they were just before the post, read the way the game reads them (`cmdmap.clock_recipe`).
- **The hold.** `clock.ClockHold`: the game is paused when a plan job or a decision-desk question
  starts, runs at speed 1 while its orders are delivered (the mod reads its mailbox on the hourly
  tick, so the orders need the clock), and gets its speed back when the orders are applied. A
  responder per country means several processes: each hold is a file in `<session>/clock/`, the
  game resumes when the last one ends, a hold whose process died is not waited for, and a hold is
  let go by its own watchdog after 15 minutes. A game already paused when a hold begins (the
  game's own pause, at load or in a menu) is left paused when it ends. The record of what to put
  back (`state.json`) is written before the command goes out, so a command whose ack is lost is
  still undone, by the hold's end or by the responder's sweep every 30 s. `--clock-hold slow` drops to speed 1 instead of pausing;
  `off` leaves the clock alone.
- **The tool.** `game_clock` (status, pause for up to 600 s, resume, set_speed 1 to 5), in the plan
  and chat tools. A pause the model asks for ends by itself: with nobody at the clock, a paused
  game would never wake the model again.
- **Who owns the clock.** `clock.owner_for`: **the person, whenever one plays** (`play-ai --me`),
  and then nothing here exists in the responder process: no hold object, no tool, and `Clock`
  refuses every call. The harness owns it in a `--no-person` session, or when whoever starts the
  session says nobody is at the clock (`--clock harness`, a rehearsal). It also needs the DLL
  (`--command-dll`); without it the game runs while the model decides, as before.
- **Faithful / invisible.** Pausing and setting the speed are a player's controls; posting the
  command is the same action without the keypress. In single player a paused game still takes
  commands (proven with the production commands, posted and read back while paused).
- **Proven live (rig, 2026-12-25, pid 38748).** Pause effective 139 to 154 ms after the post,
  resume 30 to 49 ms; the date did not move over 4 s paused; speeds 1 to 5 ran at 0.50, 1.62,
  3.24, 5.37 and 8.98 game hours per second; speed 9 was refused by the command's own check.

## The thirteen cannot-do rows

| Row | Command class(es) | Posted by | Verdict |
|---|---|---|---|
| Move/order one division or army; create armies; paradrop; exercises | `CMoveCommand`, `CMassMoveCommand`, `CArmyGroupCommand`, `COrderSetParadropTargetCommand`, `COrderSetTrainingCommand` | ai (paradrop: ui) | **designed** — above |
| Garrison templates | `CSetMainGarrisonTemplateCommand` (ai), `CSetCountryGarrisonTemplateCommand`, `CSetStateGarrisonTemplateCommand`, `CSetCountryGarrisonPriorityCommand` | ai / ui | **designed** — the AI posts the main-template command, so it is faithful for an AI country; set the template the player's screen offers |
| Edit/reorder/cancel production lines and queued construction | `CSetProductionLineCommand` (ai), `CChangeProductionLinePriorityCommand` (ai), `CRemoveProductionLineCommand`, `CAddProductionLineCommand`, `CRemoveConstructionCommand` | ai / ui | **designed** — supersedes the steer-only substitute for the AI-posted ones; the add/remove are UI-posted, verify last |
| XP research boosts | — | — | **not possible** — no `CCommand` class spends XP on research in the table; the XP→research UI is a client-side spend with no command object found. Stays on the page. |
| Preferred tactic | `CSetArmyLeaderPreferredTacticCommand` (ai), `CSetPreferredTacticCommand` (ui) | ai / ui | **designed** — the army-leader form is AI-posted, so faithful |
| Joint research facility | — | — | **not possible** — no command class for the joint-research-facility UI was found (the `NFactions` command set covers goals/programs/rules, not a joint lab). Stays, pending a deeper pass. |
| Refit, repair, shore bombardment; create/merge task forces | `CNavyDetachShipsAndRefitCommand` (ai), `CNavyRepairNowCommand` (ai), `CNavyDetachShipsAndRepairCommand`, `CCreateFleetCommand` (ai), `CMergeNaviesCommand` (ai), `CSupportAttackCommand` (shore bombardment, ui) | ai / ui | **designed** — refit, repair, create/merge fleet are AI-posted; shore bombardment (`CSupportAttackCommand`) is UI-posted, verify last |
| One air wing's mission or base | `CStratAirSetMissionCommand` (ai), `CStratAirTransferCommand` (ai), `CDeployAirWingCommand` (ai) | ai | **designed** — all AI-posted; per-wing, not per-region |
| MIO assignment to a line or research | `CSetIndustrialOrganisationTaskCommand` (ai), `CSetIndustrialManufacturerCommand` (ai), `CSetDesignTeamCommand` (ui) | ai / ui | **designed** — the task and manufacturer assignments are AI-posted |
| Requesting lend-lease | `CAmendIncomingLendLeaseActionCommand`, `CRequestExpeditionariesCommand` (ai) | ui / ai | **designed** — `CRequestExpeditionariesCommand` is AI-posted; the lend-lease request path needs the amend command (UI), verify. (Sending lend-lease stays the existing steer.) |
| Declaring war without a justified goal | — | — | **not possible, by rule.** `CDiplomaticActionCommand` can post the declaration, but a player needs the war goal first; the faithful route is `justify_war_goal` then the declaration, which is what the page already says. Posting a declaration with no goal would be the cheat. Stays. |
| Reading stability's breakdown | — | — | **not possible.** This is a *read*, not a command; no variable or trigger exposes the breakdown in 1.20 (#453). No command route changes that. Stays. |
| Game speed | `CSetGameSpeedCommand`, `CPauseGame` | ui | **built** (#481) for a clock the harness owns — above; stays listed for the human-clock case |

Plus the two the owner added beside per-army orders:

| Row | Command class | Posted by | Verdict |
|---|---|---|---|
| Army motorization button | `CSetOrderGroupMotorizationCommand` | session (ui) | **designed** — one order-group field; UI-posted, so a player action; same truck-from-stockpile cost in `Execute`. Add to the cannot-do page until the route lands. |
| Supply-node motorization priority | `CUpdateSupplyNodeCountrySettingsCommand` / `CSetSupplyReinforcementPriorityCommand` | ui | **designed** — per-hub setting; same cost. Add to the cannot-do page until the route lands. |

### What stays impossible, and why

`XP research boosts`, `joint research facility`, `declaring war without a goal`, and `reading
stability's breakdown` stay on the cannot-do page. The first two because no command class for them
was found in the 462 (a deeper RTTI pass on the research UI is the only way to overturn this, and it
is not done); the third by rule (the goal-first requirement is the faithfulness constraint itself);
the fourth because it is a hidden read, not an order. Each keeps its reason on the page; each row we
*build* is removed from `tools.NOT_FAITHFUL` and the roadmap table in the PR that lands it, keeping
`test_465` green, and its order is added to the model's vocabulary.

## Verification, end to end

| Probe | What it shows | How |
|---|---|---|
| **P1 (built)** | the running image matches the file, so the pinned post function and vtables are valid | `scripts/cmdprobe.py --pid <game>`; read-only handle; exit 0. Offline negatives in `test_474`. |
| **P2 (passed 12-25)** | the DLL can post one command (`CPauseGame`) and the log acks it, no console, no crash | rig; `screen.capture_window` before/after; 200 posts p99 219 ms; the autosave reloads. |
| **P3 (production passed 12-25)** | an invalid order is refused by the engine; valid orders post and the next save shows them | rig: production amount/remove read back from saves; events and diplomacy are built offline (#502: the event answer from the game's pending record, the diplomatic send in two stages; `static`, to be posted first in rehearsal 10; [llm-decisions.md](llm-decisions.md)). Army/division orders (`ArmyLedger`) are #480. |
| **P4** | speed and timing post on the chosen tick; speed is absent under `--player-clock` | rig (headless) + offline catalog test. |
| **P5** | each cannot-do row that is built posts and verifies; the UI-posted ones do not crash an AI country | rig, one at a time, UI-posted classes last. |

All live probes run in the rehearsal rig, and only after P1 exits 0 on that build. None launches
the game from here, and none sends a key or a click: an idle wait is not a licence to
([no-input.md](no-input.md), #568). A probe posts engine commands through the DLL or writes mod
variables; what needs a click is done by the person or left out.

## Risks of the route as a whole

| Risk | Mitigation |
|---|---|
| A UI-posted command assumes a human client and misbehaves for an AI country | Build AI-posted classes first (they are what the AI already issues); gate each UI-posted class behind its own flag and verify it alone, last. |
| Argument marshalling needs a unit/order-group handle that is hidden state | Pass selection *criteria* the command resolves itself (state + template/count, order-group id from the save), never a handle read from memory. Settled at the DLL skeleton. |
| A patch moves the post function or a vtable | Every signature is re-checked at load and by P1 before any post; `hoi4_command_map.py` re-pins in seconds. |
| Native code on the game thread can crash the game | Throwaway non-ironman save, flag off by default, one command per frame, no allocation in the hook (as `dll-channel.md`). |
| Building the DLL needs a toolchain not on this machine | The DLL is unwritten; this PR ships the read-only map, probe and tests that it depends on. The DLL is its own issue with its own review and rig run. |
