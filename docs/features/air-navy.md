# Air missions and naval task forces (#9)

Module: `src/hoi4_harness/air_navy.py` (plugin in `hooks.PLUGINS`). Tests: `tests/test_air_navy.py`.

## What the model can see

**`air_missions`** (no id): its air wings grouped by strategic region, as `<planes> <type> <mission>`
per group, with "(not flying)" for a wing that has a mission assigned but is not flying it now,
and the air map's colour over each region where it has an active mission (yours / contested /
ENEMY's / no fighters either side). Wings with no mission are summed by plane type. `id=<region
id>` lists each wing there (name, planes, type, mission, efficiency, base state, experience);
`id=<text>` finds wings by name.

The colour is `airsup.estimate`: fighters (incl. heavy, carrier, interceptors) on superiority or
interception, its own and its faction's against the countries it is at war with. Only the band is
shown, never the enemy's plane count, and only where its own wings fly (as the game colours the air
map). The save keeps no per-region superiority figure (checked: `strategic_air` has only air bases
and per-country wing pools; `effective_air_superiority` is per own wing), so this is an estimate.

**`task_forces`** (no id): its task forces as `fleet / task force: ships by type; mission (and the
mission's regions); location region; admiral; average organisation; last combat date`.
`enemy_spotted` lists enemy task forces (countries at war with it) with ships by type and region,
only under a detection signal: a spotting process of its own or a partner's (the defines' levels),
a battle report of the last 72 hours that reached it (shown to it, or its or a partner's ships in it;
the report's ships), or as a low spot a surface force in a sea region it patrols or flies a
naval-search air mission over (naval strike, port strike, recon, naval patrol, mines, kamikaze). A
submarine-only task force only by spotting or a report. No enemy admiral, organisation or mission. `id=<region id>` shows that region;
`id=<text>` finds own task forces by name (adds home base and average strength).

Both views stay well under 15k characters (`MAX_CHARS` trims the list and says so). On the
1939 save: GER air 1.1k chars, GER navy 1.4k, ENG navy 4k.

### Files and save fields read

- Save (newest, text): `strategic_air={ air_base={id state} <TAG>={ air_wing_pool={ definition
  air_base air_wings={ count experience name mission={ type active executing_mission
  strategic_region effectiveness } } } }`; every `fleet={ name home_base task_force={ name location
  logical_country last_combat_date ship={definition organisation strength} mission={ mission
  accessible_regions } naval_headquarter } }`; `navy_leader={ name naval_headquarter={id} }` for the
  admiral. Parsed once per save file (size + mtime), ~10 s on a 72 MB save.
- Wars and factions: `ViewContext.world` (world_public: `war_relation`, factions).
- Map: `map/strategicregions` + `map/definition.csv` (regions.read_regions) for province -> region
  and sea regions; names from localisation (airsup.region_names).

### Decoding, and where it was proven

- Air `mission.type` is a bit mask in the order of `NAir.MISSION_COMMAND_POWER_COSTS` in
  `common/defines/00_defines.lua` (AIR_SUPERIORITY, CAS, INTERCEPTION, STRATEGIC_BOMBER,
  NAVAL_BOMBER, DROP_NUKE, PARADROP, NAVAL_KAMIKAZE, PORT_STRIKE, ATTACK_LOGISTICS, AIR_SUPPLY,
  TRAINING, NAVAL_MINES_PLANTING, NAVAL_MINES_SWEEPING, RECON, NAVAL_PATROL). On the 1939 save every
  active wing's `executing_mission` matched its bit (1 = air_superiority, 16384 = recon), and the
  types' `allow_mission_type` masks fit (fighters 2053 = superiority + interception + training).
  `executing_mission` is the same list's define name in lower case (`cas`, `strategic_bomber`,
  `naval_bomber`, `attack_logistics`, `naval_patrol` on the 1937 SPR saves, each on its bit); the
  view maps it to the same label as the bit. A wing holding several missions (514 = CAS + logistics
  strike) shows them all.
- Naval `mission.mission` indexes `NNavy.MISSION_FUEL_COSTS` (HOLD, PATROL, STRIKE FORCE, CONVOY
  RAIDING, CONVOY ESCORT, MINES PLANTING, MINES SWEEPING, TRAIN, RESERVE_FLEET,
  NAVAL_INVASION_SUPPORT). On the save, every "Reserve fleet" task force reads 8, the one with
  convoys in its regions 4, and those training in a region 7. (world_full.NAVAL_MISSIONS, used by
  `view=navy`, has a different, unverified order from 5 on.)

## What the model can do

Plan orders, compiled to country flags; the plan's file
`common/ai_strategy/llmb_<TAG>_air_navy.txt` holds one block per (order, id, level) the plan uses:

```
llmb_SOV_an_mission_convoy_escort_more = {
	enable = { tag = SOV has_country_flag = llmb_SOV_an_mission_convoy_escort_more }
	abort_when_not_enabled = yes
	ai_strategy = { type = naval_mission_threshold id = MISSION_CONVOY_ESCORT value = -100 }
}
```

| order | ai_strategy | values | proof |
|---|---|---|---|
| `naval_mission_priority {mission, level more/less/clear}` | `naval_mission_threshold id = MISSION_<X>` | more -100, less +150 | ENG.txt:1466 (`MISSION_PATROL` -100), JAP.txt:969 (`"MISSION_CONVOY_ESCORT"` 150, "puts our threshold at 250"); the base is `NAI.MIN_NAVAL_MISSION_PRIO_TO_ASSIGN` (escort 100, others 200), so lower = more regions get the mission |
| `naval_invasion_priority {level more/much_more/clear}` | `naval_invasion_focus` | 30, 400 | ENG.txt 10-30, JAP.txt 200-400 |
| `naval_invasion_priority {region, level more/less/clear}` | `naval_invasion_support_priority id = <sea region>` | 200, -100 | ENG.txt:1267-1292, 3200 |
| `invasion_sea_control {level more/clear}` | `naval_invasion_dominance_weight` | 30 | `common/ai_strategy/_documentation.md`, USA.txt:1919 |
| `air_mission {mission, region}` | none: always refused | | see limits |

All four strategy types are in the documentation's "Related to navies" list except
`naval_invasion_support_priority`, which vanilla ENG.txt uses. The mission ids beyond the two vanilla
uses (`MISSION_STRIKE_FORCE`, `MISSION_CONVOY_RAIDING`, `MISSION_MINES_PLANTING`,
`MISSION_MINES_SWEEPING`, `MISSION_NAVAL_INVASION_SUPPORT`) appear as identifiers in `hoi4.exe` and
in no localisation file; they have no vanilla script use, so they are the least certain part.
`tag`, `has_country_flag`, `set_country_flag`, `clr_country_flag` are in the triggers/effects
documentation; `enable`/`abort_when_not_enabled` is the shape of every vanilla ai_strategy plan.

The orders are free and unilateral, as the panel's own choices are; they change what the game's
AI does with the navy, not the navy. `clear` drops the flag. A revised plan that drops an order
stops its block (the file is rewritten without it).

Not duplicated: naval dominance, convoy raiding region, avoid region, strike force home base and
air superiority by region (`set_region_order`, `steer_navy`, `air_mission`), invasion of a country
(`set_ai_directive invade`), plane and ship mix (`steer_production units`).

## Limits

- **Air missions by type cannot be chosen.** No effect assigns a wing's mission and no ai_strategy
  type picks one (the documentation's only air token is `strategic_air_importance`, which already
  backs `set_region_order air_superiority`). `air_mission` refuses with that explanation and points
  to the nearest orders. Re-basing wings, carrier air groups and day/night schedules are not
  reachable either.
- Task forces cannot be formed or given a mission, engagement level or admiral: the naval goals in
  `common/ai_navy/goals` take only `available_for`/`blocked_for` tags, no trigger, so they cannot be
  gated on a flag. Steering is through the thresholds above.
- Enemy spotting is approximated from presence (no per-country detection record in the save):
  radar, coastal and air spotting are not modelled, so a region nobody watches shows nothing;
  in a watched region every enemy surface task force is listed, where the game's spotting could
  still miss one.
- The air colour is an estimate from fighter counts; the game also weighs agility, detection and
  more.
- Steering values follow vanilla uses; how strongly they move the AI is unmeasured in a live game.
