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
| `NRaids::NNet::CSetRaidAutoLaunchOption` | launch by itself when ready | 0x1bccf90 | 0x38 | v2: handle, int |

`CRemoveRaidCommand` and `CSetRaidAutoComplete` exist too and are not laid out.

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

## The LLM's orders (#1023)

At `raids=command` with `--command-dll` (cli `_command_routes`, `deskcmd.RaidRoute`):

| order | arguments | the screen's checks made from the save before posting |
|---|---|---|
| `plan_raid` | `type`; `target_province`, `target_state` or `target_building` + `target_province`; `air_wing` or `division`; optional `source` (+ `source_state`, `source_province`, `source_ship`, `source_building`), `risk_level`, `auto_launch` | the type exists and is this country's; its command power; for a nuclear type a bomb of its `nuke_type` in stock; the target is of a kind the type takes and not held by the country or its faction; one unit, the country's, meeting one of the type's `unit_requirements` (planes of a matching unit type or equipment in one wing; battalions in one division); the source is one of the type's starting points, has the building, and is controlled by the country or its faction; no raid of the country on the same target |
| `launch_raid` | `raid` | the raid is the country's and PREPARED; at war with its victim when the type's `launchable` asks; a bomb in stock for a nuclear type |
| `cancel_raid` | `raid` | the raid is the country's and ASSEMBLING, PREPARING or PREPARED |

The raids view (`raids`) lists the country's command power and bombs, the types it has a
qualifying unit for (with what it is short of), and per type (`id=<type>`) the target kinds, the
sources it can start from and the units that qualify. Everything else is the engine's check, as
for a click. Without the route the three orders are refused with the reason; while the layouts
are `static` they post only with `unproven=raids` (`--command-route raids-unproven`). The raid
phases are the executable's (0x2a0b1a0): NONE, ASSEMBLING, PREPARING, PREPARED, IN_PROGRESS,
ENDED. A captured general's rescue is not carried yet: the leader's handle is not read from the
save.
