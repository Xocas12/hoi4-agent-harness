# The baked plan: an LLM country with no console

`hoi4-harness baked --tag SOV --player GER --game-dir <game> --chat` makes an LLM the strategist of
a country while you play another one, and nothing of it shows in the game: no console, no keys,
no window focus.

HOI4 1.20 takes new orders into a running game only through the console (the inbox file is never
reloaded, docs/inbox.md). So the model plans **before the game starts**:

1. It writes rules for its country: an opening, then the turns it expects (`when`), each with
   orders (`do`). Conditions are a small vocabulary (`baked.CONDITIONS`: dates, wars, capitulations,
   factions, surrender progress, states, focuses, political power, war support, stability), each
   checked against the playset.
2. The harness compiles each order with the console channel's own planner (AI directives and
   postures, steering, laws, advisors, decisions, construction), converts the lines as the inbox
   does, and writes two files into the installed mod: `common/scripted_effects/llm_bridge_plan.txt`
   and `common/on_actions/llm_bridge_plan.txt`.
3. When the game launches, the country is marked at startup (it reports to game.log) and its rules
   are checked once a week in its scope. A rule fires once, the first week its condition holds, and
   logs `LLMB|v5|plan|tag=..|rule=<id>`. An order's political-power price is part of its rule's
   condition; a law or decision also carries the game's own conditions as its guard.

What could not be compiled is named and sent back to the model once; what still fails is left out.
An order that lacks only a save (`edit_template`, `design_equipment` with a parent) is not a
failure: it is kept in `<run>/plan_waiting.json`, and once the first save has been read it goes to
the running game under its rule's condition (`edit_template` as `set_template`). An order nothing can
carry there leaves the plan, and the LLM is told (#1223, `plan_waiting.py`).

## What it controls

The model is a player: it decides by its own judgement unless the person gives it instructions
before the game (`--instructions "..."` or `--instructions @file`, kept in the run folder; there is
no persona otherwise). It gets a reference sheet from the playset (its focuses with prerequisites,
laws, advisors, decisions, buildable equipment, battalions and support companies, its states,
technologies) so it names real ids, and steers as much as the game allows without input:

- **Focus path** (`set_focus_path`): the mod overrides the country's focus tree file with a copy
  whose `ai_will_do` answers to flags (focus_steer.py): a focus on the path gets `add = 1000+`, any
  other is weighed down while a path is set. A later order replaces the path. The order takes
  `focuses` (ids in order) and/or a `goal` (its prerequisites first, `focus_steer.path_to`), and
  `avoid` (live only). With the live channel on it goes live instead (docs/steer-patch.md, "The
  focus path live"); one copy of the tree file carries both the flags and steer_patch's gates.
- **Event answers** (`answer_events`, event_steer.py): the option the model picks in each event
  window, decided ahead (the mod is read at launch). The mod overrides every event file of the
  playset with a copy where each option of an answered event gets two `ai_chance` modifiers keyed
  on `llmb_ev_<event>` / `llmb_ev_<event>_o<n>`: `add = 100000` for the chosen option, `factor = 0`
  for the rest. Without the flags every weight is the game's own. An option whose own `trigger`
  fails cannot be chosen; the game then takes the first it can. The modifiers name the country
  (`tag = X`), so an answer a revision drops stops at once though its flags stay in the save. One
  patched copy serves every AI country: `install` merges each country's answers through
  `llmb_event_answers.json` in the mod root, under a lock file that holds across the helper
  processes, and writes each file whole (temp file + rename) and only when its bytes change. A
  book that cannot be read stops the install (never written over). The bridge mod's own
  `llm_bridge_*` events are never patched, and the sources are walked without the bridge mod, so
  our own copies are never read as originals.
- **Single effects at the game's price** (baked_effects.py): embargo, recall volunteers, release a
  subject, faction kick/dismantle/goal, licences, doctrines (XP charged from the game files), each
  behind the game's own condition.
- Research, production, army, navy, air, spending and intelligence steering; production lines;
  division templates; construction and province buildings; laws, advisors, decisions; occupation
  laws; AI directives, postures, front and region orders.
- **Production** (#342): `production_target {equipment, factories}` keeps at least that many
  factories on the equipment's family through the AI's own `equipment_production_min_factories_archetype`
  strategy (docs/features/production.md), so the AI that runs production keeps them there. It
  takes land families (tank destroyer, SPG and SPAA chassis such as `medium_tank_destroyer_chassis`
  included) and ship hulls (`ship_hull_light`, or any ship of it) with that strategy, and ship and
  plane roles (`screen_ship`, `submarine`, `convoy`, `fighter`, `cas`, `cv_fighter`, ...; a plane
  or airframe names its role) with `equipment_production_min_factories` by type, as the game's own
  AI files do for convoys and planes (#412).
  `set_production` cannot be in a plan (it edits a line on the production screen; a plan has none),
  and is refused with that advice. `add_production_line` opens one line now, which the AI may
  remove: in the runs measured with `scripts/contested_report.py` it did, within days.
- **Repeating rules** (`"every_weeks": N`): the rule's flags expire, so it runs again every N weeks
  while its condition holds.

Each order has its own done-flag, set where the order is known to have run (inside the game's
guard for a law, a decision, an advisor), so an order the game refused that week is retried weekly.
Flags are named after the rule id plus a short digest of the order (and, for the rule's own flag,
of all its orders), so recompiling the same plan keeps a saved game's progress, while a revised
plan that keeps a rule id but changes an order runs the changed order. Naming them by position
once let a revised `opening` rule inherit the old one's "done" and never run. Timed flags carry
`value = 1`: without it the game stores value 0, which `has_country_flag` reads as unset.

What stays with the game's AI: battle plans and division moves (the console-free channel has no
faithful effect for them), and the exact research queue (steered by weights, not set).

## The chat on the game

`hoi4-harness chat-overlay` (it opens on Everyone; `--to SOV` opens on one country, `--spectate`
also shows the LLM countries' private lines) draws the chat over the game window: HOI4-styled, owned by the
game window (above it only, no taskbar or Alt+Tab entry), shown while the game is in front;
Ctrl+Enter to write, Enter to send, Esc back to the game. Borderless or windowed mode only.

## Talking to it

With `--chat`, the command stays and answers the chat (docs/chat.md): `hoi4-harness chat-gui`, or
`hoi4-harness chat --to SOV "..."`. The process is the responder (`src/hoi4_harness/responder.py`):

- **Chat:** a persistent haiku session (`--chat-model`) whose working folder is the country's world
  tree (`world_file.TREE_ROOT`, `HOI4_TREE_ROOT`). It has the chat tools over MCP and answers with
  the chat schema. Only lines addressed to the country or to its faction wake it. The prompt names
  the sender: the person, or which LLM country.
- **A bounded reply (#338):** a line from the person gets one back within 60 s (`REPLY_BOUND_S`).
  The chat roles run without extended thinking, the chat and quick processes are kept started
  while a person plays (with only LLM countries they start on the first line), and when a
  chat turn runs out of time, fails or sends the person nothing, a quick session (no tools, no
  MCP) answers from the prompt. Nothing goes out while the model drafts: the typing indicator
  shows it. A line goes out in the model's own words (#467: no tone or persona filter); it is
  tidied to a chat line's length (`chat_voice.py`), and the fact guards (`chat_facts.py`) still
  send back a claim nothing shown backs. Measured
  with `scripts/chat_smoke.py` on haiku, no game: 9 of 9 answered, median 4.6 s, max 14.1 s.
- **The chat thread (#361):** in a game the chat turn runs on its own thread (`chat-<TAG>`, polling
  every 0.3 s), not inside `tick()`. At speed 5 a tick took 40 to 200 s (a tree pass after each
  autosave, a plan commit waiting on the plan lock, session rebuilds), and on 12-18 the replies
  waited 44 to 182 s for turns of 5 to 26 s. The bound counts from the person's line: one that
  already waited more than about 30 s goes straight to the quick session. What a chat turn
  staged is applied after the reply on a commit thread, and the tick never waits for a plan lock
  a plan job holds. The chat and quick sessions are rebuilt for a new game month at most every
  10 minutes (`REBUILD_MIN_S`), never while a person's line waits or within 30 s of one.
- **Plan jobs:** when the chat asks for one (`wants_plan_change`) or when something happens, a
  sonnet session (`--plan-model`) runs in the background with the plan tools. What it delivered,
  what waits for the next launch and what was refused goes to the harness log (and the next chat
  prompt), never to the chat.
- **Wakes:** the world tree's alerts, the navy, air, spy and DLC line detectors, and evt/ctl lines
  that touch the country or the other players. Each is debounced for 10 minutes.
- **Delivery:** a rule with no condition goes through the live memory channel when
  `--live-channel` is set and the channel is ready. Every other rule, and every order the channel
  could not carry, waits for the next launch. Each case is logged in
  `runs/<tag>/deliver.jsonl`.

The rules themselves run every game hour (`llm_bridge_hourly_plan`, written from the plans
installed). A rule delivered live is kept in the plan but not compiled again, so a relaunch does
not run it twice. `--no-person --llm-tags SOV,GER` runs a country in a game with no person.

## Notes

- `--plan-file` compiles a plan you wrote; `--new` starts a new game: the run dir's last game
  (plan, timeline, chat refusals, live rules and the rest, all but `instructions.txt`) moves to
  `<run dir>.old-<time>` and a plan is written from the bookmark;
  `--remove` takes the plan out of the mod.
- `scripts/live_setup.py prepare --apply` reinstalls the mod: run `baked` after it.
- The game's AI still plays everything the plan does not steer (production, research order,
  divisions, battle plans).

## What the AI player sees

- **The world, from the newest save** (`world_public.py`, `WorldWatch`). Each time the game writes
  a save (monthly autosave by default), a thread reads it: first the AI country's government
  (ruling party, leader, national spirits, focus, completed focuses, civil war), then its own
  picture (`world.py`: army, fronts, economy, what its intel shows of others), then every public
  fact about the whole world (wars, civil wars, guarantees, pacts, subjects, embargoes, access,
  volunteer forces, factions, the tension log), with the person's country first. What changed
  between two saves is news, which can prompt the model to write first. A save the game did not
  finish (a crash or a full disk mid-save leaves the first part of the file) is not read: it has
  no checksum line and stops inside a block (`savegame.cut_short`). The last whole save stands,
  and the text, every look (`save_note`) and the world tree's index say which file was cut (#891).
  The game writes each autosave over the last one, so for some seconds every month the file is
  a newer save than the one the watch holds. A view that keeps a save's facts keeps them under
  the save its text came from (`hooks.save_stamp`), never under the file's stat, and the world
  tree's pages keep the text of the save their picture came from: a look or a tree pass in
  that window answers from the watch's save, and from the new one once the watch has read it
  (#905). The readers hold two saves' facts meanwhile and drop the older when the watch
  publishes the newer (`hooks.make_room`, `hooks.settle`).
- **Views it opens before answering** (`ask_looking`): the `inspect_world` screens plus
  `public id=TAG`, `focus` (one focus's reward, days, exclusives; or every focus it can start
  now) and `event` (one event's text, when it fires and each option's script; or the events
  written for a country). Up to 4 rounds of 6 for a plan; one round for a chat reply or for
  speaking first, because each round is a model call (live 12-16 four rounds kept the other
  player waiting seven minutes).
- **National spirits, advisors and laws** (spirits.py): from the save, every country's ideas (in its
  `politics` block), the days left on timed ones and the dynamic modifiers' current values, named
  and described from `common/ideas` and `common/dynamic_modifiers` (a dynamic modifier's lines line
  up with the save's values). The government header lists the country's own with what each does
  now; the `spirits` view opens any country's.
- **Every event window the moment it is answered**: each option of every country and news event
  logs `LLMB|v5|event|id=|opt=|tag=` when a country with `llmb_event_watch` (set weekly by the
  plan) takes it; the chat turns it into "event 'Title' (id): you took option N 'Name'". Hidden
  events are not reported (they show no window).
- **Volunteers within the week** (`volunteer_watch`): the plan file runs
  `llm_bridge_plan_watch_<TAG>` weekly, one `every_country` per watched sender (the person, the AI
  country, the majors) with a constant tag and a `country_exists` guard, and logs
  `LLMB|v5|vol|from=|to=|n=1+/5+/10+`. The mod's first volunteer lines (removed 11-22) compared
  every pair of countries through nested ROOT/PREV scopes and the game crashed right after them;
  this one has none. If a launch crashes at the first weekly tick, suspect it first.
