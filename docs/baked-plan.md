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

## Talking to it

With `--chat`, the command stays and answers the chat (docs/chat.md): `hoi4-harness chat-gui`, or
`hoi4-harness chat --to SOV "..."`. The model sees its plan, its latest state line and the
conversation, answers in character, and may rewrite its plan. **A rewritten plan takes effect the
next time the game is launched** (the game reads mod files only at launch).

## Notes

- `--plan-file` compiles a plan you wrote; `--new` asks again even when `runs/baked-<tag>/` has one;
  `--remove` takes the plan out of the mod.
- `scripts/live_setup.py prepare --apply` reinstalls the mod: run `baked` after it.
- The game's AI still plays everything the plan does not steer (production, research order,
  divisions, battle plans).
