# Who decides: the LLM or the game's AI (#477)

Five choices of an LLM country each have a setting: `llm` (the default) or `game_ai`.

Since #641 these settings are part of the control profile ([control-levels.md](control-levels.md)):
`--decide` still works and is folded into `--control` (llm = `decide`, game_ai = `steer`).

| kind | what is chosen |
|---|---|
| `focus` | the national focus started next |
| `events` | the option taken in each event window |
| `diplomacy` | accept or refuse a request another country sends |
| `production` | how many factories each equipment family or role gets |
| `prototypes` | the option taken when a prototype reward is a choice |

```
hoi4-harness play-ai --decide events=game_ai,production=game_ai
hoi4-harness play-ai --decide all=game_ai,focus=llm
HOI4_DECISIONS=all=game_ai hoi4-harness play-ai ...
```

`--decide` (or `HOI4_DECISIONS` when it is not given) goes into `session.json` and to every
responder (`baked --decide`), which writes it to `<run>/decisions.json`. With `game_ai` nothing
below runs for that kind: no question, no post, and the game picks as it did before (the plan's
steering still applies). The LLM's choices need the live channel; without it the responder says so
and the game's AI makes them.

## How it works

`decisions.Desk` (one per LLM country, its own thread) reads game.log, finds each decision point,
asks the LLM one concrete question, and delivers the answer live through `baked.Delivery`. The
question goes to its own session: the plan's system prompt, no tools, one turn, the plan model,
150 s at most, 60 questions an hour at most. Each question starts with the game date and the
country's world summary. Every step is a line in `<run>/decisions.jsonl` (`answered`, `delivered`,
and for each focus started or event taken whether it was the LLM's choice: `followed`).

## Focus: exact

**The pick gate.** Every focus copy (steer_patch, the same copies as the weights) gets two
modifiers after the five-modifier gate, on two country variables:

```
modifier = { factor = 0 check_variable = { llmb_xh_focus = 1 } NOT = { check_variable = { llmb_x_focus = <row> } } }
modifier = { add = 10 check_variable = { llmb_x_focus = <row> } }
```

With the hold (`llmb_xh_focus = 1`) every focus but the picked row weighs 0, whatever the plan's
flags, a path's wants or the game's own modifiers say. The picked one weighs w + 10, more than 0
whatever its own weight. There is no factor: one on top of a path's `only` (x 10000) would pass
the engine's number range. The game still checks its prerequisites, `available` and cost when it starts, as for a click. With
the hold on and no pick, no focus can start: the slot waits for the LLM as it would for a person
deciding. With both variables unset (focus=game_ai) the modifiers are off and the weight is the
game's own.

**Historical AI focuses.** With the Historical AI Focuses rule on (save `historical=1`), or a
country's AI behaviour rule set, the game's AI runs an AI strategy plan
(`common/ai_strategy_plans`) whose `ai_national_focuses` list it takes in order. Rehearsal 8 saw
GER follow `German_historical` focus by focus past an `only` want. A person with the rule on still
picks any focus, so the LLM must too. steer_patch copies every plan file that has a focus list
(1.20: 126 files, 360 plans, 0.85 MB) with, per plan:

- `NOT = { check_variable = { llmb_xh_focus = 1 } }` added to its `enable`;
- its `abort` made `OR = { check_variable = { llmb_xh_focus = 1 } AND = { <the old abort> } }`
  (an `abort` added if it has none).

While the LLM holds its pick, the country runs no plan with a focus list. The plan's research
and idea weights and its `ai_strategy` entries go with it for that country. With the hold unset
every plan runs as before. The copies are owned by steer_patch (its header), installed and
removed with its other copies, and never written to the game install.

**The op.** `steer_patch.want_pick` (a0 kind, a1 row, a2 hold) is one leaf that copies the cells
into the two variables, with no per-country table. The order `pick_focus {focus}` posts it;
`pick_focus {wait: true}` posts row 0, hold 1: no focus starts until one is picked (posted at
start and after a save is loaded, before the first question). `pick_focus {release: true}` posts
row 0, hold 0, and the game's AI chooses again.

**Refused and bypassed (#615).** A pick the game has not started is not offered again for 60 game days (`FOCUS_COOLING_DAYS`): the next question names it, and naming it again is refused. A focus whose `bypass` holds on the newest save (focus_bypass.py: exists, war with us, faction with us, cosmetic tag, AND/OR/NOT) is left out of the question and marked in the brief's takeable list and the focus screen; a trigger the harness cannot judge leaves the focus as it is.

**Not gated.** A focus steer_patch leaves alone keeps its own weight while the hold is on: a
single-value `ai_will_do = N`, a row past the table's limit, a file it skips. If the pick cannot
start (its `available` fails) or the slot waits, the game's AI can take one of those. A live run
should list any such focus that starts (decisions.jsonl: started, not the LLM's pick).

**When it asks.** The focus line (`LLMB|v5|focus`, daily, only while a focus is in progress)
says when a focus starts. In rehearsal 8 the AI started the next focus the day after the last
ended, so the desk asks for the next focus when the current one starts: a whole focus (35 days
or more) ahead. It also asks at start and whenever a whole day passes with no focus line. A pick
the game has not started 3 days after the slot emptied is asked again (its own conditions fail).
After 3 failed answers in a row the hold is released and the game's AI picks. With
focus=game_ai, a hold an earlier run left in the save is released at start; the run's mark is
cleared only on a live ack, so a release that never reached the game is tried again next run.
After a save is loaded every answer of the other timeline is forgotten and asked again.

## Events: exact when answered ahead

The game's AI answers an event on the game hour it opens: of the 218 `evopen`/`event` pairs of
GER in the rehearsal 8 logs, 213 closed in the same hour and 5 within a day. A question asked
when the window opens is too late, so the desk answers ahead and delivers `answer_events` (`only`
on the chosen option, `forbid` on the others, spent when the event is answered; docs/events.md):

- events an option's tooltip announced (`event_steer.Windows.expected`);
- events the current focus or the picked next focus fires in its reward;
- events the LLM answered with `every_time`, re-posted after each firing.

Up to 8 events per question. Each firing is recorded with the LLM's option and the one taken.

Those three cover few of the events that actually fire. In the L1 soak and livechecks sessions A
and B1, 0 of 119 firings had the LLM's answer standing (#915). So the desk also asks for
standing answers to events nothing announced:

- **When:** 3 questions at the start and after a save is loaded. Then 1 question on each change
  that alters what the country can receive: a war, a capitulation or a faction change involving
  it, or a focus it completed. Each kind of change asks at most once per 30 game days. There is
  also 1 question each month.
- **Which events:** those in the event files the country's weight table installs. Only those can
  be answered live. Hidden and single-option events are left out, and so are events already
  answered or asked.
- **Order:** likeliest first, by this ranking:
  1. Fired for the country in earlier games. This comes from the machine's own
     `event_history.json` in the harness home plus the shipped seed
     `data/event_history_seed.json`, which `scripts/event_history_seed.py` builds from earlier
     runs' game.log files.
  2. The event's text names the country.
  3. The event is announced, or a focus fires it.
  4. It names a country from a recent change.
  5. It can fire on its own.
- **Model:** the `preanswer` role, which is on the chat model by default
  (`--role-model preanswer=...`). The questions are asked with the game running, after any
  other question, up to 10 events per question.
- **Answers:** the model chooses each option. An answer stands every time the event fires
  unless the model says `every_time: false`. An event it leaves out is the game's AI's: the
  harness never fills in an answer. Each event is its own order, so one that cannot go live does
  not stop the rest. The answers are kept across a restart (#827). An answer that leaves every
  event out (`{"answers": []}`) is taken as given: the game's AI answers those events and they
  are not asked again. Only no answer, or one the desk cannot read, asks them again.
- **After a load:** the start questions are asked before the game has loaded, so before the
  desk knows whether the answers it restored from the run folder still hold (#827 decides on
  the first dated line). They are ranked as if nothing restored had been asked. If the loaded
  save turns out to be older, the restored answers are dropped. What this run asked, and the
  answers it got, are kept (#915; livechecks B4 spent its 30 start slots on unlikely events
  because the likeliest had been asked in the run before the load).
- **Before the live channel is found:** an answer goes live only once the live channel is
  found, and in livechecks B4 that took 48 s after the resume, about 13 game days at speed 5.
  Three answered events fired inside that window. So when play-ai starts the game, the
  answers to the start questions also go into the mod as
  `common/scripted_effects/llmb_<TAG>_start_answers.txt`, which an `on_daily` hook in
  `common/on_actions/` runs once, on the first day. The files are written after the
  countries' helpers are ready and before hoi4.exe starts. They are the same variables a
  live answer sets, so a later live answer replaces them. play-ai waits at most 6 s for
  countries still answering and then starts the game on time; whatever is not done by then
  goes live as before. It prints one line, `start answers in the launch files: GER 4 events,
  ...; waited 1.2 s`. A session on any other arm only removes an earlier session's files. A
  firing whose live answer was still queued but whose answer was in those files counts as
  the LLM's (`via: "launch files"`). Code: `start_answers.py`.

The grader's `#915` clause reports the LLM's share of the firings that had a choice. It passes
at 50%. Measured offline with a seed that left these runs out, the 3 start questions (30 events)
would have covered 53 of the 66 multi-option firings of L1, A and B1.

An event outside all of this (a random event in a file the country's table does not install)
falls to the game's AI: no hook fires before the AI answers it, and holding a window open would
need every option at 0, whose outcome the game does not document.

## Diplomacy, production: steered; prototypes: exact once rolled (unverified)

Diplomacy and production have no effect that makes the choice itself, so the desk asks the LLM
and posts the strongest steering the game has. Prototypes are below.

- **Diplomacy.** Monthly, the LLM gives accept or refuse per country (the other players, the
  majors, then the directive countries, 10 at most) and per request it can send us
  (`non_aggression_pact`, `offer_military_access`, `offer_join_faction`,
  `request_licensed_production`, `ask_for_state_control`, `give_state_control`,
  `request_foreign_manpower`, `request_expeditionary_forces`). Changes go out as
  `diplomacy_steer`: `diplo_action_acceptance` +300 or -1000. A refusal at -1000 should hold; an
  acceptance is weighed with the engine's own reasons. These targets are unproven
  (`diplo_live.STEER_ACTIONS`). A request that comes as an event (a demand, an offer written in
  script) is an event, answered as above.
- **Production.** Monthly, the LLM sets factories per family or role, delivered as
  `production_target` (0 clears). The desk records the production screen next to the standing mix
  each month. Rehearsal 8 is evidence that this route is weak: with fighter 20, light hull 5 and
  submarine 8 set (the variables are in the save), the lines went fighter 1 to 0, light hull 4 to 1
  and submarines 10 to 0 in 57 days. The 13 minimums the save holds come to 95 military factories and 18
  dockyards; whether that was more than GER had is not checked. The documentation says the strategy "doesn't take into
  account how many factories are actually available", so the prompt now tells the LLM to keep the
  total at or under its factories. Whether that holds is the live test below. The production screen has no effect that sets a
  line's factories, and a line opened by `add_equipment_production` is the AI's to remove.
  `llmb_GER_production.txt` also had 27 "Malformed token: support_ship" errors in rehearsal 8
  (`support_ship` is not an `equipment_production_min_factories` category).
- **Prototypes.** When the special projects screen lists prototype choices, the LLM picks an
  option per reward, delivered as `prefer_prototype_option` (#554). 1.20 gives an option no weight
  (`ai_chance` was "Unexpected token" 144 times at load, #547), and the game's AI takes an AI
  country's option the moment the reward rolls (no 1.20 save at hand holds a rolled reward whose
  option is still undefined), so the choice is made before the roll: the patch keeps each choice
  reward R and writes one copy per option, `R__llmb<k>`, with R's threshold, weight and
  fire_only_once and the single option k. R's weight is multiplied by 0 once the country has a
  pick (`llmb_po_R > 0`), copy k's unless the pick is k, so exactly one of them can roll, at R's
  weight: the game still decides when and whether the reward comes, and with one option there is
  nothing left for the AI to choose. A fire-once reward's options all set the project flag
  `llmb_pf_R`, which zeroes the whole family, so R cannot come once as R and again as a copy. A
  reward with `force_reward_if_available` is not split (the game takes a lone forced reward
  whatever its weight) and stays the game's AI's. The gates use `check_variable` with `compare =
  equals` / `greater_than`, not the short form, whose `=` the documentation does not define.
  Two rewards can share option tokens (1.20's stronghold `collapse_02` repeats `collapse_01`'s),
  so the order and the live table also take `<reward>:<option>`, and the desk always sends that
  form; a bare token two rewards share is refused.

  Limit: the fire-once guard exists only for a reward that fired with the patch in place. In a
  campaign begun without it (a save resumed from before #554), a reward that already fired has no
  `llmb_pf_` flag, and a pick for it would let a copy fire it again. The desk never asks about a
  reward the save shows as taken (the view drops it), but a plan rule or a tool call could still
  pick it.

  Not taken: `complete_prototype_reward_option` (scope SPECIAL_PROJECT, reachable as
  `sp:<project> = { ... }`; the key is `prototype_reward_option` in hoi4.exe, the documentation's
  example misspells it) grants an option whether or not the reward rolled, so it would hand out a
  second reward after the AI's, or one with no iteration behind it. The command route's
  `CPrototypeRewardOptionCommand` answers a window an AI country never has open.

## Routes: the mod today, the command DLL next

The decision point, the LLM call and the setting are the same for every route; only the step that
makes the game carry the answer out differs, and it is chosen per kind (`decisions.routes_for`,
`Desk(routes=...)`). The order handed to a route is the decision itself: the focus id, the event
option numbers, accept or refuse per country and action, factories per equipment family, the
prototype option.

- `mod` (built, the default): the mailbox ops and patched weights described above. It needs
  nothing injected, so it is also the route on Linux and macOS.
- `command`: the command DLL (#479, [llm-control-design.md](llm-control-design.md))
  posting the command object the UI posts for the same choice, at the engine's own cost and checks.
  Built for production, events and diplomacy (below); focus and prototypes stay on the mod
  route. A command route delivers the mod's order as well, first. The classes, from
  the 1.20.2.1 command map (`scripts/hoi4_command_map.py`; `posted_by` in brackets):

| Kind | Classes |
|---|---|
| focus | `CSetNationalFocusCommand` [none], `CDropCurrentNationalFocusCommand` [none] |
| events | `CSelectEventOptionCommand` [session] |
| diplomacy | `CDiplomaticActionCommand` [ai, session] (a send), `CIncomingDiplomaticActionActingCommand` [ai] (the AI's answer to a request; not posted by the harness) |
| production | `CSetProductionLineCommand` [ai, session], `CAddProductionLineCommand` [session], `CAddProductionLineFactoriesCommand` [session], `CRemoveProductionLineCommand` [session], `CChangeProductionLinePriorityCommand` [ai, session], `CSetProductionLinePriorityCommand` [ai] |
| prototypes | `CPrototypeRewardOptionCommand` [session] |

### Production through the command route (#502)

`play-ai --command-dll [PATH] --command-route production` (Windows, game 1.20.2.1). A
`production_target` then does two things: the mod's order as before (the AI is told to keep at
least N factories on the family), and the edit itself on the country's military lines
(`prodcmd.ProductionRoute`):

- the family's lines ask for fewer than N: `CAddProductionLineFactoriesCommand` puts the
  difference on its first line;
- the family has no line: `CAddProductionLineCommand` for the country's newest own design of it,
  then the factories on the new line;
- the lines already ask for N or more, or the target is dropped (0): nothing is posted. A target
  is a floor, as the LLM is told; the route never takes factories off a line or closes one.

What the lines are is read from a save the route asks the game for (`CAutosave`; it writes while
paused too; about 5 s for a 1945 save in the rig), so a production answer that goes through costs
one autosave, two when a line is opened, and the month's review one more when targets waited. The
save must be whole and no older than the last one read. In a game a person plays, each of those is
a hitch on their screen and overwrites `autosave.hoi4`. Each command
passes the game's own check before it is posted; a refusal (seen in the rig: +200 factories, a design
or line that does not exist) comes back as the order's result with `guard` set, and the mod's
minimum still stands.

The AI still runs the country's production: in the rig it took a direct edit back within two
game days when no minimum stood behind it. That is why both are sent.

The lines are edited only behind a minimum that is in the game: when the mod's order is still
queued (the desk asks when it starts, with the game at the menu), or the game cannot take a
command or write the save, the target is kept and carried at the next month's review. When the
mod's order was refused or only went into the plan, the lines are left alone.

The engine does not cap what a line asks for at what the country has (+88 was taken for a country
with a handful of factories), and it takes a new line for any country index. So an over-ask goes
on the family's first line as asked, and a new line is opened only for the country's own design,
with the index from the install's `common/country_tags`, and only when the playset can be read
(a mod with country tags of its own: [playsets.md](playsets.md#direct-orders-in-a-mod-with-its-own-country-tags));
the line must then be in that country's save.

The lines are left alone, with the reason in the order's text, when the DLL is not in the game,
a layout is not confirmed for the game build (`data/cmd_layouts.json`), the save cannot be read,
or the target is a ship or convoys (dockyard lines are not proven).
`CSetProductionLineCommand` (a line switched to another design),
`CChangeProductionLinePriorityCommand` (a line moved in the list), `CRemoveProductionLineCommand`
and a negative `CAddProductionLineFactoriesCommand` are proven and recorded; no order uses them
yet.

"none" means the map found no post site for the class; the AI picks a focus without posting a
command, so the focus class is the UI's, posted for an AI country. The event and prototype classes
are UI-posted too. Each is a path the AI does not take for itself, which is the risk the design
page names for UI-only commands.

### Events and diplomacy through the command route (#502)

`play-ai --command-dll [PATH] --command-route events,diplomacy`. The diplomacy command
needs no `unproven` word. Refusing and accepting were seen live on 2026-12-30 ([live-order-checks.md](live-order-checks.md)). The event command is only read from
the 1.20.2.1 executable: its layout is `static`, so `events` is wired and posts nothing, and
`events-unproven` posts it as read, which is what rehearsal 10 does. Every reason a route
stays on the mod route is logged (`events GER: command route not used: ...`).

**Events** (`deskcmd.EventRoute`, `CSelectEventOptionCommand`). The command is the event
window's button: it answers an event that is *pending* in the game, by the id of the game's own
record of it (the save's `pending_id`).

- A country the game's AI runs has no pending event to answer. The engine picks its option and
  posts this same command itself in the call that fires the event, so the record lives for that
  tick; a save taken in that hour can show it (its `timeout` is the save's date plus 13 days),
  an hour later it is gone. For such a country the route posts nothing and says so once; the
  answer-ahead of the mod route is what the AI takes. One save tells which case it is (the
  save's `player`).
- A country in the human's slot keeps its events pending until they are answered or time out.
  The route asks the game for a save (`CAutosave`, as the production route does), reads
  `pending_events`, and for each event that is this country's and that the model answered posts
  the answer. The answers that found no pending event stand, and are tried again at each new
  month of the log (`retry`), until an earlier save is loaded (`reset`). The DLL reads the
  record only on the game's main thread (`not on the game's main thread` otherwise).
- The DLL builds the command from the game's record, not from the recipe: it looks the record
  up with the engine's own function, takes the record's event and scope, and calls the
  command's six-argument constructor as the window does. It refuses, by name and before
  anything is built: no such record, a record whose scope is another country's (the command's
  validity check does not compare that; a second check of the class does, but when a post
  runs it is not read), an event with no handle (the empty id the check reads
  through), a record with no scope.

**Diplomacy** (`deskcmd.DiplomacyRoute`, `CDiplomaticActionCommand`). The command *sends* an
action; it is built in two stages, the action by its own constructor and then the command that
owns it. The layout has the three two-country actions of the desk's list:
`non_aggression_pact`, `offer_military_access`, `offer_join_faction`. The other five need
arguments that are not laid out (a licence's equipment, a state, an amount, the forces).

- `answer: "send"` posts the action now, from this country to the target. The engine's own
  check decides (cost, conditions), and the other side answers as it would a click. Nothing is
  posted when the mod route refused the order or only planned it. A send that was not posted,
  or that the game refused, comes back `ok=False` with the reason: the desk does not count it
  as sent and can offer it again next month.
- On the mod side a send is a desire (`diplo_action_desire 300`) held in the same variable as
  an accept or refuse for that country and request, so a send replaces a standing answer for
  the pair, and the desire stands after the send.
- A send given by a plan rule or a chat turn is posted the same way (`DiplomacyRoute.carry`, #1474),
  after a look in a fresh save: not while the same request still waits for their answer, nor within a
  day of the last one. A launch plan's rule runs in the mod, so its requests are sent when its line
  says it fired (`launch_sends.py`). An action the command cannot post only leans the country's AI, and
  the reply says that nothing was sent.
- `accept` and `refuse` are answers to a request that has not arrived. For a country the AI
  runs the request is answered inside the engine when it arrives, so there is nothing to post
  ahead: they stay with the mod's standing answer, and the route says so once.
- The desk's monthly diplomacy question offers a send only when its route can make one
  (`sendable`): on the mod route, and while the layout cannot be posted, the question is the
  one it always was.

Not read: whether the engine takes a send whose actor no human plays (the production commands
are taken for such a country). The class's second check (vtable +0xa0, 0x11c7640, through
0x1aa5120(cmd, &tag, out), the same helper the event command's uses) is where that is most
likely decided. That is the first live check.

## What a live run must show (rehearsal 9)

Run with the Historical AI Focuses rule on and `--decide` left at its default.

1. **Focus.** `historical=1` in the save. For three focuses in a row, decisions.jsonl has
   `delivered` for `pick_focus` with `channel: live`, then `<focus> started: the LLM's pick`
   (`followed: true`), at least one of them off `German_historical`'s list. The save holds
   `llmb_x_focus` = the picked row and `llmb_xh_focus = 1` on GER only. error.log names no
   `common/ai_strategy_plans` copy and no focus copy.
2. **Focus, game AI.** A second launch with `--decide focus=game_ai`: decisions.jsonl shows the
   release, `llmb_xh_focus` is 0 in the next save, and GER takes `German_historical`'s next focus.
3. **Events.** One event announced or fired by a focus is answered ahead with an option the AI
   would not take. decisions.jsonl shows `followed: true` for it, and its `llmb_w_event_<row>`
   variables are gone from the next save.
4. **Diplomacy.** A refusal of `offer_join_faction` or `non_aggression_pact` for a country that
   then sends it: the request is refused (the save shows no pact or membership).
5. **Production.** Over two months, with a mix that adds up to the factories GER has, compare the
   monthly `screen` rows with the mix. If the lines do not hold the mix within 2 factories per
   family, this route has failed and a stronger one is needed.
6. **Prototypes (#554).** error.log names no `R__llmb` copy, no `llmb_pf_` or `llmb_po_` line and
   no "Unexpected token" in `common/special_projects`. For a project with a choice reward the LLM
   picked before it rolled: the project's history has `prototype_reward=R__llmb<k>` with
   `option=<the picked token>`, the save holds `llmb_po_R = k` on that country, and the history
   has no second entry of R or another copy of it (a fire-once reward fires once). A country with
   no pick rolls R itself, with the option the game's AI takes.
7. **Latency.** The `seconds` of each `answered` row: a focus answer must come before the current
   focus ends at the speed played.
8. **Goal review (#510).** The harness schedules no goal review, so this check follows what the
   model chose. If it never called `schedule_goal_review`, timeline.jsonl has no `goal_review_due`
   row and `goal_reviews.json` is absent: record that and the check passes on that run. If it
   scheduled one (a `goal_review_set` row, with its trigger and note), then when it comes due
   timeline.jsonl has `goal_review_due` followed by `goal_review` with `decision` keep, change or
   drop; decisions.jsonl has the `goals` rows `review <id> set`, `review <id> due` and
   `review <id>: <decision>`; on change or drop, the next plan turn's prompt and `baked_plan.json`
   carry the new goals. A `when` review is held as `goal_review__<id>` in live_rules.json until it
   fires, once, and sends no order. The debrief's notes list each review under "How your goals
   changed".
