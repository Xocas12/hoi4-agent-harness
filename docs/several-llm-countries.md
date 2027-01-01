# Several LLM countries in one game (#576)

`play-ai --me HAI --ai GER,SOV,ENG` plays three LLM countries in one single-player game with the
person at the fourth seat, the way the game runs its own AI countries. There is no multiplayer
and no online service: one game, one save, one llm_bridge mod. Each LLM country gets its own
responder process (`baked --chat`), with its own plan, chat, goals, decision desk, live channel
ops and session folder (`<matchup>/<tag>/`), and each is told every LLM tag (`--llm-tags`).

## What the countries share, and how it stays sound

| shared | rule | where |
|---|---|---|
| the country list | no duplicate, not the person's country, a well-formed tag, at most 6 | `multi_llm.check_countries`, `Session.check` |
| the command DLL and its pipe | loaded once per game (`cmd-connect.lock`); every post is tagged with its country in `cmd-posts.jsonl` and passes a per-country limit (4 a second) and a session-wide one (10 a second) counted across the processes in one `cmd-rate-<TAG>-*.bin` for each, mapped into memory, with no lock between them, so a slow process delays nobody else (#1521). A post over the limit waits its turn, orders and the upkeep (filter renewals, holds) in turns; after 60 s it is held back (`NotReady`) and the order's reply says so. The clock's pause and speed, the reads, the save request and what gives a hold back to the game's AI never wait in that queue (`cmdchannel.unqueued`), and a closing responder refuses what still waits. The file of a process that has ended is deleted by the next one that looks. With one LLM country there is no gate: its posts go as before | `multi_llm.CommandGate`, `cmdchannel.CommandChannel.post`, `cmdchannel.Link(gate=)` |
| the model | the background turns of every country (plan jobs, goal reviews, speak turns, the decision desk, the start-of-game planning) take one of the session's model slots, lock files in `<session>/model-slots/`; a chat reply to the person never waits. Default: one slot per country, at least 2, at most a quarter of the CPUs; `HOI4_MODEL_SLOTS` overrides it, and play-ai passes one number to every responder. A plan job takes its slot before it holds the game clock, so a queued country never pauses the game while it waits. With one LLM country there are no slots | `multi_llm.ModelSlots`, `Responder._slot`, `play_session.Session.plans` |
| the mod | each country's live op files stay within the 12 MB budget (test_349); the responder logs every country's size after its install and names any over it. Installs into the mod take turns under `.llmb_install.lock`, which is taken over only when its holder's process is gone | `multi_llm.op_budget`, `baked.install_lock` |
| the static AI strategies | every entry of the shared `common/ai_strategy/llm_bridge_*.txt` files carries one `allowed` line naming the session's LLM countries (#699). play-ai's prepare writes it for all of them. Each country's install writes the per-target file (`llm_bridge_targets.txt`) again from its generator and then allows exactly the countries its helper was told (`--llm-tags`); a helper told of no other country adds itself to the ones the files name and takes nobody out (#1282: the file used to end up allowed for the last country to install alone). The list is shared, the orders are not: an entry is on only where the country itself carries the entry's own flag, and an order's effect sets that flag on the country that gave it | `ai_allowed.restrict`, `baked.install_live_for(llm=...)`, tests/test_1282_targets_allowed.py |
| the clock | one owner: every responder gets the same `--clock` (the person when seated), and the holds of all responders are counted in one folder, so the game runs again only when the last decision ends | `clock.owner_for`, `clock.ClockHold` |
| what a country knows | each responder is its own process with its own tag: its world tree, its live looks (`world_sight.LiveSight` fogs every foreign country through its intel, the other LLM countries included) and its chat (its own lines, those to it, to everyone and to its faction) are its country's alone | `world_sight`, `fog`, `chat.ChatLog.visible_to` |

Diplomacy between LLM countries goes through the normal routes: the live op tables of each
country put the person's country and the other LLM countries first among the targets
(`install_live_for(first=...)`), and a line from one LLM country to another wakes the other's chat
turn as a person's line does.

### The install lock (a bug this found)

The installs used `chat.FileLock`, which breaks a lock older than 10 seconds. One country's live
install takes about 100 seconds, so the second country's responder broke the first one's lock and
both wrote the tag dispatch and the sizes file at once (the sizes file is read, changed and
written back, so one country's size could be lost, and the dispatch is rewritten from the op
files present at that moment). The installs now take an owned lock that is taken over only when
the holding process is gone, and play-ai waits 150 s longer for the responders per country after
the first (`play_session.ready_cap`).

## Overhead per added country (offline, 2026-12-25)

`python scripts/multi_overhead.py --tags GER,SOV,ENG,FRA` on this PC (16 logical CPUs, HOI4 1.20
files, no game running, no model called):

| countries | added | install s | mod grew MB | mod MB | its op files MB | over budget |
|---|---|---|---|---|---|---|
| 1 | GER | 104.4 | 37.55 | 37.55 | 4.56 | none |
| 2 | SOV | 110.8 | 12.54 | 50.09 | 7.89 | none |
| 3 | ENG | 113.3 | 8.60 | 58.69 | 4.75 | none |
| 4 | FRA | 118.2 | 8.50 | 67.18 | 5.10 | none |

- The first country pays for the shared files (about 25 MB); each country after it adds 8.5 to
  12.5 MB to the mod and 105 to 118 s of install, done in turn at the session's start. Three
  countries are ready about 5.5 minutes after play-ai starts the responders, four about 7.5.
- A responder process before any model session: 35 MB resident (the harness imported).
- Each country runs up to five `claude` processes (chat, plan, speak, quick, decide) and two MCP
  helpers (chat and plan); the background ones share the model slots, so three countries start at
  most 3 background turns at once on this PC (defaults 2, 3, 4 slots for 2 to 4 countries).
- The command gate costs 46 ms per post (the file lock and the journal line, uncontended); a model
  slot costs 4 ms per background turn, against turns of 20 to 300 s.

Not measured offline: the game's own cost of more AI-steered countries, and the `claude`
processes' memory (they need the CLI signed in). Those are live checks: rehearsal 10's section
"Several LLM countries in one game".
