# hoi4-agent-harness

An LLM plays a country in Hearts of Iron IV 1.20 while you play another, in a normal
single-player game. It is held to what a human player could see and do, at the same costs.
Nothing appears on screen except a chat panel, and nothing is typed into the console.

The model writes a plan before the game starts. The plan is compiled into the `llm_bridge` mod,
and the game's own AI carries it out, steered by weights the model sets. Revised orders
reach the running game through a mailbox of mod variables that the harness writes in the
game's memory. You can chat with the model from a panel on the game window, and it may write
to you first. Battle plans and single-division moves stay with the game's AI.

## Requirements

- Windows, with Hearts of Iron IV 1.20 from Steam, set to borderless or windowed mode.
- Python 3.10 or newer.
- [Claude Code](https://claude.com/claude-code), signed in. The models run on your Claude
  subscription, so there is no API key to set.

## Install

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
write its plan (a few minutes), opens the chat panel and starts the game. Pick the 1936
bookmark and Germany, and leave Ironman off. When you quit the game, your settings are
restored. Run the same command again to continue the session, or add `--new` for a fresh game.

`hoi4-harness play --turns 20` runs the agent loop against a mock game with a scripted
model. It needs no game and no account.

## Status

Much of the live path, including the memory mailbox and the steered weights, is built and
passes its tests but is still waiting to be checked in a real game.
[docs/roadmap.md](docs/roadmap.md) says what has run live and what has not.

## Docs

- [docs/play-ai.md](docs/play-ai.md): options for `play-ai`
- [docs/play-vs-llm.md](docs/play-vs-llm.md): runbook for one evening, and what to do when it breaks
- [docs/setup.md](docs/setup.md): the setup window, API keys and local models
- [docs/architecture.md](docs/architecture.md): how the code is laid out
- [docs/action-schema.md](docs/action-schema.md): what the model can do (58 actions)
- [docs/live-channel.md](docs/live-channel.md), [docs/baked-plan.md](docs/baked-plan.md),
  [docs/steer-patch.md](docs/steer-patch.md): the mailbox, the plan and the steering

## License

MIT
