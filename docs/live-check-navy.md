# Live check: navy regions, home base and moves; air split, disband, cancel rebase (#1235)

Status: not run. One launch, about 45 minutes (10 to load, 25 for the steps at speed 1 or 2, 10 for
the closing watch). No game is launched by an agent; the rig operator runs it.

Every order goes through `deskcmd.AirNavyRoute`, the route the LLM's `fleet_order` and `wing_order`
take, with `unproven=navy,air` so the static layouts may be posted. The route's `ok` only says the
DLL took the order. A step passes only when a save read afterwards shows the change.

## Before the launch: offline

Run at d7030102 against hoi4.exe 1.20.2.1 (pe_timestamp 1797266916). `cmdmap.check_layouts` finds
no disagreement for these eight layouts, or for all 75 in `data/cmd_layouts.json`:

- CNavalMissionSetRegionsCommand
- CNavalMissionAddRegionCommand
- CNavalMissionRemoveRegionCommand
- CSetFleetHomeBaseCommand
- CNavalMissionMoveCommand
- CStratAirSplitCommand
- CDeleteAirWingCommand
- CStratAirCancelTransferCommand

Re-run this check on the rig's build first: if any layout disagrees, stop.

    python -c "import sys; sys.path.insert(0,'src'); from pathlib import Path; from hoi4_harness import cmdmap, cmdchannel; print(cmdmap.check_layouts(Path(r'<install>/hoi4.exe').read_bytes(), cmdchannel.load_layouts()))"

It must print `[]`.

## Launch

The save is `R10_S4c_1941.hoi4` (1941.1.10), the same one P1b used. GER is run by the game's AI.
Launch the plain arm with the command DLL and class tests on, as P1b did. When the game is loaded
and running at speed 1 or 2, run:

    python scripts/navy_live_check.py --pid <pid> --pids <run>/pids.json --dll <dll> ^
        --user-dir C:/dev/hoi4-rehearse/user --out C:/dev/hoi4-rehearse/livechecks/P10

The script asks for its own saves through the DLL's autosave command (confirmed). Each step writes
GER's task forces and wings to `P10/steps/NN-<step>.txt`. If it stops, run it again with the same
`--out`: it goes on after the last passed step.

## Steps and what passes

What the save holds before the first order: task forces 585 and 599 belong to fleet "Flotta 5"
(home 241), both on hold with no regions, both at sea off the Cape of Africa (585 at 2519, 599
at 8504, region 65). 3552, the reserve fleet's home in Western France, is GER's other naval base;
8504 is a sea province. GER's AI already patrols regions 173, 206 and 207 with
task forces 590, 593 and 596, so those regions are known to be valid for GER.

| Step | Order (through the route) | Pass: what a later save shows |
| --- | --- | --- |
| patrol | `fleet_order` mission patrol, TF 585 | TF 585 mission 1 (confirmed layout: sets up the next steps) |
| set_regions | `fleet_order` set_regions, TF 585, region 206 | TF 585 regions `[206]` |
| add_region | `fleet_order` add_region, TF 585, region 207 | 207 in TF 585's regions |
| remove_region | `fleet_order` remove_region, TF 585, region 206 | TF 585 regions `[207]` |
| refuse_land_region | `fleet_order` add_region, TF 585, region 6 (land) | refused, regions unchanged |
| home_base | `fleet_order` home_base, TF 585, province 3552 | home 3552 for TF 585 and TF 599 (one fleet) |
| refuse_home_base | `fleet_order` home_base, TF 585, province 8504 (sea) | refused, home still 3552 |
| move | `fleet_order` move, TF 599, province 2519 | TF 599 at 2519 (where TF 585 is, same sea region 65) within 5 game days |
| split | `wing_order` split, wing 40, 50 planes | wing 40 has 50 planes, and a new wing with 50 at base 13 |
| refuse_split | `wing_order` split, wing 40, 500 planes | refused, wing 40 unchanged |
| rebase_then_cancel | `wing_order` rebase wing 28 to base 141, then cancel_rebase | wing 28 still at base 13 two days later |
| disband | `wing_order` disband, wing 36 | wing 36 gone within a day |
| refuse_disband | `wing_order` disband, wing 999999 | refused, wings unchanged |
| held_10_days (part two) | none | each game day for 10 days, who changed what on TF 585, 590, 599 and wings 28, 40: passes only when nothing the game's AI did undid an order (a move alone, repair or fuel, is the engine's). Expected to FAIL for navy while the AI is not held: record it as that, not as a pass |

P1b history matters for two steps:

- **add_region.** P1b's add_region was refused by the engine's own check (guard=1), for regions 206
  and 173 on TF 599. This run tries set_regions first; it is the class GER's own AI posts. If
  set_regions passes and add_region fails again, the guard is about AddRegion itself, not the
  region. Report the `orders.log` line with `guard`.
- **rebase_then_cancel.** If the save read straight after the rebase already shows base 141, the
  transfer finished inside the hour and there was nothing to cancel. The step then fails with that
  reason, which is not a layout failure. Retry the step once at speed 1 with a base further away
  (378).

## Keep

Keep all of these:

- `P10/` (report.json, steps, orders.log, START, END and FAIL saves)
- `llmb_cmd.log`
- `error.log`
- `game.log`

Stop at once on a crash, an order applied to a task force or wing not named, or a change to another
country's units.

## After the run

Each layout whose steps pass turns `confirmed` in `data/cmd_layouts.json`, with this run's
evidence. A layout whose step fails stays `static`, with the failure written into its evidence.
The move stayed static after P10R3 (refused) and P10R4 (not told apart from the patrol). P11b
(#1460, docs/live-check-holds.md) confirmed it.

The pass for air and navy has two parts: the order took effect (the steps above), and it
still held 10 days on or each change is explained by repair or fuel (held_10_days). The second
part is expected to fail for navy until the game's AI is kept off the LLM's fleets; it is
recorded as a fail with who changed what, not as a pass.

The draft PR flips all eight with the evidence "TO FILL", and
`tests/test_1235_navy_evidence.py` fails for each one until the text says what the later save
showed (ok=1 alone is not a pass). A layout whose step failed goes back to `static` and drops
the "P10 rig run" suffix, so the PR turns on only the actions that passed. The same PR takes air
and navy out of `control_profile.UNPROVEN` (into `PROVEN`, so `unproven=air` / `unproven=navy`
is still taken and still posts what stays static): one merge brings the passed actions to the
default profile. With #1248, an action whose layout is still static is not offered.

| Layout | Step |
| --- | --- |
| CNavalMissionSetRegionsCommand | set_regions |
| CNavalMissionAddRegionCommand | add_region |
| CNavalMissionRemoveRegionCommand | remove_region |
| CSetFleetHomeBaseCommand | home_base |
| CNavalMissionMoveCommand | move |
| CStratAirSplitCommand | split |
| CDeleteAirWingCommand | disband |
| CStratAirCancelTransferCommand | rebase_then_cancel |
