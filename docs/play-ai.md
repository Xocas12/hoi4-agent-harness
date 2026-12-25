# Play Hearts of Iron IV against an AI player

You play one country in a normal single-player game. An AI (Claude) plays one or more other
countries the way a person would: it plans its focuses, research, factories, army, laws and
diplomacy, and you can chat with it in a panel on the game screen. It may write to you first.
Nothing is ever typed into your game.

## What you need

- Hearts of Iron IV on Steam (version 1.20).
- **Claude Code**, signed in once with your Claude account: https://claude.com/claude-code.
  The AI runs on your Claude subscription; there is no API key to set up.
- This project, installed once (`pip install -e .` in its folder), so `hoi4-harness` works.
- The game in **borderless** or **windowed** mode (Settings > Video), so the chat panel can sit
  on top of it.

## Start a game

Double-click **Play HOI4 vs AI** on your desktop. To create that shortcut, run this once:

```
hoi4-harness play-ai --shortcut
```

Or type `hoi4-harness play-ai` in a terminal. It asks two questions:

1. Which country will you play? (e.g. `GER` or `Germany`)
2. Which countries should the AI play? (e.g. `SOV`, or `SOV, ENG`)

Then it:

- backs up your game settings and adds the AI mod to your playset, after your own mods (your
  settings come back afterwards; `--vanilla` plays vanilla plus the AI mod instead);
- lets each AI country write its plan (a few minutes the first time);
- opens the chat panel and starts Hearts of Iron IV.

In the game, choose **Single Player > 1936 (or 1939 with `--start 1939`) > your country**, or **Continue** for a saved game.

## While you play

- **Chat:** the panel at the lower left of the game. Press **Ctrl+Enter** (or click its bottom
  line), type, press **Enter**. **Esc** goes back to the map. Click the panel's title to switch
  between AI countries; the **–** button folds it away.
- The AI answers as a player. Its words bind nobody: what it does is its own call.
- It decides its moves before the game starts. If a conversation changes its mind, it rewrites
  its plan, and the new plan applies the next time you start the game.

## When you are done

Save and quit the game. The window that started it stops the AI, puts your settings and mods
back, and closes. To continue later, start again with the same countries and click
**Continue**: the AIs keep their plans and the chat. `--new` is for a new game, not a Continue: the
AIs plan from the bookmark, and the last game's chat, plans and history are moved to a folder
named `play-<you>-vs-<ais>.old-<time>` beside the session (nothing is deleted).

## Options

```
hoi4-harness play-ai --me GER --ai SOV,ENG          # skip the questions
hoi4-harness play-ai --model opus                   # haiku (fast), sonnet (default), opus (strongest)
hoi4-harness play-ai --tell "SOV:play defensively"  # instructions for one AI, before the game
hoi4-harness play-ai --brief SOV:sov.md             # a brief about one AI's country and the mods
hoi4-harness play-ai --brief setup.md               # the same brief for every AI country
hoi4-harness play-ai --new                          # a new game: fresh plans, last game set aside
hoi4-harness play-ai --start 1939                   # the bookmark you will pick; the AIs plan for it
```

The step-by-step for one evening, with what to do when something breaks:
[play-vs-llm.md](play-vs-llm.md).

Each AI is told only that it is its country in HOI4 1.20, in full control, and does as it
pleases (#467). Without `--tell`, it sets its own goals before the game: it reads its focus tree
(every branch with its prerequisites, exclusive choices, what it commits the country to and where
it ends) and a situation section, picks its path and goals, and the path goes into its plan as
the `own_path` rule. It can change both whenever it likes during the game.

The situation section is your `--brief` when you give one (plain text or markdown, kept as
`brief.md` in the country's run folder and in its context for the whole game). Without one it is
read from the playset's files, mods included: the bookmark's text for the country, the parties
and ideologies, the leader, the national spirits, the focuses the bookmark features and the events
that can fire for it on their own, each labelled with where it came from. The world (wars,
factions, neighbours) comes from the start save. The briefing agent ([briefing.md](briefing.md))
is a separate, campaign-mode tool that writes an orientation with a model; `--brief` is a file you
write.

## Nothing is clicked for you

play-ai never sends a key or a click to the game or to any window, and neither does anything it
starts ([no-input.md](no-input.md)). It tells you what to pick in the menus. Two options take the
menus away without input:

- `--continue-save [SAVE]` starts the game with `-continuelastsave`, so it loads a save by
  itself. `SAVE` is a save in your `save games`, named as the game lists it: play-ai points the
  game's Continue at it first and keeps the file that was there in the session folder. With no
  name, the game loads what its own Continue button names. A save that is not there is refused
  before the AI plans. The game opens paused; unpause it yourself.
- `hoi4-harness clock state|pause|resume|speed N|save --run <session folder>` works the clock and
  the autosave of a session whose clock is the harness's (below), through the command DLL. It
  refuses a clock you own.

## The game clock

When you play, the clock is yours: you set the speed and you pause, and the harness never does
either. Nothing needs to be set for that; it is what `--me` means.

A session with nobody at the clock is different. In rehearsal 8 the game ran on while a country
thought, and a plan arrived 30 to 247 game days after what it was about. There the harness can hold
the clock (#481):

```
hoi4-harness play-ai --no-person --ai GER,SOV --command-dll     # only LLM countries
hoi4-harness play-ai --me HAI --ai GER --clock harness --command-dll   # a rehearsal: HAI is nobody
```

- `--command-dll [PATH]` loads `llmb_cmd.dll` into the game this session starts (a built one, or
  with no value one built for your game under the sessions folder; that needs clang). The
  environment variable `HOI4_COMMAND_DLL` (a path, or `build`) does the same. With neither,
  nothing here happens.
- `--command-route production` also has the LLM's production answers edit the country's
  production lines through that DLL, beside the mod's minimum ([llm-decisions.md](llm-decisions.md)).
  It does not depend on who owns the clock. It asks the game for an autosave when a production
  answer is carried out: in a game you play, that is a short hitch and a new `autosave.hoi4`.
- `--command-route fronts` (or `production,fronts`) has a `front_intent` move or pull back post
  unit orders through that DLL as well: the divisions are named from the newest save, at most 10
  an in-game hour, and the mod steering (`thin`, `reinforce`, `withdraw`) is posted first, every
  time ([front-intent.md](front-intent.md)). It needs the live channel. Where the DLL is not in
  the game, or no save is fresh enough to name divisions, the intent goes by the mod steering
  alone and the log says why. `fronts-unpaired` is a measuring arm, not a way to play.
- `--clock harness` says nobody is at the clock although `--me` names a country. It is the
  default with `--no-person`. If you watch a `--no-person` game and want the speed buttons to
  yourself, say `--clock player` (or set `HOI4_CLOCK_OWNER=player`): then nothing is held and the
  countries get no clock tool.
- `--clock-hold pause` (the default) pauses the game while a country decides and runs it at
  speed 1 while its orders are delivered; `slow` keeps it at speed 1 throughout; `off` holds
  nothing, and only leaves the countries their `game_clock` tool.

The game goes back to the speed it had when the last country is done. A game that is already
paused when a hold begins (the pause at load, a menu) is left paused, so an unattended game still
has to be started once: `python scripts/cmdpost.py ... clock resume`, or a country's `game_clock`.
Each country's `timeline.jsonl` has a `clock_hold` row for every begin, apply and end.

While the game is paused the live channel answers "game paused": the mod reads its mailbox on the
game's hourly tick. So during a paused hold a `look view=now` falls back to the newest save, and
orders go out when the hold lets the clock run again. `--clock-hold slow` keeps live looks
working, at the price of about half a game hour per second of thinking.

## What the AI does not control

Battle plans and moving single divisions stay with the game's own AI: without typing into the
game, no other way exists to give those orders. How the plan works is described in
[baked-plan.md](baked-plan.md).
