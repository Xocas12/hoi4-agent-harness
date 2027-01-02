# Live sight: the game as it is now, on demand (#496, #574)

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
3. **Direct reads of engine state from memory** (#574, built; `src/hoi4_harness/memsight.py`). A field
   is read only once the calibration has confirmed its offset on the running build against a save;
   as committed none is, so these looks still come from the save, and say so.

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
| battles, supply, operations, missions, projects | `battles`, `supply`, `operations`, `missions`, `projects` | | the memory route where its offsets are confirmed for the build (your own country only); otherwise the save screen with its date and why memory was not read |
| any other screen | `production`, `research`, ... | | not reached by the query yet: the save screen with its date and the feed named |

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
- **Narrowed to the provinces you see (#840).** The rule above counts a whole bordering state, which
  a person does not see: under fog of war they see enemy counters only in the provinces next to the
  ones they hold or stand in. Script has no trigger for a division's province, so the harness narrows
  the count from the newest save it read: micro/foe_sight.py counts the foreign divisions standing
  in the provinces you control or have a division in, and their neighbours. A state with your or an
  ally's division in it, or one you hold, keeps the live count; every other state's count is capped
  at that, never raised. The front picture (`div` lines) and `look` both apply it while the reading
  is at most 3 game days old (own_units.Source publishes it from its save read), and `look` says
  when a count could not be narrowed. Allies' eyes, radar, air recon and intel are not added, so
  this errs towards showing less. On the bench's start save (GER, 1942-07-19) it takes the 8
  Soviet-held states bordering German ones with no German division in them from 36 divisions to 32.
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

## Bombing damage, resources and occupation (#829)

A person sees, for any state the map shows, a bombed building in red in the state view, the
resources the state produces (the resource map mode) and the resistance and compliance of every
occupied state (those map modes). The `sights` line of a state look carries all three:
`civ_d mil_d dock_d infra_d air_d aa_d radar_d` (`damaged_building_level@<building>`),
`r_oil r_steel r_alu r_rub r_tung r_chrom` (`resource@<r>`) and `res comp` for every state. The answer
(`world_sight._state_row`) shows `damaged` ("4 of 12 out of action") and `resources` where they are
above 0, and resistance and compliance where the state is occupied (controller not the owner) or held
by the asking country. The facets are `damage` and `resources`.

Our own states: once a day the mod logs a `bomb` line for every state the LLM country controls that
was strategically bombed in the last two days (`llm_bridge_bombing.txt`, hooked from
`llm_bridge_bombing_on_actions.txt`), and `bomb_alerts.BombWatch` wakes the model when a state's
damage rose ("Westfalen (50) was bombed: 3 of 10 civilian factories, 1 of 8 military factories
damaged and out of action until repaired"). Repairs and a repeat of the same damage do not wake it.
Not yet seen in a live game: the damaged levels and the sweep are tested on the fake script VM only.

## Coverage: every screen, its route, freshness and status

Generated from `world_sight.SCREENS` (`world_sight.coverage_markdown()`; a test keeps this table in
step). Most looked-at first. On the memory route, "built" means the code is there and reads a field
once the calibration has confirmed it for the build (the section "Direct reads of engine state");
"planned" means not built.

| Area | Screen | Route now | Freshness | Status |
|---|---|---|---|---|
| 1 | top bar and alerts | query op | seconds (asked on demand) | live: stability, war_support, manpower, divisions, factories, states, war; memory read: exact political power, fuel, convoys, command power: built, read once the calibration confirms the offsets for the build |
| 2 | map and map modes | query op | seconds (asked on demand) | live: controller, owner, occupied |
| 3 | units on the map, outliner | query op | seconds (asked on demand) | live: controller, owner, core, contested, divisions, buildings, damage, resources, population, occupation; memory read: unit positions: planned |
| 16 | fronts, armies, battle plans | query op | seconds (asked on demand) | live: front_states, divisions; memory read: army/plan objects: planned |
| 3 | battles in progress | save | the newest save (minutes to a game month) | save only; memory read: land battles (province, sides, hours; the balance has no save value to confirm it): built, read once the calibration confirms the offsets for the build |
| 9 | production | rolling feed + save | equip line weekly | feed; query planned |
| 10 | construction | save | the newest save (minutes to a game month) | save only |
| 8 | research, doctrines | rolling feed + save | probe line daily | feed; query planned |
| 13 | logistics, supply, fuel | rolling feed + save | fuel in the state line (1 game day); no supply trigger exists in 1.20 script | feed; query planned; memory read: division supply: built, read once the calibration confirms the offsets for the build; supply per state or province: not reached (the save has no value to confirm an offset with) |
| 22 | diplomacy, opinions | query op | seconds (asked on demand) | live: war, enemies, in_your_faction, surrender_progress |
| 4 | politics, laws, advisors | query op | seconds (asked on demand) | live: stability, war_support |
| 17 | naval warfare | save | the newest save (minutes to a game month) | save only; memory read: fleet objects: planned |
| 18 | air warfare | save | the newest save (minutes to a game month) | save only; memory read: air wing objects: planned |
| 19 | intelligence, operatives, operations | rolling feed + save | intelb line weekly; spy lines per capture | feed; query planned; memory read: running operations (days, target): built, read once the calibration confirms the offsets for the build |
| 5 | national focus | rolling feed + save | focus line per completion | feed; query planned |
| 6 | decisions and missions | save | the newest save (minutes to a game month) | save only; memory read: mission and timed-decision days left: built, read once the calibration confirms the offsets for the build |
| 11 | trade and resources | rolling feed + save | res line weekly | feed; query planned |
| 23 | factions | query op | seconds (asked on demand) | live: in_your_faction |
| 26 | occupation, resistance | query op | seconds (asked on demand) | live: occupation |
| 7 | events and news | rolling feed + save | evt lines per event | feed; query planned |
| 15 | designers and MIOs | save | the newest save (minutes to a game month) | save only |
| 21 | special projects, scientists | save | the newest save (minutes to a game month) | save only; memory read: project progress: built, read once the calibration confirms the offsets for the build |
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
   Script cannot see a battle at all; memory is the route (built, #574: province, sides and hours
   once confirmed; the balance has no save value to confirm an offset with).
2. **Production and construction** (9, 10): lines, efficiency, queue progress. In the save; a
   query facet can count factories per state now (done), but the lines need memory or the save.
3. **Supply and logistics** (13): no script trigger. Memory only: division supply is built (#574);
   supply per state or province is not reached.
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

## Direct reads of engine state (#574)

The harness already reads hoi4.exe's memory (`varnodes.py`, `memchannel.py`), and `cmdmap.py`
parses the executable's MSVC run-time type information. `memsight.py` uses both to read engine
objects, never to write: the route goes through `memsight.ReadOnly`, which offers `read`, `regions`
and the list of loaded images (a query that reads nothing) and has no write method, and
`scripts/memcal.py` opens the process without write access.

**Finding objects.** Two ways, both in the table `src/hoi4_harness/data/mem_offsets.json`:

1. *From a root.* The executable keeps the game state in one global (image + `0x33ee030`: the
   pointer `CCountryTag::GetCountry` loads, as 6,254 other functions do). Its country table is
   indexed by tag index (the save's country order), and a country's operations, timed decisions
   and special projects hang off the country. Nothing is scanned for these: a look follows three
   or four pointers and reads a few hundred bytes.
2. *By class.* Every live object of a class starts with its vtable's address: the image's load
   address plus the RVA from the RTTI. `memsight.scan_instances` passes once over private
   read-write memory at 8-byte alignment (about 20 s idle, minutes on a loaded PC). Battles and
   divisions are found this way. The scan runs in its own thread, only when a confirmed class
   needs it, and again when a look finds its list older than 60 s; a list older than 300 s is not
   shown (the look falls back and says a scan has started). A freed object can keep its vtable
   pointer, so a scanned list is used only when the calibration saw no object the save lacks in
   two rounds between which at least one object went away; where it finds the list that holds the
   objects (the combat manager's), that list is read fresh on every look instead. What two clean
   rounds cannot rule out is a freed object that keeps its bytes at some other time: the scanned
   route (divisions) is the weaker of the two, and the answer gives the scan's age.

**Reading fields.** Each field is an offset path and an encoding: the engine's fixed point (int32
at 1000, int64 at 100000: the three and five decimals the save prints), integers, a country by tag
index or pointer, a string, a list of object pointers. A pointer is followed only when it is a
user-space address and the read comes back whole. A list whose entry does not start with its
class's vtable is dropped whole; a scanned object is checked for its vtable again at read time.

**Only confirmed fields are answers.** Every field has a status:

- `unknown`: no offset;
- `unconfirmed`: derived from the executable, never checked on a running game;
- `candidate`: agreed with one calibration round, not enough evidence yet;
- `confirmed`: agreed with a save of the same paused moment on every paired object, with at
  least three distinct non-zero values (counted once each over the rounds: a value that stood
  still between two rounds is one value). A list field is confirmed by its length: as long as the
  save's for every country, three (country, length) cases with entries. The root and the country
  table are confirmed by a country field that agreed through them in the same round;
- `refuted`: the derived offset disagreed with the save.

`look view=now` reads `confirmed` fields and nothing else. A screen whose needed fields are not all
confirmed (a battle without its province or sides, a mission without its days) is not answered from
memory at all: the look is the save screen with its as-of, and `memory` says why. Where some fields
are confirmed and others not, the answer names the others under `not_confirmed` and adds the save
screen with its own as-of. The table is for one build: a running image with another PE timestamp
turns the route off and the look says so. `HOI4_MEMSIGHT=0` turns it off by hand;
`HOI4_MEM_OFFSETS` names another table.

As committed, **nothing is confirmed**: no process is scanned and every such look is the save
fallback. Rehearsal 10 runs the calibration.

**What a memory look answers**, about the model's own country only (what its own screens show).
A division or project whose country cannot be read, or an object that changes under the read,
fails the whole answer (the look falls back) instead of being left out:

| look | rows | needs confirmed |
|---|---|---|
| `me` / `top` (inside the country answer, as `exact`) | political power, command power, fuel, fuel capacity, convoys | any of them |
| `battles` | land battles where it leads a side (one it only joins under another country's lead is not listed, and the answer says so): id, province, hours, attacker, defender | province, attacker, defender, and how battles are listed |
| `operations` | its running operations: id, days, target | the country's operation list |
| `missions` | its timed decisions and missions: name, days left | days left and the list |
| `projects` | its special projects: id, progress, phase progress | progress and the list |
| `supply` | its divisions: id, province, supply ratio, organisation | supply ratio, owner, and how divisions are listed |

**The offsets.** Generated from the data file (`memsight.status_markdown()`; a test keeps this table
in step). "high" means the instruction that reads the field was found in a function whose purpose is
known from its class (a trigger's value getter); "medium" that part of the path is an assumption
named in the row; "low" that the meaning is a guess. "not derived" fields are searched for by the
calibration.

| Object | Field | Offset | Status | Derived |
|---|---|---|---|---|
| root game_state | - | image+0x33ee030 | unconfirmed | high: CCountryTag::GetCountry (rva 0xc0b990) ends: mov rdi,[rip+..] (-> rva 0x33ee030, .data); mov rax,[rdi+0x310]; mov rax,[rax+index*8]. 6,254 functions load the same global. |
| game_state (CGameState) | countries | 0x310 (array) | unconfirmed | medium: CCountryTag::GetCountry reads [game_state+0x310] as the table of CCountry* by tag index (high). That the count sits at +0x31c (the engine's array: data, capacity, count at +0xc) is assumed from the same layout in the operation and decision lists. |
| country (CCountry) | tag_text | - | unknown | not derived: the calibration looks for the three letters in the object |
| country (CCountry) | political_power | 0xf90 -> 0xe0 (fixed64) | unconfirmed | high: CHasPoliticalPowerTrigger value getter (vtable slot 23, rva 0x40c5e0): call 0x7189b0 (mov rax,[rcx+0xf90]: the politics object); mov rcx,[rax+0xe0]; signed divide by 100000. |
| country (CCountry) | command_power | 0x1f0 (fixed64) | unconfirmed | high: CCommandPowerTrigger value getter (slot 23, rva 0x409980): mov rax,[country+0x1f0]; returned as the fixed-point value. |
| country (CCountry) | fuel | 0x1580 -> 0x8 (fixed64) | unconfirmed | high: CHasFuelTrigger value getter (slot 23, rva 0x40c0f0): mov rcx,[country+0x1580] (the fuel status); mov rax,[rcx+8]. |
| country (CCountry) | fuel_capacity | 0x1580 -> 0x10 (fixed64) | unconfirmed | medium: CHasFuelRatioTrigger (slot 23, rva 0x40c0a0) calls 0x1180940 on the fuel status: ([s+8] << 15) / [s+0x10]. The divisor is taken to be the capacity. |
| country (CCountry) | convoys | - | unknown | not derived (CConvoys has a vtable next to CCountry's, so it is likely a member; no reader of the count was found) |
| country (CCountry) | operations | 0x15a8 -> 0x10 (array) | unconfirmed | medium: CIsRunningOperation (slot 22, rva 0x3fae40): call 0x247ef0 (returns [country+0x15a8]: the operation manager); mov rcx,[m+0x10]; movsxd rax,[m+0x1c]; loop over rcx..rcx+rax*8 testing [op+0x80]. The list may also hold operations in preparation. |
| country (CCountry) | missions | 0xfa0 -> 0xa0 (array) | unconfirmed | high: CAddDaysMissionTimeoutEffect (slot 13, rva 0x363110): call 0x7185f0 (mov rax,[country+0xfa0]: the decision status); call 0x6f48c0 (lea rax,[rcx+0xa0]); loop over [a]..[a]+[a+0xc]*8. |
| country (CCountry) | program_status | 0xfa8 (ptr) | unconfirmed | medium: CHasBreakthroughPointsTrigger (slot 22, rva 0x4c04e0): mov rcx,[country+0xfa8]; call 0xeed1d0 (a tree at +0x58 keyed by specialization, value int32/10000). No save value pairs with a pointer: it stays unconfirmed and no view reads it. |
| country (CCountry) | projects | - | unknown | The program status is [country+0xfa8] (see program_status). Where its project list sits is not derived. |
| operation (COperationInstance) | id | - | unknown | not derived |
| operation (COperationInstance) | duration_days | - | unknown | not derived |
| operation (COperationInstance) | target | - | unknown | not derived |
| operation (COperationInstance) | state | 0x80 (i32) | unconfirmed | low: CIsRunningOperation tests cmp dword [op+0x80],0 (non-zero = running). The save has no number to pair it with, so the calibration cannot confirm it. |
| timed_decision (CTimedDecision) | days_left | 0x18 (i32) | unconfirmed | high: CAddDaysMissionTimeoutEffect calls 0x76f6e0 on the list entry: add dword [rcx+0x18],edx. |
| timed_decision (CTimedDecision) | state | 0x1c (i32) | unconfirmed | medium: CHasActiveTimedDecisionTrigger (slot 22, rva 0x3f1730) calls 0x77b920: finds the entry, then cmp dword [rax+0x1c],0; sete al. |
| timed_decision (CTimedDecision) | name | - | unknown | not derived: the entry's first virtual call returns its decision; the calibration looks for a pointer to a CDecision and the name inside it |
| land_combat (CLandCombat) | id | - | unknown | not derived |
| land_combat (CLandCombat) | province | - | unknown | not derived |
| land_combat (CLandCombat) | duration_hours | - | unknown | not derived |
| land_combat (CLandCombat) | attacker | - | unknown | not derived |
| land_combat (CLandCombat) | defender | - | unknown | not derived |
| land_combat (CLandCombat) | phase | 0xd0 (i32) | unconfirmed | low: CCombatPhaseTrigger (slot 22, rva 0x493590): cmp [combat+0xd0],[trigger+0x58] on the combat of the scoped unit, after a virtual call that returns 1 for the kind it accepts. No save value: not confirmable by the calibration. |
| land_combat (CLandCombat) | progress | - | unknown | not derived, and a land battle's balance is not in the save: it needs a reading of the screen to learn |
| unit (CUnit) | id | - | unknown | not derived |
| unit (CUnit) | owner | - | unknown | not derived |
| unit (CUnit) | province | - | unknown | not derived |
| unit (CUnit) | supply_ratio | - | unknown | not derived |
| unit (CUnit) | organisation | - | unknown | not derived |
| project (NProject::CProject) | id | - | unknown | not derived |
| project (NProject::CProject) | progress | - | unknown | not derived |
| project (NProject::CProject) | phase_progress | - | unknown | not derived |

**Not reached.** Supply per state or province: the save writes no supply value per state or
province, so the calibration has nothing to check a candidate against; `CSupplySystem` and
`CCountrySupplySystem` are the classes to learn from the supply map mode in a later rehearsal. A land
battle's balance (the bubble's number) is not in the save either. An operation's `state` and a
battle's `phase` have derived offsets and no save value, so they stay unconfirmed and no look shows
them. Naval and air battles, fleets and wings are not in the table yet.

**The calibration** (`scripts/memcal.py`, `memcal.py`) is what confirms. With the game paused and a
text save written at that paused moment:

1. it pairs objects with the save's records: countries by tag index in the root's table (trying
   whether the save's first country has index 1 or 0), operations, battles, divisions and projects
   by id (the id's own offset is the one where every id of the save turns up in exactly one object),
   timed decisions by their place in the list;
2. for each field it checks the derived offset on every paired object; where there is none, or it
   disagrees, it searches the object (and one pointer further where the table says through which
   class) for an offset and encoding at which all agree;
3. it looks for the list that holds a scanned class's objects in the holder objects the table
   names, and counts scanned objects the save does not have;
4. it writes each status with its evidence. A field with fewer than three distinct values, or with
   several fitting offsets, stays a candidate and keeps its candidates; a second round at another
   paused moment (another save date: the same save is refused) narrows them. Several offsets that
   still fit are settled only by a round that brings three values the earlier rounds did not have;
   repeating a round on a game that has not moved adds nothing. Evidence belongs to one offset: a
   field that moves to another offset, or was refuted, starts again from this round. A stray object
   in any round keeps a scanned list out.

It refuses to run on a game that is not paused (political power read twice, 1.5 s apart, must not
move) and on a table for another build; `--rebase` moves the table to an updated executable (new
vtable RVAs from the RTTI, every offset back to unconfirmed, then re-checked or searched).
`--census` only counts objects per class. The steps for the rig are in docs/rehearsal10.md.

## Under a clock hold

With `--clock harness` the game is paused while a country decides, and a paused game answers no
live look. A look a person's question or the model asks for then lets the game run for the hours
it needs (a peek, at most 3 s, 8 s in any 5 minutes), and one that still cannot be live answers
from the newest save and says so with its date. The rules and the rig's numbers are in
[play-ai.md](play-ai.md#the-game-clock) (#545).

### How long a look may wait (#614)

Rehearsal 10: a chat turn's looks took 214 to 716 s. The live post was not the wait (an
unanswered one is retracted after 2 to 3 s, `PEEK_POST_TIMEOUT_S` / `POST_TIMEOUT_S`): the
save screen behind a look that could not be live was, because rendering it reads the save or
waits for a read in progress. Every wait is now bounded:

| constant | seconds | what it bounds |
|---|---|---|
| `world_sight.FALLBACK_WAIT_S` | 3 | the save screens of one look. A screen not ready is rendered on for a later look; this one gets the last one rendered, with that save's date, or says the save was not read in time |
| `world_sight.LOCK_WAIT_S` | 4 | waiting for the channel while another post (an order) holds it |
| `prelook.TURN_LOOKS_CAP_S` | 10 | all the looks before one chat turn together; what is not back is reported as not looked at |

When a peek is shut (its watchdog, or no game time left), a look no longer waits out
`PEEK_WAIT_S` for the clock to move: it falls back at once.

### Whose turn it is on the channel (#1624)

A country has one mailbox and the game takes one post from it each game hour, so everything a
responder sends stands in one line: the orders, the watch list's looks, the poll that follows
the log, and the looks somebody waits for (the model's `look view=now`, the looks made for a
turn). The line had no order. In the live run U1599A a look stood behind one to seven other
posts of its own country, 3 to 10 s, and 47 of 75 turns had their looks cut at the 10 s cap.

The line now has one (`chanturn.TurnLock`, which is `memchannel.Session.lock`):

* A look somebody waits for goes ahead of every background post (the watch list, the poll, the
  queue's probes and standing answers) and of every order that asks for the channel after the
  look began. The questions of one look, and the looks of one turn, are answered back to back.
* A look never goes ahead of an order that asked for the channel before the look began, and
  orders are served in the order they asked. The live queue's own order is unchanged.
* The front orders and urgent orders given before a look are the queue's next posts. The look
  lets them be run first, for `world_sight.ORDERS_FIRST_S` from its beginning at the most.
* An order given before a look that the game had not run when the look's first question was
  answered is named in the answer (`orders_on_their_way`, right after `as_of`) and in the
  turn's prompt, so the look is not read as what that order did. A look does go ahead of the
  orders that wait deep in the queue: in U1599A 41 of 75 turns began their looks with orders
  still waiting, in backlogs that took 30 to 120 s to go out.
* A background post that has waited `chanturn.AGED_S` goes ahead of the orders, never of a
  look.

| constant | seconds | what it bounds |
|---|---|---|
| `chanturn.BACK_S` | 0.1 | how long the free turn is kept for the next question of the same look |
| `chanturn.AGED_S` | 2 | how long a background post waits behind orders |
| `world_sight.ORDERS_FIRST_S` | 2 | how long a look waits for earlier front and urgent orders to be run |
| `clock.PEEK_LOCK_WAIT_S` | 3 | how long a look waits at the clock: for the hold folder's lock, or behind another look of its country |
| `clock.KEEP_LOCK_WAIT_S` | 0.5 | the same for a peek's `keep` |

A look's question and the read of its answer are one hold of the channel, and a look that could
not have the channel says that ("the live channel was busy with another post for 4 s"). With no
country deciding, a look takes no lock of the hold folder. The memory calls of a post that move
a few bytes keep the interpreter (Windows), and a post's journal rows are one write. A look of
2 s or more says in the log where its seconds went (`look now: where its ... s went:`), and so
does a turn's `looks` line.

`python scripts/look_counts.py <run folder>` counts a run's looks per seat: the model's looks
over 10 s, the turns whose looks told the model that something could not be looked at, and how
many of those were cut at the cap. U1599A: 15 looks over 10 s, 53 of 75 turns told of a miss
(speak turns 21 of 25, chat turns 32 of 50), 47 cut.

What this costs the heavy jobs (a tree build, a save pass, the pages): while a look somebody
waits for is answered they stand still, at their pauses and when they ask for a turn
(`heavy.urgent`: the model's own looks since #1572, the looks made for a turn since #1624). One
look holds them for `heavy.URGENT_S`, 3 s, at the most, and for as long as it takes when it is
answered sooner.

| looks | the most they hold a heavy job up |
|---|---|
| the looks before a turn: four at the most (up to eight states in one look, three countries) | 12 s a turn |
| the looks a turn's drafted lines need: they share `prelook.CHECK_LOOKS_CAP_S`, 4 s, and the last one started can be out 3 s past that | 7 s a turn |
| a look the model makes | 3 s a look |

So a turn's own looks hold a job up for 19 s at the most, and that takes every one of them to
be out for 3 s or more, which is a look that waits for the save's screen (a game that is not
live) or for a game that does not answer. Looks answered in under a second hold the jobs for 1
to 4 s a turn. At U1599A's 12 to 27 turns with looks a seat in the hour the bound is 228 to 513
s of the hour per seat, and looks of a second each would make it 12 to 108 s.

What it was in a run is in each seat's log (#1630). The turns line (`heavy turns since the last line:
...`, once a minute in which a job waited) ends with `jobs stood still for looks <N> times, <S> s
since the start (<T> s of them for a turn's looks)`: every second a job stood still at a pause
for a look, or was next for a free turn and kept from it by one, since the responder's process
began. The seconds are each job's, so two jobs that stood at once count twice; two looks at once
count for the one that began first. `look_counts.py` prints the last of these per seat, added up
over the responder's starts, on the line below its table.

### A look of the own country and the read of a new save (#949)

The own country's screens come from the picture `world.WorldObserver` holds of the newest save.
Every look went through its `refresh`, which holds one lock for as long as a save's parse. So
once a game month a look that came while the watch read the autosave waited for the parse, and
one that came after the game wrote the save and before the watch read it parsed the save in its
own thread (live sessions B1 and B2, 12-27: a fifth of GER's looks took 5 s or more).

While the sight's watch polls the save folder (`WorldWatch.polling`), a new save is the watch's
to read, and a look answers from the picture held (`OwnView.query` through
`WorldObserver.look`): no wait for the read, no read of its own. Its result's `save_date` is the
save of that picture, which between the own reader taking a save and the watch publishing it is
not the watch's. The new picture goes in whole: the world, the front history, the intel ledger
and the save's key together, with no such look running across that moment (the swap waits for
the looks under way, at most `world.SWAP_PATIENCE_S`, 5 s, and a look that comes during it waits
for it). The front history is no longer changed in place for that reason: a tree page or a look
that holds its lists goes on with them as they were.

Three cases go through the lock as before: no picture yet; a last read that failed on a file the
game still held, which the next look tries again (#722); a picture that no longer fits the
campaign, which is dropped, and a save that fits read. Without a polling watch (a one-off
reader, the plan's first read) every look reads as before.

### What a look still waits for while a save is read (#957)

A look that no longer waits for the read still shares the interpreter lock with it. It lets go
of the lock about 25 times (the live view's poll of game.log) and gets it back when the reading
thread gives it up: after the interpreter's 5 ms switch interval when that thread runs Python
code, and after the end of the call when it is inside one long call. Three of those calls ran
over the whole save or over everything the process holds:

- **Full passes of the garbage collector.** A responder that has read its first save holds some
  400,000 container objects for good (the map, the names, the game's catalogues, the sight),
  and each full pass walked them all: 0.4 s, two or three times per save read. A started sight
  now sets what its process holds aside from those passes once, after its first save read and
  that read's screens (`GameSight._settle`, `longlived.settle`, which is `gc.freeze()` after
  one collection). A full pass then walks what was made since: 0.03 to 0.15 s. Nothing is kept
  alive by it; an object set aside is freed when its last reference goes. `HOI4_GC_SETTLE=0`
  leaves the collector as it is, and so do a sight that was never started and the tests.
  What is set aside must not later become garbage that only the collector can free, because
  the collector no longer looks there. The replay had one such ring: a save's two brace
  indexes (one for each text of the same bytes) held each other, with the save's bytes and
  184 MB of arrays behind them. An index now holds the one it made, and that one knows its
  maker weakly (`saveindex.Index.twin`), so both go when the save's texts go.
- **The decode of the save's text** (`savegame.read_text`, and the plugin views' own text in
  `WorldWatch.save_text`) and **the marks of the brace index** (`saveindex.build`). Each is now
  done 4 MB at a time (`saveindex.pieces`, cut after a line feed, so no CRLF pair and no UTF-8
  sequence lies across two pieces): the same text and the same index, with the lock let go
  between the pieces.

What is left of that kind is in #957's table: `war_opponents`, `leader_skills` and
`losses.read`, which the save worker (#930) takes out of the responder with the rest of the own
country's read, and the three block parses of `industry_save`, which are gone (below).

### The responder's own part of a save pass (#962)

With the worker on, what the responder still does itself for a new save is the watch's own
part of the pass: the government hooks and the pages of the tree that read the save's text.
Three readers were most of it, and each now gives the result it gave with less work:

- **The industry of the own country** (`industry_save.read`) parsed the `equipments`, `states`
  and `provinces` blocks whole, 15 MB of a 1941 save, to keep the designs' names, the own
  states and the buildings; the parse of `equipments` was the longest single call left in the
  pass. The blocks are containers of entries, and the save's brace index names them without a
  parse (`industry_save.entries`). A state that does not name the country is not parsed; a
  design or a province whose text was read in the save before is not parsed again (a design
  does not change once made, a province's buildings seldom do). When the entries cannot be
  named for certain (no index, or anything in the block besides entries one tab in) the block
  is parsed whole, as before.
- **The peace page's facts** (`peace.read_save`) stepped through each war a character at a time
  and ran four searches of the whole text through the patterns' own search. A block is now cut
  by a count from brace to brace, and a pattern whose every match begins with a fixed string is
  tried only where `str.find` finds that string (`peace._from`).
- **Which lines begin with an indentation** (`saveindex.Index.lines`) was worked out for each
  text of a save, and a responder holds two (the readers', CRLF made LF, and the plugin
  views', CRLF kept). The bytes say which lines they are, so an index and its twin work it out
  once between them.

### The production ledger takes the watch's read (#973)

Every responder keeps a production ledger (`prod_ledger.Ledger`, #570), and the ledger read each
new save itself, on a thread of the responder: the file decoded a second time in one piece, and
`industry_save.read` on a text with no index of its braces, so the three blocks were parsed
whole. 4.4 s of the responder's CPU for a 1941 save and stretches of up to 1.2 s in which no
other thread ran, for every save. No replay showed it, because the replays drive a sight and
its looks and no `Responder`.

The watch of the same responder has read that save by then, and its pass has read the
country's industry from it for the government header (`production.industry_line`). So with a
watch reading the save folder for the ledger's country (`prod_ledger.watched`, given to the
ledger as `held_fn`) the ledger takes that industry and reads no file: 0.2 s, most of it
`prodcmd.whole`'s two counts over the text.

- Which save the ledger wants is still its own `save_fn`'s to say (`world.newest_save` with the
  game's date), so a save of another campaign or of a timeline the game has left is not taken
  because the watch happens to hold it.
- A save the watch has not read yet is looked for again 5 s later (`WATCH_POLL_S`): a look is a
  few file heads and no read. A watch that is one save behind at every look still gives the
  ledger each save it looked for, one look late.
- A save the watch has still not read 180 s after the ledger first saw it (`WATCH_WAIT_S`: a
  watch that cannot read it, or has stopped) is read by the ledger itself, as before. So is
  every save when the sight has no watch reading the folder, or the watch is another country's.
- A save the ledger's own read left (not text, or not whole by `prodcmd.whole`) is left on
  this path too.

### The first read after a start (#1005)

A responder's first read of a save did work that no later read does: it cut the game's own
files, which are the same files from one start to the next. Every focus file twice
(`focus_info.raw` for each focus's reward, condition and bypass, and `pathchoice._focus_blocks`,
a second parse of what the index had parsed already), every ideas file and dynamic modifier
(`spirits._ideas`), every decisions file (`dlc_page.mission_ids`), the division names
(`DivisionNames.from_playset`), the strategic regions four times over (`regions.read_regions`)
and the English text twice (`pathchoice._all_localisation`, `savescan._all_loc`). On the game's
own files with no mod that is 7 to 12 s of the responder's CPU, in calls that keep the
interpreter for seconds at a time, at the moment a person waits for the country's first answer
after a restart.

Each of these is a loop over files whose body is a function of one file's text. So each
file's part is kept in the generated-files cache (`gencache.of_files`, #823): one bundle per
kind of result, keyed by the file's path, size and time and by the harness's own code. A start
with nothing changed opens none of those files and takes 0.7 to 1.0 s for the same calls. The
whole first read of a 1941 save by a restarted GER responder went from 13.1 to 13.8 s of its
CPU to 7.4 s on a quiet PC, and from 34 to 36 s to 17 to 18 s on a PC with every core busy:
from the cost of about four later reads to about two. SOV and ENG keep that proportion.

- A file that changed, or is new to the playset, is read again, and no other.
- A file that cannot be read is handled as it was: left out by the readers that left it out,
  an error from the three that never did (the division names, the regions and the path
  choice's text). Nothing of it is kept, so the next start tries it again.
- One case differs, by design. A file that is as an earlier start found it (its size and its
  time) is answered for without being opened, so it does not matter for that start whether
  another program holds it at that moment.
- A file that is written anew at each start has a new time each time, so it is read at each
  start. The bridge mod's own files are written so (the install writes them whether or not
  their text changed); they count only for an index whose playset has the bridge mod in it,
  where one steered country's focus file costs 0.05 to 0.15 s.
- The bundles of the game's own files are 24 MB on disk (the English text is 15 MB of it),
  under the cache's own cap, and a process holds the ones it loaded.
- `HOI4_GENCACHE=0` reads every file at every start, as before.

What a first read still does that a later one does not is in #1038: the interface layout,
the industrial organisations, the research tree and the unit catalogue are read once per
process in the same way and are not kept yet. A new reader that loops over the game's files
should go through `gencache.of_files` from the start, or every start pays for it.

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
