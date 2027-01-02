# Air and navy commands (#1058)

The orders a player gives most on the air and navy screens, as command layouts for
`llmb_cmd.dll`, read from hoi4.exe 1.20.2.1 (PE timestamp 1797266916). Every one is a
factory-mode layout: the DLL makes the empty command with the class's own factory and writes
the fields a command received over the network carries, so no live object is handed in. Every
one `needs: class_tests`: it is posted only when the engine's validity wrapper checks the class
of each handle (#537, #542), because a handle of the wrong class can crash the game inside the
raw check.

They were read from the disassembly. A layout turns `confirmed` only when a rig post reads its
effect back from a later save. The P1b rig run (2026-12-27, GER run by the game's AI) confirmed
seven: day/night, aggressiveness, SetMission, Transfer, the naval mission type, the engagement rule
and repair mode. Two stay `static`: EnableMission applied the region but reset the wing's mission
to 0, and NavalMissionAddRegion was refused by its own check (`guard=1`) for both regions tried.
The P10R3 and P10R4 runs (#1235) confirmed the regions, the home base, split, disband, cancel
rebase and EnableMission. P11b (#1460, docs/live-check-holds.md) confirmed the task force move:
TF 585's path changed from ending at 2282 to ending at 2107 seven game hours after the post. The
move's arrival and a move in a sea war with the AI filter on are not seen live. A layout still
`static` is refused by `recipe_for` unless the caller passes `allow_static`.

Handles are written type first, as the game keeps them in memory: an air wing is type 69, an
air base 65, a fleet or task force 61 (the save's `id={ id=N type=M }`).

## Air

| Command | Fields | What it does |
| --- | --- | --- |
| `CStratAirSetMissionCommand` | wings (array of handles, +0x28), mission +0x40, enable +0x44, clear +0x45, stop_training_at_max_xp +0x46 | sets the wings' mission |
| `CStratAirEnableMissionCommand` | wings (+0x28), region +0x58, is_ai +0x5c | puts the wings on a strategic region, keeping their mission |
| `CStratAirTransferCommand` | wing +0x28, air base +0x30, transfer_to_warehouse +0x38, is_ai +0x39, region +0x3c, mission +0x40 | rebases a wing to another air base |
| `CStratAirCancelTransferCommand` | wing +0x28, is_ai +0x30 | cancels a rebase under way |
| `CStratAirDayNightCommand` | wing +0x28, period +0x30 | day, night or both |
| `CStratAirChangeAggressivnessCommand` | wing +0x28, level +0x30 | how hard the wing keeps flying as it takes losses |
| `CStratAirSplitCommand` | wing +0x28, split_amount +0x30 | splits planes off into a new wing |
| `CDeleteAirWingCommand` | wings (+0x28), country +0x40 | disbands wings; the planes return to the stockpile |

Value meanings:

- mission is a bit mask, one bit per mission in the order of NAir `MISSION_COMMAND_POWER_COSTS`
  (air superiority 1, CAS 2, interception 4, strategic bombing 8, naval strike 0x10 ... training
  0x800). The save's `mission={ type= }` is the same mask, and the game's AI passes 0x800 for
  training. With enable 1 and clear 1 the mission replaces the wing's others; enable 0 with
  mission 0 idles the wing, as the AI does.
- is_ai is 0 as a player. Execute then also detaches the wing from the army it supports
  (`0xfe7e40`), which the AI's own calls skip.
- period: 0 day, 1 night, 2 day and night. Every wing in the saves read has 2, the default. The
  order is the localisation's and is not confirmed; the command's own check does not bound the
  value, so the harness must refuse anything else.
- level: 0 to 2, against NAir `AGGRESSION_THRESHOLD = { 0.0, 0.25, 0.5 }`; read as 0 no retreat,
  1 normal operations, 2 low intensity. Not confirmed, and not bounded by the command's check.
- the transfer class is posted only by the game's AI; the air screen's rebase is the same
  transfer. Region and mission 0 leave the wing idle at its new base.

## Navy

| Command | Fields | What it does |
| --- | --- | --- |
| `CNavalMissionSetTypeCommand` | task forces (+0x28), mission +0x40, stop_training_at_max_xp +0x44, cancel +0x45 | sets the task forces' mission |
| `CNavalMissionAddRegionCommand` | task force +0x28, region +0x30 | adds a sea region to the mission area |
| `CNavalMissionRemoveRegionCommand` | task force +0x28, regions (4-byte ids, +0x30) | removes sea regions |
| `CNavalMissionSetRegionsCommand` | task force +0x28, regions (+0x30) | replaces the mission area (AI-posted class) |
| `CSetNavyEngagementCommand` | task forces (+0x28), rule +0x40 | engagement rule |
| `CNavyRepairModeCommand` | task forces (+0x28), has_mode +0x40, mode +0x44, has_split +0x48, split_unit +0x49, cancel_repairs +0x4a | repair rule |
| `CSetFleetHomeBaseCommand` | fleet +0x28, naval_base +0x30, move +0x34 | home naval base |
| `CNavalMissionMoveCommand` | task forces (+0x28), safe +0x40, province +0x44 | moves task forces |

Value meanings:

- mission is an index in NNavy `MISSION_FUEL_COSTS` order: 0 hold, 1 patrol, 2 strike force, 3
  convoy raiding, 4 convoy escort, 5 mine laying, 6 mine sweeping, 7 training, 8 reserve fleet,
  9 naval invasion support. The save's task force `mission={ mission= }` is the same index.
- the engagement rule and the repair mode are the save's `navy_engagement_rule=` and
  `repair_mode=`; which number is which choice is not confirmed.
- naval_base is the base's province, the save's fleet `home_base=`.

## Slice 2 (#1094)

| Command | Fields | What it does |
| --- | --- | --- |
| `CMergeNaviesCommand` | task forces (+0x28), merge_to_first +0x40 | merges task forces into the first |
| `CNavyDetachShipsAndMergeCommand` | ships (+0x28, type 51), task force +0x40 | moves ships into another task force |
| `CSetFleetLeaderCommand` | leader +0x28, fleet +0x30 | the fleet's commander |
| `CAssignAdmiralToNavyHeadquarter` | naval headquarters +0x28 (type 4713), leader +0x30 | a task force's admiral |
| `CSetTaskForceAutoReinforcementCommand` | task forces (+0x28), auto_reinforcement +0x40 | automatic reinforcement on or off |
| `CStratAirConsolidateCommand` | wings (+0x28) | merges wings at a base into fuller ones |
| `CSetWingReinforcementPriorityCommand` | wing +0x28, priority +0x30 | reinforcement priority |
| `CSetWingReinforcementPreferenceCommand` | wings (+0x28), setting +0x40 | which planes reinforce the wings |

Not confirmed: the unit leader handle's type (no save read shows it yet, so the layouts take it
as a value with no default), and what the priority and reinforcement setting numbers mean (the
saves show 1 for both). Splitting a task force (`CReorganizeShipsCommand`) writes a list of
ship groups through its own writer and is left out until its Read slot is mapped.

## Deploying from stock (#1447)

| Command | Fields | What it does |
| --- | --- | --- |
| `CDeployAirWingCommand` | country +0x28, base (type 65) +0x30, unit type symbol +0xa4 (object), unit type pointer +0x80 (slot 8) | deploys one wing of a unit type from stock onto a base |

Read from the executable, not posted yet, so it is withheld (`wing_order` action `deploy`).
- The factory is 0x11df0f0 (0xa8 bytes). The screen's constructor (0x11d4510) names an equipment
  id, a struct with heap containers. The second constructor (0x11d46e0) names only the unit type
  at +0x80, and that is how this layout builds it.
- The Read slot keeps the unit type's symbol at +0xa4. Slot 8 (0x11f1370) turns the symbol into
  the pointer at +0x80: it looks in the country's list at +0xf70 first, then in the game's whole
  unit table, whose first entry answers a name it does not know.
- The generic post calls only the check and the sink, so the DLL calls slot 8 itself. It does so
  only for a recipe that carries `FLAG_RESOLVE`, which only this layout does. Before the call it
  checks slot 8's first 16 bytes. After it, it refuses unless the unit type found has the symbol
  asked for.
- There is no amount field: a deploy is one wing of the unit's `land_air_wing_size` (1 for
  `nuclear_missile`, 100 for most planes).
- Missiles (`missile`, `ballistic_missile`, `nuclear_missile`) go onto a rocket site, gun
  ammunition onto a gun emplacement, and every other plane onto an air base. `sam_missile` is not
  ordered here yet.
- The harness refuses before posting for an unknown unit type, too little stock of what the unit
  needs, no such base, a base of the wrong kind, one the country may not use, and a full one
  (the planes of every country's wings there against its capacity).

## Not in this slice

Creating and splitting task forces (`CCreateFleetCommand`, `CReorganizeShipsCommand`), naval
invasions and escorts, refits, and the equipment a wing flies.

## Will the game's AI undo these orders?

The LLM's country is run by the game's AI, which also places wings and fleets. What the
executable and defines say, offline:

- The air AI re-plans every `DAYS_BETWEEN_AIR_PRIORITIES_UPDATE = 4` days. It applies its
  choices by building the same commands on the stack and running them directly with is_ai 1
  (for instance `0xc4c5cc` builds `CStratAirEnableMissionCommand`, checks it with `0x19dc950`
  and executes it with `0x19d9f10`). No check found on that path skips a wing a player
  assigned, so an LLM order on an AI-run country can be overwritten at the next update.
- The naval AI re-targets every `AI_OBJECTIVE_DEFAULT_TARGET_RECALC_DAYS = 5` days (15 for
  convoy raiding, 5 for strike forces), through the same mission commands.
- The defines are global: changing them for one country changes every AI country.

So handing navy or air to the LLM needs one of: re-posting the LLM's standing orders when a
later save shows the AI moved them (the same order a player would give again, at the same
cost); or the player seat for that country, which turns off the game's AI for every domain.
A rig run settles the first question: post an order, then read the next saves over at least
eight days and see whether the wing's region and mission, or the task force's mission and
regions, change back.

## The orders (#1084)

`air=command` and `navy=command` (control_profile) give the LLM two orders, carried only by
`deskcmd.AirNavyRoute` through the command DLL; without the DLL, or while the layouts are
static and `unproven=air` / `unproven=navy` is not given, nothing is posted and the steering
orders stay the LLM's means.

Each action posts by its own layout's status (#1248): a confirmed layout once its domain has
left `control_profile.UNPROVEN` (the gate PR takes it out with the layout flips), a confirmed or
static one with `unproven=air` / `unproven=navy`. The tool offers only the
actions that can post (`airnavy_cmd.ACTION_COMMANDS`, `AirNavyRoute.offers` and `withheld`);
the others are taken out of the action list and named in the description with the reason, and
a kind with nothing but `release` left is not offered at all. Flipping a layout to confirmed in
`cmd_layouts.json` (with the domain out of `UNPROVEN`) brings its action back with no other edit, and the role table's "not
confirmed yet" follows the same status (`postable.domain_posts`).

- `wing_order`: action `mission` (wings, mission), `region` (wings, region), `rebase` (wing,
  base), `cancel_rebase`, `period` (day, night, both), `aggressiveness` (no_retreat, normal,
  low), `split` (wing, planes), `disband`, `release`.
- `fleet_order`: action `mission` (task_forces, mission), `add_region`, `remove_region`,
  `set_regions` (task_force, region), `engagement` (rule), `repair` (mode), `home_base`
  (task_force, province, move), `move` (task_forces, province, safe), `release`.

Each reads a save asked for now and is refused, with the reason, where the screen would refuse:
a wing or task force that is not the country's, a mission the wing's planes cannot fly
(`allow_mission_type`), a sea mission over land or a land mission over the sea, an air base the
country may not use, a region already in (or not in) a task force's area. The engine's check,
with class tests on, decides the rest. After a post the next save is read back. The view
`air_navy_command` lists the ids, bases, regions, can-fly missions and standing orders.

What the route needs of a save is a reading of it (`airnavy_cmd.world`: the wings, the air
bases, the task forces and fleets, the ports), up to a second of computing on a real save. It
is made once for a save's text and a country and shared (#1634): the orders one save places
and the standing pass that reads the same save take the one reading, and whoever asks while
it is being made waits for it instead of making another. Only the reading of the save is
shared. What the route posted since the save was asked for (the orders before, a rebase, a
task force's mission) is put over a copy for each order, never into the reading. A save with
another text is read anew, and as many readings are kept as texts' memos are (one, or the last
four where nobody plays). The view's looks read the save watch's own copy of the save, so they
share a reading among themselves. The log says once a minute at the most how much was shared,
in a line of this form: `airnavy GER: readings of a save since the start: 40 asked for, 22
made, 18 taken from one made before`.

Against the game's AI, which runs the country and re-plans:

- agreeing steering: an air mission on a region also sends `air_mission` (that region, that
  mission, `more`), a naval mission also sends `naval_mission_priority` (that mission, `more`),
  so the AI's own planner asks for what was ordered;
- standing orders (`airnavy_cmd.Standing`): a mission, region or rule the LLM ordered for a
  wing or task force is a claim. The responder's tick asks a save at most every two minutes
  while there are claims; a claim the save no longer shows is posted again at most once per AI
  planning cycle (96 hours for wings, 120 for task forces), each undo is counted, and after 3
  undos the claim is dropped and the LLM is told, in the view's news, that the order does not
  hold. `release` hands units back. A rebase is not a claim (it is a transfer under way).
  The route keeps the move, and puts it over a save asked for before it: the wing is on its
  way to the ordered base, with no mission and no region. The next mission, period,
  aggressiveness or rebase for that wing is placed by the save in hand, and a mission so
  ordered waits for the wing's arrival; a region and a cancelled rebase are placed by a save
  asked for after the rebase, which shows whether the transfer is still under way (#1588).
  Each undo is told to the LLM in plain words, in its next planning prompt and its next chat
  prompt as well as in the view: who changed it back, that it was posted again and that the next
  save shows whether it holds (or why it could not be, and to give it again). An area order whose
  task force the save shows in another fleet, or put in reserve after it was in force, ends as
  the AI's undo and is not posted again; so does an order waiting on a rebase when the wing
  arrives at another base than the ordered one. An order for more units than one command
  carries is posted in parts. "Not taken" is one note per order, counted per unit (#1576).
  When the game takes some parts and refuses a later one, the parts it took stand: they are
  claimed and followed, and the answer names the units the refused part held (#1585). A
  region for a wing the last save shows in transfer, and an area for a task force in reserve,
  are refused before posting, with what to do instead (#1585).
  A mission or region given after the LLM's own rebase waits for that rebase even when the
  save it was placed by does not show the transfer yet, and is posted again on arrival; a
  rebase that never begins ends it as not taken (#1606). The planning prompt carries the newest 12 such lines
  until a planning turn has finished with them. A repeat of a standing order (the same command and setting for every unit named) is
  answered "already in force" and not sent when the save read for it shows the order in force;
  that save was asked for after the harness's last post, so after any re-post. Otherwise the
  repeat is posted like any order (#1459);

- the AI filter (`aifilter=navy`, `aifilter=air`; on in the `commander` preset, `aifilter=off`
  turns it off; seen live once, in rig run P10R4): the command DLL drops the game's AI orders to
  the claimed wings and task forces and their fleets, and passes every other call through. See
  [ai-filter.md](ai-filter.md) (#1275, #1459).

The player seat for the country (no game AI at all) is not built: it would take the AI away
from every domain, and that is the owner's decision (#880).
