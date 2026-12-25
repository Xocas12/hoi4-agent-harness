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

### Several LLM countries in one game (#576)

A session of its own after S2 (call it **S5**, about 1 h): three LLM countries and the person in one
single-player game, the way play-ai runs one. It cannot join S1 (one LLM country is what S1 scores)
nor S2 (its responders are stopped). Design and the offline numbers: docs/several-llm-countries.md.

**Start save.** S1's copy (`R10_S1_1939.hoi4`, historical off); S5 never runs at the same time as
another session.

**Launch.**

```
hoi4-harness play-ai --me HAI --ai GER,SOV,ENG --new --start 1939 --clock player \
  --command-dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll --continue-save R10_S1_1939.hoi4 \
  --vanilla --user-dir C:/dev/hoi4-rehearse/user --hook-docs --runs C:/dev/hoi4-rehearse/rehearsal10/S5/runs
```

`HOI4_MODEL_SLOTS` unset (the default for three countries is 3 on a 16-CPU PC). Let it run to
1940-01 at speed 3. Watch Task Manager once at the start and once at the end (see live 5).

**By hand (the person).** Two chat lines, nothing in the game: in the first in-game week, to all:
"GER, SOV, ENG: each tell me one thing you will do this month"; in 1939-10, privately to SOV only:
"what do you think GER is planning?". Pause and unpause with the game's own controls as you like
(you hold the clock).

**Clauses.**

| clause | evidence that closes it |
|---|---|
| #576 live 1: three responders start and plan, one install at a time | the launcher reports all three responders ready (none listed as never ready) within the ready cap (`ready_cap(3)` = the one-country cap + 300 s); each country's `chat.out` has `model slots: 3 for 3 LLM countries` and one `live op files in the mod, MB:` line per country, each at most 12 MB with no `over budget`; `.llmb_install.lock` gone after start |
| #576 live 2: one DLL, every post tagged, the clock never limited | `cmd-posts.jsonl` next to the session's pids.json has lines from all three tags and one `cmd-connect.lock` taken once; no `rate limit:` line in any `chat.out` during normal play (a burst may show one; it must be followed by the order going out by the mod route, not lost); no `CPauseGame` or `CSetGameSpeedCommand` ever held back |
| #576 live 3: one clock owner | the session's clock-hold folder shows holds from all three countries; the game paused while any decision was running and ran again once the last one ended; the person's own pause is never undone (no resume line in any `chat.out` while the person had it paused) |
| #576 live 4: model concurrency | `model-slots/` in the session folder never holds more than 3 `slot-*.lock` at once (`model slots: the plan turn waited` lines show queuing); no `slot` line appears for a chat reply; a plan turn waiting for a slot does so with the game running (its `waited` line in `chat.out` comes before its clock-hold line) |
| #576 live 5: CPU and memory | Task Manager: the three responders plus their `claude` processes; note RSS per country (offline floor 35 MB per responder) and whether the game's speed 3 kept pace; a slowdown is recorded, not a failure |
| #576 live 6: they talk, and see only their own | each LLM answers the person's first line in public chat; SOV's answer to the private line shows in SOV's and the person's chat only (`chat.jsonl` recipients), not to GER or ENG (their `chat.out` never quotes it); a line one LLM writes to another (any, if one happens) goes by the normal route; diplomacy between them (a guarantee, a faction invite, a war) goes through the mod's or the DLL's diplomacy routes, never a console command |
| #576 live 7: fog | in GER's `world_sight` tool calls, SOV's and ENG's divisions and stockpiles carry the intel-fogged values, not the exact ones (compare one look to the 1939-10 autosave) |

**Evidence.** The session folder (`ger/`, `sov/`, `eng/`, `cmd-posts.jsonl`, `model-slots/`,
`session.json`), `game.log`, `error.log`, the Task Manager notes in
`rehearsal10/notes.md`, the 1939-10 autosave.

**Grade.** By reading the files above. A rate-limit line with the order lost, a third slot file,
or a private line in a third country's chat is a bug to file.

### Model use and cost (#573)

Joins **S1** (and costs nothing to add to every other session): the usage ledger is on by default,
so nothing changes at launch. Optionally, to exercise a split role, add
`--role-model goal_review=opus` to S1's `play-ai`.

**By hand (the person).** Nothing.

**Clauses.**

| clause | evidence that closes it |
|---|---|
| #573 live 1: every answered turn is booked | `ger/usage.jsonl` has rows for planner, chat, quick, speak, decide and (with the flag) goal_review; the count of `planner` rows equals the `decided` marks in the timeline, within the turns that timed out |
| #573 live 2: the split role runs in its own session | with `--role-model goal_review=opus`: `chat.out` has `claude session started (GER goal_review, opus`; without the flag no such line |
| #573 live 3: the report | `hoi4-harness cost <session>` prints a table per role with no `(est.)` rows and the subscription wording; the debrief.md ends with the same section; the sum of `cli_usd` in the ledger and the report's dollar figure agree within 1% |

**Evidence.** `ger/usage.jsonl`, `debrief.md`, `hoi4-harness cost` output saved as
`rehearsal10/S1/cost.txt`.

**Grade.** By reading the files above. Compare with the estimates for rehearsals 8 and 9 (#573's
comment): an estimate within half to twice the measured figure keeps the profile; outside it, update
`usage_ledger.PROFILE` from the ledger.
