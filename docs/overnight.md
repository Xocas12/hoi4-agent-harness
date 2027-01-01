# The overnight rig

`scripts/overnight.py` runs Hearts of Iron IV unattended for a night, checks what the harness
does against it, and always leaves the machine as it found it. It is one supervisor. Every
process it starts goes into `<rig>/pids.json`, and that file is the only thing it kills from.

The rig folder is `C:/dev/hoi4-overnight/<YYYYMMDD>/`, outside OneDrive. Pass `--rig PATH` to
use another. `build`, `run` and `stack` write the folder they used to
`C:/dev/hoi4-overnight/current`, and every later command without `--rig` uses that folder, so a
`teardown` after midnight still finds the night's `pids.json`. `teardown` exits 2, and kills
nothing, in a folder with no `pids.json` and no Phase 0 snapshot: that is not a night's rig.

## Commands

Each step can be run on its own. Each prints JSON and exits 0 only on PASS.

| command | what it does | writes |
|---|---|---|
| `hashes` | SHA-256 of the real `dlc_load.json`, `settings.txt`, `pdx_settings.txt`, `launcher-v2.sqlite` | nothing |
| `preflight [--isolation hook\|install-json\|userdir] [--min-idle S] [--idle-until HH:MM] [--spend-cap-usd X] [--min-disk-gb G] [--no-claude-check]` | Phase 0 | `<rig>/phase0/` (hashes and copies of the real files); undoes a swap a crashed run left in the install |
| `build [--save PATH ...] [--autosave MONTHLY]` | makes `<rig>/hoi4user` | the rig only |
| `probe p1` ... `probe p7 [--isolation ...] [--variant V] [--cap S] [--min-idle S]` | one launch-option probe, launch to kill; under the hook (default) the helper is killed after the game; with install-json the swap is made before it and put back after | `<rig>/launch-options.json` |
| `teardown` | kills the recorded PIDs, puts the install's `launcher-settings.json` back, re-hashes and restores, writes `report.md` | the rig; restores real files only if they changed |
| `run [--isolation hook\|install-json\|userdir] [...]` | Phase 0, P, 1, 2-3, then teardown in `finally` | the rig; the install's `launcher-settings.json` for the night |
| `stack --tag T [--vs P \| --no-person] [--llm-tags A,B] [--live-channel] [--send-map] [--overlay] [--spectate] [--spend-cap-usd X]` | one LLM country's whole stack in the rig (below) | the rig only |

The person's folder is found the way the harness finds it, ignoring `HOI4_USER_DIR`. Pass
`--real-user-dir` to name it.

Each probe refuses to start unless all of these hold:
- `preflight` has made a Phase 0 snapshot;
- `build` has made a rig;
- no hoi4.exe is running;
- the person has been idle `--min-idle` seconds (600 by default).

So the orchestrator runs `preflight`, then `build`, then the probes one at a time.

## One country's stack (`stack`)

One command per LLM country starts everything that country needs, in the rig's environment
(`HOI4_USER_DIR`, `HOI4_HARNESS_HOME`, `HOI4_CHAT`, `HOI4_TREE_ROOT`, `HOI4_WORLD_FILE_DIR` all
inside the rig), with its PID in `<rig>/pids.json` so `teardown` stops it. With a person playing
GER and one LLM country:

```
python scripts/overnight.py stack --tag SOV --vs GER --llm-tags SOV --live-channel --spend-cap-usd 10 --overlay
```

With two LLM countries and no person (`--vs` names the PERSON's country, so never name the other
LLM there):

```
python scripts/overnight.py stack --tag SOV --no-person --llm-tags SOV,GER --live-channel --spend-cap-usd 10
python scripts/overnight.py stack --tag GER --no-person --llm-tags SOV,GER --live-channel --spend-cap-usd 10 --overlay --spectate
```

`stack` is for a game the person launches. Do not run it before `run`: `run` rebuilds the rig's
mod (which deletes what a stack installed) and starts its own responders. Each command starts
`hoi4-harness baked --tag T --chat` (the responder, `src/hoi4_harness/responder.py`). That one
process runs:

- **The chat.** A haiku session answers direct and faction lines, with a typing indicator; a
  quick session answers when it is slow, within 60 s (#338).
- **The plan jobs.** Sonnet runs in the background, with the plan tools. What it delivered live,
  what waits for the next launch and what was refused goes to the log, not the chat.
- **The wakes.** These are the world tree's alerts, the navy, air, spy and DLC line detectors,
  and evt/ctl lines that touch the country, debounced 10 minutes.
- **The world tree** in `<rig>/world/<TAG>_vs_<PLAYER>/`, rebuilt from the responder's own save
  read, with `maps/*.png`.
- **The live channel** (with `--live-channel`). It attaches only to a hoi4.exe recorded as `game`
  in `<rig>/pids.json` and only on a text, non-ironman save. Until it is ready, every order goes
  into the plan for the next launch, and `runs/<tag>/deliver.jsonl` says why. How it finds its
  cells, its states, the time to attach and the live checks: [live-channel.md](live-channel.md).

The stack does not launch the game: `run` does, or the person does. The game reads its mod at
launch only, so start the stacks and wait for each `chat open:` line in
`<rig>/evidence/baked-<TAG>.out` (the plan, the op tables and the mailbox switch are written
then) BEFORE the game is launched. `--overlay` opens the chat overlay on Everyone, and
`--spectate` also shows the LLM countries' private lines.

`run` launches at the P4 speed (`-start_speed=5`); it has no slower option. S8 is scored from the
responders' `deliver.jsonl` (an order acked live), not from a latency target.

`--spend-cap-usd` sets `HOI4_SPEND_CAP_USD` for the responder. The harness enforces it. Every
`claude` call adds its reported cost to `<rig>/harness-home/spend.jsonl`. Once the total reaches
the cap, no further call is made, and the CLI also gets the remainder as `--max-budget-usd`.

## Isolation

`--isolation hook` is the default since 12-17. HOI4 1.20.2.1 ignores `-userdir`, `userdir.txt`
and the launcher's `gameDataPath`; it finds its user folder through shell32's
`SHGetFolderPathW(CSIDL_PERSONAL)` plus `Paradox Interactive/Hearts of Iron IV`. Under the hook
(`src/hoi4_harness/docs_hook.py`):

- the rig keeps `<rig>/docs`, holding one junction, `Paradox Interactive/Hearts of Iron IV` ->
  `<rig>/hoi4user` (made by `build` and before every hooked launch; an existing real folder or a
  junction elsewhere is refused, never deleted);
- the launch starts a helper, `docs_hook run` under `pythonw`, through WMI (no console, not in
  this process tree) and books it in `pids.json` with role `hook`. The helper imports the
  launching checkout's `src` (put first on its `sys.path` by its command line), so a rig started
  from any worktree hooks with that worktree's code, never an installed copy. The helper spawns
  hoi4.exe suspended with Frida, attaches an interceptor that rewrites the out buffer to
  `<rig>/docs` when `csidl & 0xff == 5` and the call succeeded, and only then resumes it. Every
  call is logged to `<rig>/hook/status-<time>.jsonl`; `SHGetFolderPathA` and
  `SHGetKnownFolderPath` are logged, never rewritten;
- the launch is refused unless the helper reports a rewrite within 30 s: the game is killed at
  once, then the helper. The helper also kills its game if no rewrite comes;
- the helper stays attached for the game's whole life (detaching unloads the hook). The teardown
  kills every other role first and the hook last, and leaves the hook alone while a game it
  could not kill still runs;
- nothing is written to the install. `-userdir` is still passed, as the marker that tells a rig
  hoi4.exe from the person's, and `-nosound` always.

P1 stays the gate: no other probe and no `live_check.py launch` launches without a recorded P1
PASS, and `live_check.py` wants that PASS under the hook (`evidence.isolation == "hook"`). P1 now
also fails when the real `logs/system.log` moves. Measured 12-17 11:07: `probe p1 --isolation
hook` PASS in 6.3 s, one rewrite, the rig's logs written, the real `system.log`/`game.log`
mtimes and the tracked files' hashes unchanged; `probe p2` (90 s cap) reached "Launching
SINGLEPLAYER-game, Start-date 1941.5.1.1" about 80 s after the launch, in the rig, with the real
folder untouched (P2 itself FAILED on its cap: the save loads in about 80 s and the daily lines
come later, so give `-continuelastsave` checks at least 300 s).

`--isolation install-json` points the install's `launcher-settings.json` at the rig for the
night (measured not to isolate, 12-17); `--isolation userdir` relies on `-userdir` alone. The
swap is described in the 12-17 section.

## Live check (`scripts/live_check.py`)

LLM countries (GER and POL by default, no person; `--tags`, `--person TAG`) in a hooked rig game,
and two tests. From a save the owner made in the rig's own game:

    python scripts/overnight.py --rig <rig> probe p1                         # the gate (hook is the default)
    python scripts/live_check.py --rig <rig> use-save <NAME>                 # (a) the start save
    python scripts/live_check.py --rig <rig> --spend-cap-usd 30 install      # (b) plans + live tables
    python scripts/live_check.py --rig <rig> --spend-cap-usd 30 launch --speed 2   # (c)
    python scripts/live_check.py --rig <rig> --spend-cap-usd 30 see          # (d)
    python scripts/live_check.py --rig <rig> --spend-cap-usd 30 speed --speeds 2,3,4 --minutes 10
    python scripts/live_check.py --rig <rig> stop

or `all --speeds 1,2,3 --minutes 10` for install, launch, see, speed and stop in one go.

`use-save` takes `<rig>/hoi4user/save games/<NAME>[.hoi4]` (a bare name only; text, not ironman)
as the start save: a pristine copy in `<rig>/start-saves`, rig.json's `start_save` and
`continue_game.json`. `install` refuses while any hoi4.exe runs, refreshes the rig's mod (the
saves are not touched), puts the start save back and starts `baked --chat --live-channel
--no-person` per country (Haiku chat, Sonnet plan, the spend cap in `HOI4_SPEND_CAP_USD`); it is
ready only when every plan file, live op table and the mailbox switch are in the mod, otherwise
the responders are stopped again. `launch` needs a P1 PASS recorded under the hook, runs the
install first when its responders are not running, takes a fresh Phase 0 snapshot (preflight
`--isolation hook`) and launches under the hook with `-continuelastsave -start_speed=<n>` (plus
P3's hands-off argument with no person). `see` waits until the game has run 2 game days, then
checks per country the tree's freshness, every registered page, the live fronts (no "live
none"), a fog leak scan (`fog_audit.scan` against the save) and the maps, and asks a 12-question
quiz through a real `ClaudeSession` that can read only the tree; the truth comes from game.log and
the save, foreign numbers scored against the band `fog.show` gives the reader's intel. `speed`
times event line -> tree and alert -> wake -> decision -> live ack -> next state line, plus
harmless `echo` ops the rig asks each responder to post (`<run>/probe-ops.jsonl`, answered in
`<run>/timeline.jsonl`), and the chat reply latency; p50/p90 in wall seconds and game hours. Each
speed other than the running game's relaunches it from the start save (the responders keep
running). Evidence: `<rig>/live-check/{see,speed-<n>,stop-*}.{json,md}`.

The game starts as
`hoi4.exe -gdpr-compliant -debug_mode -userdir=<rig>/hoi4user ...`, through `native.launch_isolated`.
The launch goes through WMI, so the game is outside the rig's process tree.
For the edited-save checks, play-ai starts the game with `-debug_mode` only given both `--rig-debug-mode` and `HOI4_RIG_DEBUG_MODE=1`, under `--hook-docs`, never in a soak (#1402); its launch output then says debug_mode is ON. In the same check `HOI4_RIG_MISSILE_STRIKE=1` lets plan_raid offer a nuclear strike from a rocket site (E5), still unproven and off otherwise. For E1 of that check, `--rig-inbox FILE` (only with `--rig-debug-mode`) writes the file's effect lines as one inbox batch after modgen, so they run once on the first game day, and puts the inbox back empty and off at the end (#1420).
`launch_isolated` refuses:
- a `-userdir` that is one of the person's user folders, is inside one, or contains one;
- a relative path;
- a path with whitespace or quotes (whether the game parses quoted arguments is unverified);
- a second `-userdir`;
- a rig with no `dlc_load.json`.

`<rig>/hoi4user` contains:
- `dlc_load.json` with llm_bridge only;
- a copy of the repo's `mod/llm_bridge`;
- `settings.txt`: the person's own file (for their graphics and keybinds) plus `master_volume=0`,
  `save_as_binary=no`, `autosave` (MONTHLY by default: at speed 5 a daily 88 MB save never
  holds still for S9's 30 s, and each save is a full read for every responder),
  `dev_master_volume=0` (the -debug_mode volume) and `fullScreen=no`;
- `pdx_settings.txt` with `dx11` and `windowed`;
- the start saves;
- a `continue_game.json` naming the first save.

The autosave choices are the game's own enum strings, read from hoi4.exe 1.20.2: NEVER, DAILY,
WEEKLY, MONTHLY, HALFYEAR, YEARLY. Ironman and binary saves are refused.

Every harness process the rig starts gets this environment:
- `HOI4_USER_DIR=<rig>/hoi4user`: `paths.find_game_dir()` and `find_in_game_dir()` return only
  that folder, and a missing one is a miss, never a fall-back to the person's folder;
- `HOI4_HARNESS_HOME=<rig>/harness-home`;
- `HOI4_CHAT=<rig>/harness-home/chat.jsonl` (a new one per run: starting the responders moves the last run's file to `chat-<when>.jsonl` beside it and drops the overlay's read markers, `overlay_seen.json`, which count message ids; when the old file cannot be moved, because another process has it open, the run logs that and goes on in it, #350);
- `HOI4_TREE_ROOT=<rig>/world` and `HOI4_WORLD_FILE_DIR=<rig>/world-file`;
- `ANTHROPIC_API_KEY` removed.

## The real files

Phase 0 hashes these files and copies them to `<rig>/phase0/real-copies`:
- `dlc_load.json`
- `settings.txt`
- `pdx_settings.txt`
- `launcher-v2.sqlite`, with its `-journal` and `-wal` files (put back together, so a restored
  database never sits beside a journal from another moment)

They are compared again after every probe and at teardown. A change is a FAIL, and the file is
copied back. A file that did not exist before is renamed `*.created-by-rig`, not deleted.

Every `preflight` takes a fresh snapshot, so a snapshot never outlives the session it was taken
for: the launcher rewrites its database whenever the person opens it, and an old copy would be
"restored" over their newer state. The exceptions:
- if the rig launched the game since the snapshot and no teardown has verified the files since,
  `preflight` FAILs `real_files_snapshot` and keeps the old snapshot: run `teardown`, read
  `report.md`, then preflight again;
- a probe refuses (ERROR, nothing launched, nothing restored) when the real files already differ
  from the snapshot before it starts: those are the person's changes;
- `teardown` restores only when a rig launch happened since the snapshot. With none, it reports
  any change as the person's and leaves it.

### Fallback when P1 fails

The owner's decision: if `-userdir` is not honoured, the night may use the person's folder after
a backup, with `--allow-fallback`. `run` then:
1. copies `continue_game.json` and `save games/autosave.hoi4` too, because the game rewrites them;
2. runs `live_setup.py prepare --apply --record <rig>/phase0/live_setup.json`;
3. re-runs P2, P4, P3 and P6 against the real folder (`launch-options-fallback.json`);
4. at teardown, runs `live_setup.py restore --apply --backup <the recorded name>`. It never uses
   a default restore. It then re-hashes every file against Phase 0.

The fallback is opt-in: `run` enters it only when `launch-options.json` records P1 as
`FAIL` and `--allow-fallback` was given (the owner's confirmation). A P1 that was refused (the
person was active, a game was running), ERROR, INCONCLUSIVE, SKIP or missing (`--skip-probes`
against a rig folder with no P1, e.g. another day's folder) stops the night instead.

`live_setup.py` changed for this:
- `restore` refuses to run without `--backup NAME`. On 2026-12-15 the newest prepare backup held
  the already-modded playset.
- `prepare` refuses when `dlc_load.json` already enables llm_bridge.
- `prepare --record FILE` writes the backup's name to FILE.
- `backups` lists every backup, its kind, and the mods it enables.

As of 2026-12-16 23:4x the real `dlc_load.json` enables two mods, ugc_2076426030 and
ugc_2913150560, and not llm_bridge. That is the 20261215-091155 playset; the owner restored it
tonight, which is pre-restore backup 20261216-233126.

## Launch-option probes (Phase P)

Each probe:
1. launches with a 600 s cap;
2. adopts any hoi4.exe whose command line carries this rig's `-userdir` (Steam may relaunch the
   stub; `steam_appid.txt` is present, so it should not);
3. checks;
4. kills by PID;
5. re-hashes the real files.

The result goes to `launch-options.json` under `P<n>[-<args>]`:
`{probe, result, reason, args, evidence, started, seconds}`.
`result` is one of PASS, FAIL, INCONCLUSIVE, SKIP or ERROR.

| probe | default args | PASS when |
|---|---|---|
| p1 | (userdir only) | the rig's `logs/game.log` appears after launch, and the real `game.log`'s mtime is unchanged |
| p2 | `-continuelastsave` | within 300 s and with no input, an `LLMB\|v5\|boot` line, or (a loaded save prints none: on_startup has not been seen to fire on a load) the first `state` line, stamped on the save's day or the next |
| p3 | `-continuelastsave -hands_off` (variant `human_ai`) | the save's player country's `state` line reads `ai=1`. No line at all is INCONCLUSIVE: the mod is silent for an AI country without the `llmb_harness` flag. |
| p4 | `-continuelastsave -start_speed=5` (variant `auto_run`: `-auto_run=1`) | the stamped date advances at least 24 game hours. The run continues for up to a week of game time to measure game hours per second. |
| p5 | `-start_tag=SOV` (variant `hands_off`) | a boot line for SOV at 1936.1.1 |
| p6 | `-continuelastsave -nosound`, plus `nosound=yes` in the rig's settings (variants `setting`, `arg`) | the game booted and holds no Windows audio session. An unreadable audio API is INCONCLUSIVE. |
| p7 | `-continuelastsave` | `probe_gui_reload.py prepare --mod-dir <rig mod>` before the launch, `poke --mod-dir ... --log-dir <rig>/hoi4user/logs --out <evidence>/p7.json` after the boot, `clean` after the kill. PASS: a reload line for the GUI or the loc route; INCONCLUSIVE: no reload line (look at the game); FAIL: errors on both. Not in the default `--probes`. |

The save's player tag is read to check P3, but it is never printed or written.

`run` then chooses the night's launch line with `best_launch_args`:
- `-continuelastsave`;
- the passing P4 speed argument;
- `-hands_off` or `-human_ai` if P3 passed;
- `-nosound` if P6 passed with it.

If P2 or P4 did not pass, the night stops and reports. There is no clicking fallback, here or
anywhere: since #568 no agent and no code in the repository sends a key or a click to the game
or to any window ([no-input.md](no-input.md)). A rehearsal with play-ai starts the same way as
the night does: `play-ai --continue-save <SAVE>` (the game's `-continuelastsave`), then
`hoi4-harness clock resume --run <session folder>` for a harness-owned clock, or the person
loads the save.

## The night (`run`)

- **Phase 0:**
  - no hoi4.exe, Paradox Launcher.exe or dowser.exe running;
  - idle for 600 s, waiting until `--idle-until` (01:00 by default);
  - at least `--min-disk-gb` free (12 GB by default; C: has about 19 GB. The game's 20 GB
    private-memory cap is a separate limit and stays);
  - one `claude -p` JSON call (Haiku, no API key), with `--max-budget-usd` set to the cap;
  - `--spend-cap-usd` given (check `spend_cap_given`). The cap reaches every responder as
    `HOI4_SPEND_CAP_USD`, and the harness's claude clients enforce it (`src/hoi4_harness/spend.py`:
    one ledger, `spend.jsonl`, in the rig's harness home). The report gives the total spent.
  - the Phase 0 snapshot taken;
  - the real playset not modded.

  KeepAwake is held for the whole run. The rig is then built, and its mod copy must equal the
  repo's.
- **Phase P:** `--probes` (p1 to p6 by default), or `--skip-probes` to use the existing
  `launch-options.json`. Each probe runs with `autosave="NEVER"` (put back after), and after the
  probes the start save is copied back from `<rig>/start-saves/`: a probe is killed at any
  moment and must not leave the night a save it rewrote.
- **Responders, before the launch:** each `--responder TAG:PLAYER` starts the same process
  `stack` does (`baked --tag TAG --player PLAYER --llm-tags <all responders> --chat --game-dir G
  --run-dir <rig>/runs/<tag> --mod-dir <rig mod> --pid-file <rig>/pids.json`, plus
  `--live-channel` with `run --live-channel`), with no window, in the rig environment. The night
  waits (at most 30 minutes) for each `chat open:` line written by the responder it just
  started: a previous run's `baked-<TAG>.out` is first moved aside to
  `baked-<TAG>.<YYYYmmdd-HHMMSS>.out` (kept), and readiness reads only from where the new
  process's output begins (#325). It then checks the rig's mod holds each
  plan file and, with `--live-channel`, each op table and `llmb_mb_on = 1`. The report's Phase 1
  block lists `responders_not_ready` and `install_problems`. The game reads the mod at launch
  only, so this is what makes the first launch carry the plans and the live switch.
- **Phase 1:** `--baseline-minutes` (30) of the game with the responders running. It measures:
  - boot lines (or, for a loaded save, each country's first state line) and the worst gap between daily `state` lines for `--baseline-tag` (default: the
    responders' tags);
  - wall seconds per game day;
  - new llm_bridge lines in `error.log` (must be fewer than 20);
  - the private-memory slope;
  - the game's audio sessions: any session of the game not muted and above volume 0 kills the
    game by PID and stops the night.
- **Phases 2 and 3**, until `--until` (06:30). Nothing is posted until every responder has
  printed `chat open:` (a line posted before that is old news to it and never answered):
  - **Every 15 minutes:** a `[rig] status?` line from `person` to the first responder.
  - **Every hour:** a global line and a DM from the first responder to the second.
  - **Every 30 minutes:** a screenshot of a window owned by a recorded game PID (PrintWindow,
    `capture_window`), only when the person is idle.
  - **At `--relaunch-at` (03:00), S9**, only when the person has been idle 600 s:
    1. wait for an autosave, then for its size and mtime to hold still for 30 s (the mtime moves
       when the write starts; a kill mid-write would leave a truncated save);
    2. kill by PID;
    3. relaunch;
    4. time it;
    5. with `--s9-rule`, wait for that rule's plan line.
- **Watchdog every 15 s:**
  - the process is alive;
  - `game.log` grew within 10 minutes (not checked while the person is active: a paused game
    writes nothing, and nothing is killed for that);
  - no new `crashes/` folder;
  - private memory under 20 GB.

  When the game is lost, the rig copies the crash folder and the last 500 lines of `game.log` and
  `error.log` (redacted) to `evidence/lost-N/`, then relaunches, at most 3 times.
- **Every launch** (the first, each relaunch, S9's) waits for 600 s of no input, because a new
  game window takes focus; if the night ends first, it does not launch. It also refuses unless the
  game will be muted: `master_volume=0` in the settings it reads, or `-nosound` from a P6 PASS.
  The fallback runs on the person's own settings.txt, so it needs a P6 PASS.
- **Screenshots** that fail are listed in the report (`Screenshots failed: N`), not dropped.
- **The person:** if they are active (idle under 60 s), the schedule pauses. Nothing is killed
  and nothing is sent. It resumes after 10 idle minutes.
- **Teardown:** runs in `finally`, so on any exception, abort or Ctrl+C. It:
  1. kills the `pids.json` entries, but only those whose image still matches and whose process
     was not created after it was booked (a reused PID), and waits 60 s. A responder or the
     overlay is killed with its process tree (`taskkill /T`), so its `claude` sessions end too;
  2. runs the fallback restore;
  3. re-hashes and restores the real files;
  4. marks the players-registry rows `ended`;
  5. empties `typing.json`;
  6. writes `report.md`, with `player=` redacted.

  The rig folder stays.

### Scenarios

**Scored by the rig:**

| scenario | PASS when |
|---|---|
| S5 | median under 20 s, p95 under 45 s, no misses or empty replies |
| S6 | the DM is answered within 60 s; at most 3 LLM-to-LLM lines per pair per game date; 0 replies to a `[rig]` global line. A reply that follows a direct line is credited to that line. |
| S7 | `--reflex-rule` and `--reflex-state`: on at least 10 samples, the plan line comes within 1 game hour of the `ctl` line |
| S8 | `--live-channel`: at least one order in the responders' `deliver.jsonl` was delivered live and acked. SKIP without `--live-channel` or when no order was sent. |
| S9 | see the night above |
| Phase 1 | the verdict described above |

**Not scored tonight (reported SKIP).** The code they test is integrated; the rig has no scorer
for them yet, so read their evidence by hand:

| scenario | evidence to read |
|---|---|
| S1 | `<rig>/world/*/INDEX.md`: its date against the log's |
| S2 | the tree's rebuild after each autosave (`changes.md`) |
| S3 | fog: the tree's country pages show bands, never exact numbers |
| S4 | `<rig>/world/*/maps/*.png` |
| S10 | `LLMB\|v5\|say` lines in the rig's `game.log` |

The hourly-rule cost check (Phase 1b, `hourly_cost_ok`: at most +15% seconds per game day and
+0.5 GB/h) is written, but nothing calls it yet. Installing the hourly rules is Track 3's
`baked.install`.

## Measured on this PC (2026-12-16, read-only)

| check | result |
|---|---|
| `preflight` against a scratch rig, claude check included | 10.4 s; `claude -p` JSON took 3.0 s |
| free disk | 20.1 GB on C: at build time; 17 to 19.9 GB on 2026-12-17, over the 12 GB gate |
| `build` from the real 1941 autosave | 0.9 s; 26 mod files; start date 1941.5.1.1 |
| Windows audio session read | 0.024 s for 4 sessions |
| hoi4.exe command-line query (CIM) | 2.1 s |
| PID image check | 0.55 s |
| private bytes of one PID | 0.9 s |
| parsing the real `game.log` | 0.78 s for 92,734 stamped lines, 3,699 `state` lines, worst state gap 1.0 day for both SOV and GER |

The default gate is 12 GB (`--min-disk-gb`), which the free disk passes. The rig plus monthly
text autosaves of about 88 MB each needs far less.

## Not verified until the night

- Phase 1b (`hourly_cost_ok`: the hourly rules cost at most 15% more seconds per game day and
  0.5 GB/h more memory). It needs a second baseline without the hourly rules, which means one
  more launch. The function is in place, but `run` does not call it yet.

- Every launch option. That is what Phase P is for.
- `continue_game.json`'s format. The game's own file is tab-indented and its title is the country
  name; the rig writes plain JSON with the save's stem as title.
- `nosound` as a settings key.
- PrintWindow on the DirectX 11 game window. The unit tests use a fake window API.

## 12-17: `-userdir` does not isolate on this install

The first real night stopped at P1. HOI4 1.20.2.1 (Steam) wrote its logs to the person's own
folder under every launch tried:

- `-userdir=C:/dev/hoi4-overnight/<date>/hoi4user` (forward slashes, as the rig passes it);
- backslashes with a trailing slash, forward slashes with a trailing slash, the whole argument quoted;
- a hard-linked copy of the install (`C:/dev/hoi4-game-mirror`, no extra disk) whose own
  `launcher-settings.json` pointed `gameDataPath` at the rig, or had no `gameDataPath`;
- the same copy with an old-style `userdir.txt`.

The binary has the strings `userdir=` and "Overridden by the gameDataPath field in
launcher-settings.json", so the most likely reading is that the game finds its install
through Steam and always reads the real install's `launcher-settings.json`, whose
`gameDataPath` is the person's Documents folder. That is unproven.

What it means: there is no isolated folder on this machine without a change the owner has to
approve. Either the real install's `launcher-settings.json` points at the rig for the night and
is put back afterwards, or the night runs in the person's own folder (`--allow-fallback`).
Since this night the rig refuses every probe after P1 unless P1 passed; before, P2-P4 went on
launching in the person's folder.

### The owner's decision: swap `launcher-settings.json` for the night (`--isolation install-json`)

The owner approved the first option, as the only exception to "never write to the game install
folder": for the night only, the install's `launcher-settings.json` names the rig's user folder,
and it is put back at teardown. It is the default (`--isolation install-json`); `--isolation
userdir` is the old behaviour. P1 still runs first and must PASS (the rig's `game.log` appears,
the real one is unchanged) before any other probe launches; the gate from ea5bb5b stays.

How the swap works:
- **Preflight** reads the install's file, refuses unless `gameDataPath` is the default
  `%USER_DOCUMENTS%/Paradox Interactive/Hearts of Iron IV`, and records its SHA-256 in
  `<rig>/phase0/install-settings.json` (check `install_settings_snapshot`). That file belongs to
  the real-files guard as "expected to be swapped during the night, must equal the original after
  teardown".
- **Before the first launch** (P1 included), `run` swaps. It refuses while any hoi4.exe runs, when
  the file's SHA-256 differs from the preflight one, or when `gameDataPath` is not the default.
  It copies the original bytes to `<rig>/phase0/launcher-settings.json.orig`, writes a marker
  (`<rig>/phase0/install-swap.json`) and a pointer (`C:/dev/hoi4-overnight/install-swap.json`:
  install path, original SHA-256, rig) first, then replaces only the characters of the
  `gameDataPath` string with `<rig>/hoi4user` (forward slashes). The BOM, tabs, CRLF and every
  other byte stay as they were; the result is re-parsed to prove that only `gameDataPath`
  differs, then written to a temp file in the install folder and moved over the original
  (`os.replace`).
- **Every launch** (probe or night) first checks that the swap is still in force. If something
  put the file back (a Steam "verify files", say), the launch is refused, because it would run in
  the person's folder.
- **Restore** kills the rig's own hoi4.exe by recorded PID first, then writes the original bytes
  back the same atomic way and checks the SHA-256. While a rig hoi4.exe still runs it writes
  nothing and says so. It never overwrites a file that is neither the original nor the rig's
  swap (Steam rewrote it mid-night): it reports that instead. It runs from the teardown, so it
  happens at the normal end of the night, on Ctrl+C, on SIGTERM and Ctrl+Break (both raised as
  Ctrl+C), on any exception, after the watchdog gives up, and before the `--allow-fallback` path
  (which must run in the person's folder). An `atexit` hook catches an interpreter that leaves
  any other way. `probe` on its own swaps before the probe and restores after it.
- **A run that died** without any of that (power cut, `taskkill /F`) leaves the pointer. The next
  `preflight` finds it, or finds the crashed rig's marker from the path the file names, and puts
  the original back before anything else (check `install_swap_stale`, logged). It will not while
  a hoi4.exe runs.
- **A failed restore is loud**: the first line of `report.md` says the install was not put back
  and how to do it by hand, the run, `probe` or `teardown` exits 3, and the teardown is not clean.

Restore by hand, with HOI4 closed: copy `<rig>/phase0/launcher-settings.json.orig` over
`C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV/launcher-settings.json`, check
its SHA-256 against `original_sha` in `C:/dev/hoi4-overnight/install-swap.json`, then delete
that pointer. `overnight.py teardown --rig <rig>` does the same and verifies it.

The person: while the file is swapped, a game the person starts (from Steam or the launcher)
reads the same `launcher-settings.json` and lands in the rig's user folder, with the rig's
playset and muted settings, not theirs. The rig shows nothing about this (no window, no
notification). When the person becomes active the schedule pauses as before (nothing killed,
nothing sent); the swap stays until teardown. A rig hoi4.exe is told from theirs by the rig's
`-userdir` on its command line, so their game is never killed. If the person wants their own
game during the night, run `overnight.py teardown` first.
