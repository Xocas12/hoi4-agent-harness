# Runbook: you play one country, an LLM plays another

The exact steps for a single-player game where you play, say, Poland in 1939 and an LLM plays
Germany (or the other way round). The command is `hoi4-harness play-ai`; how it works is in
[play-ai.md](play-ai.md) and [baked-plan.md](baked-plan.md). Checked on this PC on 12-18 against a
temp copy of a user folder, without starting the game (see "What was checked" at the end).

## Before you start (once)

`Install.cmd` (README) does this for a new PC. `hoi4-harness check` says what is missing.

1. **Use current code.** `hoi4-harness` runs the checkout it was installed from
   (`C:/Users/joaqu/OneDrive/Desktop/hoi4-agent-harness`, an editable install). Bring it up to
   date; nothing needs reinstalling:

   ```
   git -C C:/Users/joaqu/OneDrive/Desktop/hoi4-agent-harness pull --ff-only
   hoi4-harness play-ai --help
   ```

   The help must list `--start`. If it does not, the checkout is older than this runbook, and
   play-ai on that code stops at its second step (#334).
2. **Claude Code** is signed in: `claude --version` answers. The LLM runs on the subscription.
3. **The game** is closed, and so is the Paradox launcher. Video mode **borderless** or
   **windowed** (Settings > Video), or the chat panel cannot sit on top of the game.

## Start

From any folder: the plans, chat and the LLM's world view are kept in one fixed folder,
`%USERPROFILE%\.hoi4-harness\play\runs`, whatever folder you start from (the console prints it
first: `Sessions are kept in ...`). `--runs PATH` keeps them somewhere else.

```
hoi4-harness play-ai --me POL --ai GER --start 1939
```

Before this, sessions went under `runs\` in the folder you started from (the runbook said
`C:\dev\hoi4-play`; the old desktop shortcut started in the checkout). When the fixed folder has
no session for the matchup but the starting folder's `runs\` or the checkout's `runs\` does,
play-ai continues that one where it is (`Continuing the session in ...`), so its plans, chat and
bookmark are kept; `--new` starts a new game in the fixed folder instead. Any other copy is named
with the option that continues it, `--runs "C:\dev\hoi4-play\runs"`; nothing is moved.

The reverse, you as Germany against an LLM Poland:

```
hoi4-harness play-ai --me GER --ai POL --start 1939
```

`--start` is the bookmark you will pick in the game, `1936` or `1939`. The LLM writes its first plan
for that date, so pick the same one in the menu. Without `--start`, a matchup with saved plans keeps
their bookmark (a Continue), and a new one is planned for 1936. A plan saved for another bookmark
is replaced only with an explicit `--start` or `--new`. Either is a new game: the last game's chat,
plans and history move to `play-<you>-vs-<ais>.old-<time>` beside the session folder (nothing is
deleted, and the console names the folder), and the replaced plan is also kept as
`baked_plan.json.bak`.

play-ai checks the free space on the drive of your game folder: below 10 GB it warns, below 3 GB it
does not start (autosaves and the game's memory need the room).

Useful extras:

| Option | What it does |
|---|---|
| `--tell "GER:take Danzig but avoid war with France until 1940"` | an instruction to one LLM, before the game; without it the LLM plays by its own judgement |
| `--model opus` | the model that writes the plan (`sonnet` by default; `haiku` is faster and weaker) |
| `--chat-model sonnet` | the chat model (`haiku` by default; sonnet answers better and uses far more of the subscription: on 12-17 Sonnet chat sessions were $28 of a $30 night) |
| `--talk quiet` / `--talk chatty` | how much the LLM says on its own (`normal` by default); see below |
| `--answer-ticks game` | the diplomacy window's own yes and no marks. By default (`uncertain`, a box in the setup window) every AI country shows a question mark there and "They decide for themselves", since the game's mark is its AI's guess and an LLM answers for itself (#1232) |
| `--new` | a new game: last time's chat, plans and history for this matchup are set aside (`<folder>.old-<time>`) and the LLM plans from the bookmark |
| `--ai GER,SOV` | more than one LLM country |
| `--no-live-channel` | revised plans wait for the next launch instead of going into the running game (the live channel is on by default, #360) |
| `--no-debrief` | no post-game debrief (see Stopping) |

## What you see

In the console window:

1. `Your game settings are backed up (<name>); the playset is yours (N mod(s): ...) with the AI mod
   loaded last.` Your own mods load, in your order, and the AI mod after them; the LLM countries'
   plans and live orders are built from that playset (#435). With `--vanilla`:
   `... the playset is now vanilla plus the AI mod.`, and your mods come back at the end. Keep the
   backup name.
2. `The AI countries are planning (a few minutes the first time)...`, then
   `GER wrote its plan: N rules. <summary>`. Two to five minutes.
3. A short wait while the LLM's chat process opens (about 30 s). If it fails you get
   `GER's chat stopped before its chat opened: play-ai starts it again once the game runs (up to 3
   times)` with its last lines; the plan still runs in the game. The watchdog runs only while
   play-ai waits on the game, so with `--no-launch` nothing restarts it.
4. `Hearts of Iron IV is starting.` with what to click, and the terminal command for the chat. The
   game starts directly, without the launcher.

In the game: **Single Player**, the **1939** bookmark, your country, then play as usual. Do not
tick Ironman: the LLM reads the game from text saves, and Ironman saves are binary. Leave autosave
on; each autosave refreshes the LLM's view of the world.

Nothing of the harness shows in the game except the chat panel: no console, no typed keys. The LLM
plays through its plan, which the game's own AI carries out (focus path, research, production,
laws, advisors, diplomacy, fronts). Battle plans and moving single divisions stay with the game's
AI.

## Talking to the LLM

- The **chat panel** sits at the lower left of the game window. **Ctrl+Enter** (or click its
  bottom line), type, **Enter** to send, **Esc** back to the map. Against one LLM country the
  panel opens on that country's channel, so what you type goes straight to it; against several
  it opens on Everyone. Click the panel's title to pick another channel.
- The panel lists only this session's countries: yours (marked "you") and the LLM ones. Countries
  from earlier runs in the players registry, or the country you played in the last game, do not
  show up.
- Everyone is global chat. In a 1v1 a line to Everyone is a line to the LLM country: it answers,
  and its answer shows on Everyone (and in its own channel). With several LLM countries a line to
  Everyone wakes nobody; they read it at their next turn.
- A reply usually comes within a minute (the bound is 60 s, #338). There are no "give me a moment"
  placeholders: one message, when it is ready.
- It may write to you first when something happens (a war, a capitulation); if it stays quiet,
  write to it (#323).
- A war declared by or on your country, or your capitulation, gets a turn to say something even
  if it has just spoken: such a moment skips the message budget for one line (its line to you, if
  it writes one) and waits until it has had that turn. The front news of that war (breakthroughs,
  pockets, build-ups) does not: it goes through the normal budget (only the cap of six
  own-initiative turns per real hour, or your asking for quiet, holds it back).
- `--talk` sets how much it says on its own; replies to you are never limited by it.

  | `--talk` | own-initiative check | own lines per game month | lines per turn | lines per window (credits) |
  |---|---|---|---|---|
  | `quiet` | every 60 game days | 2 | 1 | 1 |
  | `normal` (default) | every 30 game days | 5 | 2 | 2 |
  | `chatty` | every 15 game days | 10 | 3 | 4 |

  The credits window is 1 game day or 2 real minutes, whichever is longer. Ask it to be quiet
  ("shut up for a while") and it stops speaking first for up to 60 game days (`quiet_days` in its
  answer); it still answers when you write to it.
- From a terminal, the console prints the exact command, for example:

  ```
  hoi4-harness chat --chat "%USERPROFILE%\.hoi4-harness\play\runs\play-pol-vs-ger\chat.jsonl" --to GER "Danzig stays Polish."
  hoi4-harness chat --chat "%USERPROFILE%\.hoi4-harness\play\runs\play-pol-vs-ger\chat.jsonl" --follow
  ```

- What it says binds nobody. If the talk changes its mind it revises its plan, and on a text,
  non-ironman save **the new orders go into the running game** through the live channel, the
  default since #360 ([live-channel.md](live-channel.md)). The channel needs a minute or two
  after the game loads to find its place in the game's memory; orders given before that wait in
  a queue and go out once it is ready. An order about a province the country did not own at
  launch, and every order on an ironman or binary save, runs from the next launch instead: save,
  quit, run the same command again, click **Continue**. `--no-live-channel` turns the channel
  off, so every revised plan waits for the next launch.
- How the live channel finds the game (#354): play-ai keeps `runs/play-<you>-vs-<ais>/pids.json`
  and passes it to every LLM country's responder (`--pid-file`). It lists the game play-ai
  launched (the hooked game's PID, or the process it started) and, for a game started some other
  way, the newest `hoi4.exe` created after the session started; a game that was already running
  is never listed. A game that exits is marked `dead` and a relaunch gets a new `live` row, so
  the responders follow it. If no live game row turns up for a minute, each responder's
  `chat.out` says so once: `live channel GER: waiting for the game's process (no live game row
  in ...pids.json)`.

## Stopping

Save and quit the game. The console notices the game is gone, stops the LLM, puts your settings
and mods back (`Your game settings and mods are back as they were.`) and says where the session is
kept. To continue another day, run the same command (or `play-ai --me POL --ai GER`, or the desktop
shortcut) and click **Continue**: the LLM keeps its plan, its bookmark and its chat (`--new` only for a
new game: it plans from the bookmark and sets this game's chat aside).

Then comes the debrief: each LLM country tells you, in its own voice, what it was really doing
("gg - here is what I was really doing"): its plan, when and why it changed its mind, which orders
reached the game, which threats were bluffs, and the lines it wanted to send but the chat limits
held back. It is one call to the plan model per LLM country, after your settings are already back,
and it waits at most 90 seconds; a failed or slow call prints `No debrief from GER: ...` and the
session ends as usual. Ctrl+C skips it. The text is printed in the console (the chat panel is
closed by then) and written to `debrief.md` in the session folder. To run it again later, or after
`--no-debrief`:

```
hoi4-harness debrief --run "%USERPROFILE%\.hoi4-harness\play\runs\play-pol-vs-ger"
```

The fog of war still holds after the game: the LLM is given only what it saw (its plan, its
timeline, the orders that went in, the chat lines it could read and the ones it held back), never
the save or the game log, and is told to claim nothing those notes do not show. Its own chat lines
are not taken as fact: some were bluffs.

When the game is over for good, `archive` writes one HTML page that sets what each country said to the
others beside the goals it was privately writing down at the time, the strongest contrasts first, then
the lines the chat limits stopped and a timeline of wars and battles:

```
hoi4-harness archive "%USERPROFILE%\.hoi4-harness\play\runs\play-pol-vs-ger" --spoilers
```

It makes no model call and needs no running game. The page opens offline and goes to
`%USERPROFILE%\.hoi4-harness\archives\` unless `--out FILE` says otherwise; nothing is written into the
session folder. It shows every rival's private goals, so without `--spoilers` it refuses while the game
runs, and also after it, because the same folder is how you continue that game. The one game it opens
without the flag is one that a later `--new` game has set aside (`play-pol-vs-ger.old-<time>`).

Do not close the console window with its X while you play: then nothing is tidied up. Ctrl+C in the
console stops the LLM and tidies up, so use it only after the game is closed.

## If something breaks

| You see | Do |
|---|---|
| `Cannot start: dlc_load.json already enables llm_bridge ...` | the last session was not tidied up. Run the restore command it prints (the backup the last session recorded, or else the newest backup without the AI mod), then start again |
| `Cannot start: only N GB free on C:\` / `Warning: only N GB free` | free space as it says (Recycle Bin, old saves, old sessions, %TEMP%) |
| `Your game settings were NOT put back: ...` | close the game, then run the restore command it prints |
| `Cannot start: Hearts of Iron IV is running` | close the game and the launcher |
| `Cannot start: Claude Code was not found` | install Claude Code and sign in once |
| `GER's chat stopped before its chat opened` | play on (the plan runs); play-ai restarts it once the game runs. If it keeps failing, read `runs/play-pol-vs-ger/ger/chat.out`, fix, restart later |
| `GER's chat responder exited (exit code N). Restarting it in 5 s` | nothing: play-ai starts it again with the same command, after 5, 30 and 120 s. Its last lines are printed with the message |
| `... it is not restarted again, and GER will not answer the chat` | the responder crashed four times in a row; the panel's alert strip says so too. Read `ger/chat.out`, fix, restart later |
| No chat panel | borderless or windowed mode; then `runs/play-pol-vs-ger/overlay.err`; the terminal chat above works without the panel |
| No answer after a minute | it should not happen (a reply is due within 60 s, #338); `runs/play-pol-vs-ger/ger/chat.out` shows what the chat process did, and `ger/timeline.jsonl` has a `chat_reply` row per answer with `waited_s` |
| The game crashes at the first week | the restore runs once the game is gone; note the time and keep `game.log` |

To stop an LLM's responder on purpose (a probe that needs its mailbox, say) without play-ai
starting it again, create `responder.stop` in its folder (`runs/play-pol-vs-ger/ger/responder.stop`)
before you stop the process. play-ai deletes the file the next time it starts the responders.

Backups of the settings: `python C:/Users/joaqu/OneDrive/Desktop/hoi4-agent-harness/scripts/live_setup.py backups`
lists them; `... restore --apply --backup NAME` puts one back.

## Where things are

Under `%USERPROFILE%\.hoi4-harness\play\runs\play-<you>-vs-<llm>\`: `session.json` (countries, backup name),
`chat.jsonl` (this matchup's chat), `<llm>/baked_plan.json` (the plan and what was refused),
`<llm>/chat.out` (the LLM process's log), `overlay.err`, `debrief.md` (the post-game debrief).
The LLM's view of the world is under `%USERPROFILE%\.hoi4-harness\play\runs\world\`.

## Test mode (rehearsals, not for the game itself)

To run this exact flow without touching the real `Documents/Paradox Interactive/Hearts of Iron IV`
(#339). Without these options `play-ai` behaves exactly as above.

| Option | What it does |
|---|---|
| `--user-dir PATH` | PATH is the user folder for everything: the mod install, the playset and its backup, the logs and saves the LLM reads, the responders and the chat panel (`HOI4_USER_DIR`), the harness's own files (`PATH/harness-home`, unless `HOI4_HARNESS_HOME` is set) and the session folder (`PATH/harness-runs`, unless `--runs` is given). The restore command it prints names PATH. |
| `--hook-docs` | with `--user-dir` only: starts `hoi4.exe` under the Frida Documents hook (`docs_hook.py`, as `scripts/live_check.py` and the overnight rig do), so the game's Documents is a folder whose `Paradox Interactive/Hearts of Iron IV` is PATH: PATH's grandparent when PATH already ends in those two folders, else `<PATH>-docs` beside it with a junction to PATH. A folder overlapping the real Documents is refused; no rewrite reported within 30 s and the game is stopped and the session ends. At the end (or Ctrl+C) the game is stopped before the hook helper. Needs `pip install frida`. |
| `--no-launch` | every step but starting the game: a dry run of the playset, the plans and the chat processes |

`--user-dir` alone is refused: it needs `--hook-docs` (the game started under the hook) or
`--no-launch` (no game at all), because a game started without the hook would use the real
Documents folder while the harness read PATH. A PATH that is, is inside, or contains the real
Documents folder or the real user folder is refused too.

A test folder needs only the files `prepare` edits, copied (never moved) from the real one. In cmd:

```
set REAL=%USERPROFILE%\OneDrive\Documents\Paradox Interactive\Hearts of Iron IV
set TEST=C:\dev\hoi4-test\docs\Paradox Interactive\Hearts of Iron IV
mkdir "%TEST%"
copy "%REAL%\dlc_load.json" "%TEST%\"
copy "%REAL%\settings.txt" "%TEST%\"
copy "%REAL%\pdx_settings.txt" "%TEST%\"
hoi4-harness play-ai --me POL --ai GER --start 1939 --model haiku --user-dir "%TEST%" --no-launch
```

Replace `--no-launch` with `--hook-docs` for the full flow with the game window.

A rehearsal never clicks ([no-input.md](no-input.md)). To load a save without walking the menus,
add `--continue-save <SAVE>` (the game starts with `-continuelastsave`), and resume the paused
game with `hoi4-harness clock resume --run <session folder>` when the session was started with
`--clock harness --command-dll`. Otherwise the person loads the save. The click helpers earlier
rehearsals used are retired.

## What was checked (12-18, without the game)

- `play-ai`, `baked`, `chat` and `chat-overlay` start and show their help.
- The session against a temp user folder, end to end except the game window: settings backed up,
  playset vanilla plus llm_bridge, a haiku 1939 plan for GER (18 rules with none refused; on a second run 13, with two orders naming a technology and a state that do not exist left out, none for production), the
  chat process ready in 24 to 30 s, a chat reply in 20 s, settings restored byte for byte.
- `scripts/live_setup.py prepare --apply` and `restore --apply` on a temp user folder.
- The unit tests for each step (`tests/test_play_session.py`, `test_live_setup.py`,
  `test_baked_plan.py`, `test_baked_chat.py`, `test_chat_overlay.py`, and #327 to #335).

Not checked: the panel over a real game window, and a real game reading the compiled plan (both
ran on 12-17 in the overnight rig, not through `play-ai`).
