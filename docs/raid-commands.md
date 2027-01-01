# Raid commands (#1022)

What a player does on the raids screen (Gotterdammerung), as commands inside hoi4.exe 1.20.2.1
(PE timestamp 1797266916), read from the executable as a file. No effect creates a raid, which
is why `start_raid` and `launch_nuke` were refused; the screen posts commands, and the command
DLL can post the same ones.

**Everything here is `static`**: read from the disassembly, checked against the image by
`cmdmap.check_layouts`, and not posted. A layout becomes `confirmed` in `cmd_layouts.json` only
when a rig run has posted it and a later save shows the effect.

| Command | What it does | Constructor | Size | Recipe |
| --- | --- | --- | --- | --- |
| `NRaids::NNet::CCreateRaidCommand` | plans a raid | 0x1bccbf0 | 0xb0 | raid mode (`FLAG_RAID`) |
| `NRaids::NNet::CExecuteRaidCommand` | launches a prepared raid | 0x1bcccd0 | 0x30 | v2: the raid's handle |
| `NRaids::NNet::CCancelRaidCommand` | cancels a raid | 0x1bccb10 | 0x30 | v2: the raid's handle |
| `NRaids::NNet::CSetRaidRiskLevelCommand` | sets a raid's risk level | 0x1bcd080 | 0x38 | v2: handle, int |
| `NRaids::NNet::CSetRaidAutoLaunchOption` | the auto-launch threshold: 0 VERY_LOW to 4 VERY_HIGH, a success chance of option x 20% (it does not turn auto-launch on) | 0x1bccf90 | 0x38 | v2: handle, int |
| `NRaids::NNet::CSetRaidAutoComplete` | the auto-launch toggle: byte 1 on, 0 off (#1469) | 0x1bccea0 | 0x38 | v2: handle, byte |

`CRemoveRaidCommand` exists too and is not laid out.

## How they were found

`scripts/hoi4_command_map.py` lists the raid classes by RTTI. The create command's constructor is
a leaf with no unwind entry, so the map lists only its factory (0x1bcd680); the constructor was
found through its three callers: the game AI's raid planner (0x1b0f7d2) and the interface
(0x133083e, 0x1333409). The field names are the tokens its Write slot (0x1bcfe20) writes; the
token ids were matched to their names through the executable's static token registrations
(`mov edx, [id]; ...; lea r8, "name"; call 0x2551bb0`).

## The create command

`ctor(obj, &country, raid type, &target, &source, &unit, risk level, auto launch)`. The
constructor copies all four structs into the command.

| Offset | Token | What |
| --- | --- | --- |
| +0x28 | `country` | the actor's tag index |
| +0x30 | `type` | the `CRaidType` object. The Read slot interns the id and calls 0xaf2520 on the table at [0x33eddc8], a map keyed by symbol at table+0x90 |
| +0x38 | `target` | 0x28 bytes: +0 the building (0x1463e70 of a descriptor), +8 the province, +0x10 the state, +0x18 a leader's handle, +0x20 the leader's province |
| +0x60 | `raid_source` | +0 the type (`air_base` 0, `rocket_site` 1, `naval_base` 2, `carrier` 3, `submarine` 4, `building` 5) and a set byte at +4; +8 the province; +0x10 a ship's handle; +0x18 a tag; +0x20 a building descriptor (vtable 0x29faf40, +8 location, +0xc the template's symbol, +0x10 a tag) |
| +0x98 | `unit` | an army's handle (`army`), then an air wing's (`air_wing`) |
| +0xa8 | `risk_level` | the AI's planner passes 1 |
| +0xac | `auto_launch` | the AI's planner passes 0 |

Where the objects come from, as the Read slot's key readers get them: a province is
`(game+8)->vtable[1](game+8, id)` for a target and `vtable[0]` for a source (two slots of the
object at game+8, game = [0x33ee030]); a state is `game+0x2c8[id]`, for 1 <= id below the count at
game+0x2d4; a building is resolved from a descriptor (0x1463d70 fills its defaults: location -1,
template `undefined`) by 0x1463e70.

**Validity check** (0x1bceb30), in order, in the game's own words: missing raid type; invalid
raid actor tag; invalid raid target; leader raid target is missing a province; invalid raid
source; invalid raid unit; raid unit is not owned by the raid actor; raid source ship is not
owned by the raid actor; raid source has no province; raid source is not controlled by the raid
actor or its faction; raid unit does not meet the raid type requirements; not allowed to create
multiple raids against same target; raid type cannot be created against this target.

The source check reads the province of an `air_base`, `rocket_site` or `naval_base` source with
no null test (0x1634edf, 0x16359c1). The DLL never builds such a source without a province.

## Launch and cancel

Both take the raid instance and read only its handle at +8: the save's
`raid_instance={ { id={ id=442 type=84 } ... } }`. The cancel check (0x1bcea50) asks only that the
handle is a raid in phase 1 to 3. **It does not compare the raid's owner with anyone**, so a
cancel naming another country's raid would be taken; the harness takes raid ids only from the
country's own `raids.countries` entry.

The launch (#1213) checks even less. CExecuteRaidCommand's check (0x1bcf520) asks only that the
handle is a raid ("#~ invalid raid instance"). Its Execute (0x1bce020) calls 0x1079d90, which
asserts CanLaunch() (phase PREPARED, the unit group still fits 0x150a020, the target check
0x10759b0, the type's `launchable` 0xaf1ac0) only when the game's asserts are on, and then
launches whatever the answer: 0x158c6d0, then phase IN_PROGRESS (0x1075ca0). So the harness's own
check is the only guard: the raid is the country's own and PREPARED, the country is at war with
the target's holder when the type's `launchable` asks for it, and a confirmed bomb is in stock (#1265) for a
nuclear type. The save writes `victim_country` only once a raid has ended, so the holder of a
live raid's target is read from the target's province (its controller) or state.

## A raid's odds (#1247)

The raids screen shows a raid's chances; the save does not carry them. The game's outcome roll
(0x1076220) combines four figures, all of which move with the moment (air superiority, the
target's interception, anti-air, intel):

- F, the type's success factors: 0x162e670(type + 0x9a8, out, raid). The raid AI launches on F
  alone against ai_min_success_chance (0x1b0f11e).
- R, the risk dial's modifier: 0x1631100(out, the raid's risk at +0x40).
- D, the disaster share (it reads the risk too): 0x162e1c0.
- C, the critical share of a success: 0x162ce70.

Success S = clamp(F + R, 0, 1 - D). A roll under S * C is CRITICAL_SUCCESS, under S SUCCESS,
under S + D FAILURE, else LIMITED_SUCCESS. 1.0 is 100000.

The DLL reads them for one raid on the game's main thread with the game's own functions
(FLAG_ODDS, layouts `queries.raid_odds`). It posts and writes nothing, and refuses on any byte
mismatch, a handle that is not a raid, off the main thread or without a game. The raids view
puts the four chances on each of the country's raids still to launch (`odds`, the newest four),
and launch_raid's answer names the odds it was given at. Without the DLL the view says they are
not available: the harness never estimates them. Status: read from the game's functions, not yet
compared with the screen. The query is `static` until a first live reading (`raidprobe odds
raid=<id>`, RIG_QUEUE P5b owner check 10) is compared with the raids screen.

## Reach (#1251)

The raids screen offers a target only within reach (tooltip_raid_cannot_reach, from a list the
interface fills: 0x16cfaa6 -> 0x13313f0). CCreateRaidCommand's validity check (0x1bceb30) has no
reach test, and "Path to raid target does not exist" (0x1076024) is a debug assert, not a refusal.

The game's reach test is 0x1635340 (read from hoi4.exe 1.20, not yet seen live). In order: a type
with `unlimited_ai_range` is in reach for an AI country; the path length from source to target
(0x1635450) must exist; it must not pass the type's `max_distance`; and it must not pass the unit's
range times (1 + the type's `range_factor`) (0x150a2d0). The daily raid update (0x1079606) runs it
for every raid not yet launched and cancels a failing one with raid_canceled_cannot_reach_source.
Whether the command power comes back is unverified. An LLM country is an AI country to the engine,
so the types with `unlimited_ai_range` (in the base game JAP_pearl_harbor_strike,
INS_militia_port_raid and AST_malaya_communist_foothold_raid) are never cancelled for it.

Until the harness reads reach itself, the raids view (`reach`) and every plan_raid answer say that
reach was not checked, with the source and target planned for. No guessed formula stands in for it.

## Reading reach from the game (#1256)

The DLL reads reach with the game's own functions (FLAG_REACH, layouts `queries.raid_reach`),
for one raid by id or for one plan before it is posted (the raid recipe's own values: the DLL finds
the same type, target, source and unit it would build the raid from, and builds nothing). It takes
steps 2 to 4 of 0x1635340: the path length (0x1635450), the type's `max_distance` (+0xbc0 set,
+0xbb8 the value) and the unit's range (0x150a2d0). It never takes step 1: the engine counts an
LLM country as an AI one and would give it unlimited range on the three types above, which a
person never gets. Nothing is posted or written. It refuses on any byte mismatch, a handle that is
not a raid, off the game's main thread or without a game.

The path length switches on the source kind. An air base, rocket site, carrier or submarine is
measured by 0xef2920 -> 0xab5e20, a straight distance between the two provinces' centres with the
map's horizontal wrap: a pure read. A naval base or a building is measured by the engine's
pathfinder (0xefdb70, 0xefdbb0). The DLL does not call it, because nothing yet shows it is safe to
call from where the DLL runs or that it writes nothing that matters; those answer
`unchecked=pathfinder`, and the harness says "not checked".

plan_raid asks before posting. Out of reach (no path, past `max_distance`, past the unit's range),
it is refused with the two numbers and the reason, and nothing is posted. In reach, the answer says
so with the numbers. No answer, a refusal or a pathfinder source keeps the not-checked note
(#1251): never "in reach". The raids view puts `in_reach` on the country's raids still to launch
(the newest four, one query each). Numbers are the game's fixed point / 100000, the unit
`max_distance` is written in. Status: read from the game's functions, not yet seen live. The
query is `static` until a throwaway launch runs `raidprobe reach raid=<id>` on a raid the AI
planned (must answer in reach) and plans one clearly out of reach (must be refused, nothing
posted): RIG_QUEUE.md.

## The DLL's raid mode

`FLAG_RAID` (512), recipe v4, twelve plain arguments and three names (`cmdchannel._raid_recipe`,
`llmb_cmd.c build_raid`). On the game's main thread the DLL finds the raid type by name, the
target's province, state or building, and the source's province, ship or building, and refuses
by name what it cannot find: nothing is allocated or built then. The command's own check runs
after, through the engine's wrapper, as for every command, and decides the rest (command power,
the unit's requirements, the target).

Not shown from the file, and so the first things a rig run settles: that the symbol lookup the
doctrines use (0x246f60, which adds nothing) finds raid type ids and building templates (the Read
slot interns through 0x2548450 instead); which of the two province getter slots returns what for
an id the game does not have; and whether the game's own costs (command power, the bomb of a
nuclear type, preparation days) are charged when the command executes, as they are for a click.

## The game's raid AI and an LLM country (#1024)

An LLM country is an AI country to the engine, and the raid AI walks every raid of the country,
whoever planned it (0x1b0f010, called from 0x1b0f360 after the `RAIDS_ENABLE_AI` gate at
0x33efc9c): it cancels a raid in phase 1 to 3 whose AI score is not above zero or that it drops
to free command power, launches a prepared raid whose success chance reaches the type's
`ai_min_success_chance` (or `RAIDS_MIN_SUCCESS_FOR_LAUNCH`), and cancels one left launchable
longer than `RAIDS_CANCEL_AFTER_DAYS_LAUNCHABLE`. What that does to a raid the LLM planned is
#1024's rig question. Until a rig run answers it, the raids view says plainly what the AI may
still do (`projects_raids.AI_SIDE`, shown as `raid_ai` and with the raid orders), and every order
returns the phase the next save shows, so a raid the AI launched or cancelled is seen.

## What cancels a raid, and the raid AI hold (#1120)

Every cancel goes through 0x1078320(raid, 5). Its callers:

- `CCancelRaidCommand` (0x1bcd920 -> 0x1077590): the screen's button, the DLL's `cancel_raid`,
  and the raid AI.
- The engine's daily raid update (0x1079130 -> 0x107b230). It cancels a raid when its start base
  is no longer held by the raider or a country that lets it in, its target or type is gone, its
  unit group is gone, changed or no longer fits the type (0x150a710, 0x150ac40, 0xaf1e80), the
  type's trigger at +0x2b0 holds, or, before launch, the target check (0x10759b0) or the type's
  `available` (0xaf15e0) fails. A war is not checked there: `launchable` (most often
  `has_war_with = FROM`) is asked only for a launch. So a player prepares a raid without a war,
  and `plan_raid` does not refuse one; it says that the launch will need the war
  (`raid_plan.launch_note`).
- Two bulk paths for a whole country (0x158ba00, from ten callers, and 0xefe2d0).
- The raid AI, once a day per country (0x1b0f360 -> 0x1b0f010; the hour staggered by the tag).

The P1 rig run's raid 469 (facility_strike on a SOV naval facility, planned 1941-02-12, cancelled
1941-03-23 while ASSEMBLING) was the raid AI's score going to zero or the engine's unit/base check;
not the missing war. The rig run asked for in #1120 tells which, from the wing's lines.

**The hold.** The raid AI is not a module with a vtable slot: CAIMilitaryMinister's hourly update
(slot 13, 0x1153510) calls it directly at 0x11536ab. With `FLAG_CALL_HOLD` (4096) the DLL points
that one call at its own function, through a jump placed within reach of it; that function returns
at once when the raid AI's country (its tag at +8) is held, and calls 0x1b0f360 otherwise. So
every other country's raid AI, and the rest of the held country's AI, run as before.

- Every country whose raids go by command is held (`deskcmd.RAID_HOLDS`): `call_holds.raids`
  is confirmed from the V1 raid pass and raids have left `UNPROVEN` (#1218).
- Nothing is patched unless the call site is `call 0x1b0f360` (E8 and its operand), the
  operand is 4-byte aligned, and 0x1b0f360 starts with the layout's 8 bytes; a mismatch is
  refused by name. The DLL also checks the game build (PE timestamp) at load, and a hold is taken
  only on the game's main thread with a game loaded, like every other post.
- A lease. The responder renews the hold every 60 s for 180 s (`RaidRoute.keep_hold`). The call
  is written back on a release, when the last hold lapses (the first raid AI call that finds no
  country held writes it back), and when the DLL is unloaded. A harness that dies gives the raids
  back to the game's AI within three minutes.
- With the raid AI held, nothing launches the LLM's raid for it and the AI spends none of the
  country's command power on raids of its own: a raid costs the type's `command_power` at the
  plan, as for a player, and nothing comes back on a cancel. `RAIDS_CANCEL_AFTER_DAYS_LAUNCHABLE`
  is read only by the define loader and the raid AI (0x1b0f148), so a held country's prepared raid
  does not expire; the engine's own checks above still drop it. A raid turning PREPARED wakes the
  LLM (`raid_ready`), with the launch order and the date the AI would cancel it if the hold lapsed.
- A rise in the country's own bomb stock (sp_nuclear_bomb completed, a kept test bomb, a reactor)
  wakes the LLM too (`bomb_ready`, #1228), naming plan_raid with the strike type that drops it.

## Bomb stock (#1265, corrected by #1332)

The save's `countries.<TAG>.nukes = { { amount nukes_ready } { amount nukes_ready } }` (fission,
then thermonuclear) holds the stock: `amount` is 1000 x bombs + production progress toward the
next bomb. Seen live in V1-B option B (livechecks/NB and P, USA): cancelling raid 545 added
exactly 1000 (270.44819 to 1270.44819, the same date), and planning raid 549 took exactly 1000
(1284.53820, plus 4 daily ticks of 4.69667, less 1000, is the next save's 303.32488). #1265 read
the amount as progress only and called V1-B's USA on 1943-08-01 (amount=1018.79) "no bomb"; that
was one bomb and 18.8 toward the next, and USA planned nuclear raid 529 with it later in 1943.
The NUCLEAR_BOMB_PRODUCTION_SCALE define (2555) sets the production rate, not the size of a bomb
in the amount. What `nukes_ready` holds is not confirmed; the harness does not read it.

`raid_plan.bomb_counts` reads the free fission bombs as floor(amount / 1000), cross-checked with
the game's own count, the trigger `num_of_nukes`, which the bridge keeps as the country variable
`llmb_nukes` (llm_bridge_telemetry.txt) for every country the harness runs. When the two differ
the mismatch is logged and the lower is used (the bridge's value lags a refresh: B3 showed 0
with the amount at 1270). A planned raid carries `nukes=1` at once, but the amount gives the bomb
up only at the next daily tick (B5 at 8.6.10 still 1284.5; P_1 down by exactly 1000), so a raid's
bomb is taken off the count only on the save day the harness first sees it carrying one. A raid
first seen already carrying a bomb (planned before this run) is taken off for that one day: the
lower count, one day only. With no nukes block and no `llmb_nukes` the count cannot be read, and
since the game never checks the stock, that is a refusal, not a guess.

The second (thermonuclear) block is counted the same way (#1448). The edited-save check EDIT-B2
(USA, 1945) saw it: planning thermonuclear raid 555 took the second amount from 1013.70 to 30.14
(exactly 1000 plus the daily gain) with the fission block untouched, and the launch hit SPR's
state 790 (fallout_thermonuclear, raid ENDED with SUCCESS). So a thermonuclear strike from an air
base is offered like the fission one. The count must be right, because the game itself would not
stop a strike planned without a bomb: the raid create command's validity (CCreateRaidCommand
0x1bceb30, hoi4.exe 1.20.2.1) checks the type, actor, target, source, unit and its requirements,
and duplicates, but not the bomb stock, and the launch command's (0x1bcf520) checks only that the
raid exists. A strike from a rocket site or a submarine stays refused: no order deploys a missile
yet (#1447). `bomb_ready` fires when the free count
rises; cancelling a nuclear raid that carries a bomb puts it back in the stock.

A bomb the game has put on a raid is written on the raid record, `nukes=1` (#1274): V1-B's USA
raid 535 carried it from ASSEMBLING on 1944-02-01 until the AI launched it to SUCCESS on
1944-03-08. That bomb counts for that raid's launch only (`raid_plan.bombs_to_find`), never for
another raid or a new plan, and the raids view shows it as `bombs_on_raid` in `your_raids`.

## The LLM's orders (#1023)

At `raids=command` with `--command-dll` (cli `_command_routes`, `deskcmd.RaidRoute`):

| order | arguments | the screen's checks made from the save before posting |
|---|---|---|
| `plan_raid` | `type`; `target_province`, `target_state` or `target_building` + `target_province`; `air_wing` or `division`; optional `source` (+ `source_state`, `source_province`, `source_ship`, `source_building`), `risk_level`, `auto_launch` | the type exists and is this country's; its command power; for a nuclear type a free bomb of its `nuke_type` in stock (#1265, #1332); the target is of a kind the type takes and not held by the country or its faction; one unit, the country's, meeting one of the type's `unit_requirements` (planes of a matching unit type or equipment in one wing; battalions in one division); the source is one of the type's starting points, has the building, and is controlled by the country or its faction; no raid of the country on the same target |
| `launch_raid` | `raid` | the raid is the country's and PREPARED; at war with its victim when the type's `launchable` asks; a free bomb in stock for a nuclear type (#1265, #1332), unless the raid record already carries it (#1274) |
| `cancel_raid` | `raid` | the raid is the country's and ASSEMBLING, PREPARING or PREPARED; a bomb on the raid goes back to the stock (seen live, #1332) |
| `set_raid_risk` | `raid`, `risk_level` (0 low, 1 medium, 2 high) | as `cancel_raid`; posts `CSetRaidRiskLevelCommand` (0x1bcd080), static until a rig run (#1290) |
| `set_raid_auto_launch` | `raid`, `auto_launch`, optional `min_success` (0, 20, 40, 60 or 80; default 40) | as `cancel_raid`; on posts `CSetRaidAutoLaunchOption` (0x1bccf90) with the threshold, then `CSetRaidAutoComplete` (0x1bccea0) with 1; off posts only the toggle with 0. Static until a rig run (#1290, #1469) |

The raids view (`raids`) lists the country's command power and bombs, the types it has a
qualifying unit for (with what it is short of), and per type (`id=<type>`) the target kinds, the
sources it can start from and the units that qualify. Everything else is the engine's check, as
for a click. Without the route the three orders are refused with the reason. All three layouts
are confirmed (create and cancel #1114, launch #1218), so they post under the default profile;
an older `unproven=raids` is still taken and changes nothing. The raid
phases are the executable's (0x2a0b1a0): NONE, ASSEMBLING, PREPARING, PREPARED, IN_PROGRESS,
ENDED. A captured general's rescue is not carried yet: the leader's handle is not read from the
save.
