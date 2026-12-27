# An agent does not click

The owner's rule, 2026-12-25: **an agent does not click, since it may share a single player game
with the person playing it.**

No agent and no code in this repository sends mouse or keyboard input to Hearts of Iron IV or to
any other window. That means no clicks, no keys, no `SendInput`, no pyautogui, no XTest, no
CGEvent, no posted window messages and no menu walks. Waiting until the keyboard has been idle is
not a way around it: in rehearsal 9 an idle-gated click went into the owner's browser (#534).
Issue #568 removed the code; `src/hoi4_harness/no_input.py` is the short form of this page.

## How things are done instead

| What | How | Where |
|---|---|---|
| Pause, resume, speed | the engine's own commands through the command DLL: `CPauseGame`, `CSetGameSpeedCommand` | `clock.py`, `hoi4-harness clock`, [play-ai.md](play-ai.md#the-game-clock) |
| Save | `CAutosave` through the command DLL (writes `autosave.hoi4`, also while paused) | `Clock.save`, `hoi4-harness clock save`, `prodcmd.py` |
| Orders | the mod route (variables in the game's memory, the inbox file) or a confirmed engine command | [live-channel.md](live-channel.md), [dll-channel.md](dll-channel.md), `data/cmd_layouts.json` |
| Loading a save | the person loads it, or the game loads it from its command line: `play-ai --continue-save [SAVE]` | below |
| Starting a new game, the lobby, game rules | the person | play-ai says what to pick |
| Anything with neither an engine command nor a mod route | the person does it, or it is not done | |

The chat panel reads the keyboard (your own Ctrl+Enter opens it) and never writes to it. It puts
its own window in front when you press Ctrl+Enter or click it, and gives the game the keyboard
back when you press Enter or Escape or click elsewhere on the panel. Both are one plain
`SetForegroundWindow`, which Windows grants only to the process you are using; the panel never
joins its input queue to the game's (`AttachThreadInput`, removed in #1010). Ctrl+Enter is a
hotkey the panel registers while the game is in front, so the game does not see that one key.
Nothing else in the repository brings a window to the front.

## Starting a rehearsal

A rehearsal is a play-ai session in the isolated rig with nobody at the clock. It used to be
started by click helpers that walked Single Player, Load, the save, Load and START, then sent a
space to unpause. It is now started in one of two ways, and neither sends input.

**From the command line.** The game loads the save itself:

```
hoi4-harness play-ai --me HAI --ai GER --clock harness --command-dll ^
    --user-dir C:/dev/hoi4-rehearse/user --hook-docs --continue-save <SAVE>
```

`--continue-save <SAVE>` writes the rig's `continue_game.json` to name `<SAVE>` (a save in the
rig's `save games`, named as the game lists it; the file that was there is kept in the session
folder as `continue_game.json.before`) and starts the game with `-continuelastsave`. With no name
it uses the save the game's own Continue button already names. A save that is not there is
refused before the models plan. In the overnight rig on 12-17 a save started this way was running
about 80 s after the launch with no input ([overnight.md](overnight.md)); the play-ai flag itself
has not been run against a game yet, so the first rehearsal that uses it is its live check.

The game opens paused. With the harness's clock (`--clock harness --command-dll`):

```
hoi4-harness clock resume --run <session folder>     # also: state, pause, speed 3, save
```

`hoi4-harness clock` reads the session's `session.json`, attaches to the session's game through
the command DLL and posts the engine's command. It refuses a session whose clock a person owns.

**By the person.** Start play-ai without `--continue-save`. It prints what to click (Single
Player, the bookmark and country, or Continue / Load), and the person does it. An agent running a
rehearsal waits for the game to appear in the session's `pids.json` and for its date to move; it
does not click for them, and it does not ask a tool to.

If the command-line load stops at the main menu (a save from another playset, a checksum
question), the person loads the save. There is no clicking fallback.

## What an agent may not do

- Run or write a helper that clicks, types, moves the pointer or pulls a window to the front,
  inside the repository or in a scratch folder. The old rehearsal helpers (`start2.py`,
  `step4.py`, `drive3.py`, `drive4.py`, `gclick.py`, `passloop.py`, `gate.py`, `peek4.py`) are
  retired; they import calls that no longer exist.
- Add an input library (`pyautogui`, `pynput`, `pydirectinput`, `keyboard`, `mouse`, ...) as a
  dependency or an import.
- Use computer-use or any other tool that drives the desktop while the game may be open.

## What is left of the hotkey adapters

The single-LLM modes that acted by hotkey and click (`play --adapter headless`, `logtail+input`,
`savegame+input`, `screen+input`, campaigns with the mouse tools, rival mode, co-op handover, the
lobby and load walks, the click restart) had no other way to act on a real game. Their
operating-system senders were deleted, not put behind a flag: a flag is one wrong default away
from a click in a shared game. The adapters still run against the fake game (`--fake-game`,
`hoi4-harness fakegame`), which is what their tests use, and in a dry run. Built for a real game
they stop with `SyntheticInputRemoved`. Bringing one back means porting it to engine commands or
the mod route, not restoring a sender.

Removed outright: `keys._sendinput` (SendInput), `plat/keysend.py` (XTest, CGEvent), the
pyautogui mouse in `input_driver.py` and `lobby.LiveClicker`, `restart.live_seams` (the load walk
after a relaunch), `window.take_focus` / `take_focus_fresh`, and the keyboard-layout request
posted to the foreground window. `campaign_on_memory = "restart"` fails the campaign check. The
`[input]` extra no longer installs pyautogui; `[screen]` is its new name and holds only `mss`.

Deleted in #586, after #569 left them running only against test doubles: the lobby and menu walks
(`campaign/lobby.py`, `lobby_scan.py`, `new_game.py`, `load_walk.py`), the relaunch-and-load
restart (`GameRestarter`; the WMI launch and the one-pid kill it used live on in
`campaign/launch.py`), the idle-gated and guard-gated focus takes (`idle_gated`,
`InputGuard.gate_take`, `PatientFocus.take`), and their settings and flags. A removed flag
(`--lobby-rule`, `--lobby-scan`, `--lobby-calibrate`, `--new-game`) or profile key
(`campaign_take_focus*`, `campaign_lobby_*`, `campaign_new_game*`, `campaign_restart_*`) stops
with a sentence that points here and to `play-ai --continue-save`, not with "unrecognized
arguments". `hoi4-harness bench` runs only `--report`: each scenario was loaded by the restart's
menu walk.

## The guard

`tests/test_568_no_synthetic_input.py` scans every source file under `src`, `scripts`, `mod`,
`bench` and `examples` (a superset of what play-ai and the rehearsal and probe scripts reach) for
an input library or an input API, as an import, a name, or a string. There is no allowlist. A
second test allows bring-to-front calls only in the chat overlay's `activate`. `tests/conftest.py`
makes every input library unimportable while the suite runs. `tests/input_ban.py` holds the list.
