# Chat with the LLM countries (#133)

In a single-player game where countries are played by LLMs (`native --rival`, `rival`), you can talk to them, they answer, and they can talk to each other. Nothing goes through the game: the chat is a file beside it, so your keyboard and the game window are never touched.

```
hoi4-harness chat --to POL "Poland, join me against the Soviets and I will guarantee you"
hoi4-harness chat "Anyone who attacks Romania answers to me"      # global: every country reads it
hoi4-harness chat --follow                                        # watch replies as they come
```

- **The file:** `~/.hoi4-harness/chat.jsonl` (or `HOI4_CHAT`, or `--chat PATH`), one JSON line per message: `id`, `ts`, `date` (game date when a country wrote it), `from` (`person` or a tag), `to` (`global`, `person`, a tag, or `faction:<id>`), `text`; plus `members` on a faction line and `cut: true` on a message cut to the limit.
- **Ids are unique across processes.** Every post reads the last id and appends under a lock file (`chat.jsonl.lock`, `os.open(O_EXCL)`); a lock older than 10 s is a crashed writer's and is broken. Two processes posting 200 lines each get ids 1-400 with no gap or clash.
- **Length.** A message holds up to 2,000 characters. A longer one is cut, ends with "…", carries `cut: true`, and the cut is logged (live 12-16: 47 of 80 LLM lines were cut at 800 mid-word, unmarked).
- **A country reads** the global channel, its own direct lines and its factions' lines, never another pair's. New lines show in its brief under "Messages", marked NEW, with a few earlier lines for context.
- **A message addressed to a country wakes it** at the harness's next poll. Global messages wait for its next turn.
- **A country writes** with `send_message(to, text)`: to `person`, `global`, or another country's tag. Two LLM countries in one game (multi rival) can talk the same way.
- **Talk binds nobody.** The strategist is told to judge others, and expect to be judged, by what is done. A promise in chat is not an action; the game's state is what counts.

## The chat window

`hoi4-harness chat-gui` (or the "Open chat window" button in `hoi4-harness setup`) is the same chat in a window, for someone who would rather not type commands. The list on the left has **Everyone (global)** at the top, then one entry per AI country, then your own country (marked "you", not messageable). A country shows its run status (playing, waiting for the game, stopped) and a count of messages you have not read. Pick one, read the conversation, type, press Enter. New lines from the countries appear while the window is open (it re-reads the file every second). It reads and writes only through `chat.ChatLog`, so it and `hoi4-harness chat` see the same thing.

Which countries are AIs comes from `~/.hoi4-harness/players.json`, which every `native` or `rival` run writes when it starts (tag, provider, model, status, pid, started) and marks when it ends; a run that died without marking is shown as stopped. `HOI4_HARNESS_HOME` moves the whole `~/.hoi4-harness` folder (chat, players, setup), which is how the tests keep off the real one. The window needs a desktop; without one it says so, and `hoi4-harness chat` still works.

Multiplayer is different: see [multiplayer.md](multiplayer.md) (talking to the other player).

## Country names (`playset_names.py`, #1048)

The panel, the chat window, play-ai's country question, the setup window and the LLM prompts name countries as the session's playset does, never from the base game alone. Live 12-27 in KaiserreduX the panel called Russia "Reichskommissariat Nordamerika": the base game's name for RUS, a tag the mod gives to Russia.

- The playset is the play-ai session's (`session.json` "mods"), else the launcher's enabled mods, else the base game. Mods load in order and `replace_path` holds (`Playset.layered`).
- A tag a mod points at another country file than the base game does (`world_public.redefined_tags`) keeps none of the base game's names. It shows the mod's own name, or the tag.
- Each country is named in its start ideology's form when the playset has one (`RUS_totalist` "Russian Republic", `FRA_syndicalist` "Commune of France"). Once a responder reads a save, the name the game shows now (cosmetic tag, ruling ideology) is written to `country_names.json` beside the chat file, and the panel prefers it.
- A total conversion's names take tens of seconds to read the first time (KaiserreduX about 30 s), so they are cached in the harness home (`country_names_cache.json`, by the mod folders and their dates). The panel reads them off its UI thread and shows tags until they arrive. The setup window reads the cache only.
- The prompts say "You are Russian Republic (RUS) in Hearts of Iron IV 1.20 with the mod KaiserreduX", and name the person's country and the other LLM countries the same way.

## Channels and fog (multi-LLM)

| `to` | Meaning | LLMs that read it | The person reads it |
|---|---|---|---|
| `global` | all-chat | all | yes |
| `person` | to the human | the sender | yes |
| `<TAG>` | a private line between two countries | the two | no; yes in spectate mode ("Overheard") |
| `faction:<id>` | faction chat | the members **when it was sent** | if the person's country was a member |

Faction membership comes from `~/.hoi4-harness/factions.json` (`chat.Factions`), written by the responders from the latest world picture; a faction line stores its members, so a country that leaves does not read later lines and one that joins does not read earlier ones. `ChatLog.visible_to(party, spectate=False, person_tags=())` applies the table.

Spectate mode is a debug view (`HOI4_CHAT_SPECTATE=1`, or `run(spectate=True)`): the overlay gains an "Overheard" channel, italic and dimmed, read-only. It breaks the fake human's fog, so it is off by default and on only in the unattended test game.

## Keeping LLMs from looping (`chat_policy.py`)

`Policy(run_dir).check(sender, to, text, game_date) -> (ok, reason)`, shared by baked, rival and the windows. Every count is derived from the chat file and `chat_acts.jsonl` beside it, so it survives restarts and two responders agree without talking.

- **The window:** both counters count a sliding window. A line counts while it is under 15 minutes of wall time old or under 1 game day old, whichever is longer; dated and undated lines share it. (A game day runs about 20 s of real time and one reply takes 100 s or more, so counters that reset on each new game day never stopped a loop.) The credits use 2 minutes of wall time instead of 15 (CREDIT_WINDOW_SECONDS): at speed 5 fifteen minutes are months of game time, and in rehearsal 3 two own lines kept GER silent through the war on its neighbour and that neighbour's capitulation. A speak turn on a key event about the person's country (a war declared by or on it, or its capitulation; not the front alerts of that war) has one reserved credit that skips the check, spent on its line to the person when it has one.
- **Pair cap:** at most 3 LLM-to-LLM lines between two countries (either direction) in the window and since either of them last acted (`Policy.record_act(tag, what, date)`: an order delivered, a plan revised).
- **Credits:** at most 2 lines per country in the window. A reply to the person is exempt: a line to the person while the person has a line to that country (direct, or to a faction it is in) still unanswered. An unprompted line to the person spends a credit, and it does not count as the reply (#363): the chat log marks a responder's lines `reply_to` (the id of the person's line a chat or quick turn answers) or `own` (a speak turn's or a plan job's line, or a line to someone who did not write), and an `own` line never clears what the country owes the person. On 12-18 a plan job's line went out right after the person's question, was taken for the answer, and the real answer was refused with the daily limit. A line with neither mark (an older chat file) is read as before.
- **Atomic:** `send_many` runs the check inside `ChatLog.post`, under the chat lock, on the history at the moment of the append (`post(..., check=)`; a refusal raises `PolicyRefusal`), so two responders answering each other at once cannot both pass.
- **Repeats:** a line with a normalised similarity above 0.9 to the sender's previous line to the same recipient is refused.
- **No tone filter (#467):** how the country talks is its own call. The refrain check (#350), the "reads like a bot" check (#338), the phrasing rewrites (#410) and the "names your next operation" check (#388) are gone. What the responder still checks is truth: a claim about other countries that nothing shown backs, a yes to a question whose premise nothing backs, and a war under way spoken of as still to come (`chat_facts.py`).
- **Dates (#350):** a line is stamped with game.log's newest date at the moment it is sent (`chat.log_date`), not the date of the responder's last tick: a chat turn takes 30-60 s. `game_date.json` names the game.log, so a line the person posts meanwhile gets the same. The chat prompt gives today's game date and the date of each line it answers.
- **Wakes:** global lines wake nobody; direct and faction lines do, except an LLM's bare acknowledgement under 40 characters ("Agreed.", "Noted, thanks"). The person's lines always wake. The person's global lines wake each of the session's LLM countries (`Policy(llm_tags=...)`, which `baked --chat` builds from `--llm-tags`), and each one's answer, to the person or to everyone, is marked `reply_to` that line and counts as a reply. `ChatChannel.wakes()` applies it.
- **Refusals** go to `<run_dir>/chat_refused.jsonl` (`ts`, `date`, `from`, `to`, `text`, `reason`). `ChatChannel.send_many(sender, messages, policy, date)` returns a `Refused` in place of each refused message, so the responder can tell the model in the same loop.

A headless three-party test (`tests/test_chat_session.py`) runs two fake responders that always answer: with the policy the pair stops at 3 lines; without it they talk until the round limit.

## Speaking first (`initiative.py`, #323)

An LLM country does not only answer. Each responder offers its model a turn to speak first:

- **When:** on a key event (a war declared on or by it or someone it watches, a capitulation, a faction or subject change, a peace conference, a big battle: breakthrough, collapse, pocket, enemy offensive, a losing front), and on a regular diplomacy check every 30 game days (the first 3 game days after the responder sees its first date). A key event that comes while the budget is shut waits for the next turn, but not for ever (#362): key events and news lines carry their game date and are dropped once they are 14 (key events) or 45 (news) game days older than the log's date; a mass declaration (one actor, 3 or more countries, one date) is one line; the speak prompt puts the date in front of each reason and news line. On 12-18 Italy's April declarations reached an October speak turn undated and the model called them current.
- **State:** `initiative.json` carries the campaign it was written for (from the play session's `session.json`); another campaign's file is ignored, and a date earlier than the last check starts the schedule and budget over instead of speaking at once.
- **Where:** a third session per country (the chat model, `GER speak` in the logs), in the background with a 120 s deadline, so a reply to the person never waits behind it. It has no order tools; it can ask for a planning turn. The 12-17 run had none of this: its speak turns ran on the 25 s reply deadline, 14 of them timed out (11 POL, 3 GER), the 8 that finished sent nothing, and nobody said a word in four game years.
- **Who else speaks first:** a plan job's `messages`, and a reply turn's line to anyone other than who wrote. A plan job writes to the person only when the person asked for that job and has written nothing since its prompt was built (#363): its prompt is minutes old by the time it sends. All of them go through the same `send_many` path as a reply, so a line to another LLM country lands in its inbox and wakes it.
- **Budgets:** at most 6 turns to speak first per real hour, 90 s apart; at most 5 lines a country starts per game month, 2 from one turn, 60 s of real time between two turns' lines. A reply to whoever wrote is never counted. A turn is not offered while the policy's credits are spent. Lines held back go to the model's next prompt as "not sent". The counts live in `<run_dir>/initiative.json`. The policy above still applies to every line.

## How fast the reply comes (#816)

Measured on the 12-27 live checks (three LLM countries, 52 person turns), the wait from the person's line to its first reply was 26.9 s median, 86 s p90; the model (haiku) took 2.5 s of it. The rest: the looks before the turn (6.5 s median, the 10 s cap at p90), the turn without the model (prompt, line checks, post: 4.9 / 29 s), a turn answering another LLM country the line waited behind (p90 27 s), and stalls of the whole responder before the turn started (3.5 / 16 s; the world tree build holds the CPU, #807, #637).

- **Stages:** each `chat_reply` row in `timeline.jsonl` carries `stages`: `pickup_s` (the oldest waking line to the looks' start), `looks_s`, `prompt_s`, `model_s`, `quick_s`, `checks_s` (the rest of the turn: line checks, send-backs, the post) and `first_line_s`. The grader's `#816` clause (`rehearsal_grade.py`) reports the first reply's median, p90 and max from `chat.jsonl` against the targets (median 15 s, max 60 s) and the stages' median/p90.
- **Memo:** a live answer (a turn's look, or the model's own `look view=now` without facets) is given again by a later look while game.log still shows the game hour it was asked at, for up to 5 minutes (`prelook.LookMemo`): the game has not moved, so it is the game now, and the prompt says how many seconds ago it was asked. A paused game, whose channel answers nothing, is the common case.
- **Save screens together:** when the channel is not ready, every look of a turn falls back to the newest save; those screens now start rendering together (`LiveSight.prefetch`), so four looks wait about one 3 s bound, not four.
- **Line checks capped:** the looks a drafted line needs after the model answered (`TurnLooks.check`) share 4 s per turn (`CHECK_LOOKS_CAP_S`); before, one could wait out a save read.
- **What a look shows from the save (#861):** a country the save's country screen does not know (it knows neighbours, enemies and the person's country) is shown with the save's public facts and that save's date; a state whose save screen was not read in time is said to be that, not absent from the save. The model's own `look view=now` calls are written to `timeline.jsonl` as `tool_look` rows (states, country, live, as-of). Grader #545 reads the looks from the timeline against the clock holds: during a hold a look must come back live or from the save; outside one (the person's pause, which the harness never undoes) the newest save with its date is the answer. Grader #565 counts the turns' look rows and the look tool calls.
- **The person first:** a turn answering only other LLM countries gives way before its model call to a line from the person that came in during its looks (`chat_yield` in the timeline); the next poll answers both. Such a turn also skips its send-back round while the person waits.

## The overlay (`hoi4-harness chat-overlay`)

A HOI4-styled panel (olive, brass, parchment, Georgia) owned by the game window, placed at its lower left until you move it, hidden whenever the game is not in front, and never typing into the game. It reads `chat_gui.ChatModel`, the same model as the chat window:

- **Channel column:** Everyone; each country with its map colour and its game name, both from the session's playset (`playset_names`, #1048), an `AI · <model>` badge and status from players.json, and an unread count; the person's faction; Overheard (spectate only). Click to read; what you type goes to the selected channel. Overheard is read-only, the person's own country is not messageable.
- **Unread** counts persist in `~/.hoi4-harness/overlay_seen.json`.
- **Typing:** "Soviet Union is typing..." comes from `~/.hoi4-harness/typing.json`, which each responder writes while its call runs (`chat.Typing.set(tag, to)` / `.clear(tag)`, atomic). A row older than 10 minutes is a crashed responder's and is ignored. The gap between `since` and the reply's `ts` is the latency the person feels.
- **Long messages** fold after 6 wrapped lines under a "more" link; an opened one shows "less", which folds it again. Opening one keeps the view where it is (#1015).
- **Scrolling (#1015):** the mouse wheel anywhere on the open panel scrolls the conversation. A new line moves the view to the bottom only when the reader was already there (or just sent a line); someone reading older lines stays put.
- **Moving and sizing (#1011):** drag the title bar to move the panel, drag the grip at its lower right to resize it (never under 420x200 at 100 % scaling), or click the size button (the square left of the fold button) to cycle small 480x240, medium 600x300 and large 780x440. The spot and size are remembered per monitor in `overlay_place.json` beside `overlay_seen.json`: the top-left corner as a fraction of the game window, the size in 96-DPI pixels. When the game window moves or resizes, the panel keeps its spot relative to it and stays inside the game window and on its monitor. The window's geometry is set only when that spot changes (#1012), not on every 250 ms tick.
- **The keyboard (#1010, #1013, #1014):** typing starts only from your click on the bottom line or Ctrl+Enter in the game, never from the panel getting the focus. Enter sends and gives the keyboard back to the game; Esc gives it back without sending and keeps what you typed; clicking another window keeps it too. A click anywhere else on the panel (a channel, the alerts strip, "more", the fold or size button, the end of a drag) gives the keyboard straight back to the game. The hand-off is one `SetForegroundWindow`, made only while the panel's own process holds the foreground (Windows' rule for any program); the panel never joins its input queue to the game's (`AttachThreadInput`, used until #1010, shares the cursor between the two and was the likely cause of the second mouse cursor). Ctrl+Enter is read every 30 ms while the game is in front, both keys held down, and is registered as the panel's hotkey while the game is in front (`HOI4_OVERLAY_HOTKEY=0` turns that off): pressing a registered hotkey is the person's own key to the panel's process, which is what lets Windows hand it the keyboard. If Windows refuses anyway, the panel opens and says to click the line. A line the chat refuses (Overheard is read-only) stays in the box, and the reason stays on the typing line for 6 seconds (#1016).
- **The pointer (#1010, after the 12-27 live check):** HOI4 1.20 draws no cursor of its own: hoi4.exe imports `SetCursor`, `LoadCursorFromFileA` and `CreateIconIndirect`, never `ShowCursor`, and its pointers are the `.cur`/`.ani` files in `gfx/cursors`, so Windows draws them. Over the panel Windows draws the panel's pointer instead. That used to be a four-way arrow on the title bar, a hand on channels and buttons, an I-beam in the box, the grip's arrow and the plain arrow elsewhere: a change of picture at every edge. The panel now uses the game's own `normal.cur` over every widget: the last enabled mod's when one replaces it (The New Order, Red Flood, The Fire Rises do), else the install's (`cursor_file`), else the arrow. It is an ordinary window, no longer a layered one at 0.93 opacity: `HOI4_OVERLAY_ALPHA=0.9` brings the translucency back. Labels are configured only when what they show changes, and the folded tab is measured only when its text changes, so a quiet tick redraws nothing under the pointer.
- **DPI (#1017):** on Windows the overlay declares per-monitor DPI awareness before Tk starts, so its text is drawn at the display's scale instead of stretched, and sizes, margins and presets are scaled by the game window's DPI.
- **Testing it without the game:** `hoi4-harness chat-overlay --stand-in` opens a stand-in game window (`overlay_standin.py`, its own process, titled "Hearts of Iron IV (stand-in)") with a sample chat in a folder of its own (`%TEMP%/hoi4-overlay-stand-in`), so the real chat files are untouched. Its clock advances one game day a second, so the panel opens a few seconds in, as it would when a game starts. Move or resize the stand-in to see the panel follow; close it to end. `tests/test_1011_overlay_real_window.py` runs the real panel and a stand-in on a desktop of their own (CreateDesktop), which nobody sees, and checks the geometry Windows gives the windows.
- **Alerts strip:** the newest alert, coloured by severity, with an unread count; a click opens the list.
- play-ai opens it on the AI country's channel when there is exactly one (`--to GER`), on Everyone (`--to global`) otherwise, and passes the session's countries (`--me POL --ai GER`): the panel then lists exactly those, not the registry's rows or the human country in the last game.log. On Everyone, a country's answer to a line the person wrote to everyone shows too, marked "(to you)".
- **Folded until the game starts (#366):** until the game date in `game_date.json` first advances in the session, the panel is folded to its tab, and the tab sits at the bottom centre, clear of the Load screen's save list, the bottom buttons, START, the lobby's rules controls and the top bar (`MENU_KEEP_CLEAR`, measured at 1920x1080 and scaled to the window). The tab counts unread lines in every channel and unread alerts. A click on it or Ctrl+Enter opens the panel; the first date advance opens it once by itself, unless the person folded or opened it by hand first. A date that goes back, or jumps ahead by more than about four months (a later bookmark or save built in the lobby), is only a new starting point.
- **It ends with its session (#374):** the overlay follows one game, the first HOI4 window it attaches to, and never moves to another one that shows up later. play-ai starts it with `--parent-pid` (its own pid: the overlay exits once play-ai is gone) and `--pid-file` (the session's pids.json: it follows only a live game listed there, a relaunch included), and exits when its game exits and no relaunch is listed within 20 seconds (a listed relaunch is waited for until its window shows). play-ai also puts the overlay and the responders, not the game, in a Windows job object with KILL_ON_JOB_CLOSE, so they end even when play-ai's console is closed or it crashes. Started by hand, `hoi4-harness chat-overlay` needs none of this; it may move to a game started again, but exits once no game window has been there for 10 minutes after its game closed (`--linger MIN`).

## The alerts feed (`chat.AlertFeed`)

`~/.hoi4-harness/alerts.jsonl`, one JSON line per alert: `id`, `ts`, `date`, `tag` (the country it is about), `kind`, `severity` (`info`, `warn`, `urgent`), `text` (at most 300 characters), `audience`, `key`, `extra`. The responders feed it (Track 3); the overlay shows it.

| kind | example | audience |
|---|---|---|
| `war` | "Germany declared war on you" | person |
| `front` | "Minsk fell to Germany" (a `ctl` line touching the person's or a neighbour's state) | person |
| `say` | "SOV's note was shown in the game" (a say rule fired) | person |
| `stale` | "The world tree is 3 days behind the game" | person |
| `order` | "SOV: build_factory accepted, takes effect within 1 game hour" / refused | spectate |
| `plan` | "SOV revised its plan: 3 rules" | spectate |
| `channel` | "live channel disabled after a failed ack" | spectate |

`audience: person` is for what the person's own game would show them anyway; `spectate` is for another country's plans, orders and channel state, and is hidden unless spectating, so the feed never breaks the fog. `key` deduplicates: an alert with the key of one pushed in the last 10 minutes is dropped (`push` returns None).

## Messages inside the game: say rules (`say_rules.py`)

HOI4 1.20 loads no new text while it runs, so the only in-game text an LLM can show is text written before launch. A plan rule may carry `say: {to, title, text}`; `say_rules.compile_say(tag, rule_id, to, title, text, when)` returns `SayFiles(event_txt, loc_yml, on_action_snippet, log_line)`:

- a country event `llmb_say_<tag>.<n>` (`is_triggered_only`, the `GFX_report_event_generic_read_write` picture, one "Noted." option), whose number is stable per rule id;
- its title and text in `localisation/english/llm_bridge_say_<TAG>_l_english.yml`, UTF-8 with a BOM and `l_english:`, one file per country;
- an effect snippet for the plan's check: fires once per game (a global done-flag), only if the recipient exists, and logs `LLMB|v5|say|tag=<TAG>|id=<rule>|to=<TO>` (`say_rules.fired(line)` parses it).

The model's text is cleaned for the loc format (no `"`, `$`, `[`, `]`, `§`, `£`, backslash; line breaks become the game's `\n`; at most 1,200 characters). `to` must be a tag: the caller resolves `person` to the person's country. `say_rules.install(mod_dir, tag, says)` / `uninstall(mod_dir, tag=None)` write and remove the files. Every keyword is checked against the 1.20 documentation in `tests/test_say_rule.py`.

## Probe P7: interface and loc hot reload

`scripts/probe_gui_reload.py` tests whether `-debug_mode` reloads an interface file (route B: a scripted GUI with a literal text box) or a loc file (route C) while the game runs. It writes the files (`prepare`), rewrites them N times while tailing game.log and error.log (`poke`), and removes them (`clean`). It never launches the game or types, refuses a mod folder inside the real user folder, and always refuses one inside the game install. A log line credits a route only when it names that route's file; generic reload lines go under `unattributed`. It runs only in the overnight Phase P, against the rig's `-userdir`. If neither route reloads, the overlay stays the in-game chat surface and say rules the only in-game text.
