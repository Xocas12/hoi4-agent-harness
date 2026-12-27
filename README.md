# hoi4-agent-harness

An LLM plays a country in Hearts of Iron IV 1.20 while you play another, in a normal
single-player game. Nothing of it shows in the game except a chat panel, where you can talk to
it and it may write first. Nothing is typed into the console. It has only the choices a human
player has, at the same costs.

**It never clicks or types.** The game may be the one you are playing, so no agent and no code
here sends mouse or keyboard input to the game or to any window ([docs/no-input.md](docs/no-input.md)).
Game actions go through the game's own commands or the mod; anything else is yours to do.

The model writes a plan before the game starts. The plan is compiled into the `llm_bridge` mod
and carried out by the game's own AI, steered by weights the model sets. Orders it revises
mid-game are written into mod variables in the game's memory. Battle plans and single-division
moves stay with the game's AI.

## Requirements

- Windows, with Hearts of Iron IV 1.20 from Steam, set to borderless or windowed mode.
  Linux and macOS are experimental: written and tested without a running game. See
  [docs/platforms.md](docs/platforms.md) for what works, what it needs, and the probes to run.
- [Claude Code](https://claude.com/claude-code), signed in. The models run on your Claude
  subscription, so there is no API key to set.

## Install

From download to playing, on Windows:

1. Install Hearts of Iron IV from Steam and start it once. In Settings, Video, pick borderless or
   windowed.
2. Install [Claude Code](https://claude.com/claude-code) and sign in once.
3. Download this repository (Code, Download ZIP) or the release zip, and unzip it.
4. Double-click **Install.cmd**. It makes a Python environment of its own under
   `%LOCALAPPDATA%\HOI4 vs AI` (and offers to install Python if there is none), copies the
   harness into it, checks the PC and puts **Play HOI4 vs AI** on the desktop. Fix what it marks
   PROBLEM. The downloaded folder can be deleted afterwards.
5. Double-click **Play HOI4 vs AI**, choose your country and the AI's, and press **Play**.
6. In the game, start a new single player game (or Continue) as your country. Quit when done.

`hoi4-harness check` repeats the checks. To remove it, delete that folder and the shortcut; your
sessions are kept in `%USERPROFILE%\.hoi4-harness`. To update, download again and run
Install.cmd again.

To work on the code, or on Linux and macOS (Python 3.10 or newer):

```
git clone https://github.com/Xocas12/hoi4-agent-harness
cd hoi4-agent-harness
pip install -e .
```

## Play one game

Close the game and the Paradox launcher, then run:

```
hoi4-harness play-ai --me GER --ai SOV --start 1936
```

It backs up your game settings, adds the mod to your playset after your own mods, lets SOV
write its plan (a few minutes) and starts the game with the chat panel. Pick the 1936
bookmark and Germany, and leave Ironman off. When you quit the game, your settings are
restored. To continue, run the same command again and click Continue in
the game (or add `--continue-save` and the game loads your last save by itself); add `--new` for
a fresh game. play-ai tells you what to click and clicks nothing itself.

How much of the country the LLM runs, from steering its general path down to unit micro, is
`--control` ([docs/control-levels.md](docs/control-levels.md)). The default is
`commander,micro=ai`: the LLM runs every domain and the game's AI moves single divisions;
`--control commander` hands it those too. On Windows the command DLL is built and loaded by
default (a ready-made one ships for game 1.20.2.1; another build of the game needs clang from
llvm-mingw, and without it the game starts on the mod route with one line saying so;
`--no-command-dll` turns it off).

`hoi4-harness play --turns 20` runs the agent loop against a mock game with a scripted
model. It needs no game and no account.

## Status

The memory channel has carried orders into a real game (rehearsal 5, #349). Most order kinds
added since, and the steered weights, pass their tests but have not yet been checked in one.
See [docs/roadmap.md](docs/roadmap.md), and [docs/v1-readiness.md](docs/v1-readiness.md) for
what is left before v1, issue by issue.

## Docs

- [docs/play-ai.md](docs/play-ai.md): options for `play-ai`
- [docs/control-levels.md](docs/control-levels.md): how much the LLM takes over from the game's AI, per domain (`--control advisor`, `general`, `standard`, `commander`)
- [docs/no-input.md](docs/no-input.md): the no-input rule, and how a rehearsal starts
- [docs/play-vs-llm.md](docs/play-vs-llm.md): runbook for one evening, and what to do when it breaks
- [docs/setup.md](docs/setup.md): other model providers (API keys, local models) through the setup window
- [docs/architecture.md](docs/architecture.md): how the code is laid out
- [docs/action-schema.md](docs/action-schema.md): the `play` agent loop's catalog (58 actions)
- [docs/live-channel.md](docs/live-channel.md), [docs/baked-plan.md](docs/baked-plan.md),
  [docs/steer-patch.md](docs/steer-patch.md): the memory channel, the plan and the steering

## License

MIT
