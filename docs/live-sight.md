# Live sight: the game as it is now, on demand (#496)

A person at the screen sees the whole map, any state's controller and the divisions on it, any
country's public numbers and every screen of their own country, live. Before #496 the model saw
the game mostly through saves (an 86 MB save takes about 72 s to read and arrives every few
minutes), a world tree that could freeze for months (#482) and telemetry lines that covered part
of the screen. Live 12-25, asked about Minsk in 1943-11, GER said "no clue tbh, my front reports
are old"; later it said "hessen's gone" while it held Hessen.

Three routes reach the model:

1. **The query op** (this PR). `look view=now id=<subject>` posts a mailbox op; the mod logs what
   a player would see; the harness reads the lines between the op's header and its ack, about a
   quarter of a second after the post. Code: `src/hoi4_harness/world_sight.py`, the mod's
   `common/scripted_effects/llm_bridge_sight.txt`, the channel's `MemChannel.sights`.
2. **The rolling feed.** The mod's periodic lines: a `ctl` line for every change of a state's
   controller anywhere (seconds), the owner sweep after a peace or an annexation, the `state`,
   `div` and `war` lines every telemetry tick (one game day by default), weekly `intelb`, `tension`,
   `res`, `equip`, `garrison` lines. `live_front.py` keeps the map and the front from them.
3. **Direct reads of engine state from memory** (designed below, not built).

## Look first, every turn

Asking in the prompt was not enough, so the harness looks for the model (`src/hoi4_harness/prelook.py`):

- Before every chat, quick and speak turn, it finds the states (by name, `state <id>`, `p<province>`)
  and countries named in the waking lines and the last 6 lines of the thread, and asks the query
  about them: one post for up to 8 states, one per country (at most 3). The answers go into the
  prompt with their as-of ("What the game shows now for what the conversation names") and into the
  facts the line guards read.
- Before each drafted line is sent (`responder._send_own`), a state the line names that the turn
  had not looked at is looked at now. A sentence that claims something about this country's control
  of a state now is compared with the game. Only first-person and plain forms count ("we lost X",
  "X is gone", "X fell"; "we still hold X", "X is ours"); a condition, a plan, a question, a denial
  or another country's action ("the soviets are holding minsk", "if we lose X", "X fell to us") is
  no claim. A line whose claim the game contradicts, or whose claim is about a state looked at only
  now, goes back to the model once with the look (the send-back round the fact guard uses); a mere
  mention is looked at but not sent back. On the final pass a contradicted sentence is dropped. A
  look that fails never stops the turn. The looks of a turn end with it, so a later plan job's lines
  are not checked against them.
- Each turn's looks are logged in the responder's output (`chat.out`):
  `responder GER: chat looks (0.61 s): states 206 (live, 0.27 s); SOV (live, 0.31 s)`, and as a
  `looks` row of the timeline with the seconds, the as-of and the misses.
- Without a live channel nothing is looked at and the log says `looks: none`; the fact guard
  (chat_facts, the truth builder's) stays the backstop either way.

**Added latency per turn.** One post is 0.23-0.28 s median, 2.4 s at worst, post to ack
(rehearsals 1-3, docs/live-channel.md). A turn naming one or two states and one country makes 2
posts before it starts: about 0.5 s median, under 5 s at worst. A drafted line naming something new
adds its post and one model round. Rehearsal 9 measures it from the `looks` rows.

## What a look answers

`look view=now id=<subject>`, optional `facets`. Every answer has `as_of` (the game hour the mod
logged it and the wall seconds since) and `source`.

| Subject | id | Facets | From |
|---|---|---|---|
| a state | `206`, `Minsk`, `state 206`, `p3409` (its state), `206, 207` (up to 40) | control, divisions, buildings, population, occupation | `world_sight.states`: 8 states a post, each in `var:llmb_mb_aN = { }` |
| a country | `SOV`, `country SOV`, `me` / `top` (yours) | politics, army, industry, territory, war | `world_sight.country`: one leaf per tag |
| the fronts | `front` (also `divisions`, `units`) | | `world_sight.front`: the div lines, now |
| the map | `map` | | `world_sight.map`: the owner sweep, now (~1,081 lines) |
| any other screen | `battles`, `supply`, `operations`, `production`, ... | | not reached by the query yet: the save screen with its date, the feed named, and the planned route |

A state answer: controller, owner, your core, contested; divisions yours (with weak: strength under
0.5, and low organisation: under 0.3), allied, enemy (with weak in contact), neutral; buildings
(infrastructure, civilian and military factories, dockyards, forts, coastal forts, air bases,
anti-air, radar, supply hubs, railways, naval bases); population; resistance and compliance where
you control it. A country answer: stability, war support, manpower, divisions, factories, states
owned and controlled, surrender progress, at war, at war with you, in your faction, capitulated, its
enemies.

## Visibility limits

- **Enemy and neutral divisions** are counted only where a person has eyes, and script has no
  trigger for a province's vision. The rule used: the state is controlled by you or a faction member,
  borders such a state, or holds your or an ally's divisions. Elsewhere the answer says "unseen".
  This can show units a person would not see (a bordering state with no unit or radar near), and
  hides some a person would (deep air recon, radar, high army intel). The same rule as the front
  lines' fair play (#246).
- **An enemy's strength** shows only in contact (your or an ally's division in the state), as a
  count of weak divisions; script has no strength value for a division, only `unit_strength <`.
- **A foreign country's** divisions, manpower and factories go through `fog.show` with the intel
  ledger: `???` or a range below full intel. The ledger itself is as of the last save. Stability,
  war support, states, surrender progress and war participation are shown as public.
- **Supply** has no trigger in 1.20 script (the `supply_low` diplo kind is never printed for this
  reason), so neither a state's nor a division's supply is live. Memory is the only route.
- **Provinces** are answered at state level (`p3409` answers for its state).
- **Resistance and compliance** only in states you control (the occupation view a person has).
- State names are matched in free text from 4 letters up; a 3-letter name needs `state <id>`.

## Sizes

The sight ops add, per country, one leaf for `states` (eight scope reads, no leaf per state), one
for `front`, one for `map`, and for `country` one leaf per tag of the playset (439 on 1.20):
about 65 KB a country, nearly all of it the country op's 439 leaves (each
`<TAG> = { llmb_sc = yes }` behind its branch; the effects themselves are in the committed
`llm_bridge_sight.txt`, read once). Measured with `test_349_mod_static`'s install on the 1.20 install
(the six largest countries, GER against POL with the test's plan):

| | GER | SOV | USA | FRA | ENG | CHI |
|---|---|---|---|---|---|---|
| origin/main (dc198e9) | 8.43 | 11.76 | 9.30 | 8.97 | 8.62 | 8.55 |
| with the sight ops | 8.49 | 11.83 | 9.37 | 9.03 | 8.68 | 8.61 |

MB. SOV stays under the 12 MB guard (`OP_FILE_BUDGET`) with 0.17 MB to spare; the scope arguments
of #456 (#499) take ops 13 and 14 from one leaf per state to one, which frees about 4 MB when they
are switched on. A first version with `llm_bridge_sight_head_c` and `country_exists` in every leaf
was 0.10 MB a country.

## Coverage: every screen, its route, freshness and status

Generated from `world_sight.SCREENS` (`world_sight.coverage_markdown()`; a test keeps this table in
step). Most looked-at first. "planned" on the memory route means designed below, not built.

| Area | Screen | Route now | Freshness | Status |
|---|---|---|---|---|
| 1 | top bar and alerts | query op | seconds (asked on demand) | live: stability, war_support, manpower, divisions, factories, states, war; memory read: political power and fuel exact: planned |
| 2 | map and map modes | query op | seconds (asked on demand) | live: controller, owner, occupied |
| 3 | units on the map, outliner | query op | seconds (asked on demand) | live: controller, owner, core, contested, divisions, buildings, population, occupation; memory read: unit positions: planned |
| 16 | fronts, armies, battle plans | query op | seconds (asked on demand) | live: front_states, divisions; memory read: army/plan objects: planned |
| 3 | battles in progress | save | the newest save (minutes to a game month) | save only; memory read: CCombat objects (attacker, defender, odds, width): planned |
| 9 | production | rolling feed + save | equip line weekly | feed; query planned |
| 10 | construction | save | the newest save (minutes to a game month) | save only |
| 8 | research, doctrines | rolling feed + save | probe line daily | feed; query planned |
| 13 | logistics, supply, fuel | rolling feed + save | fuel in the state line (1 game day); no supply trigger exists in 1.20 script | feed; query planned; memory read: supply per province: planned (only route) |
| 22 | diplomacy, opinions | query op | seconds (asked on demand) | live: war, enemies, in_your_faction, surrender_progress |
| 4 | politics, laws, advisors | query op | seconds (asked on demand) | live: stability, war_support |
| 17 | naval warfare | save | the newest save (minutes to a game month) | save only; memory read: fleet objects: planned |
| 18 | air warfare | save | the newest save (minutes to a game month) | save only; memory read: air wing objects: planned |
| 19 | intelligence, operatives, operations | rolling feed + save | intelb line weekly; spy lines per capture | feed; query planned; memory read: operation progress: planned (only route) |
| 5 | national focus | rolling feed + save | focus line per completion | feed; query planned |
| 6 | decisions and missions | save | the newest save (minutes to a game month) | save only; memory read: mission timers: planned |
| 11 | trade and resources | rolling feed + save | res line weekly | feed; query planned |
| 23 | factions | query op | seconds (asked on demand) | live: in_your_faction |
| 26 | occupation, resistance | query op | seconds (asked on demand) | live: occupation |
| 7 | events and news | rolling feed + save | evt lines per event | feed; query planned |
| 15 | designers and MIOs | save | the newest save (minutes to a game month) | save only |
| 21 | special projects, scientists | save | the newest save (minutes to a game month) | save only; memory read: project progress: planned |
| 24 | war goals, tension | rolling feed + save | tension line weekly | feed; query planned |
| 25 | peace conference | rolling feed + save | peace line open/close | feed; query planned |
| 12 | international market | save | the newest save (minutes to a game month) | save only |
| 14 | recruit and deploy | rolling feed + save | mpdep in the state line | feed; query planned |
| 20 | raids, railway guns, nukes | save | the newest save (minutes to a game month) | save only |
| 27 | subjects, exiles | save | the newest save (minutes to a game month) | save only |
| 28 | volunteers, lend-lease | rolling feed + save | diplo lend-lease lines | feed; query planned |
| 29 | civil wars, ideology | save | the newest save (minutes to a game month) | save only |
| 30 | characters and traits | save | the newest save (minutes to a game month) | save only |

### Gaps, by how often a player looks

1. **Battles in progress and the combat window** (area 3): attacker, defender, odds, width, phase.
   Script cannot see a battle at all; memory is the route (CCombat objects, below).
2. **Production and construction** (9, 10): lines, efficiency, queue progress. In the save; a
   query facet can count factories per state now (done), but the lines need memory or the save.
3. **Supply and logistics** (13): no script trigger. Memory only.
4. **Research** (8): the probe line says what is researched daily; progress is in the save.
5. **Politics, advisors, laws** (4): stability and war support are live; political power live is the daily
   state line, exact political power needs memory.
6. **Navy and air** (17, 18): missions and positions: memory, or the save.
7. **Operations and agents** (19): operation progress: memory only.
8. The rest (factions, decisions and mission timers, MIOs, projects, peace conferences, events,
   market, deploy, raids, subjects, volunteers, ideology, characters): the save and the feed;
   each can get a country-scope query facet where script has a getter (most have triggers, few
   have values), which is the next PR's work.

## The rolling feed and the watch list

What is always in the log already: the map (`ctl` per flip, the sweep after a redraw), the
fronts (`div` lines every telemetry tick) and the top bar (`state` line every tick).

On top of that the planner keeps a watch list with the `watch` tool (`watch.py`), offered only
when the live channel is configured:

- `action=add subject=<what look view=now id= takes> every_hours=<game hours>`, with optional
  `facets` and `id`; `action=remove id=<id>`; `action=list`. Every answer shows the list and the
  budget used.
- Defaults: `front` and `top` (the model's own country), daily. The model may remove them.
- The list is the model's and lives in `runs/<tag>/watch.json`, written on every change, so it
  survives a restart. A subject the query does not reach (a screen like `battles`) or a facet it
  does not answer is refused with the reason.
- Each responder tick starts the due entries, at most 2, on a side thread (never while the last
  batch runs), so a slow or absent channel never holds the tick. The cadence is counted in game
  hours from game.log's newest stamp.
- Answers, each with its as-of, go to `views/watch.md` in the tree. Each run logs a line to the
  responder output: `watch <id> (<subject>): live in 0.27 s, as of game hour ...`, or `not live`
  with the reason; a look that did not run live is tried again 6 game hours later.
- Budget per country and game day, checked on add: at most 24 posts and about 3,000 log lines
  (estimate per post: a state about 3 lines plus 1 per state, a country 8, the front 60, the map
  1,085). At most 16 entries.

## Direct reads of engine state (designed, not built)

The harness already reads hoi4.exe's memory read-only (`varnodes.py`, `memchannel.py`: a handle
with `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION`, never written outside the mailbox cells), and
`cmdmap.py` parses the executable's MSVC run-time type information. Together they give a route to
any engine object, read-only:

1. **Find the classes.** From the RTTI (`.?AVCCombat@@`, the operation, supply-area, army and
   fleet classes, the country's political-power and fuel holders) take each class's vtable RVA, as
   cmdmap does for CCommand.
2. **Find the instances.** The module base (`EnumProcessModules`) plus the RVA is the vtable
   address; every live object of the class starts with it. One pass over private read-write
   memory at 8-byte alignment finds them (the same pass as the mailbox locate: about 20 s idle,
   2-4 minutes on the loaded PC, so it runs once per game and caches the containers, not per look).
3. **Learn each class's fields**, once per game version, with differential reads on a running game:
   values that must match what the screen and the save say (a battle's province id, the two
   sides' tags as country pointers, an operation's progress against the save's `progress`). This
   is the expensive step and needs a running game.
4. **Read on demand.** From the cached container (the combat manager's list, a country's operation
   list), a look reads a few hundred bytes: well under a millisecond, any game speed, nothing logged.

Read-only by construction: the reader opens no write access, follows pointers only inside committed
private memory, guards each read like the mailbox's (`varnodes.guard`), and drops an object whose
vtable no longer matches. A game update changes field offsets; the self-check (known values from
the save) turns the route off and the look falls back to the save, saying so.

Why it is not built here: steps 3 and 4 need a running game to learn and verify the offsets, and
this work was not to launch HOI4 or touch the person's game. Targets in order: battles (CCombat),
operation progress, supply per province, exact political power and fuel, mission and decision timers, project
progress. The first probe belongs in the rehearsal rig, after the vtable census (steps 1-2), which
needs only the executable and a read-only scan.

## Under a clock hold

With `--clock harness` the game is paused while a country decides, and a paused game answers no
live look. A look a person's question or the model asks for then lets the game run for the hours
it needs (a peek, at most 3 s, 8 s in any 5 minutes), and one that still cannot be live answers
from the newest save and says so with its date. The rules and the rig's numbers are in
[play-ai.md](play-ai.md#the-game-clock) (#545).

## Rehearsal 9 check

In the rehearsal rig only (`C:/dev/hoi4-rehearse`), with GER as an LLM country and the live channel
on:

1. Once `live channel GER: ready`, ask GER in the chat: "who holds minsk and how many divisions are
   there?". Pass: the responder output shows `chat looks (...): states 206 (live, ...)` for that
   turn, the reply names the controller the game's map shows for Minsk, and its division count is
   the count a person sees there (yours, allied, and enemy where visible); the look's as-of is under
   5 s old.
2. The probe, with GER's responder stopped (`ger/responder.stop`, then stop it) so the probe is the
   only writer: `set HOI4_SIGHT_PROBE=1`, `HOI4_PROBE_PID`, `HOI4_PROBE_PIDS`, `HOI4_PROBE_SAVE`,
   `HOI4_PROBE_LOG` (`user/logs/game.log`), `HOI4_PROBE_MOD`, `HOI4_PROBE_RUN`, `HOI4_PROBE_GAME`
   (the install), optionally `HOI4_PROBE_STATE` (206) and `HOI4_PROBE_OTHER` (SOV); then
   `python -m pytest tests/live/test_496_sight_probe.py -s`. Pass: both tests pass (the state answer
   within 5 s and agreeing with the owner sweep of the same moment, a country answer, no error.log
   line naming `llm_bridge_sight` or a `var:llmb_mb_a` scope).
3. Watch list: in a plan turn GER may call `watch`; or add one by hand through the planner. Pass:
   the responder output shows `watch front (front): live in ...` within a game day of the session
   starting, and `views/watch.md` in GER's tree has the front with a live as-of.
4. Say "hessen's gone" is false: ask "is hessen lost?" while GER holds it. Pass: the reply says it
   is held, and if a draft said otherwise the output shows `sent back (looked: ..., 1 contradicted)`.
