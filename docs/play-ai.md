# Play Hearts of Iron IV against an AI player

You play one country in a normal single-player game. An AI (Claude) plays one or more other
countries the way a person would: it plans its focuses, research, factories, army, laws and
diplomacy, and you can chat with it in a panel on the game screen. It may write to you first.
Nothing is ever typed into your game.

## What you need

- Hearts of Iron IV on Steam (version 1.20).
- **Claude Code**, signed in once with your Claude account: https://claude.com/claude-code.
  The AI runs on your Claude subscription; there is no API key to set up.
- This project, installed once: double-click `Install.cmd` (see the README), which also makes the
  desktop shortcut. From a clone for development: `pip install -e .`.
- The game in **borderless** or **windowed** mode (Settings > Video), so the chat panel can sit
  on top of it.

## Start a game

Double-click **Play HOI4 vs AI** on your desktop (`Install.cmd` makes it; so does
`hoi4-harness play-ai --shortcut`). A window opens: choose your country and the AI's, press
**Play**. **More options** holds the start date, the mods, the models, how much it talks, pausing,
an instruction per country and what the AI handles. It runs the same `play-ai` as the command
line, and remembers your choices. It goes on if you close it.

Or type `hoi4-harness play-ai` in a terminal. It asks two questions:

1. Which country will you play? (e.g. `GER` or `Germany`)
2. Which countries should the AI play? (e.g. `SOV`, or `SOV, ENG`)

A tag the playset does not define (a typo, or a mod's country under `--vanilla`) is refused
before anything is changed, with the closest tags it knows (#887). A mod's own countries are
accepted when the mod is in your playset.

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
- It writes a plan before the game starts, and changes it while you play: what it decides
  mid-game reaches the running game through the live channel within about a game hour
  ([live-channel.md](live-channel.md); on by default). With `--no-live-channel` a revised plan
  applies the next time you start the game.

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
hoi4-harness play-ai --continue-save                # the game loads its Continue save by itself
hoi4-harness play-ai --control general              # how much the AI takes over from the game's AI
hoi4-harness play-ai --control commander            # all of it, unit micro too (default: commander,micro=ai)
hoi4-harness play-ai --no-command-dll               # the mod route only (default: the DLL is built and loaded)
hoi4-harness play-ai --talk quiet                   # how much the AIs say on their own (quiet, normal, chatty)
hoi4-harness play-ai --spectate                     # also see what the AIs say to each other
hoi4-harness play-ai --vanilla                      # vanilla plus the AI mod, not your playset
```

`hoi4-harness play-ai --help` lists every option. `--control` is in
[control-levels.md](control-levels.md); the clock options are below.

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

- The command DLL is on by default (#1046): on Windows, when play-ai launches the game, it loads
  `llmb_cmd.dll` from a folder under the sessions folder. A ready-made one ships with the package
  (#1053) and is used when your hoi4.exe is byte for byte the one it was built for, so no compiler
  is needed. For any other build of the game one is compiled (about 10 s, while the countries plan)
  and reused until the game or the DLL's source changes. The compiler
  is clang from llvm-mingw: `LLMB_CC` names it, else clang on PATH, else a common unpacked install
  (`llvm-mingw*` under the system drive, its `tools`, `dev` or `dev/tools` folders, your home
  folder, `%LOCALAPPDATA%/Programs`, scoop, or MSYS2's clang64 and ucrt64). With no compiler, or
  a build that fails, the game still starts on the mod route and one line says what is lost (the
  clock hold, unit orders, the command routes) and how to fix it.
- `--command-dll PATH` loads a built one instead; `HOI4_COMMAND_DLL` (a path, or `build`) does the
  same. `--no-command-dll` or `HOI4_COMMAND_DLL=off` turns it off. On Linux and macOS, and with
  `--no-launch`, nothing is built unless asked, as before. No route marked unproven is turned on
  by this: those still need `unproven=` in `--control`.
- `--command-route production` also has the LLM's production answers edit the country's
  production lines through that DLL, beside the mod's minimum ([llm-decisions.md](llm-decisions.md)).
  It does not depend on who owns the clock. It asks the game for an autosave when a production
  answer is carried out: in a game you play, that is a short hitch and a new `autosave.hoi4`.
- `--command-route events,diplomacy` wires the event and diplomacy commands (#502). The
  event layout is not yet confirmed in a game, so `events` posts nothing and `events-unproven`
  posts it as read from the executable, for the rehearsal
  ([llm-decisions.md](llm-decisions.md)). An event answer asks the game for an autosave, as a
  production answer does, once if the country is run by the game's AI.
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
- `--pause` (older name `--clock-hold`, or `pause=` in `--control`) says who may pause the game
  ([control-levels.md](control-levels.md#pausing-one-setting-854), #854). `auto`, the default,
  holds nothing and gives the countries no clock tool when a person plays in the game (a `--me`
  tag, even with `--clock harness`), and is `urgent` in an unattended run. `all` (or `pause`)
  pauses the game while a country decides and runs it at speed 1 while its orders are delivered;
  `slow` keeps it at speed 1 throughout; `off` holds nothing and leaves the countries only the
  speed; `own` is `urgent` for alerts about the country itself only.
- `--pace auto|off`: in a game nobody plays, `auto` (the default) lowers the game speed while an LLM
  country is behind and raises it when all keep up. With a person playing it does nothing
  ([control-levels.md](control-levels.md)).
- `--pause urgent` (the unattended default) is for a game that runs at speed 5
  ([speed5.md](speed5.md), #647). Only
  a planning turn that an urgent alert woke (war declared on or by the country, a capitulation on
  its side, a landing, a core state lost, enemy divisions in an empty sector) pauses the game,
  for at most `--hold-cap` seconds (20): after that the turn goes on with the game running.
  All holds together take at most `--hold-share` of the wall time (0.05) plus one minute. Desk
  questions and every other planning turn are answered with the game running, and leave a
  `clock_hold` row with `step: skip` and the reason (`not urgent`, `budget`). A country's own
  `game_clock` pause is its choice and is not capped. An urgent alert a rule of the plan already
  answers holds nothing; any other gets a short turn of its own on a fast model (role `urgent`).
  With no `--plan-gather` the gather is 30 s. It became the default when a live run from 1939 to
  1943 passed the grader's `#644a` and `#644b` (62 minutes, 4.0% held, longest hold 17.4 s).
- `--fresh-save off|on_demand|weekly` (#1082). `off`, the default in every game, with a person
  playing or not, never asks the game for a save so that the LLM can read a fresher one.
  `on_demand` asks for one when an LLM country is about to plan on a save more than a game week
  old. `weekly` also asks once a game week. There is at most one such save per game week for
  the whole session, whichever country asks, and none while a save a week old or newer is on
  disk. Each save freezes the game for a moment while it is written, and every LLM country
  then reads it in full, the largest slowdown of the V1-B game. Until #1199 an unattended run
  was always `on_demand`, but no fresh save was ever asked for in a real game (the responder's
  call failed every time); it stays off by default until the rig has measured the freeze and
  the cost (P6). Each save asked for is logged (`fresh save: GER asked for a save on ...`).

  **What you will see in your save folder.** Every save the harness asks for (this one, the
  micro and command routes, `clock save`) is written by the game as `autosave.hoi4`. When you
  play, the harness copies it to `llmb_fresh.hoi4` and puts your own autosave back, byte for
  byte with its own time (#1090). If the game wrote a newer autosave of its own meanwhile,
  that one stays. So your load list shows one extra entry, `llmb_fresh`: the harness's latest
  save, reused each time. You can load it, but you do not need it. Your manual saves are never
  touched.

The game goes back to the speed it had when the last country is done. A game that is already
paused when a hold begins (the pause at load, a menu) is left paused, so an unattended game still
has to be started once: `python scripts/cmdpost.py ... clock resume`, or a country's `game_clock`.
Each country's `timeline.jsonl` has a `clock_hold` row for every begin, apply and end.

**Where a hold lands.** The pause is posted from the place the harness first sees the reason for a
decision (the log line that wakes a plan job, the question that reaches the decision desk), before
anything is written or queued, in one message to the DLL. The decision that follows takes that
hold over; one that nothing takes over within a minute is let go. What that gives, measured in the
rig on 25 December (speed 5, 1940):

| | rehearsal 9 | now |
|---|---|---|
| reason seen to pause acknowledged | not recorded | 63 ms median, 125 ms at the 90th percentile |
| reason seen to the game saying it stands | 714 ms median, 2.6 s at the 90th percentile | 172 ms median |
| game hours from a state changing hands to the hold | 10 median, 40 at the 90th percentile (82 holds) | 1 to 2 (4 holds) |

So the clause is in wall time: the pause is acknowledged within 150 ms of the reason being seen
(90th percentile), and the game stands about 110 ms after that (the game runs a command a few
frames after it takes it; nothing outside the game shortens that). In game hours that is within
1 at speeds 1 to 3 (a game hour is 309 ms or more), 1 to 2 at speed 4 (186 ms) and 2 to 6 at speed
5, which is unpaced (9 to 22 game hours a second, 45 to 110 ms an hour). A session that needs the
hour at any price runs at speed 3.

Two things are outside that clause, and the rows show both:

- A reason seen while the orders of the decision before are going out (`step: carry`). The game
  is then running at speed 1 so the mod can take those orders, one an hour. It stays at speed 1
  until they are in and is paused again without going back to its own speed in between; in
  rehearsal 9 it ran at full speed there, 413 ms at the median.
- The hours a live look costs under the hold (a peek: #545).

A pause whose acknowledgement does not come in time (frames stalled for longer than the 5 s the
clock waits) is not known to have stopped a running game: the game may have been paused by its own
load. Until the late acknowledgement is in, the hold folder's record says only that a post is
pending; nobody resumes on it and no new hold begins over it. The process that posted settles it
on its next hold or sweep: the post paused the game (the record becomes an ordinary one, with the
speed to put back) or it did not (the record goes, and the game's own pause is left alone).

Every hold row names its hold (`hold: ger-plan`, `ger-desk`), and a hold that could not be taken
is a row too (`step: refused`, with the reason and the milliseconds it took to fail). The `wake`
row's `hour` is read before the pause is posted, so it is the trigger's hour and not the hold's.
`plan_start` and `decided` carry `hour`, the newest hour stamp in `game.log` once the log stands
still, so the two can be compared: in rehearsal 9 their `date` came from the last tick and
differed in 122 of 233 cycles while the game had not moved. A `begin` row carries `early`,
`pre_ms`, `post_ms` and `held_ms` (to just before the post, to its acknowledgement, to the game
saying it stands). `python scripts/clock_hold_check.py <run>/<tag>/timeline.jsonl <logs>/game.log
--max-lag 3 --max-post-ms 150 --min-live 0.7` prints all of it for a session and exits 1 when a
limit is not met.

**Looking while the clock is held (#545).** While the game is paused the live channel answers
"game paused": the mod reads its mailbox on the game's hourly tick. In rehearsal 9 the clock was
held 70% of the run (86% of its second half), 31 of the 51 looks made under a hold came back with
nothing, and the country answered "I don't know". Now a look that a person's question or the
model itself asks for lets the held game run just long enough to be answered (a *peek*):

- the game runs at speed 3 until the look is in and is paused again, at most 3 s a peek and 8 s
  of peeks in any 5 minutes for each country. The looks made before a chat turn share one peek,
  and when that peek runs out the rest of them are answered from the save. A look the model
  makes itself during the turn (`look view=now`), and the check of a drafted line against the
  game, open their own, inside the same 8 s;
- a peek never runs a clock that is not the harness's pause: a person's clock, the game's own
  pause, a game that runs, a pause made while the peek is open that is not a new decision's.
  If the command that pauses the game again is not acknowledged, it is tried again every 2 s;
- measured in the rig (25 December): a chat turn's looks took 0.72 s at the median and let the
  game run 3 game hours (12 at most); 12 of 16 looks under a hold were live, and the other 4 came
  after the 8 s were spent. At speed 1 the same looks took 29 s, because the mod takes one mailbox
  op a game hour; that is why a peek does not run at the slowest speed;
- a look that cannot be live is never silent. The turn's prompt carries the newest save's answer
  as `NOT LIVE, from the save of <date>` or, with no save either, `could not be looked at (<why>)`,
  and the country says which it is: "As of the save of 1 January, yes: Warsaw is under our
  control. I couldn't check it live just now because the game is paused";
- the watch list and other background looks never peek: they wait for the clock to run.

A peek is a `clock_hold` row with `step: peek`, and `peek_end` with its seconds. Its game hours
are why `decided` can carry a later `hour` than `plan_start`: the check script counts them as the
looks' own. A person's clock is never touched, nor is the game's own pause (at load, in a menu).
`--clock-hold slow` needs none of this, at the price of about half a game hour per second of
thinking. Serving a look on a paused game with no game time at all needs the DLL to run the
mod's effect itself; that is #563.

## What the AI does not control

Battle plans and moving single divisions stay with the game's own AI: without typing into the
game, no other way exists to give those orders. How the plan works is described in
[baked-plan.md](baked-plan.md).
