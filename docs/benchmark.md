# The live benchmark: the LLM against the plain game AI (#572)

The owner's measure of "good enough": the same start played by the model, by the game's own AI,
and by the harness's reflexes with no model, over several seeds, scored on the outcome. One run
per arm is an anecdote; the report shows the spread and the difference with an interval.

It runs unattended and sends no input (#568): play-ai starts the game and has it load the save
from its command line (`--continue-save`, `-continuelastsave`), the harness owns the clock through
the command DLL (`--clock harness`), and a run ends with a DLL autosave and the game process ended
by its pid. Run it on the rig only (`C:/dev/hoi4-rehearse`), never on a game a person is playing.

The older `bench.py` (#296) plays through `play --campaign` and loads by a menu walk, which is
retired with #568; this replaces it for the play-ai path.

## What one run does

1. Copies the scenario's start save into the rig's `save games` as `BENCH_<scenario>_s<seed>.hoi4`,
   with the seed in `multiplayer_random_seed` and, when the scenario says, `historical` set
   (`save_prep.py`: two header lines; binary and ironman saves are refused). The run folder keeps
   that copy as `start.hoi4`. Any `autosave.hoi4` already there is moved into the run folder
   (`autosave.before.hoi4`) so the last game's date is not read as this one's.
2. Starts `hoi4-harness play-ai --me <the save's seat> --ai <country> --arm <arm> --new --start
   <bookmark> --clock harness --command-dll <dll> --continue-save BENCH_... --user-dir <rig>/user
   --hook-docs --vanilla --runs <run>/session --talk quiet --no-debrief`.
   - `llm`: the model plans and plays the country (responders, chat, holds), as in a rehearsal.
   - `plain`: no model and no plan: play-ai removes the country's plan files from the mod, starts
     no responder, and the game's own AI runs it.
   - `reflex`: an empty plan is installed (the mod marks the country as harness-run and its
     reflexes run), with no model and no responder.
3. Waits for the game's pid in the session's `pids.json`, then 90 s for the DLL's 60 s gate and
   the load, then posts `clock resume` and `clock speed <n>` (`scripts/cmdpost.py`).
4. Each minute posts `clock save` and reads the date in `autosave.hoi4`'s header. A date that
   does not move for 15 minutes gets one `clock resume` (counted as `nudges` in the row).
5. At the end date: `clock pause`, `clock save`, the autosave is copied to `end.hoi4`, the game is
   ended by pid, and play-ai's own tidy-up puts the playset back. `game.log` and `error.log` are
   copied into the run folder.
6. Scores `start.hoi4` and `end.hoi4` and appends one row to `<runs>/results.jsonl`. A run that
   does not reach its date (the game exited, no pid, the DLL refused the clock, the 12 h wall
   cap) is a row with that `status` and no score, and the report lists it.

Metrics, from the saves unless said: owned and controlled states, divisions, military and civilian
factories (each as the change from the start), own and enemy casualties over the run (the
`war_relation` blocks), enemy capitulations (game.log `LLMB|v5|evt|...|kind=2` lines of countries
at war with it at the start or the end), own capitulation, and wars won (start enemies that
capitulated).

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
python scripts/bench_live.py plan --rig C:/dev/hoi4-rehearse
```

## Run it unattended

```
python scripts/bench_live.py run --rig C:/dev/hoi4-rehearse \
    --dll C:/dev/hoi4-rehearse/rehearsal10/dll/llmb_cmd.dll [--only ger_1939]
```

Seeds are the outer loop, so a night cut short still has every arm of the first seeds. A run
already scored in `results.jsonl` is skipped, so the same command picks up where it stopped. Two
scenarios x three arms x five seeds is 30 runs; at speed 5 a plain or reflex run of 22 game months
is roughly 30 to 60 minutes, an llm run several hours (rehearsal 9 paced 2 to 3 game days a wall
minute with holds). Plan for more than one night, or run `--only` one scenario at a time.

## Read the report

```
python scripts/bench_live.py report --rig C:/dev/hoi4-rehearse [--md report.md]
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
- `--continue-save` (PR #569, #568) loading the save with no menu, and `cmdpost.py clock` resuming
  a game the llm arm's responder may be holding: in the llm arm the runner resumes only at the
  start and after a 15-minute stall.
- The autosave the DLL writes is `autosave.hoi4` in text (the rig's settings); a binary autosave
  cannot be dated or scored.
- `plain` with the mod loaded but no plan files: the country is not marked, so the game's AI runs
  it as in an unmodded game, apart from the mod's always-on files. `reflex`: what the empty plan's
  marking turns on is the mod's reflexes; which of them act with no rule is to be read from the
  first run's game.log.
- Killing the game by pid ends play-ai's wait, and its tidy-up puts the playset back. A run whose
  play-ai does not exit within 3 minutes is terminated; check `user/dlc_load.json` afterwards.
- Not run in this change: no game was started and no model was called.
