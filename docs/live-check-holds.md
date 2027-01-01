# Live check P11: move, split hold, cancel hold (#1235, #1426)

Status: not run. One short launch: about 5 minutes to load, then 5 game days at speed 2
(P10R4 ran at about 1.3 minutes a game day), so about 15 minutes in all. No game is launched by an
agent; the rig operator runs it.

These are the three air and navy checks that have not been seen live:

- a task force's move (the layout is still `static`, so it is off by default);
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
