# The live benchmark: the LLM against the plain game AI (#572)

The owner's measure of "good enough": the same start played by the model, by the game's own AI,
and by the harness's reflexes with no model, over several seeds, scored on the outcome. One run
per arm is an anecdote; the report shows the spread and the difference with an interval.

It runs unattended and sends no input (#568): play-ai starts the game and has it load the save
from its command line (`--continue-save`, `-continuelastsave`), the harness owns the clock through
the command DLL (`--clock harness`), and a run ends with a DLL autosave and the game process ended
by its pid. Run it on the rig only (`C:/dev/hoi4-rehearse`), never on a game a person is playing.

The older `hoi4-harness bench` (`bench.py`, #296) loaded each save by a menu walk and played it
through the `play --campaign` route, whose senders stop on a real game since #568/#586; it keeps
only `--report` for its old results. This benchmark replaces it: play-ai loads the save from its
command line and the command DLL runs the clock. `scripts/bench_live.py` is the same command.

## What one run does

1. Copies the scenario's start save into the rig's `save games` as `BENCH_<scenario>_s<seed>.hoi4`,
   with the seed in `multiplayer_random_seed` and, when the scenario says, `historical` set
   (`save_prep.py`: two header lines; binary and ironman saves are refused). The run folder keeps
   that copy as `start.hoi4`. Any `autosave.hoi4` already there is moved into the run folder
   (`autosave.before.hoi4`) so the last game's date is not read as this one's.
2. Starts `hoi4-harness play-ai --me <the save's seat> --ai <country> --arm <arm> --new --start
   <bookmark> --clock harness --command-dll <dll> --continue-save BENCH_... --user-dir <rig>/user
   --hook-docs --vanilla --runs <run>/session --talk quiet --no-debrief --control <profile>`, the
   arm's own profile, or `commander` for an arm without one (play-ai's default before it became
   `commander,micro=ai`, #1046, so runs before and after compare).
   - `llm`: the model plans and plays the country (responders, chat, holds), as in a rehearsal.
   - `plain`: no model and no plan: play-ai removes the country's plan files from the mod, starts
     no responder, and the game's own AI runs it.
   - `reflex`: an empty plan is installed (the mod marks the country as harness-run and its
     reflexes run), with no model and no responder.
3. Waits for the game's pid in the session's `pids.json`, then 90 s for the DLL's 60 s gate and
   the load, then posts `clock resume` and `clock speed <n>` (`hoi4-harness clock ... --run
   <session>`, the command DLL).
4. Each minute posts `clock save`, waits until `autosave.hoi4` has been written again (the ack
   comes before the write), and reads its date and its `war_relation` blocks. A date that does not
   move for 15 minutes gets one `clock resume` (counted as `nudges` in the row). Within 45 game
   days of the end date the speed drops to 3 and the poll to 15 s, so every run stops within a
   few game days of the date; the row's `overshoot_days` says how far past it the end save is.
5. At the end date: `clock pause`, `clock save` (waited for), the autosave is copied to
   `end.hoi4`, the game is ended by pid, and play-ai's own tidy-up puts the playset back.
   `game.log` and `error.log` are copied into the run folder. If play-ai does not exit within 3
   minutes it is terminated, its tidy-up did not run, and the whole night stops with a
   `stopped:` row: the next run would find a modded playset.
6. Scores `start.hoi4` and `end.hoi4` and appends one row to `<runs>/results.jsonl`. A run that
   does not reach its date (the start save refused, play-ai exited, no pid, the DLL refused the
   clock, the game exited, the 12 h wall cap, a save that cannot be scored) is a row with that
   `status` and no score, the report lists it, and the night goes on. A game play-ai started
   but never recorded in pids.json is found by its start time and ended.

Metrics: owned and controlled states, divisions, military and civilian factories (each as the
change from the start save); every country it was at war with at any poll; own and enemy
casualties (each war's highest reading over the run, summed, so a war that ended in a peace
still counts); enemy capitulations (countries it fought that are capitulated, read from each
country's own block, or that own no state in the end save; a country puppeted after its peace
reads as standing); wars won (those of them it is no longer at war with, while it stands); own capitulation.
These come from the saves, not game.log: the mod logs a capitulation only for a country it
marks, which the plain arm never is.

## Prepare

- The rig: `C:/dev/hoi4-rehearse` with `user/`, the AI mod installed, and a built
  `llmb_cmd.dll` for the installed game (the same one rehearsal 10 uses).
- The start saves are text, non-ironman, and their player seat is not the arm's country.
  `src/hoi4_harness/data/bench_live.json` holds two scenarios on the rig's
  `TEST_FAIL_AUS_seyss_inquart_not_hired_1939_8_15.hoi4` (seat HAI, 1939-08-15): `ger_1939` (GER,
  to 1941-06-22) and `sov_1939` (SOV, to 1941-12-31), historical off, speed 5, seeds 1 to 5, arms
  llm, plain, reflex. Edit the file for other starts; `--source DIR` points at a folder of saves.
- Check the commands first, which writes nothing:

```
hoi4-harness bench-live plan --rig C:/dev/hoi4-rehearse
```

## Run it unattended

```
hoi4-harness bench-live run --rig C:/dev/hoi4-rehearse \
    --dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll [--only ger_1939]
```

Seeds are the outer loop, so a night cut short still has every arm of the first seeds. A run
already scored in `results.jsonl` is skipped, so the same command picks up where it stopped. Two
scenarios x three arms x five seeds is 30 runs; at speed 5 a plain or reflex run of 22 game months
is roughly 30 to 60 minutes, an llm run several hours (rehearsal 9 paced 2 to 3 game days a wall
minute with holds). Plan for more than one night, or run `--only` one scenario at a time.

## Read the report

```
hoi4-harness bench-live report --rig C:/dev/hoi4-rehearse [--md report.md]
```

Per scenario: each arm's mean, standard deviation, [min..max] and n for every metric, then the
llm and reflex arms' difference from plain with a Welch 95% interval. An interval that does not
cross 0 is a difference the seeds support; with fewer than two scored runs on a side no interval
is given. The line under each heading lists the harness commits the rows ran on, and says MIXED
when they differ: rows from different code are not one sample.

## Unverified until the first run

- The seed: writing `multiplayer_random_seed` into a single-player save may not change the
  game's randomness. If the plain arm's sd is 0 across seeds, it does not, and the seeds only
  repeat the run; another source of variance is then needed (the save's `game_unique_seed`, or a
  different start day per seed).
- The edited save's `checksum`: the game has loaded hand-edited text saves before, but these two
  lines have not been tried.
- `--continue-save` (#586) loading the save with no menu, and `hoi4-harness clock resume`
  on a game the llm arm's responder may be holding: in the llm arm the runner resumes only at the
  start and after a 15-minute stall.
- The game writes the DLL autosave as `autosave.hoi4` in text (the rig's settings); a binary autosave
  cannot be dated or scored.
- `plain` with the mod loaded but no plan files: the country is not marked, so the game's AI runs
  it as in an unmodded game, apart from the mod's always-on files. `reflex`: what the empty plan's
  marking turns on is the mod's reflexes; which of them act with no rule is to be read from the
  first run's game.log.
- Killing the game by pid ends play-ai's wait, and its tidy-up puts the playset back. A run whose
  play-ai does not exit within 3 minutes is terminated; check `user/dlc_load.json` afterwards.
- Scoring was tried once, read-only, on the rig's 1940-02-01 GER autosave: 21 countries fought,
  BEL, HOL, LUX and POL capitulated, about 75 s for the end save's read.
- Not run in this change: no game was started and no model was called.

## The front micro benchmark (#734)

`src/hoi4_harness/data/bench_micro.json` runs the question the v1 ruling asks: does front micro
help in a live war. Three arms per seed, all from the same start save:

| arm | play-ai | what plays the fronts |
|---|---|---|
| `micro` | `--arm llm --control general,strategy=ai,micro=command` | the model's front intents, carried by unit orders (command DLL) beside the steering, with the hold (#733) |
| `steer` | `--arm llm --control general,strategy=ai` | the same model and instructions, its intents carried by steering alone |
| `plain` | `--arm plain` | the game's AI, no model |
| `micro_free` | `--arm llm --control general,strategy=ai,micro=command,nohold=micro` | as `micro`, but each intent's unit orders go out once and no hold pass orders the divisions back (#798) |
| `micro_conc` | `--arm llm --control general,strategy=ai,micro=command,conc=micro` | as `micro`, but the hold pass leaves a division within 2 provinces of the destination alone and orders back only one that left that sector (#923) |

Everything else is the game's AI in all three arms, so the arms differ only at the front. Each
scenario's `tell` is given to both model arms (`--tell`). Run it with
`hoi4-harness bench-live run --scenarios src/hoi4_harness/data/bench_micro.json --rig ... --dll ...
--game-dir ...` (the install is needed for the map).

Front measures, added to every run's row:

- `controlled_provinces`: land provinces the country controls (needs the map). A front that moves
  inside its states shows here and not in `controlled_states`.
- `own_casualties`, `enemy_casualties`: over the run only. Each war's highest reading, less the
  start save's (a run that starts at war used to count the war's dead since 1941). `casualty_ratio`
  is enemy over own.
- `own_cut_off`, `enemy_cut_off`: divisions standing in a pocket (pockets.py) at the end, and
  `*_max`, the most seen at any read during the run (every 15 game days).
- `sector_provinces` (#923): land provinces gained, or lost, inside the run's sector between the
  start and end saves. The sector is the destination state of every move or pull back the model
  gave (the `intent` rows of `micro_decisions.jsonl`) and the states bordering them; each save row
  carries `state_provinces` (controlled land provinces by state) so any sector can be scored on
  it. A paired comparison scores both runs on the first arm's sector, so `micro_conc - plain` asks
  how much ground the plain AI took in the sector the model chose. Plain has no sector of its own,
  so its per-arm cell is empty. Casualties by sector are not in a save and are not scored.

The report adds a seed-paired table (micro - steer, micro - plain, steer - plain): the mean
difference, a 95% t interval over the seeds, and how many seeds came out above, equal and below.

**The shared rig.** Other sessions run games on the same PC. A run neither starts nor touches the
save folder (it moves `autosave.hoi4` aside) while a hoi4.exe it did not start is running. It
waits up to `RIG_WAIT_S` (3 hours) for that game to close, checks again right before the launch,
and otherwise writes a row saying the rig was busy.

`run` also takes `RIG.lock` next to the rig's user folder (created with O_CREAT | O_EXCL, holding
the role, the time and play-ai's pid) for one arm at a time, waits while another session holds it,
and leaves it free for `rig_gap_s` (5 minutes) between arms, so a session waiting on it gets a
turn. A play-ai that did not tidy up keeps the lock: the playset is not back.

**The end date.** The arms run at different paces: the plain arm has no model and covers a month of
1942 in about a minute at speed 5, a model arm a few days. Inside the end window (`near_days`) a
poll waits half the time the measured pace needs to reach the end date, less the poll's own work
(the save and the reads), and the pockets read (13 s on a 1942 save) is left to the end save. Each
row's `overshoot_days` says how far past the end date its end save is; before this the plain arm
overshot by 27-28 days, the model arms by 2-4.

**Fresher saves for the micro controller (micro_live, #734).** The controller decides on the
newest save at most `own_units.FRESH_HOURS` (72) game hours old, and asks for an autosave at most
once every `ASK_EVERY_S` (60) wall seconds. In the ger_1942 rigs, a day after a save 39-43% of GER
divisions had moved, started or left a battle, or started a retreat. `HOI4_MICRO_FRESH_HOURS` and
`HOI4_MICRO_ASK_EVERY_S` set both bounds; the micro_live arm runs micro_v2's code with 6 hours and
10 s. Every order row in `micro_decisions.jsonl` carries `save_age_h`, the age in game hours of
the save it was decided on. `CAutosave` overwrites one file (`autosave.hoi4`), so asking more
often adds no files.

**The end date itself (exact end).** In the ger_1942 round, runs still stopped 0-9 days past
1942-10-19 (plain overshot micro by 4-6 days on seeds 5 and 6). The sector loses about 0.4
provinces a game day, so that gap is noise in the score. With `Timing.exact_end` (on by default),
the waits inside the end window watch game.log's newest stamped hour (`watch.log_hour`, about 70
lines a game day) instead of sleeping blind. Two days (`exact_slow_days`) before the end, the game
goes to speed 1, posted again every 5 s since a model arm may set its own speed. It is paused on
the first log line of the end date. Each row's `end_rule` says which rule ended it: `exact`, or
`poll` (the rule off, or no stamped line in the log). Rows from before this change carry neither,
so a round that mixes them compares by `sector_provinces` divided by game days, not by the raw
count.
