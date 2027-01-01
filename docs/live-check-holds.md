# Live check P11: move, split hold, cancel hold (#1235, #1426)

Status: run. P11 passed both holds, and P11b passed the move (results at the end). One short launch: about 5 minutes to load, then 5 game days at speed 2
(P10R4 ran at about 1.3 minutes a game day), so about 15 minutes in all. No game is launched by an
agent; the rig operator runs it.

These are the three air and navy checks that have not been seen live:

- a task force's move (the layout was still `static` then, so it was off by default; P11b
  confirmed it);
- the hold on a split wing's two halves (#1426). In P10R3 and P10R4 the game's AI merged a split
  wing back within a day;
- the hold on a wing whose rebase was cancelled. In P10R4 the AI sent wing 6 on its own transfer
  within two days of the cancel.

The state is set by the save, not by waiting. The launch loads a copy of P10R4's END save
(1941.2.8.11): every unit these checks need is already in place at load. There is no typed
console, no key and no click. Every order goes through `deskcmd.AirNavyRoute`, the route the
LLM's `fleet_order` and `wing_order` take, with the AI filter on, as a commanding LLM plays.

## The save

`P11_HOLDS_1941.hoi4` is a byte-for-byte copy of `livechecks/P10R4/END.hoi4`. Its sha256 starts
`6b70a0cdf230e256`. It is a text save: it has no replacement characters and ends in the game's own
checksum line. The operator copies it into the rig user folder's `save games` and launches it as
P10R4 was launched: `--me HAI --ai GER --arm plain`, command DLL 97638397, class tests on.

## Expected values

| Check | The save at load (1941.2.8.11) | Day 0: the order | Pass |
| --- | --- | --- | --- |
| move | TF 585 (fleet 912, home 6389) at 2309, patrol (mission 1) over 206 and 207, path [2256] | `fleet_order` move, TF 585, to the nearest sea province off its path (2282 in the dry run) | a save on day 0 or day 1 shows TF 585's path ending at 2282, or TF 585 at 2282. Whether it is at 2282 by day 3 is recorded, not graded |
| split_held_5_days | wing 40, 100 fighters at base 131, no mission | `wing_order` split 50 | from day 1 to day 5, wing 40 (50 planes) and the new wing (50 planes, base 131) are both there every day, and both are on the AI filter's held list at day 5 |
| cancel_held_5_days | wing 6, 100 tactical bombers at base 378, no transfer | `wing_order` rebase to base 199 (state 171). The save after it must show the transfer under way (else SETUP), then `wing_order` cancel_rebase | from day 1 to day 5, wing 6 is at base 378 with no transfer under way every day |

Each day's save is kept (`DAY0.hoi4` to `DAY5.hoi4`), together with `START` and `END`. The
`timeline` note in `report.json` has, per day: TF 585's location, the last province of its path
and its mission; wing 40's base and planes; the new wings; wing 6's base and transfer; and the
AI filter's held list. Every wait is capped. There are five game days after day 0, and the
script stops if the game clock does not move for 15 minutes.

## Launch

Once the game is loaded and running at speed 1 or 2:

    python scripts/navy_live_check.py --plan holds --pid <pid> --pids <run>/pids.json ^
        --dll <dll> --user-dir C:/dev/hoi4-rehearse/user --out C:/dev/hoi4-rehearse/livechecks/P11

Exit codes: 0 means all four steps passed (`day0_orders` and the three checks); 1 means some
failed; 2 means it could not run.

Dry run, with no game and no DLL (a stand-in acks every post and the save never moves, so the
three checks come out as fails and only `day0_orders` passes):

    python scripts/navy_live_dryrun.py C:/dev/hoi4w-p11-state/P11_HOLDS_1941.hoi4 --plan holds

It ran to its end on the P10R4 END save, with a peak of 380 MB.

## What this cannot prove

- It proves a move only in reach of the fleet's home base. The P10R3 refusal (a target out of
  range after the home base moved) is not re-tested. Since this change the route's refusal text
  says why.
- It proves the holds only for the game's AI as it plays in 1941 over five days. A longer
  campaign, a war at sea and a unit the AI badly wants back are not covered.
- The new wing is held only once a save shows it, so a merge in the first game hour after the
  split would escape the hold. The check records it if that happens.

## P11 result and P11b: the move again

P11 passed both holds. The split hold (#1426): wing 40 (GER, 100 fighters at base 131) was split
on day 0, and `DAY0.hoi4` (1941.2.10.8) to `DAY5.hoi4` (1941.2.15.1) each show wing 40 with 50
planes and the new wing 472 at base 131 (50 planes, 48 by day 5 with the parent unchanged, so a
loss and not a merge). Both were on the AI filter's held list at day 5. That is more than an AI
planning cycle (4 days) with the filter on, so the `wing_order` text no longer warns that the AI
may merge a split wing back. The move failed:

- The check picked province 408 because region 206 (Lower Baltic Sea) lists it. But 408 is land: it is Visby, Sweden's port on Gotland (definition.csv: `408;...;land;true;plains`; `history/states/124-Gotland.txt`: owner SWE, naval_base 1). The game refused it ("none of the navies were able to move to the target").
- The cause is the target, not range. TF 585 was at 2230, a sea province in the same region, a few map pixels away.
- The planner now refuses a move to land without a naval base, to a foreign port or to a lake, before posting anything.
- The rig picks only provinces whose definition.csv kind is `sea`.

P10R3's refusal (target 2789, Cape Approach, with the fleet's home at 6389 some 1,190 map pixels away) is not explained by the saves:

- The game's check (vtable slot 0x88 of the task force, 0xdd2c50 -> 0xdd80d0) refuses a retreating fleet. It then runs a route search (0x13f86f0) from where the fleet is. I did not read whether that search limits range.
- A straight-line range model fitted to 321 region reach flags in one save agrees on only 77% of them, so the harness does not guess region reach for regions outside a fleet's mission area.

P11b runs on the same start save (`P11_HOLDS_1941.hoi4`) or in any rig launch where GER is run by the game's AI with the command DLL and no LLM commands GER's navy:

    python scripts/navy_live_check.py --plan move --pid <pid> --pids <run>/pids.json ^
        --dll <dll> --user-dir C:/dev/hoi4-rehearse/user --out C:/dev/hoi4-rehearse/livechecks/P11b

About 5 minutes after load: one game day. The three targets are picked at run time from the save in front of it. The planner must take each one. They are tried in turn until the game's check takes one, and a refused move posts nothing. On the P11 start save (1941.2.9.11) the dry run picked:

| Choice | Province | Why |
| --- | --- | --- |
| 1 | 2107 (sea, region 206) | the nearest sea province in TF 585's own region, off its path |
| 2 | 2382 (sea, region 207) | the nearest in a mission region in reach of its home base (the target P10R4's move took) |
| 3 | 321 | its fleet's home port, at load |

The pass: within one game day a save (kept as `MOVE_DAY1.hoi4`) shows TF 585's path ending at the target taken, or TF 585 there.

## P11b result: the move is confirmed

P11b passed (tree 460f51d2, DLL 700880b5; the game closed clean). The first choice was taken: TF 585 to 2107, posted as the navy screen's own command. At the start save (1941.2.9.11) TF 585 was at 2230 with its path ending at 2282. In `MOVE_DAY1.hoi4` (1941.2.9.18, seven game hours later) it is still at 2230, with its path ending at 2107. `CNavalMissionMoveCommand` is now `confirmed`, so `fleet_order` move is offered at the default profile.

Not seen live:

- the arrival at the target;
- a move in a sea war with the AI filter on. P11b moved TF 585 a short way inside its own region (206), and no run has yet moved a fleet through waters where it is fighting while the AI filter keeps the game's AI off it.
