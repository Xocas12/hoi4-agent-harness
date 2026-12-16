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

## What it controls

The model is a player: it decides by its own judgement unless the person gives it instructions
before the game (`--instructions "..."` or `--instructions @file`, kept in the run folder; there is
no persona otherwise). It gets a reference sheet from the playset (its focuses with prerequisites,
laws, advisors, decisions, buildable equipment, battalions and support companies, its states,
technologies) so it names real ids, and steers as much as the game allows without input:

- **Focus path** (`set_focus_path`): the mod overrides the country's focus tree file with a copy
  whose `ai_will_do` answers to flags (focus_steer.py): a focus on the path gets `add = 1000+`, any
  other is weighed down while a path is set. A later order replaces the path.
- Research, production, army, navy, air, spending and intelligence steering; production lines;
  division templates; construction and province buildings; laws, advisors, decisions; occupation
  laws; AI directives, postures, front and region orders.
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

`hoi4-harness chat-overlay --to SOV` draws the chat over the game window: HOI4-styled, owned by the
game window (above it only, no taskbar or Alt+Tab entry), shown while the game is in front;
Ctrl+Enter to write, Enter to send, Esc back to the game. Borderless or windowed mode only.

## Talking to it

With `--chat`, the command stays and answers the chat (docs/chat.md): `hoi4-harness chat-gui`, or
`hoi4-harness chat --to SOV "..."`. The model sees its plan, its latest state line and the
conversation, answers as a player, and decides for itself what to say, promise and keep, and whether
to rewrite its plan. **A rewritten plan takes effect the
next time the game is launched** (the game reads mod files only at launch).

## Notes

- `--plan-file` compiles a plan you wrote; `--new` asks again even when `runs/baked-<tag>/` has one;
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
  between two saves is news, which can prompt the model to write first.
- **Views it opens before answering** (`ask_looking`): the `inspect_world` screens plus
  `public id=TAG`, up to 4 rounds of 6.
- **Volunteers within the week** (`volunteer_watch`): the plan file runs
  `llm_bridge_plan_watch_<TAG>` weekly, one `every_country` per watched sender (the person, the AI
  country, the majors) with a constant tag and a `country_exists` guard, and logs
  `LLMB|v5|vol|from=|to=|n=1+/5+/10+`. The mod's first volunteer lines (removed 11-22) compared
  every pair of countries through nested ROOT/PREV scopes and the game crashed right after them;
  this one has none. If a launch crashes at the first weekly tick, suspect it first.
