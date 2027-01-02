# The world file: everything a player can see, as files an LLM reads in parts

Status: design plus a working prototype (`src/hoi4_harness/world_file.py`, `tests/test_world_file.py`).
Nothing existing was changed. The sample in `docs/world-file-sample/` was built from a real
single-player game (person on GER, LLM on SOV, HOI4 1.20.2) on 2026-12-16.

The requirement list is the SEE items of [player-surface-checklist.md](player-surface-checklist.md)
(147 of them). Section 6 maps every one.

## 1. What the model gets today, and what is wrong with it

`baked.chat_once`, `speak_up` and `make_plan` (through `ask_looking`) give the model:

1. The plan and the live state (`LiveView.text`, the log reader's `render_full`).
2. `WorldWatch.text`: `world_public.government` + `OwnView.brief` + `world_public.brief`, one block
   of prose. Measured on the sample game: 15,847 characters, about 4,000 tokens, sent whole on
   every call.
3. Up to 4 rounds of 6 `look` views, answered as JSON from the newest save. Everything looked at is
   cut to 40,000 characters. Measured view sizes: `economy` 44,287 characters (438 trade routes),
   `odds` 39,580, `divisions` 28,750, `occupation` 11,706. One look at `economy` already
   overflows the cut.

Four things are missing:

- **No table of contents.** The model has a list of view names, not what is in each, how big it
  is, how old it is, or whether it changed.
- **No "what changed".** `WorldWatch.news` diffs the public facts of two saves, and `GameNews`
  reports wars, focus changes and volunteers. Nothing says "the save still shows a civil war that
  the log says ended yesterday".
- **No search.** A model that wants to know who holds Sudetenland has no view to ask.
- **Most of the world is one list.** `world_public.brief` prints at most 120 facts as sentences.
  There is no line per country, and no page for a country outside the 16 the save reader parses.

## 2. Layout

One folder per LLM country, by default `<run_dir>/world/`. Markdown, UTF-8, LF. Many small files
and one index, not one large file. A single file was rejected for three reasons: the model
would have to be sent all of it (53,000 tokens on the sample) or the harness would have to cut it
anyway; one atomic rewrite per week would touch 200 KB to change four lines; and "what changed
since you looked" is naturally a per-file mark.

```
INDEX.md                 read first; always in the prompt (budget 9,000 characters)
you/now.md               top bar, focus, research, resources, equipment gap, wars      LOG
you/brief.md             the existing one-page brief (WorldObserver.brief_lines)       SAVE
you/politics.md          parties, leaders, elections, laws, advisors, spirits          SAVE
you/research.md          focus, research slots, doctrines, decisions                   SAVE
you/economy.md           factories, lines, stockpile, need, resources, fuel, designs   SAVE+LOG
you/army.md              templates, divisions by state, worst-off divisions, generals  SAVE
you/fronts.md            fronts, battles, odds, pockets, borders, supply               SAVE
you/navy-air.md          task forces and wings                                         SAVE
you/intel.md             agency, networks, the intel ledger for every country          SAVE+LOG
you/projects.md          special projects, facilities, scientists                      SAVE
you/occupation.md        resistance, compliance, land lost, victory points             SAVE+LOG
you/diplomacy.md         own wars, treaties, opinions, war goals, own faction          SAVE
world/wars.md            every war as two sides, civil wars, war news since the save   SAVE+LOG
world/treaties.md        guarantees, pacts, subjects, access, embargoes, volunteers    SAVE
world/factions.md        every faction; goals and rules of yours and the person's      SAVE
world/tension.md         tension percent (log) and who raised it (save)                SAVE+LOG
world/countries.md       one line per country on the map                               SAVE
world/map.md             states held by someone other than their owner                 SAVE
countries/<TAG>.md       one page per country on the map (98 in the sample)            SAVE+LOG
events.md                the message feed from the log; event windows from the save    LOG+SAVE
changes.md               every fact that changed between two builds, newest first      BUILD
.state.json              the builder's memory (facts, change log, read marks)
```

### The index

`INDEX.md` is the only file the model always receives. In order:

1. **Who and when.** "you play Russia (SOV); a person plays Germany (GER)", the build number, the
   game date.
2. **Freshness**, in one sentence: how far the log reaches, which save the save sections are and
   how many days old it is, that the log wins where they disagree, and that foreign numbers are
   intel-banded.
3. **Now**: the first lines of `you/now.md` (the top bar).
4. **Alerts**: what the game's alert strip would show, as far as the readers know it (section 6,
   area 1), plus anything the log knows that the save contradicts (a war that ended, a country
   annexed, a new war).
5. **Changed since you last looked**: up to 24 entries of the change log since the read mark,
   wars and governments first, at most 4 per file (12 for the event feed), with the count of the
   rest.
6. **Files**: one line per file: path, what is in it, source and date, size in tokens, and `*`
   when its content changed since the read mark.
7. **Countries**: one line for each country that matters to the reader (the person, enemies,
   neighbours, faction partners, the seven majors): ideology, faction, "AT WAR WITH YOU", army
   as intel shows it. Every other tag is listed by tag only.
8. **How to look**: the three new views (section 5).

### Each file

The first two lines are the same everywhere:

```
# Economy and production
source: save+log | as of 1938-06-01 (resources and equipment need: log 1938-06-19) | file: you/economy.md
```

Then compact lines. A view's answer is rendered by one generic function (`render`): `key: value`
for a scalar, one line per list entry, two spaces of nesting, lists cut at a cap with the count of
the rest, state ids turned into names. Dense lists use tags (`- FRA: BEL, CZE, ROM, YUG`), with
the names in `world/countries.md`; a civil-war side is always written with its origin
(`D07(SOV rebels)`). Wars are grouped into two sides per connected group of war relations
(`CHI, GDC, GXC, NXM, SHX, SIC, XIC vs JAP, MAN (since 1937-07-04)`), which is 7 lines where
`world_public.facts` needs 17 sentences.

### Country pages and the one-table view

`world/countries.md` answers "every country's industry and army" in one read: one line per
country with ideology, faction, overlord, wars, divisions, factories civ/mil/dock, states owned
and controlled, and current focus. 98 lines, 2,400 tokens.

`countries/<TAG>.md` has public facts first (ideology, faction, wars, focus tree progress, every
public fact that names it, the states it owns, what of its land others hold), then what the
reader's intel shows. For the 16 countries `world.read_world` parses (the reader, the person,
enemies, neighbours, faction partners) the page adds politics, stockpile, navy, air and treaties
from the existing views. For the rest it says in one line that they were not read in detail.
Median page 1,090 characters; a detailed page up to 3,800.

### Size, measured on the sample (4 characters per token)

| part | files | characters | ~tokens |
|---|---|---|---|
| `INDEX.md` | 1 | 8,624 | 2,160 |
| `you/` | 12 | 45,784 | 11,450 |
| `world/` | 6 | 14,324 | 3,580 |
| `events.md`, `changes.md` | 2 | 18,841 | 4,710 |
| `countries/` | 98 | 125,059 | 31,270 |
| **all** | **119** | **212,632** | **53,160** |

213 KB on disk. The largest file is `you/army.md` (13,202 characters, two pages). The estimate of
4 characters per token is rough: tag-and-number lines run nearer 3, prose nearer 4.5. Nothing in
the design depends on it.

Budgets the code enforces: the index is cut at 9,000 characters; a file is served in pages of
12,000 characters so three fit under `ask_looking`'s 40,000-character cut; lists inside a file are
capped (25 to 60 entries) and say how many were left out.

## 3. Freshness

Two sources, two clocks. Every file names both.

| source | written by the game | reaches the file | sections |
|---|---|---|---|
| game.log, LLM Bridge lines | daily or weekly (`cadence.py`) | within one poll (20 s) | `you/now.md`, `events.md`, tension percent, resource and equipment-need lines, the intel ledger's `(log)` lines, "since the save" in `world/wars.md` |
| the text autosave | on the 1st of each month | 40 to 80 s after the game finishes writing it | everything else |
| the game's files | never change in a session | read once | names of countries, states, events |

Rules the builder follows:

- A file's `as of` is the game date of its data, not the time it was written. A mixed file gives
  both.
- The index says how many days old the save is. In the sample's first build the log was at
  1938-01-27 and the save at 1938-01-01: the save sections showed a civil war with 12 enemy
  divisions in contact, and the log had "SOV annexed D07" on 01-26. The index's Alerts carried
  that line and `world/wars.md` listed it under "Since the save: the lists above do not have
  these yet".
- The save is only read in the version `WorldObserver` accepted. The game overwrites
  `autosave.hoi4` in place, and `world.newest_save` refuses a save dated more than
  `LOG_LAG_DAYS` after the last log line, so the file on disk can be newer than the picture. The
  public half waits for the same version, so one build never mixes two saves.
- A file whose text did not change is not rewritten, so its modification time is the last time
  its content changed.

## 4. Changes since the last look

Each section declares **facts**: a label that exists (`law civilian_economy`, `war between Japan
(JAP) and China (CHI)`, `Slovakia (SLO) exists`) or a label with a reading (`national focus`,
`states owned by Poland (POL)`, `fuel stock`). On each build the facts of each file are compared
with the last build's:

- a label that appeared: `new: ...`; one that disappeared: `ended: ...`;
- a reading that moved: `label: old -> new`. A number has a tolerance (stability 3 points, manpower
  15%, divisions 5%). Inside it nothing is reported and the old value is kept, so a slow drift
  is reported once it adds up.

Log events are added as they arrive, de-duplicated by date, kind and text, and a run of the same
thing on one day is folded: the peace that ended the sample's civil war is one line, "SOV took
control from D07 (90 states: Altai Krai, Leningrad, Murmansk, Arkhangelsk, +86 more)", not 90.

Every entry has the game date of its source (the log's day, or the save's date for a save fact),
its source, and its file. `changes.md` is the whole log, newest first, 1,500 entries kept.

The first build is the baseline and reports nothing. A section whose source is missing (no save
yet) keeps its old facts instead of reporting everything as ended.

**The read mark.** `WorldFile.mark_read()` records the last change the model was shown and the
content hash of every file. The index's "Changed since you last looked" and the `*` marks are
relative to it. The consumer calls it after a model call that carried the index. In the sample
the model "looked" at 1938-01-27 and next at 1938-06-23: 152 entries, of which the index shows
24 (the civil war ending, four annexations, ruling parties changing, ships 43 -> 59, planes
379 -> 1154) and names `changes.md` for the other 128.

## 5. How the model reads it

Index always, files on demand. The whole tree is never sent.

`WorldFile.text()` returns the index: it goes where `WorldWatch.text` goes today (the `world`
argument of `chat_once`, `speak_up`, `make_plan`). `WorldFile.lookup(view, id)` has the signature
`ask_looking` already calls, and adds:

| look | answer |
|---|---|
| `{"view": "file", "id": "you/economy.md"}` | that file; a long one in pages (`"id": "you/army.md#2"`) |
| `{"view": "file", "id": "GER"}` (or `"germany"`, or `"economy"`) | the country page, or the file with that name |
| `{"view": "find", "id": "Sudetenland"}` | up to 40 `path:line: text` hits across every file |
| `{"view": "changes"}` | the change log |
| any other view | passed to the existing lookup (`WorldWatch.query`), so `divisions`, `odds`, `state id=...`, `public id=TAG` still work |

Cost per call on the sample: the index is about 2,160 tokens against 3,960 for today's context,
and it also lists the changes and every file. A look at the economy is 2,400 tokens of text
against 44,000 characters of JSON that is cut before the model reads the end of it.

### Wiring (not done here: it touches `baked.py` and `cli.py`)

In `cmd_baked` and `game_context`, after the `WorldWatch` is built:

```python
from .world_file import WorldFile
files = WorldFile(run_dir / "world", tag, player, save_dir=user / "save games",
                  log_path=game_log, game_dir=Path(args.game_dir), index=channel.index,
                  run_dir=run_dir, fallback=watch.query).start()
# then: world=files.text() or watch.text, lookup=files.lookup; files.mark_read() after each reply
```

and one sentence in `baked.LOOK_VIEWS` naming `file`, `find` and `changes` (until then the
index's last section teaches them, which is why it is in the index). `WorldWatch` stays as the
fallback for the old views. `WorldFile` builds its own `WorldObserver`; sharing `OwnView`'s
would save the second parse of the save and is the first thing to do when wiring it.

What it replaces: `WorldWatch.text` as the context. What it adds: the index, per-country pages,
search, the change log, the read mark. What it leaves alone: the plan, the chat, `GameNews`
(whose notes become redundant with the index's change list, but they also decide when to speak).

It can also run by itself, which is how the sample was made:

```
python -m hoi4_harness.world_file --tag SOV --player GER --out runs/baked-sov/world \
    --game-dir "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV" --watch 20
```

## 6. The checklist's SEE items

F = in the file. P = partly; the note says what is missing. R = a definition, not world state:
it stays in `baked.reference` (the sheet in the system prompt). N = not in the file; the note says
why. "new reader" means the save has it and nothing parses it; "not saved" means only a new mod
log line can supply it.

| # | SEE item | | where, or why not |
|---|---|---|---|
| 1.1 | Political power stock | F | `you/now.md` (log), `you/economy.md` (save) |
| 1.2 | PP daily gain and breakdown | P | `now`: net per day over 30 days from the log. The breakdown is not saved |
| 1.3 | Stability and war support | F | `now` |
| 1.4 | Stability and war support breakdown | N | new reader (`being_bombed_support_penalty` and the like) |
| 1.5 | Manpower available | F | `now` |
| 1.6 | Manpower breakdown | P | `economy`: available and not yet recruitable. In training and deployed: new reader |
| 1.7 | Factory counts | F | `now` |
| 1.8 | Civilian factories free vs committed | P | `now`: the trade share. Consumer goods and construction split: not saved |
| 1.9 | Fuel stock and capacity | F | `economy` |
| 1.10 | Logistics fulfilment | P | `fronts`, Supply: trucks held and wanted. Trains and the ratio: new reader |
| 1.11 | Convoys | F | `economy` |
| 1.12 | Command power | F | `economy` |
| 1.13 | Army, navy, air experience | F | `army`, Templates |
| 1.14 | Nuclear bombs | F | `economy` |
| 1.15 | World tension percent | F | `now`, `world/tension.md` (log) |
| 1.16 | World tension contributors | F | `world/tension.md` |
| 1.17 | Alerts strip | P | index Alerts: no focus, idle research slot, equipment short, low supply, cut-off divisions, surrender progress, the save contradicted by the log. Idle factories, unused XP, decision available, army without commander: not derived |
| 1.18 | Message log | P | `events.md`: states changing hands, wars, capitulations, annexations, landings, nukes, captured operatives, party changes, focus, research and construction done. Unit arrivals and battle results are not logged |
| 1.19 | Date | F | index |
| 2.1 | Owner and controller of any state | F | country pages (states owned, held by others), `world/map.md`, `find` by state name |
| 2.2 | Border states: holder and terrain | F | `fronts` |
| 2.3 | Terrain of any province | N | the map layer has it; only border states and battle provinces print it |
| 2.4 | Rivers, straits, crossings | P | `fronts`, odds: "every approach crosses a river". No river map |
| 2.5 | Ideology of every country | F | `world/countries.md` |
| 2.6 | Diplomacy map mode | F | country page (public facts), `world/treaties.md` |
| 2.7 | Factions map mode | F | `world/factions.md` |
| 2.8 | Resistance and compliance | F | `you/occupation.md` |
| 2.9 | Resources of each state | N | new reader (`states.<id>.resources`) |
| 2.10 | Population per state | N | `StatePicture.manpower` is read; no view prints it |
| 2.11 | Infrastructure and railways (own) | F | `fronts`, Supply |
| 2.12 | Supply per province | N | not saved |
| 2.13 | Strategic navy map mode | N | new reader (`strategic_navy`) |
| 2.14 | Air superiority per region | F | `you/brief.md` (an estimate, as in the reader) |
| 2.15 | Operatives map mode | F | `you/intel.md`, networks |
| 2.16 | Weather | N | new reader for temperature; weather events not saved |
| 2.17 | State details | N | new reader (category, slots, cores, DMZ) |
| 2.18 | Victory points | F | `occupation`, `brief` |
| 3.1 | Own divisions | F | `army`: by state, and the 25 worst; the rest through `view=divisions` |
| 3.2 | Own battles | F | `fronts`, Battles |
| 3.3 | Battle odds and combat detail | F | `fronts`: best approach per sector, tactics and damage per battle |
| 3.4 | Enemy divisions in contact | F | `army` ("facing"), the enemy's page |
| 3.5 | Foreign army size and templates at intel | F | `world/countries.md` and every page: a range or unknown from the ledger; templates when the intel is exact |
| 3.6 | Encirclements and pockets | F | `fronts`, Pockets |
| 3.7 | How the front moved | F | `fronts` (front report across saves), `changes.md` (states changing hands, from the log) |
| 3.8 | Naval and air losses | F | `brief` (printed when there are any) |
| 3.9 | Land combat history | N | new reader (`combat_data_entry`) |
| 4.1 | Ruling party, popularities, leaders | F | `politics` |
| 4.2 | Elections | F | `politics` |
| 4.3 | Laws in force | F | `politics` |
| 4.4 | Law ids that can be taken | R | |
| 4.5 | Hired advisors | F | `politics` |
| 4.6 | Advisors that can be hired | R | |
| 4.7 | National spirits: effects and days left | P | ids only |
| 4.8 | Country leader and traits | P | party leaders by name; traits: new reader |
| 4.9 | Balance of power | N | new reader (`power_balance`) |
| 4.10 | Foreign ruling party | F | `world/countries.md` |
| 4.11 | Foreign popularities, laws, advisors at intel | P | the 16 detailed pages; other countries are not parsed |
| 5.1 | Focus tree | R | |
| 5.2 | Current focus, progress, completed | F | `research`, `now` |
| 5.3 | Exclusive branches, conditions, bypasses | N | definitions the sheet does not carry yet |
| 5.4 | What each focus gives | N | same |
| 5.5 | The other player's focus | F | every country's page and its line in `world/countries.md` |
| 5.6 | Continuous focuses | N | new reader |
| 6.1 | Decision ids | R | |
| 6.2 | Active timed and available targeted decisions | F | `research` |
| 6.3 | Decisions available now, cost, cooldown | N | needs a script probe |
| 6.4 | Active missions and deadlines | P | `research`: timed entries with days left; not told apart from decisions |
| 7.1 | Events the country receives | P | `events.md`: fire-once events since the previous save and those scheduled, with titles. Not the option taken, and repeatable events are not in `fired_event_names` |
| 7.2 | News events | P | same source and limit |
| 8.1 | Research slots | F | `research`, `now` |
| 8.2 | Technology ids | R | |
| 8.3 | Tech tree shape, days left | N | definitions; days left not saved |
| 8.4 | Research bonuses held | N | new reader |
| 8.5 | Doctrines | F | `research` |
| 8.6 | Generals and admirals | F | `army`, Commanders |
| 8.7 | Army, navy, air spirits | N | new reader |
| 8.8 | Preferred tactic | N | new reader |
| 9.1 | Production lines | F | `economy` |
| 9.2 | Efficiency, output, shortfall, priority, MIO per line | N | new reader (`military_lines[]`) |
| 9.3 | Stockpile and equipment in service | F | `economy` |
| 9.4 | Equipment need against stock | F | `economy`, `now` (log) |
| 9.5 | Production licences | N | new reader |
| 10.1 | Construction queue | N | new reader. `events.md` has completions only |
| 10.2 | Buildings and free slots per state | N | new reader |
| 10.3 | States owned at the start | R | the page of the reader's country lists the states it owns now |
| 11.1 | Own trade routes | F | `economy`, counted by partner and direction |
| 11.2 | Resource balance per resource | F | `economy`, `now` (log) |
| 11.3 | Possible trade partners | N | needs 2.9 |
| 12.1 | Market offers and contracts | N | new reader (`equipment_market`) |
| 13.1 | Hubs, railways, trucks, low supply | F | `fronts`, Supply |
| 13.2 | Fuel | F | `economy`, and the trend in `brief` |
| 13.3 | Trains | P | trains lost; count and wanted: new reader |
| 13.4 | Stockpile history graphs | N | undecoded in the save. `changes.md` is the file's own history |
| 14.1 | Training queue | N | new reader (`deployment`) |
| 15.1 | Own templates | F | `army` |
| 15.2 | Template stats | P | combat width only |
| 15.3 | Battalion and equipment ids | R | |
| 15.4 | Own equipment variants | P | `economy`, designs: modules and upgrades; no stats |
| 15.5 | MIOs | P | names only |
| 16.1 | Own armies, fronts, battle plans | N | new reader (`theatres`) |
| 16.2 | Planning bonus per army | N | not saved |
| 17.1 | Own fleets | F | `navy-air` |
| 17.2 | Foreign fleets at intel | P | the 16 detailed pages |
| 17.3 | Naval superiority, invasion capacity | N | new reader |
| 18.1 | Own air wings | F | `navy-air` |
| 18.2 | Air base overload | F | `brief` |
| 18.3 | Air superiority per region | F | `brief` (estimate) |
| 18.4 | Foreign air forces at intel | P | the 16 detailed pages |
| 18.5 | Aces | N | new reader |
| 19.1 | Own agency | F | `you/intel.md` |
| 19.2 | Own networks | F | `you/intel.md` |
| 19.3 | Intel ledger | F | `you/intel.md`: every country, from the save's ledger, overridden by the log's lines |
| 19.4 | Foreign operatives against the country | P | the "operative captured" event; no reader for the rest |
| 20.1 | Raids | N | new reader |
| 20.2 | Railway guns | N | new reader |
| 20.3 | Nuclear bombs held | F | `economy` |
| 21.1 | Projects, facilities, scientists | F | `projects` |
| 21.2 | Projects that can start, prototype choices | P | the count not started |
| 22.1 | Treaties of countries read in full | F | `you/diplomacy.md`, detailed pages |
| 22.2 | Public relations of every country | F | `world/wars.md`, `world/treaties.md`, pages |
| 22.3 | Opinion of every country and why | P | `diplomacy`: opinions of 50 or more either way; no modifiers |
| 22.4 | Pending proposals | N | new reader (`incoming_diplomatic_action`) |
| 23.1 | Faction: members, goals, rules | F | `world/factions.md` |
| 23.2 | Influence, initiative, contribution | N | new reader (`faction_system`) |
| 23.3 | Power projection and ranking | N | not saved |
| 23.4 | Faction theatres, joint research | N | new reader |
| 24.1 | Own war goals | F | `diplomacy` |
| 24.2 | Justification in progress | P | the log's justification pulse in `events.md`; no days left |
| 24.3 | Others justifying against the country | P | same pulse when the target is the reader; not from the save |
| 24.4 | Tension thresholds | P | the percent. What each ideology may do at it is a rule, not state |
| 25.1 | The peace conference | P | "started" and "ended" in `events.md`, and the result as states changing hands. Scores and demands: the mod line was removed |
| 26.1 | Resistance, compliance, land lost, occupation law | F | `occupation` |
| 26.2 | Garrison need, resistance attacks | P | need from the log (`now`, `occupation`); attacks: new reader |
| 26.3 | Collaboration | N | new reader |
| 27.1 | Own subjects and autonomy level | F | `diplomacy`, `world/treaties.md` |
| 27.2 | Autonomy progress | N | not saved |
| 27.3 | Governments in exile | N | new reader |
| 28.1 | Volunteers worldwide | F | `world/treaties.md` |
| 28.2 | Own divisions abroad | F | `brief` |
| 28.3 | Lend-lease flows | P | own relations and the detailed pages |
| 28.4 | Expeditionary forces | N | new reader |
| 29.1 | Civil wars and their sides | F | `world/wars.md`, index Alerts when it is yours |
| 29.2 | A country's slide towards civil war | P | party support on the 16 detailed pages, at civilian intel |
| 30.1 | Commanders | F | `army` |
| 30.2 | Advisors hired | F | `politics` |
| 30.3 | Commanders available to hire | N | definitions |
| 30.4 | Trait progress of commanders | P | traits; no progress |

Counts: F 69, P 30, R 7, N 41 (147 items). So 99 of 147 are in the file in full or in part,
7 are definitions that stay in the reference sheet, and 41 are not covered.

The 41 N items fall in three groups:

- **Not in the save, no log line (5):** supply per province (2.12), decisions available now (6.3),
  planning bonus (16.2), power projection (23.3), autonomy progress (27.2). The same holds for the
  missing halves of several P items (the PP and consumer-goods breakdowns, days left on research
  and justification, peace conference scores). Each needs a flat, cheap mod line and a relaunch.
  The file gets them for free once `logtail` parses them into `GameState`, because `you/now.md`
  is `render_full`.
- **In the save or the map layer, no reader or no view prints it (32):** the largest in value are
  the construction queue and per-state buildings (10.1, 10.2), production-line efficiency (9.2),
  the training queue (14.1), armies and battle plans (16.1), balance of power (4.9), pending
  proposals (22.4), faction influence (23.2), state resources (2.9, which also gives 11.3). A
  new reader that returns a dict slots in as one more section builder.
- **Definitions the reference sheet does not carry yet (4):** focus exclusions and rewards (5.3,
  5.4), tech tree shape (8.3), the commander pool (30.3).

## 7. Intel

The file never computes a foreign number of its own:

- Division totals, factories, production and the stockpile, navy, air and politics of the 16
  parsed countries come out of `world.picture` and the `world_full` views, already filtered.
- For every other country, `world/countries.md` and the page show the division count
  (`world_public.Country.divisions`) and the factory counts (`World.factories`) through
  `intel.shown`, with the same seed strings `world._foreign` uses, so the page and
  `view=country` print the same range.
- The intel value is the log's line when the mod wrote one for that country (23 countries in the
  sample), else the save's ledger (`countries.<me>.intel.intel`, read by `read_ledger`, the one
  piece of save parsing in the module). With neither, the number is "unknown".
- Public facts are printed in full: wars, treaties, factions, ideology, focus trees, who owns
  and controls each state, volunteers.

Tests hold this: at 2% army intel the page says "at least 2 seen" (the two divisions on the
border), at 50% a range that is not the bare true number, at 90% the number.

One judgement call to confirm: factory counts per country follow civilian intel, as in
`world._foreign`. In the game a player can also click a foreign state and read its buildings, so
this is stricter than the game for countries the reader borders.

## 8. The update loop

`WorldFile.refresh()` does one pass; `start(poll_seconds=20)` runs it in a daemon thread, the way
`WorldWatch` runs today.

1. **Log.** `LogTailAdapter.read_state()` reads from where it stopped. 0.0 to 0.4 s.
2. **Save.** `WorldObserver.picture()` rereads only when the newest save changed. Then
   `world_public.read` and the ledger, only for that version.
3. **Render** every section from what is in memory: 0.4 to 1.0 s.
4. **Diff** the facts, append to the change log.
5. **Write** the files whose content hash changed, each through a temporary file in the same
   folder and `os.replace` (retried on Windows when a reader holds the old file open). The index
   is written last, so it never names a file that is not complete on disk. The state file last
   of all. A build that changes nothing writes nothing and keeps its build number.

Measured on this PC with the game running (65 MB saves, 2.2 to 2.6 MB log):

| pass | wall time | files rewritten |
|---|---|---|
| playset index, once per process | 1.7 to 3.6 s | |
| first build, or a new save | 38 to 78 s over eight runs (own picture 22 to 51 s, public pass 13 to 28 s) | all 119 |
| new log lines only (two weeks of them) | 1.6 s | 10 |
| nothing new | 0.5 to 1.1 s | 0 |

The spread on a new save is load from the game. It is two full passes over the save where one
would do, plus two more reads of the text inside `brief_lines` (events, AI intentions). At speed
5 a game month can pass in under a minute, so at full speed the save sections can lag one save
behind; the index says how old they are either way. `lookup` and `text` are answered from memory
and never wait for a build.

Failure handling: a section that raises becomes `errors/<name>.md` with the error and costs no
other file; a reader problem (binary save, a save cut short, unreadable ledger) is a line under
Alerts and the pages stay the last whole save's; a missing
source leaves its files saying why ("No text save of this campaign has been read yet...").

The pages that read the save's text (`PageContext.save_text`) get the text of the save the
picture came from, with the key that names it (`WorldFile._save_text_keyed`). The game writes
the next autosave over the same file, and a log pass before the session has read it keeps the
held text: it reads no save and rewrites no page (#905; before, such a pass put the new save's
facts on 23 pages under the old save's date and took 14 s of CPU in the responder's tick).

A page whose text changed is written without reading the old file back. The tree keeps the hash
of what it last wrote to each path (`WorldFile._on_disk`), and `write_atomic` opens the old file
to compare only for a path this process has not written yet. Before, a log pass that rewrote 40
pages opened each of the 40 first (#928); beside a running game, where every file operation is
slower, that and the page facts worked out again on every pass (the peace page's defines and
rules, the training page's equipment names, the surfaces page comparing every item with every
entry) were a third to two thirds of the pass. The picture of the own country is built by one
look thread at a time (`WorldObserver._pic_lock`): the looks that waited for a save's read are
let go together, and each used to build its own.

The save's two parses do not run in the responder (#930). `save_worker` keeps one child process
per responder (`python -m hoi4_harness.save_worker`: no window, and it ends when its pipe
closes, which is when the responder ends, however it ends). The watch asks it for the public
world and the own reader asks it for the own country; the asking thread waits on a pipe, so the
chat thread, the looks and the live channel do not share the interpreter lock with a parse. The
answer carries the save's bytes and the index of its braces: the pages and views that read the
save's text afterwards find in the responder what a parse there would have left, with no second
read of the file and no second pass for the index. The own world comes back pointing into the
responder's own text of those bytes. Whatever the child cannot do is done in the responder as
before: a child that cannot be started, one that died or gave no answer in
`HOI4_SAVE_WORKER_TIMEOUT` seconds (180), an answer that cannot be read, and a save the child
refuses, which the responder's own read then refuses in the same words. `GameSight.start` turns
the worker on, `HOI4_SAVE_WORKER=0` keeps every read in the responder, and a save under 4 MB is
read where it is asked for.

What a new save still costs the responder itself: taking the two answers (a third of a second
of CPU for a 75 MB save, against close to four for the two parses), the tree's render and the
rest of the watch's pass. On the replay of live session A (12-27, its 1941 autosave, beside a
running game) that is 3.4 to 5.4 s of CPU a save for GER instead of 6.5 to 12.5, 7.2 instead of
12.3 for SOV and 10.4 instead of 18.6 for ENG.

The worker is on by default because of what the rest of the responder gets in that time. A
look of the own country during the read, which answers from the picture held (#949), took
0.03 to 0.05 s on average with the worker and 0.17 to 0.25 s without it, 0.11 to 0.27 s
instead of 0.47 to 1.15 s at the 95th percentile, and what a chat reply gathers before it asks
the model took 0.12 to 0.33 s instead of 0.56 to 1.24 s. The slowest look is not reliably
shorter (0.5 to 2.4 s with the worker, 0.9 to 2.1 s without): that is the longest single call
in the responder's own part of the pass, which #957 shortens. The price is the read's own
duration: about 0.8 s longer on a quiet PC (7.3 s instead of 6.5 for GER: the answers are
pickled, sent and taken, and the text is decoded on both sides) and longer beside a running
game in 10 of the 11 pairs measured, mostly by one to five seconds, plus the child's memory
while it reads (some 400 MB for a 75 MB save, let go after the second read).
`HOI4_SAVE_WORKER=0` puts the reads back in the responder.

A set inside a parsed world (`World.enemies`) comes back equal but is not walked in the order
the read in the responder would walk it. That order was never the same from one process to the
next either (strings hash differently in each), and every page sorts before it writes.

Several responders beside one game (#1173). In the V1-B soak four responders used about one
and a half cores each all the time, more together than the game's three, and the game ran at
0.14 days a second against 0.25 to 0.31 at the start of the soak before it. Its logs showed two
things: every responder read each new save at the same moment (47 to 78 s a pass, 35 to 48 s of
it the tree's rebuild), and a tree pass of about two seconds was made for every game day (29 to
38 % of each responder's time). Four changes follow. What they give is for the next soak to
measure; nothing here was timed beside a game.

* One save pass at a time. The responders of one play-ai session take turns (`save_turn.py`):
  a lock on `save_turn.lock` in the session's folder, taken through the operating system
  (`oslock.py`) by the watch's thread before it reads a new save and given back after the pass
  and its screens. It is free the moment its holder's process ends. A responder waits for its
  turn for at most 60 s (`HOI4_SAVE_TURN_WAIT`, 0 for no turns), then reads beside the holder
  and says so. A holder that has had the turn for more than 120 s is not waited for at all.
  The wait is the watch thread's own: the tick, the chat and the looks go on with the picture
  held. A responder started without a session's pid file has nobody to take turns with.
  Where turns are taken, the watch's thread reads a save only in a poll that asked for the
  turn: a poll decides once whether a save is there to read, and one that turns up between
  that look and the read's own (a save counts once the game finished it 5 s ago) waits for
  the next poll. The save line gives each pass the turn it was read in. Two reads take no
  turn. One is a responder's first read at its start. The other is the catch-up read (the own
  side alone, when a newer save lands while the watch is inside a pass, or the own picture
  is more than 45 game days behind): it has a log line of its own, `catch-up read N: ...`,
  which says whose save turn it ran beside.
* Where nobody plays and the responders take no save turns (16 logical processors, 8 GB free),
  a process keeps what it worked out over the last 4 texts of saves and the brace indexes of
  the last 4 (a save has up to two texts), not of one save (#1592, `savegame.keep_several`):
  its pages, its save pass and an order's read are then often on three different saves. Under
  8 GB of memory left to ask for it goes back to one save's for the rest of the session, and
  says so. With a person playing it keeps one save's, as since #1418.
* The save worker's child runs at the responder's priority. `HOI4_SAVE_WORKER_PRIORITY=below_normal`
  starts it below normal on Windows instead; the responder itself keeps its priority, and an
  answer that has not come after 10 s (or half the answer's timeout, if that is less) puts the
  child back to normal until it has answered. It is off by default: a PC with every core busy
  gives a process below normal next to nothing, so the save is read late exactly where a full
  game runs, and no gain for the game's pace has been measured (in V1-B the children used
  under a tenth of a core each).
* The tree's log pass starts no sooner after the last one's start than four times what that
  one took, never sooner than 1 s and never later than 10 s (`responder.TREE_SHARE`,
  `TREE_MIN_S`, `TREE_MAX_S`). No line is skipped: the lines wait for the pass. The prompt of
  any turn still has every line the tick has read: lines that are held back when a prompt is
  built are asked for, the tick passes them at once, and the prompt reads the tree after that
  (`Responder._tree_settle`). A line from the person and an urgent wake ask sooner, when the
  turn begins (`Responder.tree_now`), so the pass is made while the turn takes its looks. A
  prompt waits for the pass for at most 3 s (`TREE_WAIT_S`), and not at all for a pass that
  has been on its way for that long (a save's build). With no line held back nothing is asked
  for and no prompt waits. The log says when a prompt went on without the lines, and a chat
  turn's row has the wait as `tree_wait_s` in its stages.
* The tick does not sit in a pass (#1526). A pass of log lines is made in a thread of its own
  (`tree-pass-<TAG>`) and the tick waits for it for at most one second (`TREE_TICK_S`): an
  ordinary pass takes a fraction of that, and the tick has its alerts in the same turn. A pass
  that takes longer (a new save's sections, pages and detectors took 97 to 579 s beside the
  responder's other threads in the war run's repeat, and a stop waited 8.5 minutes for one)
  goes on without the tick, whose other work is done meanwhile: the stop file, the orders, the
  raid warning, the wakes of its own detectors. There is one pass at a time. The lines read
  while one is on its way wait for the next, in the order they came, and the end of the pass
  brings the tick on at once, so the alerts it found are not a poll late. A prompt built in
  the tick's own thread waits for the pass that has that tick's lines, within the same 3 s.
* Heavy work takes turns (#1553, `heavy.py`). Reading a save, a build's sections and pages,
  the detectors and a route's read of a save are computed by one thread of a responder at a
  time. Two threads that compute at once do not go faster under the interpreter's lock, and a
  build lets go of that lock at every small file operation and then stands in line behind
  every thread that computes: beside three threads reading saves without pause, a build that
  takes 10 s alone was not done after 75 s. A job asks for the turn (`heavy.turn`); a read
  for an order goes to the front of the line; a long job hands the turn on between its parts
  (`heavy.pause`) once it has had it for a second, and at once when a read for an order
  waits. Nobody waits for ever: after 20 s (2 s for an order's read) a job goes on without
  the turn, a holder that has had it for 60 s or whose thread is gone loses it, and the log
  says each of these and, once a minute, the counts. Chat, a stop, the orders and a hold's
  begin and end take no turn. `HOI4_HEAVY_TURNS=0` turns it off. Measured with a save of
  1942-04-17, sections / all pages, in a 75 s window (tests/test_1553_heavy_turns.py has the
  rules, these are one PC's seconds):

  | beside the build | without turns | with turns |
  |---|---|---|
  | nothing (one process, quiet PC) | 5.5 / 9.9 s | 5.4 / 9.9 s |
  | 3 threads computing without pause | not done in 75 s | 7.1 / 14.6 s |
  | 6 such threads | not done in 75 s | 8.9 / 19.7 s |
  | three processes at once, nothing else in them (PC about 45% busy with other work) | 15.7 / 29.5 s | 12.3 / 22.9 s |
  | three processes, 3 such threads in each (same PC load) | not done in 75 s | 17.1 / 37.4 s |
  | three processes, 3 threads each doing 0.5 s of work every 2.5 s (same PC load) | 17.4 / 38.8 s | 12.8 / 25.6 s |

  Turns order only the jobs that take one: a thread that computes without a turn still
  stands in the build's way as before.
* A save is decoded once per process, and no reader holds it against the game (#1553,
  #1554). Every reader of a whole save in a responder takes the process's one text of it
  (`savegame.opened_text`, `loose_text`: the same characters `Path.read_text` and the tools'
  own decode gave, tests/test_1553_shared_decode.py and, on real saves,
  tests/test_1553_real_saves.py), where each route, tool and detector decoded the 80 MB file
  again. Every read and copy of a save goes through a handle that lets the game rename its
  new autosave over the file (`shared_read`), so a harness read can no longer make the
  game's own save fail with errno 13 (tests/test_1554_shared_save_reads.py searches the
  package for a plain open of a save).
* Saves keep their distance (#1557, `save_guard.py`). With nobody playing, every save the
  harness asks for stops the game while it is written, about 8 s: 68 of them in the 30
  minutes of the war run's repeat, 36 of those for the two reads around each wing or fleet
  order. Now a save that nothing waits for urgently (an order's read-back, the standing
  orders' check) is asked for no sooner than `HOI4_SAVE_EVERY_S` (60 s then, 41 s since
  #1572; 0 turns sharing and spacing off) after the last save, whoever asked for that one
  and also when the game wrote
  it by itself, and never while a hold has the game paused; it waits without a lock, and one
  save serves every country that waits. An order does not wait: it is placed by the newest
  save when that one was asked for after the route's last order that changes what a later
  order reads (a deploy, a split, a rebase, a disband, a fleet's area, base or move) and no
  longer ago than the gap and 30 s, with the LLM's own mission, region and period orders put
  over what the save shows (`airnavy_cmd.as_ordered`), so the orders of one answer are placed
  by one save; in any other case a save is asked for at once. An order refused as such an
  older save placed it is placed once more by a save asked for at once, and the answer says
  so (#1582 narrowed both rules: a mark per unit, and a second placement only where a newer
  save can change the command; see below). The unit is claimed and on the AI filter's list from the post. A deploy and a split
  ask for a save at once before the order and after it: the wing they make is told from the
  others by what the save before the order shows, and only a save has its number. Every other
  order is read back by the standing pass (`standing-<TAG>`) from the next save asked for
  after it: the answer says that it waits for that save, and the LLM is told again only when
  the save does not show the order. A standing order is judged, and given again, only by a
  save asked for after its own last post (`Claim.after`). Every save asked for and every
  request served by another's is in the log with its purpose (`save asked for: GER's read
  before a wing order (at once; ...)`, `save shared: ...`). Replaying the run's 68 requests
  under these rules gives 38 saves at 60 s and 45 at 20 s (an estimate: it takes the orders
  of one answer as posted within seconds, which is what the change is for).
* A detector reads a save once (#1562, `readings.py`). The detectors compare two saves and
  read their facts from both texts. The old text was the new one of the build before, and
  what the readers keep per save is let go when the watch has read the new save, which is
  before the tree compares the two: the first build from a new save read the save before
  once more, with nothing of it at hand, and a build from the log read its one save twice.
  Now what a detector read from a text (the air reserve and the idle wings, the outdated
  lines, the spy, navy and DLC snapshots, the empty battle plans, the bomb stock) is kept
  for the two texts a build compares, under what the text says (its length and hash, never
  its place in memory), the country, the sides of a war and the index it was read with,
  and handed out as a copy. After a save pass only the readings of the texts still read
  stay (`hooks.settle_texts`): one save's, under 0.1 MB a country, and no text. Offline on
  the eight saves of the war run's repeat (GER, three such processes at once): `alerts.run`
  in the first build from a new save took 10.1 s before and 2.1 s after (medians of seven),
  in a build from the log 0.40 and 0.03 s, and the watch's whole pass after a new save
  18 to 23 s before and 12 to 14 s after. Every alert of every build is the one the code
  gave before, also across a skipped save and a load of an earlier one.
  `HOI4_DETECTOR_READINGS=0` turns the keeping off.
* The sections are written before the detectors run (#1632). No section holds an alert, but the
  files used to wait for every detector and for every turn handed on between two of them: up
  to two minutes in a bench of four countries at war. Every build still has its own run of the
  detectors, over the build before it and itself, in the same call. INDEX.md does list the
  alerts: it is written again once they are out, and until then it keeps those of the last
  run, each with its date. The build line's seconds
  end with the files; a line of its own, `alerts of build N ... out in T s`, gives the build's
  and the detectors' seconds and their sum.
* One run of the detectors at a time, and no save waits for the last one's alerts (#1642). The
  save watch and the log pass each ran the detectors of their builds in their own thread: two
  runs over one save read its facts side by side and pushed each other's out of `readings.py`,
  and the watch read no new save until its detectors were done. In the play session
  (`alerts="after"`) they run on the tree's `world-alerts` thread, one build after the other in
  the order the builds were written, each against the build before it, so none is left out and
  none compared twice. A build reads what its run needs of the save (the text, the front model)
  before it returns. An alert the responder's tick has not read stands through later runs
  (`GameSight.alerts_read`); a log pass waits up to `ALERTS_WAIT_S` for its own. What the
  process holds of the save before goes when it has been compared. The `alerts of build` line
  names the parts: the wait behind earlier runs, the heavy turn, the CPU seconds, the slowest
  detectors, the readings kept and read, whether the save worker's were there, and how many
  runs still wait. A new alert that wakes brings the tick on. INDEX.md says so while a save's
  own alerts are still to come. The line cannot grow without end: with `ALERTS_BEHIND` runs
  waiting a log pass waits for them, with twice as many the save pass does, a minute at the
  most; a build whose alerts are a minute late is said in the log. `HOI4_TREE_ALERTS=now` runs
  the detectors in the build, as before.
* One save for every country, and looks first (#1572, `save_guard.py`, `heavy.py`,
  `world_public.py`). In the war run of 01-02 (nobody playing, 636 game days an hour) each
  country built its sections from about one save in four, 17 game days old at the median: a
  save was only ever asked for by an order, the countries read it in turn, and the watch
  looked for it every 20 s. Now, where nobody plays, a save is asked for `HOI4_SAVE_EVERY_S`
  (41 s) after the last one was written, by whichever responder finds it due
  (`save_guard.steady`; `HOI4_SAVE_BEAT=0` for none), and any save an order asks for starts
  that gap again. A read of production, requests, intelligence or diplomacy takes the newest
  save when it was asked for after the country's last post that could change what the read
  shows and is at most `HOI4_SAVE_RECENT_DAYS` game days (2.5) and `HOI4_SAVE_RECENT_S`
  seconds (45) old. Once 7 saves were asked for in five minutes or 42 in thirty, a save that
  can wait comes 90 s after the last (120 s until #1588); one an order needs is never held.
  The watch looks for
  a new save every second and reads it once its stamp has stood and the file ends whole. On
  a PC with 16 logical processors and 8 GB of memory free the responders of such a game take
  no save turn (four countries parsing one 88 MB save at the same moment were each done in
  6.1 to 6.5 s, with 2.4 GB held among them; the last of four in turn after 16.5 s);
  elsewhere they take turns, given on after the two parses. With a person playing none of
  this applies: no steady save, a save of its own for each read, turns for the whole pass.
  Two rules hold everywhere. No job waits for a lock with the heavy turn in its hand
  (`heavy.locked`): the save pass and the catch-up read did, each for what the other held,
  and a build stood 41 s in line behind them. And while a look is answered no job is given
  the heavy turn and one that pauses stands still (`heavy.urgent`, 3 s a look at the most);
  a tool call over 2 s says in the log where its seconds went. Replaying the run's 354
  requests under these rules gives 52 saves per 30 minutes where the run had 59.5, and 46
  without its 26 wing-order repeats: the rest are the order routes' own saves, and nothing
  of this has run beside a game yet.
* An order asks for a save only over its own units (#1582, `deskcmd.AirNavyRoute`,
  `airnavy_cmd.touches`). The first trial with the steady save (U1573B: four LLM countries,
  273 game days an hour) asked for 103 saves in 30 minutes, 53 of them before a wing or
  fleet order and 28 to place an order a second time, and the steady save came twice: the
  orders' saves had used its budget up. Two rules of #1557 did that. One mark for the whole
  route made the newest save too old for every later order after any rebase, fleet area or
  release, whatever unit the order named. And an order the game's own check refused was
  placed again by a save of now, although 14 of the 15 such orders of the trial before
  (U1573A) posted the same command for the same units the second time. Now the route keeps
  a mark per unit (a wing, a task force, and for an area or a home base order the fleet of
  the named task force). An order is placed by the newest save unless that one was asked
  for before the route's last post on a unit the order names that no claim carries, or
  longer ago than one gap and 30 s, or more than `HOI4_SAVE_ORDER_DAYS` game days (2.5) ago
  by the game's own hour: at the speeds of these trials 71 s are 4 to 5 game days, and in
  the war run of 01-02 they were 12. An order sent and not answered, and one posted in two
  halves of which the second failed, mark their units as well. After the game's own check
  refuses an order that another request's save placed, a save of now follows only when the
  command carries a value read from the save, which is the fleet an area or a home base
  order names (`airnavy_cmd.from_save`); for every other command the answer says that a
  save of now would post the same order. A refusal of the order's own words (`Fixed`) asks
  for no save; a refusal by what the save shows is still tried once more by a save of now.
  A deploy and a split ask as before. Replayed order by order from the run's journal (the
  same replay under the rules before gives 107 saves where U1573B had 106), these rules
  give 68 saves per 30 minutes for U1573B's requests where the rules before give 105, and
  51 for U1573A's where they give 72. No order waits longer at the median and none more
  than 3.4 s longer; the save an order is placed by is 0.6 game days old at the median and
  2.5 at the oldest. What is left is mostly not this route's: the reads of production and
  intelligence after the country's own posts, the deploys, and the steady save. Nothing of
  this has run beside a game yet.
* Fewer saves for the same orders, second part (#1588, `save_guard.APART`,
  `airnavy_cmd.as_ordered`, `deskcmd.AirNavyRoute`). Under the rules of #1582 the requests
  of U1573B still gave 68 saves per 30 minutes and those of U1573A 51, against a limit of
  45. By the records, 37 of U1573B's were asked for before a wing or fleet order: 17 because
  the save in hand was more than 2.5 game days old, which at 273 game days an hour is 33 s,
  less than the gap between two steady saves, and 16 over the route's own post on a unit the
  order named. And every order through the mod (801 answers to events and 337 orders to
  units in those 30 minutes) sent the next read of the production lines and of the agency
  back for a save of its own. Five rules changed.
  An order through the mod counts for the reads its delivery can change: an order to units
  that are there for none of the four, `steer_army` for the lines, an answer to events for
  the lines, requests and diplomacy (what its option gives when the event fires can be
  factories or equipment as well as a war), any other name for all of them as before.
  A rebase the route posted is put over a save asked for before it: the wing is on its way
  to the ordered base with no mission and no region. A mission, a period, an aggressiveness
  and a further rebase are placed by the save in hand, and a mission so ordered waits for
  the arrival. A region and a cancelled rebase read whether a transfer is under way and are
  placed by a save asked for after the rebase: the game took regions 14 to 37 game hours
  after a wing's rebase in the two runs and refused others days later, so the route can
  assume neither.
  An area or a home base marks its fleet and not the task force the order named, and a task
  force's ordered mission is put over a save asked for before it, so a mission and then an
  area for a fleet in reserve are placed by one save.
  A save places an order that posts nothing read from it for `HOI4_SAVE_PLAIN_DAYS` game
  days (5). An area or a home base keeps `HOI4_SAVE_ORDER_DAYS` (2.5), a deploy and a split
  a save of now, and a claim's clocks start at the game's hour of its post, not at the hour
  of a save that can be five days older. An order sent and not answered marks every unit
  it names, whatever its command.
  With the budget used up a save that can wait comes 90 s after the last, not 120 (the
  longest stretch without a save in U1573A's replay was 124 s, 6.6 game days).
  The steady save says in the log when it starts and stops for a responder, when its budget
  holds it back, how often in each five minutes, and when no longer; a responder that asks
  for none says why. U1573B's came twice in 30 minutes, and no line said why.
  Replayed order by order: 47 saves per 30 minutes for U1573A's requests (between two saves
  36 s at the median and 94 s at the longest, 1.9 and 5.0 game days) and 57 for U1573B's
  (27 s and 94 s, 2.1 and 7.1 game days). No order waits more than 3.4 s longer than under
  #1582; the save an order is placed by is 0.8 and 0.9 game days old at the median and 4.0
  and 4.9 at the oldest. Both counts are over the limit of 45 that stood when this was
  built, by 2 and by 12; the limit for the next war run was then set at under 60, before
  that run. What is left: the orders' own saves (22 of U1573B's before a wing or fleet
  order, 8 before a deploy), the reads of the lines after an answer to events (3 of
  U1573B's 11), the read-backs of the agency and of the lines (#1589), and deploys (#1590).
  A save stops the game's clock for 3.3 s at the median (U1573B, 93 saves; 3.1 s in
  U1573A), and that is the game's own writing: the file's last write comes 3.5 s after the
  post, and the clock moves again in the same second. It is 20% of U1573B's wall time and
  13% of U1573A's. Nothing of this has run beside a game yet.
* The public half of a save is parsed once for all countries (#1591, `shared_parse.py`,
  `save_worker.py`). Four responders each parsed the same public half of each save and only
  then their own. Where nobody plays and the PC reads at once (#1572's measure), the first
  responder at a save has its helper process parse the public half and writes the answer to
  the session's folder; the others take it, and each country's worker parses the own half
  meanwhile. A lock the system lets go when its holder dies says who parses. A responder that
  has waited 20 s for the answer parses for itself, and an answer is taken only whole (a
  sha256) and only for the same version of the file. Everything a pass publishes is of the
  save it began with, and the own half is asked for with the countries at war at that moment.
  The worker then reads for the detectors what needs only the save's text
  and the country's tag (the air reserve, the idle wings, the outdated lines, the bomb stock),
  from the text with the game's line ends, as they read it. `HOI4_SHARED_PARSE=0` turns this
  off. Not measured yet, neither on the bench nor beside a game.
* The lines say where the time went. The build line ends with the seconds of each part (`log`,
  `own save`, `public read`, `public save`, `render`, `write`) and the log passes since the
  last line: how many, their seconds, the ticks whose pass was held back, the passes asked
  for. The save line names the wait for the turn, each part of the watch's pass (`public`,
  `sections`, `own`, `header`, `publish`, `listeners`), the sight's share of the listeners
  (`tree`, `views`, `names`, `others`) and the seconds and CPU of the save worker's last
  answers. The screens the watch renders after a save have a line of their own.

## 9. The sample

`docs/world-file-sample/` is the tree after three builds on real data, cut to 28 files: the
index, every `you/` and `world/` file, `events.md`, `changes.md`, and 6 of the 98 country pages
(GER, POL, JAP, FRA, D05 as detailed pages; BRA as one that is not). The full tree is 119 files,
212,632 characters. `INDEX-first-build.md` is the index of the first build.

1. Save of 1938-01-01, log to 1938-01-27. First build; then the read mark was set.
2. Save of 1938-06-01, log to 1938-06-09 (the autosaves in between were overwritten): 150
   changes.
3. Same save, log to 1938-06-23: 2 more.

Things the sample shows that are the readers', not the file's:

- `world_public.country_names` takes the first localisation line for a tag, so Manchukuo prints
  as "China (MAN)" and the USSR as "Russia".
- The "ruling party changed" event has lost its country by the time `logtail` has turned it into
  text ("ruling_party"). `world/countries.md` reports the change itself one save later.
- The save's factory count for the reader is by owned states (3 civ in January, when SOV owned 11
  states and controlled 55); the log's is what the country can use (51).
- The brief's wording belongs to the rival harness ("inspect_world view=divisions",
  "queue_province_building"): tools a baked-plan model does not have.

## 10. Open questions

1. **One observer or two.** Wired as in section 5, `OwnView` and `WorldFile` each parse the save.
   Passing one `WorldObserver` to both halves the save cost. Should `WorldFile` take over
   `WorldWatch`'s job entirely (it already has the public world), leaving `WorldWatch` only as the
   `public` view?
2. **One pass over the save.** `read_world`, `world_public.read`, `save_events` and `ai_intent`
   each read the 65 MB text. A shared text and one tokenising pass would bring a new save to
   perhaps 25 s. Worth it only if the lag at speed 5 matters in play.
3. **The 16-country cap.** `world.MAX_COUNTRIES` decides which pages are detailed. A Soviet
   reader has more than 16 neighbours and enemies, so a major like Japan can fall outside it (in
   the sample it did not). Should the majors always be parsed, and the cap raised at 0.25 s each?
4. **Whose read mark.** One mark per `WorldFile` (`reader="llm"`). `chat_once` and `speak_up`
   are the same model, so one mark is right for them; a plan rewrite (`make_plan`) probably wants
   its own, since it should see everything since the last plan, not since the last chat line.
5. **The save refused until the next log tick.** Fixed: `world.newest_save` dropped a save dated
   after the last log line, so the new month's save waited for the next log tick (a day with
   daily telemetry, up to 30 days with `--telemetry-hours 720`). It now accepts a save up to
   `world.LOG_LAG_DAYS` (31, the slowest supported cadence) ahead of the log; see
   docs/features/world-file.md.
6. **How much of the change log is noise.** Focus changes of every watched country arrive once a
   month (about 20 lines). They are ranked last in the index and capped per file, but a model
   reading `changes.md` whole gets them. Drop them, or keep them only for the person's country?
7. **Factories of far countries**: civilian intel (as now) or always visible, as on the map?
   Section 7.
8. **Events.** Only fire-once events are in `fired_event_names`, and the reader keeps those about
   the country or world news. Between the two sample saves 12 fired and none passed the filter.
   Whether to list all of them, and how to see repeatable events, is open (a mod line on
   `on_event` is not available; an `evt` line per event id would be one line each in the event
   files).
9. **Next readers.** In order of value for play: construction queue and buildings per state,
   production-line efficiency, training queue, armies and battle plans, balance of power, pending
   proposals, state resources. All are single country-block reads.
10. **Where the tree lives.** `<run_dir>/world/` keeps it with the plan and the chat. It is also
    the natural thing to show the person after a game ("what did the AI know on this date"), which
    would mean keeping one copy per save instead of overwriting. Not built.
