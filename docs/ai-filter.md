# The AI filter: fleets and wings the game's AI may not order (#1275)

An LLM country is an AI country to the engine. Its military minister re-plans its fleets and wings
on its own clock, and in the P1b rig run (#1235) it overwrote an LLM order to task force 599 within
20 seconds (mission, engagement and repair at once). The naval and air AI cannot be switched off as
a module: it runs inside the minister's hourly and daily update, beside the land AI. So the command
DLL filters per unit instead.

On in the `commander` preset (the default) for air and navy, each while its level is `command`
(#1459); `aifilter=off` turns it off, and every other preset leaves it off unless it is named. In
the full game of 2027-01-01 (four LLM countries, filter off) the standing pass found 796 of the
LLMs' wing and fleet settings undone by the game's AI, and a third of their orders repeated one
they had already given.

Seen live once, in rig run P10R4 (2027-01-01, one LLM country, orders from
`scripts/navy_live_check.py`, not from a playing LLM): with the filter on, all four ordered values
held for 10 game days; after the release the AI's own orders to those units showed in later saves;
the DLL's last list ack said `held=6|blocked=41` and error.log had 44 of the AI's "invalid
command" lines; the harness stopping gave the checks back (`released`). The arm with the filter
off could not be held as a control: three of its four day-0 values no longer showed at the first
read. `ai_filter` in `cmd_layouts.json` still says `static`.

Seen live in a war, in rig launch U1459 (2027-01-01, four LLM countries, nobody playing, 114 game
days at speed 5): 12 of the 20 wing orders that could be followed for 10 game days were still in
force at their last save (60%) and 4 of the 7 fleet orders (57%); with the filter off the same day
it was 24% and 14%. The DLL dropped 2,637 of the AI's orders. What undid the rest were two kinds
of order the filter did not see (#1490, below): fleet re-forming and the daily theatre update's
wing orders. Both are built and tested against the shipped C; neither has been seen in a game yet.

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
| CCreateFleetCommand, CSetFleetCommand, CSetAsReserveFleetCommand (#1490) | CDeployAirWingCommand (by country, #1473) |
| CNavalMissionMassMoveCommand, CNavalMissionSetTargetCommand (#1490) | |
| CAutomateHomebaseForFleetCommand, CNavyRepairNowCommand (#1490) | |

Its function answers "not valid" only when the call returns to 0x2b6cd4 (the AI's post) and the
command names a held unit. Everything else, the player's screen, the harness's own posts (they go
through the session post), every other country's AI and every unheld unit, gets the class's own
check with the same arguments and its return value unchanged. The layouts carry each class's
vtable, check and first bytes (`ai_filter` in `cmd_layouts.json`); the DLL takes a class only when
its slot holds that check and the check starts with those bytes, and `cmdmap.check_layouts` checks
the same against a new build.

### Fleet re-forming (#1490)

In U1459 the game's AI moved held task forces into other fleets and into the reserve, which took
their area with them: the Soviet task force 1388 went through three fleets and ended in the
reserve fleet, the British 8677 through three. Those orders are posted like the others, by classes
the list did not name. It names them now, each by the field that holds the task forces it moves
(the fleet, for the two that name one): create fleet (+0x38), set fleet (+0x30), set as reserve
(+0x30), mass move (+0x28), set target (+0x28), automate home base (+0x28), repair now (+0x28).
For set fleet only the moved task forces are read, so the AI may still put another task force
into a held task force's fleet.

### A command that names several units (#1490)

A command with a held unit and other units in it used to be dropped whole, so the other units
lost their order too. Now:

- a class whose command is one plain list of units and a setting for all of them is marked
  `"split": true` in the layouts: the DLL takes the held units out of the list and the class's own
  check and the post go on for the others. These are the air mission (set, enable), the naval
  mission type, engagement, repair mode and the naval move;
- every other class is still dropped whole: merge, detach and merge, create fleet, set fleet, set
  as reserve, mass move, set target, consolidate and delete either re-form units or keep a second
  list beside the units that would no longer match.

The ack of every list counts both: `mixed=` is the number of dropped commands that also named a
unit the LLM does not hold, `split=` the number of commands a held unit was taken out of. Once a
minute, when a count moved, the DLL also writes one line
`LLMB|v5|dll|note|filter drops|<vtable>=<dropped>/<mixed>/<cut>|...|site <rva>=...`
with every class and direct check that dropped or cut something. To drop a split class whole
again, take `"split"` out of its entry in `cmd_layouts.json`: no new DLL is needed.

### The daily theatre update's wing orders (#1490)

Not every order of the AI is posted. The daily theatre update (0xc495d0 and 0xc4c510, called from
the country's daily update) builds an enable-mission or a transfer command for one wing on its
stack, calls the command's check by address and, when the check says yes, its execute by address.
Slot 9 is never asked, so the filter above does not see it: in U1459 that update rebased and
re-missioned held Soviet wings 53, 435, 469 and 482 while their lease was running.

The layouts' `ai_filter.direct` names the four check calls (0xc4c5e1 and 0xc4c68e in 0xc4c510,
0xc49e97 and 0xc4a8f8 in 0xc495d0) with their first 8 bytes and the command each builds. The DLL
takes a site only when those bytes are there, the call goes to that command's check and the check
starts with its bytes. While a list is held the call goes to the DLL instead: for a held wing it
answers "not valid" (the update then skips the execute, as it does when the game's own check
fails), for every other wing it calls the check and returns its answer. So a wing the LLM does
not hold gets its order in the same update. The lease is the list's own, and the game's own call
is written back when the last country lets go and when the DLL is unloaded. The ack's `direct=`
counts the orders dropped there, `sites=` the sites taken.

Left alone on purpose: the carrier logic that sets a carrier wing's mission when its task force
gets one (0xfee5b5, 0x10344cd) and the naval mission logic's own moves of a task force (0xd75fc0,
0x1043f59, 0x13f31ae, 0x13f8d92, 0x1636254). Those are the game's rules for every country, a
person's too, not its AI's choices.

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
- while the LLM is offline (its backend does not answer: usage limit, network, a stopped
  session) no unit is held: the list is sent empty at once and the standing pass stands down, so
  the game's AI runs the fleets and wings. When the LLM answers again the list holds them again,
  and the next pass gives again what the AI changed meanwhile, without counting it an undo (#1459);
- the harness stopping (the responder's close) releases every unit at once; a harness that dies, or
  a person who stops it, leaves no unit held for more than 180 s;
- one country's list may have 512 handles, and the DLL's table has 512 places for all countries
  together (#1481): a list that does not fit holds what fits and the rest stay with the game's AI.
  A longer list than 512 holds the first 512 and the log says how many units stay with the game's
  AI (before #1459 the whole list was refused and nothing was held);
- a game restarted under the harness has a new DLL, which refuses the list until it has the classes
  again; the route sends them again by itself.

The LLM sees `held_from_ai` in the `air_navy_command` view: the units it holds, and that the AI no
longer sets their missions, regions, repair, engagement or home base, rebases, merges or splits
them. Holding a unit is therefore taking over its repair and its base as well: the AI will not
send a held task force to repair or a held wing to a better field.

Only what the LLM ordered is held. A wing or task force it never named, and every unit of the
domains it does not command, stays with the game's AI.

### A wing the LLM deploys (#1503)

A deploy names no wing: the wing does not exist yet. In a live check the game's AI rebased a wing
the LLM had deployed and gave it a mission within eleven game days, because nothing held it. So a
posted deploy is followed, as a split is. The route reads the save after the order and the
standing pass reads every later one, and the wing is held from the first save that shows it for
certain:

- it was not one of the country's wings in the save the order was planned from;
- its id is above every wing's in that save, any country's (wing ids only grow);
- it is of the ordered unit type, on the ordered base, with that type's wing size.

Deploys of one type onto one base are matched together, the lowest new id to the oldest order. As
many fitting wings as orders, or fewer, and each is held; the orders left over wait for a later
save. One fitting wing more than orders means one of them is not the LLM's (the game's AI deployed
it where the deploy hold is off, or it came some other way): none of them is held and the LLM is
told their ids, so it can order the one it means. A deploy no save shows within 10 game days is
given up and said. The order's answer gives the wing's id when the next save shows it; a wing
found by a later pass is told to the LLM then. A held wing gets no mission from the game's AI, so
the LLM gives it one; `release` hands it back. Where air is not filtered a deploy is not
followed: nothing could hold the wing.

The list goes out in the order's own call, not at the responder's next pass (#1519): in the long
rig run of 2027-01-01 (U1459R) two new wings came onto the list 39 and 40 seconds after their deploys,
and one of them flew a mission of the game's AI in the save five game days later. Right after the post of a deploy or a split the list also names the
eight wing ids above the highest one in the save the order was planned from (wing ids only grow, by
one a wing, over all countries). They are entries of the list, not claims: the save that shows the
new wing ends them, or two minutes without one. The DLL reads a wing's id and not its country, so
another country's wing made in those seconds gets no orders of the game's AI until then. When the
save shows the wing, the list that names it is sent before the answer goes back; the answer says so
when it did not reach the game, and names a mission or a rebase the save already shows that the LLM
did not order.

### A wing with exiled pilots (#1520)

The engine itself dissolves every wing of exiled pilots a host has when one of the governments in
exile it hosts goes home, whichever country the pilots are from. Nothing is posted for it, so the
filter cannot stop it. In game U1459R all 13 British wings with `government_in_exile_tag` went
between 1942-04-17 and 04-22, when Lithuania's exile ended, and all 13 again before 05-10, when
Poland's did; none went between the saves where no exile ended.

## Turning it on and off

The `commander` preset holds air and navy by itself, each while its level is `command`
(`commander,navy=steer` holds the wings only). To turn it off: `--control commander,aifilter=off`
(`none`, `no`, `false` and `0` say the same), or `"aifilter": false` (or `"off"`, or `[]`) in the
control file. To hold one domain only: `aifilter=navy`. In another preset it is off until named:
`--control standard,navy=command,aifilter=navy`. A control file without the key, or with `null`,
leaves the preset's own; a spec laid over a control file keeps the file's choice unless the spec
names `aifilter` itself. The session's `control.json` carries the list, so a resumed session keeps
it (#1466: before that fix the resolver dropped it, and no play-ai session could turn the filter
on at all).

It does nothing for a domain whose orders do not post (#1239's gate): with nothing claimed,
nothing is held.

## Rig run (the operator)

These steps were run once as P10R4 (above). They stay as the way to see it again on a new game
build. After the template launch, on the rig only, single-player, the harness as for P10N (#1235):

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
   of AI orders the DLL dropped (`mixed=` of them named another unit too), `split=` the number it
   cut a held unit out of and `direct=` the number it dropped at the theatre update's checks; the
   last `filter drops` line says which classes. Divide by 10 days and by the held fleets. Then count the lines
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
session for each dropped order). An order dropped at a direct check writes no line: the update
skips it as it skips one its own check refuses.
