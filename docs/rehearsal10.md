# Rehearsal 10: one combined run plan

The run plan itself is #571's (PR #580); until it lands this file holds only the sections other
work appends.

## Sections added by other work

### The first start with no input: `--continue-save` and `clock resume` (#586)

The live clause of #586, and the first time either command runs against a game (both are tested
offline only). It is how every session of this rehearsal starts, so it is done once, at the start
of the first one, and its log is quoted on #586. Nobody and nothing clicks or types: no helper
script, no computer-use tool, no person at the menus for this check (docs/no-input.md).

1. **Launch.** In the rig, with the save chosen for the session in its `save games`:

   ```
   hoi4-harness play-ai --me HAI --ai GER --clock harness --command-dll ^
       --user-dir C:/dev/hoi4-rehearse/user --hook-docs --continue-save <SAVE>
   ```

   Pass: the session folder has `continue_game.json.before`, `pids.json` names the new hoi4.exe,
   and the game reaches the map on `<SAVE>`'s date with no input (game.log shows the save loaded;
   expect about 80 s, as on 12-17). Fail: it stops at the main menu or on a question (checksum,
   another playset). Then the person loads the save, the failure and the screen it stopped on go
   on #586, and the session carries on from there.
2. **Resume.** The game opens paused. From a second shell:

   ```
   hoi4-harness clock state --run <session folder>
   hoi4-harness clock resume --run <session folder>
   hoi4-harness clock state --run <session folder>
   ```

   Pass: the first `state` says paused, `resume` prints `resumed`, and the second `state` shows
   the game running, with the date in game.log moving within a minute. Fail: an error, or a date
   that does not move.
3. **Refusal.** Optional, one line: `hoi4-harness clock pause --run <a session started with --me
   and no --clock harness>` is refused because a person owns that clock.
4. **Record.** Quote the session log lines of steps 1 and 2 (the launch command line with
   `-continuelastsave`, the load, `resumed`, the two `state` lines) on #586. That closes its last
   clause.
