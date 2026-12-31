# The AI filter: fleets and wings the game's AI may not order (#1275)

An LLM country is an AI country to the engine. Its military minister re-plans its fleets and wings
on its own clock, and in the P1b rig run (#1235) it overwrote an LLM order to task force 599 within
20 seconds (mission, engagement and repair at once). The naval and air AI cannot be switched off as
a module: it runs inside the minister's hourly and daily update, beside the land AI. So the command
DLL filters per unit instead.

Off by default. It is static (read from hoi4.exe 1.20.2.1, not run) until the rig run below passes.

## How it works

Every naval and air order the AI gives goes through one function (0x2b6be0 in 1.20.2.1). It asks
the command whether it is valid through the command's vtable slot 9, called at 0x2b6cd1
(`call [rax+0x48]`, returning to 0x2b6cd4), and when the answer is no it writes "AI tried to post
an invalid command: %s" and frees the command. The DLL swaps slot 9 of these classes for its own
function:

| navy | air |
|---|---|
| CNavalMissionSetTypeCommand, AddRegion, RemoveRegion, SetRegions | CStratAirSetMissionCommand, EnableMission |
| CSetNavyEngagementCommand, CNavyRepairModeCommand | CStratAirTransferCommand, CancelTransfer |
| CSetFleetHomeBaseCommand, CNavalMissionMoveCommand | CStratAirDayNightCommand, ChangeAggressivness |
| CMergeNaviesCommand, CNavyDetachShipsAndMergeCommand | CStratAirSplitCommand, CDeleteAirWingCommand, Consolidate |

Its function answers "not valid" only when the call returns to 0x2b6cd4 (the AI's post) and the
command names a held unit. Everything else, the player's screen, the harness's own posts (they go
through the session post), every other country's AI and every unheld unit, gets the class's own
check with the same arguments and its return value unchanged. A command that lists several units is
dropped when any of them is held. The layouts carry each class's vtable, check and first bytes
(`ai_filter` in `cmd_layouts.json`); the DLL takes a class only when its slot holds that check and
the check starts with those bytes, and `cmdmap.check_layouts` checks the same against a new build.

Known gap: CNavyDetachShipsAndMergeCommand names the task force the ships join. Ships the AI
detaches from a held task force into an unheld one pass.

## What is held, and for how long

The held list is the standing-order claims of the filtered domains (`airnavy_cmd.Standing`): each
claimed wing, each claimed task force, and the fleet of each claimed task force (the home base
order names the fleet). The responder sends it from its tick: whole, swapped in at once when its
last message arrives, renewed every 60 s, with a 180 s lease. So:

- `release` (fleet_order, wing_order) drops the unit at the next tick;
- a unit gone from the country (sunk, captured, transferred) leaves the claims at the next standing
  pass (`Standing.review`), and the list with it;
- the harness stopping (the responder's close) releases every unit at once; a harness that dies, or
  a person who stops it, leaves no unit held for more than 180 s;
- a game restarted under the harness has a new DLL, which refuses the list until it has the classes
  again; the route sends them again by itself.

The LLM sees `held_from_ai` in the `air_navy_command` view: the units it holds, and that the AI no
longer sets their missions, regions, repair, engagement or home base, rebases, merges or splits
them.

## Turning it on

`--control commander,navy=command,aifilter=navy` (or `aifilter=air`, both by naming each), or
`"aifilter": ["navy"]` in the control file. It does nothing for a domain whose orders do not post
(#1239's gate): with nothing claimed, nothing is held.

## Rig run (the operator)

After the template launch, on the rig only, single-player, the harness as for P10N (#1235):

1. Start GER with `--control commander,navy=command,air=command,aifilter=navy,aifilter=air`
   and the command DLL. In the start log, find `the game's AI may not order the air and navy units`.
2. With the game running at speed 3, have the LLM (or `scripts/navy_live_check.py`) order one task
   force (A) to patrol with engagement 2 and repair 5, and one wing (W) to a mission over a region.
   Leave a second task force of GER (B) unordered. Note the time; the responder log shows
   `the game's AI may not order: task force A, fleet F, wing W` within a minute.
3. Let 10 game days pass. Ask an autosave each game day (or keep the daily autosaves) and read A,
   B and W from each: A's mission, regions, engagement and repair and W's mission and region must
   not change; B must change at least once (the AI still orders it). A change on A or W fails the
   run; no change on B in 10 days makes the run inconclusive (try a B the AI is busy with).
4. Count the cost: in the responder's `llmb_cmd.log`, the last list ack's `blocked=` is the number
   of AI orders the DLL dropped. Divide by 10 days and by the held fleets. Then count the lines
   `AI tried to post an invalid command` in the game's `error.log` over the same days; they should
   match `blocked=` (if the game does not write them in a release build, say so). Our readers never
   read error.log for orders: an LLM order's refusal is the DLL's `refused` line, not this one.
5. Check the ids: save, quit to menu, load the save, and see that the responder's next list ack
   still has the same `held=` and A keeps its orders. No order of ours merges or splits a task
   force, and nobody clicks, so merges and splits are read from the AI's own: across the daily
   saves, note every task force of GER whose id goes or comes, and whether a merged or split task
   force kept an id or got a new one. If a held task force is sunk, its id must leave the list at
   the next standing pass (2 minutes), and no task force built later may get it (compare the ids in
   the later saves).
6. Release: `fleet_order action=release task_forces=[A]` and the same for W. Within a minute the
   list ack has `held=0`; within one AI cycle (5 days for fleets, 4 for wings) the AI gives A and W
   orders of its own again.
7. Stop the harness: the log says `the game's AI has the fleets and wings back`, and `llmb_cmd.log`
   says `the naval and air commands' checks are the game's own again (released)`.

Send the save folder, `llmb_cmd.log`, `error.log` and the responder log. A pass on steps 3, 6 and 7
moves `ai_filter` to `confirmed`; step 4 gives the log cost, step 5 the id answers.

Log volume, before the run: every dropped order is one error.log line, written by the shared AI
post after the check says no, so swapping the classes' checks cannot avoid it. The AI re-plans a
task force at most every 5 days and a wing every 4, but it may try again each tick the check fails,
so the count is the run's to give. If it is large, the way to lower it is to answer "valid" and empty
the command's unit list, so it posts as a no-op; that is not built (it puts a command through the
session for each dropped order).
