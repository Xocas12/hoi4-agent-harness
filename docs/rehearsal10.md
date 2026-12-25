# Rehearsal 10: one combined run plan

The run plan itself is #571's (PR #580); until it lands this file holds only the sections other
work appends.

## Sections added by other work

### Memory-read calibration for live sight (#574)

Joins **S1** (the scored game: GER at war from 1939-09, so there are battles, missions and, later,
operations to pair with a save). Two rounds at two paused moments, about five minutes each; nothing
is sent to the game (the script opens the process read-only) and nothing is asked of the person.
Design and status table: docs/live-sight.md, "Direct reads of engine state".

**Launch.** Before S1's `play-ai`, in the same shell, name the rig's table so that the running
responder takes up what the calibration writes (the file need not exist yet):

```
set HOI4_MEM_OFFSETS=C:/dev/hoi4-rehearse/rehearsal10/mem_offsets.json
```

Once the game is loaded (any time; no pause needed), the census (steps 1 and 2 of the design: the
image, the root and the objects per class, read-only):

```
python scripts/memcal.py --pid <game pid from the session's pids.json> --census > rehearsal10/S1/memcal-census.txt
```

Round 1, at a moment with land battles running (1939-09, during Poland), and round 2 at least a game
month later with other battles (1940-05 or later). The second round counts only for what changed:
values that stood still add no evidence, and the scanned division list is accepted only if at least
one division of round 1 is gone by round 2 (GER loses or disbands one in that time; if not, the
`unit.(list)` line stays `candidate` and a third round after a loss settles it). For each round:

```
hoi4-harness clock pause --run <session>
hoi4-harness clock save --run <session>
copy "user\save games\autosave.hoi4" rehearsal10\S1\memcal-round<N>.hoi4
python scripts/memcal.py --pid <pid> --save rehearsal10/S1/memcal-round<N>.hoi4 --units GER ^
  --table C:/dev/hoi4-rehearse/rehearsal10/mem_offsets.json --write ^
  --report rehearsal10/S1/memcal-round<N>.json > rehearsal10/S1/memcal-round<N>.txt
python scripts/memcal.py --pid <pid> --table C:/dev/hoi4-rehearse/rehearsal10/mem_offsets.json ^
  --views GER > rehearsal10/S1/memcal-views<N>.txt
hoi4-harness clock resume --run <session>
```

The save must be the one written during this pause, before the clock resumes; the script refuses a
game that is not paused, a save date it has already used, and a table for another build (after a
game update add `--rebase`). The `--table` file need not exist for the first round: the script starts
from the packaged table and writes the outcome there.

After round 2, with the clock running again, ask GER in the chat: "look at our top bar and our
battles now: how much political power do we have exactly, and how many battles are we in?".

**By hand (the person).** The chat question above. Nothing in the game.

**Clauses.**

| clause | evidence that closes it |
|---|---|
| #574 live 1: the census finds the image, a game state object at the root, and objects of each class | `memcal-census.txt`: `game state root: 0x...` (not "not a game state object"), `country` in the hundreds, `land_combat` and `unit` above zero during a war, no `table:` line (a `table:` line is a vtable RVA that does not match the executable) |
| #574 live 2: the derived offsets hold on the running game | `memcal-round1.txt`: `confirmed` for `root.game_state`, `game_state.countries`, `country.political_power`, `command_power`, `fuel`, `fuel_capacity`, `country.missions`, `timed_decision.days_left`; any `refuted` line is a finding to file, with the line |
| #574 live 3: the calibration finds what was not derived | `memcal-round2.txt`: `confirmed` for `country.tag_text`, `land_combat.id`, `province`, `duration_hours`, `attacker`, `defender` and `land_combat.(list)`; `operation.*` and `country.operations` once three countries run operations; `unit.*`, `project.*`, `country.convoys` as found. A field left `candidate` or `unknown` is reported as such, not as a failure of the run |
| #574 live 4: a look reads memory | `memcal-views2.txt`: `top` is `"ok": true` with political power equal to the round-2 save's `political_power` for GER; `battles` lists the battles GER is a side of with the save's provinces. If the model looked in that turn (`look view=now id=me` or `id=battles` among its tool calls), the answer carries `exact` or `rows` with `memory read` as the source and the reply's political power is the top bar's; a turn in which it did not look is not-exercised, not a failure |
| #574 live 5: nothing was written or sent | `error.log` has no new line across each round; the game window was never focused; `memcal-round<N>.txt` ends with `table written:` naming the rig's file only |

**Evidence.** `rehearsal10/S1/memcal-*.txt`, `memcal-round<N>.json`, the two saves, and
`C:/dev/hoi4-rehearse/rehearsal10/mem_offsets.json` (the calibrated table).

**Grade.** By reading the files above (the grader does not read them). Afterwards the calibrated
table goes into `src/hoi4_harness/data/mem_offsets.json` in a PR of its own, with the round reports
attached; `tests/test_574_memsight.py::test_574_the_committed_table_has_every_subject_and_confirms_nothing`
then changes to name exactly the fields the reports confirmed.

**If it fails.** A `refuted` root or country table: the round goes on with countries paired by scan
and political power, and says so in a `note:` line; keep the output. No `confirmed` line at all:
check the save is of the paused moment (the script prints its age) and that the two reads of the
pause check did not race a day tick. A scan longer than ten minutes: the PC is loaded; run it again
with the other sessions idle.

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

## Shorter plan cycles (#595)

Offline baseline (rehearsal 9, `python -m hoi4_harness.cycle_report
C:/dev/hoi4-rehearse/rehearsal9/scored/run/ger/timeline.jsonl --chat-out .../chat.out`): 233 cycles;
model median 17.7 s (71% of cycle time); apply median 16.8 s on the 124 turns that changed the plan;
34.8 new model processes per 100 cycles (median 33.0 s on a new process, 10.7 s warm).

1. **The report runs on this run.** After the session:
   `python -m hoi4_harness.cycle_report <session>/ger/timeline.jsonl`.
   Pass: it prints the build/model/apply/total lines, the model time by tool calls, round trips per
   turn, and the new-process line, with no `--chat-out` (the `decided` marks carry `tools`,
   `turns`, `cold`, `prompt_chars`). Fail: any of those lines missing.
2. **Apply is off the turn.** Same report. Pass: `apply, turns that changed the plan` median under
   2 s (rehearsal 9: 16.8 s). Fail: 2 s or more. Then check the next-launch files were still
   written: `<session>/ger/baked_plan.json` has every rule id that `plan` shows at the end, and
   the session log has no `plan files not written` line and no `still being written at close`.
3. **Fewer new processes.** Same report. Pass: `new processes per 100 cycles` under 34.8, and
   `prompt characters` median lower than the first planning prompt's. Record both numbers on #595
   whatever they are: this is the measured effect of sending the plan in force as a diff.
4. **The diff reaches the model as meant.** In chat.out or the session transcript, find two plan
   prompts in a row to the same process (no `claude session started (GER plan` between them).
   Pass: the second says `Your plan in force: as in your last planning prompt` and lists only
   rules added or changed (or none); the first prompt after a `claude session started` line has
   the whole `Your plan in force: [` list. Fail: a diff right after a new process.
5. **A compile refusal still reaches the model.** Only if one happens: grep chat.out for
   `Left out of the plan files for the next launch`. Pass: it appears in the plan prompt after the
   turn that caused it, once.
6. **game_clock is offered.** Pass: `<session>/ger/system_GER_plan.md` contains `game_clock pauses the game or sets its speed` when the session
   ran with `--clock harness --command-dll`, and not when a person owns the clock. Record whether
   the model called it (`tool game_clock:` in chat.out) and what it asked for; the harness does
   not suggest when to.
7. **drop_rule with ids.** If the model drops several rules in one call, chat.out shows one
   `tool drop_rule:` line followed by one result line per id. Record the count of drop_rule calls
   per plan turn against rehearsal 9's 66 in 233 turns.
