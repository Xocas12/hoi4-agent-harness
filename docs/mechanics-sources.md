# Mechanics the model is told, against the wiki and the 1.20 files

Checked 2026-12-26 against the HOI4 1.20.2.1 install (`launcher-settings.json` rawVersion) and the
official wiki, hoi4.paradoxwikis.com. Repo lines are at `a630731` (origin/main when the check
started). [mechanics-guide.md](mechanics-guide.md) is the broader 11-29 audit by mechanic; this
file is the claim-by-claim table of what the model reads. Nothing here quotes the wiki; each verdict is a summary in our words with the page cited.

Rules used:

- **Files win.** The wiki is often a version or two behind. Where it disagrees with the 1.20 files
  the files decide the verdict, and the disagreement is listed in its own table at the end.
- **Verdicts.** `ok`: matches the files (and the wiki where it has a page). `wrong`: the files
  contradict it. `outdated`: true once, or true only with a DLC or setting the text does not name.
  `unverifiable`: neither the wiki nor the files settle it (patch-note history, AI habits, advice).
- **How the wiki was read.** The live wiki answers scripts with a JavaScript challenge, so pages
  were read from Internet Archive captures (newest capture on or before 2026-12-26). The page
  footers give the edit date and the version category; both are in the page list at the end.

Paths: `S` = `src/hoi4_harness/guidance/strategy.md`, `P/` = `src/hoi4_harness/guidance/playbooks/`,
`D` = `common/defines/00_defines.lua` in the install, `W/` = `https://hoi4.paradoxwikis.com/`.

## Corrections made

| Issue | PR | What was wrong |
|---|---|---|
| #745 | #747 | a tech past its year was said to be cheaper; the first MIO size-up was said to be 700 funds |
| #749 | #750 | war support gating declarations; convoy routes through enemy water "blocked"; command power "assigns" leaders; planning "lost when the plan changes"; civil wars won "by the capital's states"; a capital-holder peace claim and a white-peace option |
| #751 | #753 | Spain's civil war on a fixed July 1936 date; France's 1936 Stronghold Network without its DLC condition |

## Claims

### Combat

| Claim | Repo | Wiki | Files | Verdict |
|---|---|---|---|---|
| Terrain width 70/60/50/80, +half per extra direction | S:367 | W/Land_battle | `common/terrain/00_terrain.txt` combat_width, combat_support_width | ok |
| Over-width costs 1% per percent over, capped at -33% | S:367 | W/Land_battle | D `COMBAT_OVER_WIDTH_PENALTY` -1, `_MAX` -0.33 | ok |
| Infantry, tank, motorised 2 wide, line artillery 3, support 0 | S:367 | W/Land_battle (says SP artillery 3) | `common/units/*.txt` combat_width; SP artillery is 2 | ok (wiki outdated on SP artillery) |
| Stacking: 5 plus 3 per extra direction, -2% each | S:435 | W/Land_battle | D `COMBAT_STACKING_*` | ok |
| Out of supply in combat: attacker -25%/-65%, defender -35%/-15% | S:430 | W/Land_battle | D `COMBAT_SUPPLY_LACK_*` | ok |
| Enemy air superiority: up to -35% defence and breakthrough, -30% speed; CAS up to +25% | S:400 | W/Air_warfare, W/Air_missions | D `ENEMY_AIR_SUPERIORITY_IMPACT`, `_SPEED_IMPACT`, `AIR_SUPPORT_BASE` | ok |
| River -30%/-60%, forts -15% a level, night -50%, encircled -30% | docs/mechanics-guide.md:86,98,130 | W/Land_battle | D `RIVER_CROSSING_PENALTY*`, `BASE_FORT_PENALTY`, `BASE_NIGHT_ATTACK_PENALTY`, `ENCIRCLED_PENALTY` | ok |
| Army intel 5 to 50 gives up to +15% | S:440 | W/Land_battle, W/Intel | D `ARMY_INTEL_COMBAT_BONUS_*` | ok |
| Planning: +2% a day to 30%; lost slowly while moving or fighting | S:298 (was "lost when the plan changes"), docs/tactics.md:46 | W/Battle_plan | D `PLANNING_GAIN`, `PLANNING_MAX`, `PLANNING_DECAY` 0.01, `PLAYER_ORDER_PLANNING_DECAY` 0.03 | wrong in S:298, fixed #749; tactics.md ok |
| Plan execution: careful 25 and full supply, no attack on forts 5+; balanced 0; rush -200 | S:469 | W/Battle_plan (no numbers) | D `PLAN_EXECUTE_*` | ok |
| Entrenchment +2% defence a level | docs/tactics.md:44 | W/Land_battle | D `DIG_IN_FACTOR` 0.02 | ok |

### Economy, laws, politics

| Claim | Repo | Wiki | Files | Verdict |
|---|---|---|---|---|
| Economy laws: consumer goods 35/30/25/20/15%, war support 15/25/50/80, war economy needs fascist, communist or an enemy over 40% of your industry, total mobilisation costs 3% recruitable | S:368-375 | W/Laws is a 1.8 page | `common/ideas/_economic.txt` | ok |
| Every law change costs 150 political power | S:377 | W/Laws (1.8) | `_economic.txt`, `_manpower.txt` cost = 150 | ok (base; modifiers change it) |
| Trade laws +15/+10/+5% output and construction, research +10/+5%, export 80/50/25/0% | S:379-384 | W/Trade | `_economic.txt` | ok (Limited Exports also gives +1% research, unmentioned) |
| Conscription 1.5/2.5/5/10/20/25% | S:386-395 | W/Manpower | `common/ideas/_manpower.txt` | ok |
| Energy: 10 + 9 per coal, 0.25 a factory scaling 0.0225 to 6.6; powered 5/4.5/2.5, unpowered 4/3.5/2.0; law multipliers; energy infrastructure -7.5% a level | S:398 | W/Production (edited 2026-09-18) | D `BASE_COUNTRY_ENERGY_PRODUCTION`, `RESOURCE_TO_ENERGY_COEFFICIENT`, `POWERED_FACTORY_SPEED*`, `BASE_FACTORY_SPEED*`; `00_buildings.txt` | ok |
| Stability over 50%: +20% output, -20% consumer goods, +10% PP; under: -50% output, -20% PP | S:399 | W/Stability (1.9) says -50%/+20% PP | `common/modifiers/00_static_modifiers.txt` stability_good/bad | ok (wiki outdated) |
| War support under 50%: -50% mobilisation, -95% command power, surrender limit up to -30% | S:399 | W/Surrender | `00_static_modifiers.txt` war_support_bad_modifier | ok |
| War support gates war declarations | S:101 | W/War_goal | no `war_support` in `common/wargoals`, `common/scripted_diplomatic_actions` | wrong, fixed #749 |
| A tech past its year costs less | S:92, S:237 | W/Research (1.19) | D `BASE_YEAR_AHEAD_PENALTY_FACTOR` only; no behind-year cost define | wrong, fixed #745 |
| Tech base 110, ahead penalty factor 2, 30 points banked, licence +20%, sharing up to +50% | S:449 | W/Research | D `BASE_TECH_COST` etc. | ok |
| Germany starts on partial mobilisation | P/GER.md:8 | none | `history/countries/GER - Germany.txt` add_ideas | ok |
| Germany has no oil or rubber | P/GER.md:8 | none | GER states in `history/states`: oil 2, rubber 0 | ok |
| USA: world tension gates the laws | P/USA.md:18 | W/World_tension | D `WAR_SUPPORT_TENSION_IMPACT` 0.4 feeds war support, which gates the laws | ok (indirect) |
| A guarantee costs 15 PP more per guarantee held | src/hoi4_harness/policy_effects.py:464 | W/Diplomacy | D `GUARANTEE_COST` 15 | ok |
| Embargo 100 PP and 30 tension generated by the target | src/hoi4_harness/baked_effects.py:58 | W/Diplomacy (no numbers) | D `EMBARGO_COST`, `EMBARGO_THREAT_THRESHOLD` | ok (modifiers change both; #674) |
| Command power recruits and assigns leaders | S:247 | W/Commander | D `PROMOTE_LEADER_CP_COST`, `UNIT_LEADER_ASSIGN_TRAIT_COST`, `PREFERRED_TACTIC_COMMAND_POWER_COST`, `BASE_SEND_ATTACHE_CP_COST`; no assign cost | wrong, fixed #749 |
| Recruiting a leader: 5 CP per leader held, max 80 | S:470 | W/Commander | D `ARMY_LEADER_COST`, `ARMY_LEADER_MAX_COST` | ok |
| A declared war adds 10 tension with a war goal, 14 without | S:401 | W/World_tension | D `TENSION_CB_WAR`, `TENSION_NO_CB_WAR` | ok (base; scaled down after 1936 by `TENSION_TIME_SCALE_*`) |

### Supply, fuel, logistics

| Claim | Repo | Wiki | Files | Verdict |
|---|---|---|---|---|
| 72 hours of carried supply; full penalty at 30 days: 20% attrition, -80% speed, -20% org regain, max org x0.35 | S:428-429 | W/Logistics (stored supply 150%, 2-3 days) | D `SUPPLY_GRACE`, `MAX_OUT_OF_SUPPLY_DAYS`, `OUT_OF_SUPPLY_*`, `SUPPLY_ORG_MAX_CAP` | ok |
| Capital supply 5 + 0.3/0.6/0.4 per civ/mil/dockyard | S:431 | W/Supply | D `CAPITAL_SUPPLY_*` | ok |
| Rail 10 + 5 a level, 5 levels; captured rail 10 days (5 core) | S:432 | W/Logistics (15 at level 1, 35 at 5) | D `RAILWAY_BASE_FLOW`, `RAILWAY_FLOW_PER_LEVEL`, `MAX_RAILWAY_LEVEL`, `RAILWAY_CONVERSION_COOLDOWN*` | ok |
| Full motorisation 60 trucks, +2.2 reach | S:433 | W/Logistics | D `SUPPLY_HUB_FULL_MOTORIZATION_*` | ok |
| Newly occupied land gives less local supply | S:192 | W/Logistics (state supply, no core rule) | D `NON_CORE_MANPOWER_STATE_SUPPLY` 0.2 | ok (files) |
| Fuel: start 25%, capacity 50,000; unit penalty from 25% of its own fuel, 0.4 speed and 0.1 stats when empty | S:434 | W/Fuel | D `STARTING_FUEL_RATIO`, `BASE_FUEL_CAPACITY`, `FUEL_PENALTY_START_RATIO`, `OUT_OF_FUEL_*` | ok |
| A convoy route through enemy-held water is blocked | S:133 | W/Trade (route scoring) | D `REGION_THREAT_LEVEL_TO_AVOID_REGION`, `..._BLOCK_REGION` are AI route settings | wrong, fixed #749 |
| 0.25 convoys per supply, 25% fewer through controlled water | S:413 | W/Naval_invasion | D `SUPPLY_CONVOY_FACTOR`, `CONVOY_CONTROLLED_ROUTE_COST_REDUCTION_FACTOR` | ok |

### Navy and air

| Claim | Repo | Wiki | Files | Verdict |
|---|---|---|---|---|
| Control at 60% of needed dominance; +2%/-4% a day | S:408-409 | W/Naval_invasion (Lua error where the number should be) | D `DOMINANCE_*` | ok |
| Mission weights 1/1/1/0.5/0.5/0.3/0 | S:410 | none | D `MISSION_DOMINANCE_RATIOS` | ok |
| Air base 0.02, radar 0.05, naval base 0.01 toward dominance | S:411 | none | D `*_DOMINANCE_FACTOR` | ok |
| Below 0.4 naval intel dominance falls, to half at 0.1 | S:412 | W/Naval_invasion | D `NAVAL_DOMINANCE_INTEL_LOW*` | ok |
| Convoy efficiency: back after 7 days, 0.04 a day, floor 0.05 | S:413 | none | D `CONVOY_EFFICIENCY_*` | ok |
| Invasion: 60 days, one plan, 4 divisions a plan at base | S:414, docs/mechanics-guide.md:259 | W/Naval_invasion, W/Land_warfare (old capacity system) | D `NAVAL_INVASION_PREPARE_DAYS`, `_PLAN_CAP`, `BASE_NAVAL_INVASION_DIVISION_CAP`; techs add `naval_invasion_division_cap` | ok (wiki outdated) |
| Naval invasions gain 2% planning a day | S:469 | W/Battle_plan says -100% malus | D `NAVAL_INVASION_PLANNING_BONUS_GAIN` 0.02, `_MALUS` 0 | ok (wiki outdated) |
| Port: 0.05 repair a level, 3 throughput a level; buildings to 15 | S:415 | none | D `NAVALBASE_REPAIR_MULT`, `SUPPLY_PORT_LEVEL_THROUGHPUT`, `MAX_BUILDING_LEVELS` | ok |
| Air base 200 planes a level; deploy 2 days; wing max 1,000 | S:418-419 | W/Air_warfare | D `AIRBASE_CAPACITY_MULT`, `AIR_DEPLOYMENT_DAYS`, `AIR_WING_MAX_SIZE` | ok |
| 3 planes per target; speed and agility caps 3.5 and 4.0 | S:420 | W/Air_combat | D `COMBAT_MULTIPLANE_CAP`, `BIGGEST_*_FACTOR_DIFF` | ok |
| AA building level = 5 superiority reduction; CAS at night x0.1; no fuel 0.25 efficiency | S:421-423 | W/Air_missions | D `ANTI_AIR_SUPERIORITY_MULT`, `CAS_NIGHT_ATTACK_FACTOR`, `MISSION_EFFICIENCY_MULT_AT_LACK_OF_FUEL` | ok |
| Region change regain 0.888/0.192/0.072 a day | S:424 | none | D `EFFICIENCY_REGION_CHANGE_DAILY_GAIN_*` | ok |
| 35% of a carrier's planes defend it | S:425 | none | D `CARRIER_PERCENTAGE_DEFEND` | ok (1.17 added carrier stances that set this share) |

### Intelligence, projects, MIOs, doctrine

| Claim | Repo | Wiki | Files | Verdict |
|---|---|---|---|---|
| Agency 30 days and 5 factories, upgrades 30 days, 1 slot per 5 upgrades, spymaster at 3 | S:438 | W/Intelligence_agency | D `AGENCY_*`, `BECOME_SPYMASTER_MIN_UPGRADES` | ok |
| Intel capped at 100; radar 10/10/20/20; allies share 30% of the gap | S:439 | W/Intel | D `COUNTRY_LEVEL_INTEL_MAXIMUMS`, `STATIC_INTEL_SOURCE_RADAR_MAXIMUMS`, `INTEL_FROM_ALLIANCE_FACTOR` | ok |
| Scientists 25/50/75/100 PP; levels 100/100/300/700/1500; 35% trait chance; 10 days to unassign | S:443 | W/Scientist | D `RECRUIT_SCIENTIST_COST`, `SCIENTIST_SKILL_LEVEL_*`, `DAYS_TO_REMOVE_SCIENTIST` | ok |
| Project: 100 progress a phase, 3 supply, 20% floor, 10 days to stop, 100 to dismantle, 20% to a captor | S:444 | W/Special_project | D `PROTOTYPE_PHASE_MAX_PROGRESS` etc. | ok |
| Faction: 3 projects, 3 supportive scientists | S:445 | none | D `MAX_PROJECT_COUNT`, `AMOUNT_OF_SUPPORTIVE_SCIENTISTS` | ok |
| MIO design team +5% for 0.1 PP a day | S:446 | W/Military_industrial_organization | D `DESIGN_TEAM_RESEARCH_BONUS`, `ASSIGN_DESIGN_TEAM_PP_COST_PER_DAY` | ok |
| The first MIO size-up needs 700 funds | S:446 | W/Military_industrial_organization (800, then 1,048) | D `FUNDS_FOR_SIZE_UP` 700 + `_LEVEL_FACTOR` 100 x (size+1)^`_LEVEL_POW` 1.8 | wrong, fixed #745 |
| Mastery: 100 a reward, 40 a month, bank 200, training x0.1 | S:450 | W/Land_doctrine (1.19) | D `DEFAULT_REWARD_MASTERY`, `MAX_MONTHLY_MASTERY_GAIN`, `MASTERY_BANK_MAX`, `TRAINING_MASTERY_GAIN_FACTOR` | ok |
| 1.17 replaced the doctrine trees; grand doctrine plus subdoctrines | S:360 | W/Patch_1.17 | `common/doctrines` | ok |
| Designer slot costs 5/6/3/1; design team 0 | S:474 | W/Tank_designer | D `EQUIPMENT_MODULE_*_XP_COST`, `DESIGN_TEAM_CHANGE_XP_COST` | ok |
| Upgrade base and ramp 10/5 land, 25/5 navy and air | S:476 | none | D `*_EQUIPMENT_BASE_COST`, `*_RAMP_COST` | ok |
| AI designs at 35 army, 50 navy, 25 air XP | S:477 | none | D `DEFAULT_MODULE_VARIANT_CREATION_XP_CUTOFF_*` | ok |
| Chassis: light 2.7/6/20/1.1, medium 1940 4.0/6/40/1.0, heavy 1940 11/5/60/1.1 and 1 chromium | S:478 | W/Tank_designer | `common/units/equipment` light_tank_chassis_2, medium_tank_chassis_2, heavy_tank_chassis_2 | ok |

### Occupation, war score, peace, factions

| Claim | Repo | Wiki | Files | Verdict |
|---|---|---|---|---|
| Resistance target 35, -10 at peace, -5 claim, +0.2 per stability point lost, -0.5 per compliance, +10 if capitulated | S:453 | no 1.20 page captured | D `RESISTANCE_TARGET_*` | ok |
| Compliance 0.075 a day base | S:454 | none | D `COMPLIANCE_GROWTH_BASE` | ok |
| Occupation law list | S:455 | none | `common/occupation_laws` (also reconciliation, independent rule, senbu, secretaries general) | ok (the list says "include") |
| Surrender at 80%, floor 20%, x0.7 with no cores; 7 days; regain at 10% and the capital | S:458 | W/Surrender (1.8) | D `BASE_SURRENDER_LIMIT`, `MIN_SURRENDER_LIMIT`, `SURRENDER_LIMIT_MULT_FOR_COUNTRIES_WITH_NO_CORES`, `DAYS_OF_WAR_BEFORE_SURRENDER`, `UNCAPITULATE_LEVEL` | ok |
| A country capitulates when its lost victory points reach its surrender limit | src/hoi4_harness/guidance/doctrine.md:13 | W/Surrender | as above | ok |
| War score: province x4, 0.5 per 1,000 casualties, ships 0.05 per IC, convoys 0.05 each, bombing 0.02, lend-lease 0.003 per IC | S:459 | W/Patch_1.17: convoys now scored by IC like ships | D `WAR_SCORE_*`; `WAR_SCORE_GAIN_FOR_SUNK_CONVOY` still 0.05 | unverifiable for convoys (the sheet already says the file values may not be the whole story) |
| Contested bid x1.2; uncontested 1.15 rising 0.15 a turn to 1.6; uncontrolled x10, faction-controlled x0.5 | S:460 | W/Peace_conference | D `PEACE_COST_FACTOR_*`, `BASE_PEACE_TAKE_*` | ok |
| The capital-taker has a strong claim; a war can end in white peace | S:317 | W/Peace_conference, W/Surrender (capital bonus picks who a country capitulates to) | D `CAPITAL_CAPITULATE_BONUS_SCORE`; loc `DIPLOMACY_PEACE_PROPOSAL_TITLE` (conditional surrender), no white-peace action | wrong, fixed #749 |
| Conditional surrender: 3 months, half the war score, war leaders only | src/hoi4_harness/surrender.py:66-74 | none | D `BASE_CONDITIONAL_PEACE_MONTHS`, `_WARESCORE_RATIO`; loc refusal strings | ok |
| Truce 180 days, breaking it 200 PP; kicked member 60 days | S:461, S:466 | W/Diplomacy | D `BASE_TRUCE_PERIOD`, `TRUCE_BREAK_COST_PP`, `TRUCE_PERIOD_AFTER_KICKING_FROM_FACTION` | ok |
| Faction rule change 1 initiative; leadership at 40% influence; leader +200; theatre commander 3 | S:465 | W/Faction (edited 2026-10-27, marked outdated) | D `FACTION_*`, `BECOME_FACTION_LEADER_INFLUENCE_THRESHOLD` | ok |
| Civil wars are won by taking the capital's states | S:309 | W/Civil_war | ends by capitulation like any war | wrong, fixed #749 |
| Britain and France guarantee Poland | P/GER.md:18 | none | `common/ai_strategy/ENG.txt` guarantee POL; `common/national_focus/france.txt` give_guarantee = POL | ok (AI and focus, not scripted at start) |
| Balance of power bars: ITA, SWE, SWI, FIN, BRA, PRC, CZE, DEN, ETH | S:501 | W/Balance_of_power (1.14) | `common/bop/*.txt` | ok |

### Patch history and dated events

| Claim | Repo | Wiki | Files | Verdict |
|---|---|---|---|---|
| 1.17 released Nov 2025; factions, doctrines, invasions reworked | S:360 | W/Patch_1.17 (2025-11-20) | as above | ok |
| 1.17 "lowered naval dominance to 60%" | S:360 | W/Patch_1.17 does not list it | D `DOMINANCE_CONTROLLED_THRESHOLD_RATIO` 0.60 today | unverifiable (the value is ok; "lowered" is not in the notes captured) |
| 1.18: faction and sunk-ship war score cut; GER AI takes Service by Requirement; strike forces cannot avoid combat | S:361 | W/Patch_1.18 not captured (challenge page only) | none | unverifiable |
| 1.19 released Jun 2026 with regimental support row, Special Forces and Dispersed Operations doctrines | S:362 | W/Patch_1.19 (2026-06-10) | `common/units` regimental support | ok |
| 1.19 Sep and Oct passes: TD, SPG and SP AA nerfs, line tank HP, artillery breakthrough | S:362 | not captured | not checked | unverifiable |
| 1.20: Desperate Measures +50% mobilisation | S:363 | no 1.20 page captured | `common/ideas/SOV.txt` SOV_desperate_measures_ns mobilization_speed 0.50 | ok |
| 1.20: France starts with Stronghold Network | S:363 | none | `history/countries/FRA - France.txt`: only with Gotterdammerung | outdated, fixed #751 |
| 1.20: Stalin Line land forts | S:363 | none | not checked | unverifiable |
| Spain's civil war starts in July 1936 | P/SPR.md:6 | W/Civil_war | `events/Spain.txt` spain.1: after 1936-02-16, MTTH 151 days, off with La Resistance; `events/LaR_Spain.txt` | wrong, fixed #751 |
| Japan's war with China comes in 1937 | P/JAP.md:8 | none | by focus and AI timing | unverifiable |

### Advice and community claims

The `[community]` lines of S (economy opener, political power order, templates, designers, the
AI's naval habits), the coach and doctrine packs, and the playbooks' templates and sequences are
advice, not rules. They were read for factual slips only; the ones above are the only checkable
statements found.

## Wiki against the 1.20 files

| Topic | Wiki says | 1.20 files say | Wiki page |
|---|---|---|---|
| Stability and political power | -50% PP at 0% stability, +20% at 100% | `stability_bad_modifier` -20%, `stability_good_modifier` +10% | W/Stability (1.9, edited 2025-05-22) |
| Naval invasion capacity | global capacity 10/20/100 divisions by transport tech; 7 days per division | one plan at base, 4 divisions a plan (`BASE_NAVAL_INVASION_DIVISION_CAP`), 60 days base; Patch 1.17 notes describe this rework | W/Naval_invasion (edited 2026-03-27), W/Land_warfare (1.9) |
| Naval invasion planning | -100% malus on the 2% daily gain | `NAVAL_INVASION_PLANNING_BONUS_MALUS = 0` | W/Battle_plan (1.9, edited 2026-05-14) |
| Self-propelled artillery width | 3, like towed artillery | 2 (`sp_artillery_brigade.txt`); Patch 1.17 notes say it went from 3 to 2 | W/Land_battle (1.15, edited 2026-06-05) |
| War score for sunk convoys | Patch 1.17 notes: convoys now scored by IC like ships | `WAR_SCORE_GAIN_FOR_SUNK_CONVOY = 0.05` is still defined | W/Patch_1.17 |
| Naval supremacy threshold | the page renders a Lua error where the define should be | `DOMINANCE_CONTROLLED_THRESHOLD_RATIO = 0.60` | W/Naval_invasion |

## What could not be verified

- Patch notes after 1.19: the wiki has no captured 1.18 or 1.20 page (the 1.18 capture is the
  challenge page), so the 1.18 and the 1.19 Sep/Oct balance claims stand on the sheet's own
  `[notes]` tag.
- Engine behaviour no file states: whether a convoy-scored war score follows the define or the
  1.17 IC rule; how module `xp_cost` combines with the slot defines (S:475 already says it prices
  an upper bound).
- AI habits and timings (Japan's 1937 war, the Rhineland and Sudetenland conditions in
  P/GER.md:16), which depend on focus and AI weights rather than a fixed rule.
- Not covered in this pass: the hint and refusal strings of every module (the 12-26 audit read
  them against the files: #669, #670, #673, #674, #693, #694); the 1.20 Stalin Line forts; ship
  and plane module numbers (S:480-482).

## Wiki pages read

Edit date and version category are from each page's footer in the capture.

| Page | Edited | Version tag |
|---|---|---|
| W/Land_battle | 2026-06-05 | 1.15 |
| W/Land_warfare | 2025-05-17 | 1.9 |
| W/Battle_plan | 2026-05-14 | 1.9 |
| W/Logistics, W/Supply | 2026-01-09 | 1.11 |
| W/Fuel | 2025-12-10 | 1.16 |
| W/Air_warfare | 2026-10-17 | 1.16 |
| W/Air_missions | 2025-12-19 | 1.15 |
| W/Air_combat | 2026-11-26 | 1.15 |
| W/Naval_invasion | 2026-03-27 | (script errors) |
| W/Production | 2026-09-18 | 1.16 |
| W/Trade | 2026-03-14 | 1.16 |
| W/Manpower | 2026-10-17 | 1.8 |
| W/Laws | 2020-08-18 | 1.8 |
| W/Stability | 2025-05-22 | 1.9 |
| W/World_tension | 2026-06-29 | 1.16 |
| W/War_goal | 2026-05-28 | 1.8 |
| W/Diplomacy | 2026-10-17 | 1.9 |
| W/Surrender | 2023-09-11 | 1.8 |
| W/Peace_conference | 2025-08-31 | 1.16 |
| W/Civil_war | 2025-10-22 | 1.8 |
| W/Faction | 2026-10-27 | 1.9, marked outdated |
| W/Commander | 2026-08-04 | 1.16 |
| W/Research | 2026-12-13 | 1.19 |
| W/Land_doctrine | 2026-08-29 | 1.19 |
| W/Intel | 2026-11-26 | 1.16 |
| W/Intelligence_agency | 2026-03-14 | 1.16 |
| W/Scientist | 2025-03-31 | 1.16 |
| W/Special_project | 2026-12-09 | 1.15 |
| W/Military_industrial_organization | 2026-12-20 | 1.13 |
| W/Tank_designer | 2026-03-14 | 1.16 |
| W/Balance_of_power | 2026-06-23 | 1.14 |
| W/Patch_1.17 | 2025-11-25 | release 2025-11-20 |
| W/Patch_1.19 | 2026-06-11 | release 2026-06-10 |
