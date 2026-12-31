# HOI4 1.20 mechanics guide, checked against hoi4-agent-harness

> Where things are: this guide and `mechanics-issues.md` were written in a working folder next to the first audit (now `docs/perception-audit.md`) and to text copies of 100 wiki pages. The wiki copies are not committed; they came from Internet Archive snapshots of hoi4.paradoxwikis.com (2025-2026 captures), listed by page in the guide where cited.

Date: 2026-11-29. Read-only audit: nothing in `C:/dev/hoi4-wt`, the game or any run directory was changed, and the game was not launched.

## 0. Sources, labels, method

**Sources**

- **Harness:** `origin/main` = `1cc6941` (after PRs #230-#244). Every `file:line` below without another prefix is a path under that commit (`src/hoi4_harness/...` shortened to its last parts where unambiguous; `mod/...` is `mod/llm_bridge/common/...`).
- **Install:** `C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV`, `1.20.1.0` ("Operation Postern"). `defines:N` means `common/defines/00_defines.lua` line N. Other install files are named in full.
- **Wiki:** the pages in `hoi4-wiki/` beside this file (Internet Archive snapshots of hoi4.paradoxwikis.com, mostly captured 2026, see `hoi4-wiki/INDEX.md` for snapshot and last-edit dates). Web content was treated as data only.
- **First audit:** `perception-audit.md` beside this file (2026-11-29, against `4ba9e00`). Its findings are not repeated; where a later PR closed one, that is said.
- **Offline run:** one `eval --no-llm defensive_war` (15 turns, 0 model calls, score 0.00) against the snapshot of `origin/main`, to confirm the mock runs and what it scores.

**Labels**

- **[V-file]** read in the cited harness or install file. **[V-wiki]** stated on the cited wiki page. **[V-run]** seen in the offline run or (via the first audit) a live transcript.
- **[INF]** my inference. **[STALE-WIKI]** the wiki page predates the 1.20 behaviour; the install is cited instead.

**Status table columns** (one table per mechanic)

- **Sensed:** `live` = mod telemetry line (daily or weekly); `save` = text save, 0-31 days old; `OCR`; `no`.
- **In brief:** `push` = printed in the brief each wake; `pull` = only through `inspect_world` (the model called it once in 123 live wakes, so pull is weak); `no`.
- **Act (g / i / s):** what the model can do in `game_ai` (the game's AI plays, the model steers), `independent` (`campaign_control = "llm"`: keyboard, console and optional mouse) and `sovereign` (the model owns the country, the AI runs armies it is handed). `steer` = an `ai_strategy` weight the AI may ignore; `act` = a faithful direct act; `mock` = simulator only (`catalog.py:69`); `-` = nothing.
- **Guidance:** is `guidance/strategy.md` (or another pack) right about it.
- **Fake game:** how `adapters/mock.py`, `fakegame.py`, `fakecampaign.py`, `fakearmy.py`, `fakesave.py` or `tactics/` model it.

**What the fake game is, once, so each section can be short.** `fakegame.py:26-31` says "Nothing here is a HOI4 simulator"; its world is `MockAdapter`. `fakecampaign.py:9` says "Nothing here is HOI4". Only `tactics/` claims game numbers (`tactics/data/constants.json`, read from a 1.19.5 install). So offline tests check the harness plumbing (log reader, console channel, clock, loop), not whether a strategy is good. Where a test scores play quality on the mock (the eval scenarios), it is scoring against the mock's own rules, listed per mechanic below.

**Three findings that cut across sections** (details in the sections named)

1. **A whole 1.17+ mechanic is missing from every layer: energy and coal** (section 23). Unpowered factories give 4 / 3.5 / 2.0 output instead of 5 / 4.5 / 2.5 (`defines:633-639`). No telemetry line, no brief line, no guidance sentence and no fake-game rule knows coal exists (`git grep -i coal` and `energy` on `origin/main`: no hit outside a technology id).
2. **Three perceptions exceed what a human sees** (section 52): the `div` line counts enemy divisions in every enemy-held state in the world, not only at the front (`mod/scripted_effects/llm_bridge_divisions.txt:38-47`); the daily `war` line gives each enemy's exact division total whatever the army intel (`llm_bridge_telemetry.txt:156`, printed by `observation/render.py:66`); and the "estimate" intel band prints the true number rounded to 5 or 10 where the game shows a range of plus or minus 50-80% (`world.py:596-600` against `defines:4075-4079` and the wiki's Intel tables).
3. **The wiki is uneven for the systems rebuilt in 1.17-1.20.** 30 of the 100 pages fetched were last edited before 1.17 (`hoi4-wiki/INDEX.md`). Naval dominance is not described anywhere on it (the naval pages and the Intel page still say "supremacy", and Intel prints an "unrecognized define" error for it); the Faction page carries an update notice; coal and powered factories are on the Production page (edited September 2026) and in the 1.17 patch notes. The guidance was mostly written from the 1.20 files and is right where the wiki is stale; the exceptions are listed per section and in `mechanics-issues.md`.

---

# A. Land war

## 1. Land combat resolution

**What it is.** A battle is fought hourly in the defender's province. Each division turns soft and hard attack into a number of attacks by the target's hardness; the target absorbs attacks with defense (defender) or breakthrough (attacker); attacks past that pool hit four times as often [V-wiki Land_battle "Damage dealing"].

**Numbers [V-file].** Hit chance 10% while the target has defenses left and 40% after (`BASE_CHANCE_TO_AVOID_HIT` 90, `CHANCE_TO_AVOID_HIT_AT_NO_DEF` 60, `defines:925-926`). Dice: strength d2 x 0.060, organisation d4 x 0.053; an unpierced armoured attacker rolls d6 for organisation; an unpierced target halves both (`defines:902-914`). Shortest battle 4 hours (`defines:895`). Coordinated share 35% + coordination [V-wiki]. Damage output scales with remaining strength in 10% steps [V-wiki].

**A human sees** the battle bubble (0-100 odds), the battle window (both sides' divisions, organisation and strength bars, modifiers, tactics), and the tooltip of every modifier.

**Decisions it drives.** Whether to keep attacking, where to add divisions, when to stop a losing battle, what template beats what.

**How it fails.** Attacks that never exceed the defender's defense do 10% hits for days and burn the attacker's organisation; the model cannot see "attacks vs defense" at all.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: `combat` block, battles in flight only (`battles.py:232`); finished battles (`combat_data_entry`) unread | push: up to 5 battles with an estimated winner (`battles.py:529`, `world.py:898`) | steer (`set_front_order`, posture) / mock, plus mouse orders if recorded / via `assign_army_front` | right in kind (`strategy.md:35-38`); no numbers for hit chance | `tactics/combat.py:54-58` uses its own `A/(A+D')` hit rule and `hit_rate` 0.30 (`constants.json`, "sim"); the mock is a 2:1 division-count rule (`mock.py:430`) |

**Issues.** (a) The "who is winning" estimate is organisation burn-down (`battles.py:339`), not the game's attack-vs-defense comparison; it cannot say why a battle is being lost. (b) Casualties: `war_relation` casualties are parsed (`world_full.py:294`) but only shown by `view=diplomacy`; the first audit's `combat_data_entry` gap stands. (c) `tactics/` breakthrough rule `max(D - B, 0.25 D)` (`combat.py:57`) is not the game's (breakthrough is the attacker's own defense pool, it does not reduce the defender's defense), so a tank-heavy attacker is modelled as dealing more damage rather than taking less.

## 2. Organisation and strength

**What it is.** Organisation is staying power; at zero a division retreats. Strength is manpower and equipment (HP). Both recover out of combat, organisation fast, strength only as replacements and equipment arrive.

**Numbers [V-file].** Taking a province costs 20% of maximum organisation (`ORG_LOSS_FACTOR_ON_CONQUER`, `defines:1025`). Below 30% organisation a division slows on hostile moves (`LOW_ORG_FOR_ATTACK`, `defines:1026`). Equipment lost in combat is 70% of the strength ratio lost (`EQUIPMENT_COMBAT_LOSS_FACTOR`, `defines:1001`). Reinforcement: manpower in chunks of 10% of the template need, equipment at 0.3 speed (`defines:318-320`). Infrastructure scales organisation regain by 0.5 (`INFRA_ORG_IMPACT`, `defines:811`).

**A human sees** the green and orange bars on every counter, exact numbers in the division tooltip.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: `organisation`, `strength`, manpower ratio per own division (`world.py:399-403`); live: only "strength < 0.5" counts per state (`llm_bridge_divisions.txt:56`) | push: army average and "N under 30% org" (`world.py:888-892`, `condition.py:196`) | steer / - / - | right (`strategy.md:31-34`) | `tactics/` has both with sim-only recovery rates (`constants.json` "recovery", all "sim"); mock has neither |

**Issues.** The save writes no maximum organisation, so the share is "against the best copy of the same template" (`world.py:993`); a whole army worn down together reads as healthy. `unit_organization` (0-1) exists in division scope (`documentation/triggers_documentation.md`, cited by `llm_bridge_divisions.txt:4`) and is not counted in the `div` line.

## 3. Combat width, reserves, reinforcement, stacking

**Numbers [V-file].** Width by terrain: plains, hills, desert 70; forest, jungle 60; mountain, marsh 50; urban 80; each extra attack direction adds half (`common/terrain/00_terrain.txt:33-206`). Over-width penalty is 1% per **percent** over, joining stops when it would pass 33% (`COMBAT_OVER_WIDTH_PENALTY` -1 "per %", `..._MAX` -0.33, `defines:1111-1112`; the wiki formula is -100% x (total - width) / width). Reserves join at 2% an hour base (`REINFORCE_CHANCE`, `defines:1020`). Stacking penalty: 2% per division above 5, plus 3 more allowed per extra direction (`defines:1108-1110`). Defender attacked from several directions: -50% (`MULTIPLE_COMBATS_PENALTY`, `defines:945`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: per battle, divisions on the line and in reserve (`battles.py:94-122`); width used is not computed | pull (`view=battles`); brief shows division counts | steer `steer_army template` / `design_division_template` / same | **two errors** (below) | `tactics/` has width, over-width and stacking from the install; "extra_direction_width 0.5" is marked "sim" but matches the terrain file |

**Issues.** (a) `strategy.md:344` says "Width over the limit costs 1% per point". It is 1% per percent: one point over on a 50-width mountain is 2%, on 80-width urban 1.25% [V-file `defines:1111`, V-wiki Land_battle]. (b) `strategy.md:409` gives stacking as "more than 5 divisions"; it omits the +3 per extra direction (`COMBAT_STACKING_EXTRA`, `defines:1109`), which is what makes multi-direction attacks worth it. (c) No brief line says a battle is over width or stacked, though both are computable from the save's battle (unit list and terrain) and the templates.

## 4. Terrain, rivers, forts

**Numbers [V-file].** River crossing -30% attack (small) and -60% (large), speed -25% and -50% (`defines:937-940`). Forts -15% attack per level (`BASE_FORT_PENALTY`, `defines:944`). Terrain attack penalties per `common/terrain/00_terrain.txt` (forest -15%, hills -25%, mountain -50%, urban -30%, marsh -40%, jungle -30%; the values `tactics/data/constants.json` carries, re-read here and still right in 1.20). Infrastructure below maximum slows movement 5% per level (`defines:814`).

**A human sees** the terrain map mode, the province tooltip, river lines, fort icons.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| map files: terrain per province (`mapdata.py`), on each division and border state (`world.py:390-392`, `:650`); rivers and fort levels **not read** | push: terrain of border states; pull `view=borders`, `view=state` | steer front orders by state / `queue_province_building fortification` / same | right, qualitative (`strategy.md:42-45`) | `tactics/` terrain and rivers from the install; armour terrain modifiers from `units/medium_armor.txt`; forts absent |

**Issues.** Fort levels are in the save's province buildings (`read_provinces` reads only controller, VP, hub, rail: `world.py:215`) and matter for the careful execution rule (never attacks forts of level 5+, `defines:1085`). A front order "push" into the Maginot line gives no warning.

## 5. Weather, night, acclimatisation

**Numbers.** Night: attacker -50% (`BASE_NIGHT_ATTACK_PENALTY`, `defines:997`). Weather modifiers are in `common/weather.txt` (rain, snow, mud, sandstorm, blizzard; mud is the large one for movement and attrition), mud growth cut 80% by full infrastructure (`defines:763`). Acclimatisation in `common/acclimatation.txt` [V-wiki Weather].

**A human sees** the weather map mode and the battle window's modifier list.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: acclimatisation per division (`world.py:360`, `:410`); the save's `weather` block (81K lines) unread | pull only (causes in `view=divisions`) | - / - / - | one sentence (`strategy.md:44`), right | mock: a 1.2% daily "blizzard" on winter fronts that scales friendly strength by 0.95 (`mock.py:82-83`); nothing else |

**Issues.** No push for "mud season on the front you are pushing". Low priority: the AI's own planner already weighs weather.

## 6. Entrenchment and planning bonus

**Numbers [V-file].** Entrenchment +2% per level (`DIG_IN_FACTOR`, `defines:946`). Planning +2% a day to a base cap of 30%, decaying 1% (`PLANNING_GAIN`, `PLANNING_MAX`, `PLANNING_DECAY`, `defines:1028-1033`); naval invasions gain 2% a day (`defines:1031`). No army leader scales the cap by 0.8 (`defines:1278`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: `dig_in`, `dig_in_cap` per own division (`world.py:401-404`); planning not read | pull (`view=divisions` "dug_in") | steer (hold orders) / - / pace via `set_army_execution` | right (`strategy.md:46`) | absent from mock and `tactics/` |

**Issues.** `tactics/` scores "hold_line" and "break_line" with no entrenchment or planning, the two modifiers that most separate a prepared line from a fresh one; learned plans from it (`tactics/learned_plans.py`) under-value waiting.

## 7. Combat tactics

Chosen every 12 hours by the leaders (`TACTIC_SWAP_FREQUENCEY`, `defines:928`); recon advantage is worth 5 skill points in the pick (`defines:862`); a field marshal's preferred tactic gets +25% weight (`defines:932`). Definitions in `common/combat_tactics.txt`.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: current tactic per side (`battles.py:61-82`) | pull (`view=battles`) | - / - / - (preferred tactic is a leader setting no tool reaches) | not taught | absent |

No issue worth filing: tactics are automatic for a human too.

## 8. Encirclement, retreat, overrun

**Numbers [V-file].** Fully encircled: -30% (`ENCIRCLED_PENALTY`, `defines:963`). A unit with nowhere to retreat is destroyed; retreating units move 25% faster (`defines:1113`). An overrun unit is lost and gives 35 leader XP (`defines:1233`). Disbanding an encircled unit returns 20% of its manpower (`defines:1024`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save, computed: pocket search from each division's province (`condition.py:95`, `POCKET` 12) | push: "N encircled in <state>" (`condition.py:196`); wake rule `wake_on_encirclement` (`policy.py:108`) | steer / mouse orders / via army front | right (`strategy.md:157`) | `tactics/`: pockets and the -30% from the install; scenarios `close_encirclement`, `escape_encirclement` |

**Issues.** Enemy pockets (the opportunity) are not reported, only own ones.

## 9. Supply and logistics

**What it is.** Supply flows from the capital along railways to hubs and naval bases, then out by horse or truck; each province has a supply value and each division a supply ratio [V-wiki Logistics].

**Numbers [V-file].** Capital supply 5 + 0.3 per civilian factory, 0.6 per military, 0.4 per dockyard (`defines:4284-4287`). Rail flow 10 + 5 per level, 5 levels (`defines:4347-4348`, `:4280`). Captured rail unusable 10 days, 5 in a core, 0 in a civil war (`defines:4366-4368`). Naval base 3 throughput per level (`defines:756`). Full hub motorisation 60 trucks (`defines:4341`). River crossings cost 20% of flow (`defines:4330`). Trains: 0 in stock still gives 50% (`MIN_TRAIN_SUPPLY_FACTOR`, `defines:4392`). Grace 72 hours (`defines:1004`).

**A human sees** the supply map mode (flow per province, hub reach, the bottleneck link), each division's supply icon, the logistics alert.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: hubs and rail per province (`world.py:215`), each own division's supply ratio and days out (`world.py:402-405`), truck and train totals (`world_full.py:704`) | push: "N out of supply 6+ days in <state>" (`condition.py:40-41`, `:196`); pull `view=supply` | steer `steer_army trucks/trains/fuel`, `steer_production building` / `queue_province_building supply_hub`, `queue_construction infrastructure` / same | right and detailed (`strategy.md:53-58`, `:149-158`, `:401-407`) | `tactics/`: "full supply within 4 hops of a hub, -20% per hop" (`constants.json` "sim"); mock: a per-front supply number with a random opening band (`mock.py:74`) |

**Issues.** (a) Per-province flow and the limiting rail link are map-mode only; the harness can say that divisions are hungry, not why. The railway level per province is read, so the bottleneck on the path capital -> hub is computable and is not computed. (b) Railways cannot be queued by any tool (`catalog.py:44-56` has no `rail_way`), though rail is the usual fix. (c) `view=supply` filters hubs to the ones the country controls (`world_full.py:1037`): right for fair play.

## 10. Attrition, accidents, out of supply

**Numbers [V-file].** Out of supply builds over 30 days to 20% attrition, -80% speed, -20% organisation regain, organisation capped at 35% (`defines:1006-1012`). In combat without supply: attacker -25% attack and -65% defense; defender -35% and -15% (`defines:1104-1107`). Attrition damages organisation 0.08 and loses equipment at 0.5% chance, x1.2 while moving (`defines:918-920`). Training adds 5% attrition (`defines:1013`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: days out of supply, equipment missing per division (`world.py:345`, `:405`); attrition itself is not saved (`world.py:995`) | push (condition line); equipment gap push from the weekly `equip` lines (`observation/mechanics.py:52-58`) | steer / - / - | right (`strategy.md:155`, `:402-404`) | `tactics/`: a flat strength loss per hour after the grace; mock: "a losing front bleeds about a division every ten days" (`mock.py:396-403`) |

No new issue.

## 11. Fuel

**Numbers [V-file].** Fuel comes from excess oil: 2 an hour per excess oil plus 2 base (`defines:457-458`); capacity 50,000 base, start 25% (`defines:456`, `:459`). Penalties start below 25% of an army's need; at zero, speed x0.4 and fuel-using equipment at 10% of its stats (`defines:1238`, `:1256-1257`). Air missions without fuel run at 25% efficiency (`defines:1522`). The economy law changes fuel gain (civilian economy -40%, `common/ideas/_economic.txt:101`).

**A human sees** the top bar fuel number with hours remaining and the per-branch consumption tooltip.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: `fuel_k`, `max_fuel_k`, `fuelr` (`fuel_ratio`) and `convoys` on the daily state line, kept by the reader since #831 (`logtail.FIELDS`, `topbar_alerts.update`); save: `fuel_status` stock, max, gain, cost (`world_full.py:567-576`) | push, live: "fuel Nk of Mk (r%, +x.xk/day)" on the brief's Factories line, which the INDEX Now block carries (`topbar_alerts.bits`); from the save: "Fuel X of Y; convoys N" (`world_full.py:963-967`) | steer `steer_army fuel`, `steer_production building synthetic_refinery` / `queue_construction synthetic_refinery` / same | right (`strategy.md:57`, `:408`) | "Oil is displayed but inert -- the mock has no fuel consumption" (`mock.py:373`) |

**Issues.** (a) Closed by #831: fuel is live (the state line's `fuel_k`, `max_fuel_k`, `fuelr`), with the daily change taken between two days' readings. (b) "Days to empty" is still not printed; the live daily change is the number it would come from. (c) The fuel change covers one day, not a trend. (d) The alert strip's "Out of fuel" wakes the model (urgent at empty, a wake under 25% that stays open until over 35%, the defines' `FUEL_PENALTY_START_RATIO` and its buffer) and wakes it again when it clears (#832, `topbar_alerts.Watch`); the country's stock stands in for each army's.

## 12. Division design, templates, equipment designers

**Numbers [V-file].** Battalion widths: infantry, armour, motorised 2; line artillery 3; support 0 [V-wiki Land_battle]. Designer costs: add 5, replace 6, convert 3, remove 1 XP (`defines:671` and following). The AI waits for 35 army, 50 navy or 25 air XP before a modular design (`defines:2478`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: template names and armour share (`world.py:249-308`), own designs (`designers.read_variants`, `world.py:530`); the battalions of a template are not shown | push: divisions by template per state; pull `list_designs` | steer `steer_army template/roles`, `steer_production variant` / `design_division_template`, `design_equipment` (console effects, not live-verified per the first audit) / same | long and careful (`strategy.md:228-270`, `:446-456`); designer numbers were read from the files | fakegame accepts a template or variant effect and records it (`fakegame.py:1626-1677`); no stats follow from it |

**Issues.** (a) The model is never shown what its own templates contain (battalions, width, organisation, attack), which is the first screen a human opens before a war. `read_template_armour` (`world.py:287`) already walks the regiments. (b) Army XP, the currency for templates and designs, is not in the brief (save `experience_status`, first audit 4.3). (c) `strategy.md:468` "plus heavy weapons in the regimental row" was not checked against `common/units` here [INF: plausible for 1.19+, unverified].

## 13. Battle plans and the front AI

**Numbers [V-file].** Careful attacks at plan score 25+ with full supply and never into forts of level 5+; balanced at 0; rush at -200 (`defines:1082-1088`).

**A human sees** front lines, arrows, the plan's readiness and each army's execution mode.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: own `theatres` (fronts, orders, plan value) read only for sovereign mode (`armies.py`); under `game_ai` unread | push in sovereign mode ("armies and which hold a front"); `game_ai`: the standing front orders line (`front_orders.py:155`) | steer: `set_front_order` (ai_strategy `front_unit_request`, `front_control`, `force_concentration_*`, `invasion`; `front_orders.py:49-100`), `set_ai_posture` / mouse `draw_front_line`, `draw_offensive` (recorded points) / `assign_army_front`, `set_army_execution` | right (`strategy.md:272-279`, `:443`) | fakecampaign: surrender progress rises 0.4% a day x division ratio (capped 4) x 1.5 offensive or 0.7 defensive (`fakecampaign.py:137-150`) |

**Issues.** (a) The first audit's "effect not observable" was softened by #240 but there is still no read-back of whether a front order moved divisions: the country's own `theatres` block is the player's own delegated AI (allowed by the fair-play rule) and is unread under `game_ai`. (b) The fake campaign makes "offensive posture" strictly better (x1.5 progress, no cost), so an offline campaign run rewards permanent offensives; in the game an offensive into a stronger line loses the army.

## 14. Unit leaders, traits, command power, army spirits, medals

**Numbers [V-file].** Command power +0.4 a day to 80 (`defines:445-446`). Recruiting a leader costs 5 x the number already held, to 80 (`defines:729-731`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: commanders with skill and traits (`world_full.py:397`), command power (`world_full.py:574`) | pull (`view=commanders`, `view=economy`) | steer `steer_spending land_xp army_spirit`, `pp army_chief` / - / - | right but thin (`strategy.md:220-226`, `:444`); officer corps and army spirits are not explained | absent |

**Issues.** No mode can assign a general, promote, pick a trait or an army spirit. Under `game_ai` that is the AI's; in sovereign and independent mode nobody does it, and `sovereign.md` does not say so.

## 15. Experience

**Numbers [V-file].** Army XP at most 1.2 a day from combat and 0.08 from training (`defines:975`, `:1015`); air 2, navy 50 (`defines:1347`, `:1659`). Division training reaches level 2 on exercise, 1 on deployment (`defines:968-969`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: division experience (`world.py:406`), wing experience (`world_full.py:562`); the country's army, navy and air XP **unread** | no | steer `steer_spending` / spends through `design_*` | right in passing (`strategy.md:240`) | `fakegame.py:419` holds three XP numbers, spent by design effects, never earned |

**Issues.** The three XP pools are top-bar numbers a human reads constantly; they gate templates, designs and (before 1.17) doctrines. Not sensed in any channel.

---
# B. Air and sea

## 16. Air warfare

**What it is.** Wings fly missions over strategic regions from air bases in range. Air superiority is the ratio of the two sides' air power in a region; it penalises the enemy's ground troops and protects bombers [V-wiki Air_warfare "Air superiority"].

**Numbers [V-file].** Enemy air superiority costs ground troops up to -35% defense and breakthrough (0.7% a point) and -30% speed (`ENEMY_AIR_SUPERIORITY_IMPACT`, `..._SPEED_IMPACT`, `defines:951`, `:958`); divisional anti-air removes up to 75% of that (`defines:956`). Close air support adds up to +25% (`AIR_SUPPORT_BASE`, `defines:1016`) and does 10% at night (`defines:1448`). 200 planes per air base level (`defines:746`); a wing is at most 1,000 (`defines:1305`). Region colours: red under 40%, green over 60% [V-wiki]. Paradrops need 70% superiority (`defines:386`). Bombing costs the target war support, to -30% (`defines:404-407`).

**A human sees** the air map mode (region colour, superiority percent, mission efficiency, losses by type), each air base's load, the air war statistics window.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: own wings with type, planes, base, mission, region, experience (`world_full.py:544-563`); superiority, losses, bombing damage, base overcrowding: **no** | push: one line, "N planes in M wings" (`world_full.py:956-960`); pull `view=air` | `air_mission` (`strategic_air_importance`; `steer_air` removed as its duplicate, #412), `set_region_order air_superiority`, `steer_production units fighter` / mock only (`set_air_mission`) / nobody ("Navy and air: nobody orders fleets or air wings in this run", `sovereign.md`) | **one error** (below); the rest right (`strategy.md:124-147`, `:391-399`) | absent from every fake |

**Issues.** (a) `strategy.md:128` says the side with superiority "gives its ground troops an attack and defence bonus" and "brings the enemy's reinforcement and entrenchment down". The install and the wiki say it is a penalty on the enemy's defense and breakthrough (to -35%) and speed (-30%); there is no attack bonus from superiority itself (that is close air support) and no entrenchment effect [V-file `defines:951-958`, V-wiki]. (b) Air superiority per region is the single most decision-relevant air fact and no channel has it. No trigger exposes it (first audit 2.2), so it needs the air map mode by OCR or an inference from own and foreign wings by region in the save (`strategic_air` is already loaded: `world.py:457`). (c) Wings on a base beyond 200 x level lose efficiency; base level and load are both in the save and are not compared. (d) In sovereign and independent mode no one flies the air force: a model that owns the country has no air war at all. That is stated in `sovereign.md` but is the largest hole in those modes after land orders.

## 17. Naval warfare

**What it is (1.17+).** Each sea region tracks naval dominance per side; a side with at least 60% of the dominance needed over its enemies controls the region. [STALE-WIKI: the Naval_warfare and Intel pages still describe "naval supremacy"; the Intel page prints "unrecognized define NAVAL_SUPREMACY_INTEL_LOW".]

**Numbers [V-file].** Control at 0.60 (`defines:1733`). Dominance gains 2% of its target a day and loses 4% (`defines:2069-2070`). Mission weights: patrol, strike force, invasion support 1.0; convoy raiding and escort 0.5; mines 0.3; hold, training, reserve 0 (`defines:1918-1929`). Air base +2%, radar +5%, naval base +1% per level (`defines:1731-1732`, `:2251`). Below 40% navy intel dominance is reduced, to half at 10% (`defines:4097-4099`). Dominance gives +5% spotting, +10% organisation recovery, +20% mine laying and sweeping (`defines:1566-1570`). Naval combat base hit chance 10% (`defines:1602`).

**A human sees** the naval map mode (region control and dominance bars), task force cards with mission, fuel and repair state, the naval battle window, sunk-ship reports.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: own task forces with ships by type, mission, location, organisation, strength (`world_full.py:513-541`); naval battles in flight (`battles.py:198`); dominance per region, sunk ships, mines: **no** | push: "N ships in M task forces" (`world_full.py:956`); pull `view=navy` | steer `steer_navy dominance/raiding`, `set_region_order dominate/raid_convoys/avoid/home_base` (`naval_dominance`, `naval_avoid_region`, `strike_force_home_base`, `naval_convoy_raid_region`) / mock only (`set_naval_mission`) / nobody | right and current: it uses "dominance" and the 1.20 defines (`strategy.md:90-122`, `:381-389`) | absent |

**Issues.** (a) Dominance per region is unsensed, so a `dominate` order has no read-back and an invasion order has no pre-check. The country's own `strategic_navy` block (per-region danger, mines, convoys, access; first audit 4.3) is the player's own data and is unread. (b) Ships sunk (`history.sunk_ship`) still unread after #230-#244. (c) `strategy.md:105` "convoys cannot pass through a region the enemy controls" is stated as a rule; I found no define or wiki text for a hard block in 1.20 (the defines give positioning and spotting effects, `defines:1562-1571`, `:2173-2174`). Marked unverified: confirm in a live game or soften the sentence [INF].

## 18. Convoys and trade interdiction

**Numbers [V-file].** Each unit of resource moved by sea needs 0.1 convoys (`common/resources/00_resources.txt`), each supply 0.25 (`defines:334`), 25% fewer through controlled water (`defines:339`). Convoy efficiency regains 0.04 a day after 7 quiet days, floor 0.05 (`defines:1646-1648`). Raided trade convoys cost war support, to -50% (`defines:415-418`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: convoy stock (`world_full.py:568`), trade routes by sea (`world_full.py:585`); convoys sunk, routes at risk, efficiency: **no** | push: "convoys N" (`world_full.py:966`) | steer `steer_production units convoy`, `steer_navy raiding`, `set_region_order raid_convoys` / mock / nobody | right (`strategy.md:110`, `:387`) | absent |

**Issues.** `sunk_convoys_history` unread (first audit); a convoy war is invisible until resources vanish.

## 19. Naval invasion and paradrop

**Numbers [V-file].** 60 days to prepare, one plan at a time and 4 divisions per plan at base (`defines:1676-1678`); technology raises both. Landing penalty -50% (`AMPHIBIOUS_LANDING_PENALTY`, `defines:1664`). Airborne plans take 7 days (`defines:1297`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| no channel reports a plan in preparation, its readiness, or an enemy landing (`on_naval_invasion`, `on_paradrop` are not hooked: `mod/on_actions/llm_bridge_on_actions.txt`) | no | steer `set_front_order invade` (`invasion`, `invasion_unit_request`: `front_orders.py:40`) / - / - | right; gives prepare time and plan cap (`strategy.md:388`) but not the 4-division base cap | absent |

**Issues.** (a) An enemy landing on the model's coast produces no event; state control changes are now hooked (#241) so the first sign is a lost state. `on_naval_invasion` has ROOT = invader (first audit 4.2). (b) `invade` has no pre-flight: no check that the target state is coastal, that a port is in range or that the sea regions on the path are controlled.

## 20. Nuclear weapons and missiles

**Numbers [V-file].** In 1.20 nukes are delivered as a raid category (`NUCLEAR_RAID_CATEGORY_NAME = "nuclear_raids"`, `defines:4577`; `common/raids/nuclear_raids.txt`). Damage 10-90% of strength and organisation (`defines:4573-4574`); war support hit scales with infrastructure and victory points (`defines:328-331`); `+1 nuclear_production` is one bomb per 7 years (`defines:4570`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: every drop (`on_nuke_drop`, evt kind 36: dropper, state id and name, owner, controller, the dropper's bombs left); own bomb count on the telemetry state line (`nukes`, `num_of_nukes`). save: own bombs, reactors, nuclear projects (`nukes` view) | push: a world line for every LLM country naming who dropped it on which state and whose it is, with the effect; urgent for a bomb on the country itself or an ally (owner or controller), or one a harness country dropped, a wake otherwise; own bombs in "Your numbers" once there are any. Pull: `world/nuclear.md` (own bombs, countries seen dropping one, every drop) | - / - / - (no tool; the AI's own decision under `game_ai`) | the effect is stated on each drop line (#818) | absent |

**What the game exposes (#818).** `on_nuke_drop`: ROOT the dropper, FROM the state hit (no scopes in `_documentation.md`; vanilla's own uses fix them: `global.nukecountry = ROOT`, `goto_state = FROM`, `FROM = { state = 378 }`, `00_on_actions.txt:384`). No province is passed on, so the model is told the state, not the province. In 1.20 every bomb goes through a raid (`nuclear_strike`, `nuclear_missile_strike` from a rocket site, `nuclear_missile_strike_submarine`), each ending in `launch_nuke` plus a `fallout_atomic` state modifier for 180/365/730 days: a nuclear missile reports as a drop, and nothing reports a missile as such. Another country's bomb count is on no screen, so the model is told only who has dropped one.

**Issues.** No mode can drop a bomb or fire a missile (the raid is the AI's own). `launch_nuke` from a raid fires `on_nuke_drop` with the new fields, seen live on 1.20.2.1 (#818, NB2: USA raid 550 on Campania, `evt|tag=USA|other=ITA|owner=ITA|kind=36|state=117|detail=Campania|left=0` at 1944.10.07.06; ITA woke urgent at that hour); the old line (`detail=nuke`, dropper only) was seen live on 1.20 (HAI, 1940-07-07). A game started before the new line (on_actions load at game start) still logs the old one: a bomb from a country at war with the LLM country is then urgent ("it may have hit your land"), and the next save names the state through its `fallout_atomic` modifier (`nuclear_page.detect`: urgent on the country itself or an ally, a wake elsewhere; on the first build after a responder restart, every state under fallout).

## 21. Raids (Gotterdammerung)

Raids are planned strikes (air, paratrooper, naval commando, land infiltration, nuclear) on a target building or facility (`common/raids/*.txt`). Risk dial: medium +10% success and +10% disaster, high +25% each (`defines:4541-4553`); same target cooldown 365 days (`defines:4547`). The defender is warned at launch with 10% air intel, halfway with 50%, early with 80% (`defines:4138-4142`) [V-wiki Intel "Air intel effects"].

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| no (the save's `raids` top-level block is named in `world_full.py:106` only as a delimiter) | no | - / - / - | not taught (`git grep -n raid guidance/strategy.md` finds only convoy raiding) | absent |

**Issues.** A DLC mechanic with no sensing, acting or teaching. `dlc.py` should at least tell the model the feature exists and is not reachable.

---

# C. Economy

## 22. Production

**Numbers [V-file].** A military factory makes 4.5 IC a day when powered and 3.5 when not; a dockyard 2.5 and 2.0 (`defines:634-635`, `:638-639`). A line starts at 10% efficiency and caps at 50% before technology (`defines:636`, `:640`); changing a variant keeps 90%, a child or parent 30%, same family 70% (`defines:643-645`). At most 150 military factories on a line, 10 dockyards (5 for capital ships) (`defines:617-621`). A unit of resource missing slows the line [V-wiki Production].

**A human sees** the production screen: lines, factories, efficiency bars, output a day, resource shortfall icons, the stockpile and deficit window.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: lines with equipment, factories, efficiency (`world.py:415`); live: factory counts daily (`llm_bridge_telemetry.txt:36-38`), equipment stock vs army need weekly for 11 land archetypes (`llm_bridge_observe.txt:84-127`) | push: Industry line, top 5 lines, equipment gap (`world.py:902-908`, `observation/mechanics.py:52`) | steer `steer_production` (10 kinds), `add_production_line` (failed 2 of 4 live per the first audit) / `set_production`, `add_production_line`, `change_production_equipment` / same | right (`strategy.md:63-67`); no numbers for efficiency | mock: efficiency +0.4 points a day linearly to 100%, output `factories x 4.5 x (0.35 + 0.65 x eff)`, halved with no rubber (`mock.py:376-381`) |

**Issues.** (a) The mock's line reaches 100% efficiency and its floor output is 35% at zero efficiency; the game's base cap is 50% and output is proportional to efficiency. An eval scenario that scores stockpiles (`eval/scenarios.py` `WAR_READINESS`, `REARMAMENT_RACE`) rewards early line-opening about half as much as the game does and never punishes switching (the retention rule is absent). (b) The equipment gap covers land archetypes only: no aircraft, ships, trains or convoys (`llm_bridge_observe.txt:84-127`; trucks are covered as `motorized_equipment`). (c) The 4.5 the mock uses is the powered figure; see section 23.

## 23. Energy and coal (1.17+; missing from the harness)

**What it is [V-file].** Coal is the seventh resource (`common/resources/00_resources.txt`: oil, aluminium, rubber, tungsten, steel, chromium, coal) and `ENERGY_RESOURCE = "coal"` (`defines:24`). A country produces 10 energy plus 9 per coal (`defines:627-628`). Each factory consumes energy, 0.25 base, scaling with the total factory count by 0.0225 to a cap of 6.6 (`defines:629-631`); factories lent to trade count at 25% (`defines:632`). Powered factories work at 5 / 4.5 / 2.5 (civilian / military / naval), unpowered at 4 / 3.5 / 2.0 (`defines:633-639`): being short of energy costs about 20% of construction and 22% of arms output. Economy laws move consumption: civilian economy -30%, low mobilisation -15%, war economy +25% (`common/ideas/_economic.txt`, `factory_energy_consumption`). Buildings reduce it: `energy_infrastructure` (-7.5% per infrastructure level in the state, cost 12,000) and its exclusive twin `industrial_infrastructure` (`common/buildings/00_buildings.txt:713-730`) [V-wiki Construction "Reinforced Electrical Grid"]. The game exposes it to script: trigger and variable `energy_ratio` (`documentation/triggers_documentation.md:2707`, `dynamic_variables_documentation.md:304`), and resource variables accept `@coal` (`triggers_documentation.md:7515`).

**A human sees** coal and energy on the top bar's factory display and coal in the mobilisation laws interface [V-wiki Patch_1.17: "Updated the top bar factory display to show coal and energy information"]; the Production page gives the same powered and unpowered outputs as the defines [V-wiki Production, edited 18 September 2026]. `common/alerts.txt` has no energy alert [V-file].

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| **no**: the `res` lines list six resources and stop at chromium (`llm_bridge_observe.txt:41-76`); no `energy_ratio` anywhere | no | - (the `build_building` steer has no energy building; `steering.py:292` RESOURCES omits coal, so coal cannot even be named in a trade steer) / `queue_construction` enum has no energy building (`catalog.py:44-54`) / same | **absent and contradicted**: `strategy.md:187` lists the importable resources as "steel, oil, aluminium, rubber, tungsten or chromium" | absent; the mock's 4.5 IC is the powered rate |

**Issues.** This is the highest-value gap found: a 20% swing in all factory output that the model can neither see nor reason about, in the patch range the guidance claims to cover ("Part 2: vanilla 1.20"). The wiki's Production page states the output numbers and nothing about how consumption scales, so the install is the source for the rest. Fix in `mechanics-issues.md` item 1.

## 24. Construction and buildings

**Numbers [V-file].** A civilian factory builds 5 a day powered, 4 unpowered (`defines:633`, `:637`); at most 15 on a project (`defines:616`). Costs: civilian factory 10,800; military 7,200; dockyard 6,400; infrastructure 6,000; synthetic refinery 14,500; air base 1,250; anti-air 2,500; radar 3,375; supply hub 20,000; naval base 5,000; fort 500 per level; railway 170 per level and province (`common/buildings/00_buildings.txt`, `base_cost`). Buildings cap at level 15 (`defines:745`). Consumer goods take a share of civilian factories by economy law: 35 / 30 / 25 / 20 / 15% (`common/ideas/_economic.txt:108`, `:274`, `:397`, `:619`, `:914`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: cumulative civ, mil, dockyard, infrastructure built (`llm_bridge_telemetry.txt:61-64`), completions derived (`logtail.py:851`); save: queue (`general_lines`), buildings per state (`world.py:192`) | push: factories, completions, queue head | steer `steer_production building`, `military_share`, `dockyard_share` / `queue_construction`, `queue_province_building` (console) / same | right (`strategy.md:62`, `:68`, `:460`) | mock: one project at a time at `civ - queue + 1` speed against `BUILD_DAYS x 5` (`mock.py:47-56`, `:358-362`); **fakesave costs are wrong for 6 of 8 buildings** (below) |

**Issues.** (a) `fakesave.py:22-25` writes `cost` 7,200 for a dockyard (game 6,400), 3,000 for infrastructure (6,000), 1,000 for air base (1,250), anti-air (2,500) and radar (3,375), and 7,200 for a synthetic refinery (14,500). Its docstring says the numbers are "the real queue's `cost`". Any test that derives days-left from the fake save is checking the wrong numbers. (b) Free building slots per state are not shown to the model; `queue_construction` discovers a full state by refusal. (c) `catalog.py:44-56` offers nine state buildings and four province buildings; it lacks `rail_way`, `fuel_silo`, the project facilities and both energy buildings.

## 25. Resources

**Numbers.** Seven resources (section 23). Infrastructure adds 15% extraction per level (`defines:761`). A missing resource penalises the lines that need it; the screen turns the bar red past 80% (`defines:626`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live, weekly: produced, consumed, imported, exported, net for six resources (`llm_bridge_observe.txt:41-76`) | push: "Resources (net a day, mod): ... SHORT: ..." (`observation/mechanics.py:46-51`) | steer `steer_market` is equipment, not resources; resource trade is the AI's / `set_trade` mock only / mock only | right except for coal | mock: rubber at zero halves all lines; other resources inert (`mock.py:370-376`) |

**Issues.** (a) Coal missing (section 23). (b) In independent and sovereign mode nobody can open a resource trade (`set_trade` is in `MOCK_ONLY`, `catalog.py:69`): a model that owns production cannot import the steel its lines lack. (c) Which line is short of which resource is not shown; only the national net.

## 26. Trade and trade laws

**Numbers [V-file].** One civilian factory buys 8 units (`cic = 0.125`, `common/resources/00_resources.txt`). Trade laws: free trade exports 80% and gives +15% factory and dockyard output, +15% construction, +10% research; export focus 50%, +10%, +10%, +5%; limited exports 25%, +5%, +5%, +1%; closed economy 0 (`common/ideas/_economic.txt:1203`, `:1309`, `:1417`, `:1669`). Each law change costs 150 PP. Trade laws also give other countries civilian and navy intel on you (free trade +40% civilian) [V-file, V-wiki Intel].

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: laws (`world_full.py:237-249`), trade routes; live: import and export per resource, civilian factories gained from trade (`logtail.py:827`) | push: Laws line (`world.py:913`), "+N from trade" (`render.py:150`) | `change_law` (act, all modes) | right (`strategy.md:356-362`); one omission: limited exports gives +1% research | mock: `set_trade` moves a resource number |

No issue beyond 25(b).

## 27. International market (equipment)

Buying and selling equipment for civilian factory output, with contracts, convoys and market access [V-wiki International_market]. Market access acceptance: embargo -200, no trade route -100, non-aggression pact +25 (`defines:293-300`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| no (the save's `equipment_market` block holds contracts and prices: first audit 4.3; `docs/observation.md` row 49 still says "not feasible") | no | steer `steer_market` (5 kinds; rejected twice live per the first audit) / - / - | the section "Trade and the market" (`strategy.md:183-190`) is about resources; the equipment market is not explained | absent |

**Issues.** A steer with no read-back and no teaching. Either read the contracts or drop the tool from the default set.

## 28. Research

**Numbers [V-file].** 2 base slots (`defines:305`). Base cost 110, year-ahead penalty factor 2 (`defines:712-713`). A free slot banks 30 days (`defines:711`). Licence +20%, tech sharing to +50% (`defines:714-715`). MIO design team +5% for 0.1 PP a day (`defines:4465`, `:4476`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: each technology being researched and the slot count (`modgen.py:530` probe, `llm_bridge_telemetry.txt:68`), completions from the tech counter; save: points per slot (`world_full.py:432`) | push: Research line with free slots (`render.py:173-180`); days left unknown under the log reader | steer `steer_research first` (`research_tech`) / `start_research` (mouse, live-verified 11-19) / same | right (`strategy.md:69-72`, `:214-216`, `:423`) | mock: a slot counts down days; fakecampaign: one tech every 60 days (`fakecampaign.py:43`) |

**Issues.** Days left per technology remains unsensed (row 39 "not feasible"). It is computable: the save has `research_points`, the cost is in `common/technologies` (base cost x 110 x ahead-of-time factor), and research speed is a country modifier; an estimate from points gained between two saves is enough.

## 29. Doctrines and mastery (1.17+)

**Numbers [V-file].** A reward costs 100 mastery by default, monthly gain is capped at 40, the bank at 200, training counts 10% (`defines:4707-4715`). Files: `common/doctrines/grand_doctrines`, `subdoctrines`, `tracks`. [STALE-WIKI: Land_doctrine, Air_doctrine and Naval_doctrine were last edited 2025-2026 and need checking against the files before any wiki number is used.]

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: grand doctrine, tracks, mastery and rewards per track (`world_full.py:455-472`) | pull (`view=research`) | steer `steer_spending land_xp unlock_doctrine` / - / - | right and current (`strategy.md:217`, `:337`, `:424`) | absent |

**Issues.** (a) `steer_spending ... unlock_doctrine` is an XP spend priority (`land_xp_spend_priority`); since 1.17 doctrine rewards cost mastery, not XP. Whether the 1.20 AI still reads that strategy for doctrines is unverified [INF]; the tool text (`catalog.py:1075`) presents it as current. (b) In sovereign and independent mode nobody picks a grand doctrine or a reward: a model-owned country fights the whole war without doctrine.

## 30. Military-industrial organisations

700 funds for the first size-up (`defines:4467`); design team change costs 0 XP in vanilla (`defines:4471`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: names only (`world_full.py:597`) | pull (`view=economy`) | steer `steer_spending pp industrial_concern` / - / - | right (`strategy.md:176-181`, `:420`) | absent |

**Issues.** Traits, funds and which line or slot each is on are unread; no mode assigns one.

## 31. Special projects, scientists, facilities

Numbers in `strategy.md:417-419` were checked against `defines:4487-4531` and are right.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: projects with phase and progress, facilities, scientists, breakthrough points (`world_full.py:357-431`) | pull (`view=projects`) | - / - / - | right (`strategy.md:169-174`) | absent |

**Issues.** No mode can start a project or hire a scientist.

## 32. Manpower and conscription

**Numbers [V-file].** Recruitable population by law: disarmed 1%, volunteer 1.5%, limited 2.5%, extensive 5%, service by requirement 10%, all adults 20%, scraping the barrel 25% (`common/ideas/_manpower.txt:18`, `:132`, `:321`, `:712`, `:1021`, `:1311`, `:1560`). Garrison manpower is taken first (section 54).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: `manpower` daily (`llm_bridge_telemetry.txt:44`), garrison need weekly; trend per month with months to zero (#237: `logtail.py:631`, `delta.py:60-78`) | push | `change_law` (act) | right (`strategy.md:363-374`) | mock: manpower grows by `120 + 10 x civilian factories` every day (`mock.py:342`) |

**Issues.** (a) Manpower in the field, in training and the cap are still not on the line (first audit 4.4: `max_available_manpower_k`, `deployed_army_manpower_k`, `amount_manpower_in_deployment_queue`). The trend line says how fast it falls, not what took it. (b) The mock's manpower rises with industry and never falls from casualties, so no offline scenario can reach the manpower exhaustion that ended live run b.

---
# D. Politics

## 33. Political power

**Numbers [V-file].** +2 a day base (`BASE_POLITICAL_POWER_INCREASE`, `defines:728`; the define's comment says "weekly", the game and the wiki treat it as daily), bounds -500 to 2,000 (`defines:378-379`). Stability over 50% gives up to +10% gain, under 50% down to -20% (`common/modifiers/00_static_modifiers.txt:327-340`). Standing costs: a law 150, a guarantee 15 x the number already given, an embargo 100, improving relations 10 plus 0.2-0.4 a day, justifying 0.2 a day base, an MIO design team 0.1 a day, a truce break 200 (`defines:49`, `:108-113`, `:169`, `:270`, `:4465`).

**A human sees** the top bar number and the tooltip that itemises every source and drain.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: `pp` daily (`llm_bridge_telemetry.txt:28`); 30-day net and one-day drops as purchases (#239: `logtail.py:606`, `:118-122`) | push: "PP n (net x/day ...)", "PP spent in one go ..." (`render.py:119-133`, `delta.py:40`) | `change_law`, `hire_advisor`, `take_decision` (act); `steer_spending pp`, `pp_amount` (steer) | right (`strategy.md:77`, `:461-466`; `world-conquest.md` "Political power") | mock: +1 a day flat plus an advisor bonus (`mock.py:341`); law and advisor costs are charged by fakegame |

**Issues.** (a) Income is still not separated from spending: `political_power_growth` is not on the state line (first audit 4.4), so "net +0.3/day" cannot tell a starved income from a spending AI. (b) A drop is detected, not named: the brief says "A law, an advisor or a decision: the Laws line shows what changed" (`delta.py:46`) and leaves the diff to the model; advisors and decisions are not on that line. (c) The mock earns half the game's base rate, so scenario timings for "afford a law" are twice the game's.

## 34. Stability

**Numbers [V-file].** Over 50%: up to +20% factory and dockyard output, -20% consumer goods, +10% PP. Under 50%: down to -50% output and -20% PP (`00_static_modifiers.txt:327-340`). War costs stability (`BASE_STABILITY_WAR_FACTOR` -0.2, `defines:344`); ruling party popularity adds up to 15% (`defines:345`). Coups need target stability under 80% (`MIN_COUP_SUCCESS_STABILITY`, `defines:349`). Resistance target rises 0.2 per point of the occupier's stability below 100 (`defines:524`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: `stab` daily; save: base value | push | indirect: decisions, advisors | right in kind (`strategy.md:78`); **no numbers**, though the -50% output cliff is the reason stability matters | mock: a constant with a random opening band (`mock.py:78`) |

**Issues.** Guidance should carry the two output numbers; they are the largest single modifier on industry after the economy law.

## 35. War support

**Numbers [V-file].** Under 50%: mobilisation speed down to -50%, command power gain -95%, and **surrender limit -30%**; over 50%: +30% mobilisation speed, +10% core attack and defense, +50% command power gain (`00_static_modifiers.txt:341-353`). Offensive war -20%, defensive +20%, world tension up to +40% (`defines:350-352`). Weekly penalties, each decaying 0.1 points a week: casualties to -30%, bombing to -30%, convoys raided to -50% (`defines:404-418`). It gates economy laws: 15 / 25 / 50 / 80% (`common/ideas/_economic.txt:144`, `:304`, `:479`, `:709`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: `ws` daily (computed value, `llm_bridge_telemetry.txt:31-35`); the parts (casualties, bombing, convoys) are in the save, unread (first audit 4.3) | push (the number) | indirect | right in kind (`strategy.md:79`); **misses the surrender limit link and the low-mobilisation gate** (below) | absent |

**Issues.** (a) Nothing tells the model that war support under 50% lowers its own capitulation threshold from 80% toward 50%. The brief prints "YOUR OWN surrender progress x% (100% = you capitulate)" (`delta.py:57`): `surrender_progress` is progress toward the limit, so the wording holds, but the trend line cannot explain a jump when war support falls. (b) `strategy.md:349-353` leaves Low Mobilisation's requirement blank; it needs war support over 15%. Total Mobilisation also needs an enemy with more than half your industry (`_economic.txt:709` `available`), which the table omits.

## 36. Laws, advisors, national spirits

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: laws, advisors, spirits (`world_full.py:237-249`) | push: Laws line only (`world.py:909-913`); advisors and spirits pull (`view=politics`) | `change_law`, `hire_advisor`, `fire_advisor`, `set_occupation_law` (act, all modes; `catalog.py:919-969`) | right; law tables read from the files (`strategy.md:345-374`) | fakegame checks PP, slot and allowed conditions (`fakegame.py:1734`) |

**Issues.** (a) The cost and availability of the next law are not pushed; live run b spent six wakes waiting for 150 PP for a law the AI then took itself (first audit 5.3). `describe_action` has it; nothing volunteers it. (b) `docs/observation.md` row 11 still marks hired advisors "unverified on a real save".

## 37. National focus

**Numbers.** One focus point is 7 days (`FOCUS_POINT_DAYS`, `defines:3615`); the usual cost of 10 is 70 days. A focus costs 1 PP a day while it runs [V-wiki National_focus].

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: the running focus by id, daily (generated probe, `modgen.py:530`; `llm_bridge_probe.txt`); save: completed list and progress (`world_full.py:480-487`); territorial path progress (`pathchoice.path_progress`, `world.py:842`) | push: Focus line, path lines | - (in `GAME_AI_OWNED`, `hybrid.py:57`; a path can be chosen before the campaign) / `set_national_focus` (keyboard) / same | right (`strategy.md:16`) | mock: a countdown with 3 days of jitter (`mock.py:86`, `:344-349`) |

**Issues.** The first audit's "no focus lever under game_ai" stands; the pre-campaign path choice (`pathchoice.py`) is the only steer. Days left is not shown under the log reader (`render.py:164`), though `focus.progress` is in the save and the cost is in the focus tree file.

## 38. Decisions and missions

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: active timed decisions with days left, targeted decisions available (`world_full.py:475-483`); playset files: every decision with cost and conditions (`modcontext/`) | pull (`list_decisions`, `view=research`) | `take_decision` (act, all modes; 2 of 2 failed live per the first audit) | right (`strategy.md:17`, `:481`) | fakegame runs a decision's effect (`fakegame.py:1750`) |

**Issues.** A timed **mission** about to fail (a countdown the game shows as an alert) is in `timed_active` and is pull-only; it should wake.

## 39. Events

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save, since #242: ids fired since the previous save and the country's scheduled `delayed_event` (`save_events.py:18-50`, `world.py:1281-1306`); OCR of an open window in independent mode (`adapters/event_windows.py`, not live-verified) | push (titles resolved from localisation) | - (the AI answers) / `read_event`, `choose_event_option` (`catalog.py:1158-1190`) / same | not taught beyond a clause | `fakegame.open_event` opens a window a test can click (`fakegame.py:717`) |

**Issues.** (a) Which option the AI took is still unknown (first audit 4.7). (b) Fair play: `SE.relevant(now - before, me, hints)` filters the world's fired list by the country's tag and a few name hints (`world.py:1276-1299`). News events are public; another country's private event ids that happen to match a hint would leak, a small risk. (c) `docs/events.md:18` still answers "Does the save list pending events? No".

## 40. Ideology, elections, drift

Popularity drift from boosting is 0.1 a day (`defines:121`), an operative adds at most 0.25 (`defines:3701`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: parties with popularity, ruling party, election dates (`world_full.py:217-236`); government changes elsewhere: **no event** (`on_government_change`, `on_ruling_party_change` unhooked) | pull (`view=politics`) | - | right (`strategy.md:81`, `:281-288`) | absent |

**Issues.** The "communist Sweden" surprise of live run c is still unreported: #238 hooked war, annexation, puppeting and faction joins but not government change.

## 41. Coups and civil wars

Staging a coup: 0.5 PP a day, 200 total cost factor (`defines:122-123`), now a timed activity (`common/timed_activities/00_stage_coup.txt`). Civil war sides are dynamic tags (D01...). The wiki's Civil_war page could not be fetched (challenge page in every snapshot tried).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: dynamic tags mapped to the country they split from (`world.py:573`), named in the brief (`world.py:829`); own civil war start: only as a war | push | - | `strategy.md:286` "Win or lose them by taking the capital's states" is loose: a civil war is an ordinary war decided by victory points and the surrender limit | absent |

## 42. Balance of power

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: one `bop` line per active bar, daily (generated probe; `logtail.py:668`) | push, with the band and what moves it (`identifiers.py:881`, `modcontext/surface.py:670`) | `take_decision` in the bar's category | right (`strategy.md:328`, `:475`) | fakegame moves a bar on an effect (`fakegame.py:1489`) |

**Issues.** Never exercised live (no country with a bar was played; first audit 2.2). The wiki page could not be fetched; `common/bop` is the source.

---

# E. Diplomacy

## 43. World tension

**Numbers [V-file].** Each source decays 0.005 a day (`defines:152`). Declaring war: 10 with a casus belli, 14 without, scaled by the attacker's size and by a time factor that falls 0.5% a month to 25% (`defines:144-145`, `:153-156`). Annexing a state: +0.2 without a claim, +0.1 with one, -0.5 for a core (`defines:146-148`). Faction join +4, guarantee -5, each volunteer division +0.2, joining the attacker +2 (`defines:151`, `:157-159`). Democracies need tension to act: generate war goal 100%, guarantee 25% [V-wiki World_tension].

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live, weekly: `global.threat` (`llm_bridge_observe.txt:79-81`); who raised it and why (save `threat` ledger): unread | push: "world tension x%" (`observation/mechanics.py:60`) | - | **one error**: `strategy.md:375` "A war with a claim or core raises world tension by 10, one without by 14". The define separates wars with and without a **casus belli** (a war goal), not claims; claims change the annexation tension | absent |

**Issues.** The thresholds that gate a democracy's actions are in the wiki and the ideology files and are not shown next to the number; a democratic model cannot tell which act the current tension allows.

## 44. War goals, justification, declaring war

**Numbers [V-file].** Justifying costs 0.2 PP a day base, x1.5 per country already at war with or justified against, -75% against a major at war, -50% at 100% tension (`defines:113-118`); "usually 6-9 months" [V-wiki Warfare, 2023 text]. Tension from a justification builds over its length (`defines:119`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: `justifying` event once per pair, both directions (#238: `on_justifying_wargoal_pulse`, `logtail.py:72`, `:82`); `war_declared`, `war_joined` (`on_declare_war`, `on_war_relation_added`); save: war goals held (`world_full.py:300-308`) | push: events; pre-flight on a war directive names guarantors and faction (#236: `env.py:546-556`, `world.py:1203`) | steer `set_ai_directive prepare_war / declare_war / avoid_war` (`prepare_for_war`, `declare_war` strategies) / `diplomacy` mock only; `diplomacy_act` refuses justify and declare (`catalog.py:971-980`) / same | right (`strategy.md:85`; `world-conquest.md` "War and peace") | fakecampaign declares 14 days after an `invade` directive, at most 3 wars (`fakecampaign.py:38-40`); no justification, tension or guarantors |

**Issues.** (a) In independent and sovereign mode the model owns diplomacy by the prompt (`sovereign.md` "What you run ... diplomacy") and has no live way to justify or declare: the country can only be attacked. (b) Days left on a justification are not shown (`is_justifying_wargoal_against` exists, first audit 4.1). (c) The fake campaign's wars have no cost of entry, so offline campaign results say nothing about choosing wars.

## 45. Guarantees, pacts, access, opinion, embargo

Guarantee 15 PP x count, revoke 15, breaking one -20% war support (`defines:169-174`). Embargo 100 PP, target must have generated 30 threat (`defines:270-272`). Improve relations 10 PP then 0.2 or 0.4 a day (`defines:108-110`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: guarantees, non-aggression pacts, military access, docking, air base access, market access, opinion, attitude per country (`world_full.py:256-299`) | push: own guarantees given, subjects (`world_full.py:940-946`); guarantors of a directive target at pre-flight; the rest pull (`view=diplomacy`) | `diplomacy_act guarantee`, `leave_faction` (act, live-verified per the first audit); `set_ai_directive befriend`, `steer_spending pp relation/guarantee` (steer) / same acts / same | right (`strategy.md:203-209`) | absent |

**Issues.** Truces are not read anywhere (`git grep -i truce src`: nothing), yet `strategy.md:209`, `:435` teach them: a war directive against a country under truce is refused by the game with no explanation.

## 46. Factions (1.17 system)

Rules, goals, initiative, influence (`common/factions/*`; `defines:4585-4627`). [STALE-WIKI: the Faction page carries a "may need to be updated" notice.]

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: members, leader (first member), goals, rules, upgrades (`world_full.py:654`); live: `joined_faction` event for every country (`on_join_faction`, unfiltered: `llm_bridge_on_actions.txt`), in-faction and leader flags weekly (`llm_bridge_telemetry.txt:213-222`); influence and initiative: **no** (the mod block was removed after the 11-22 crash, `llm_bridge_observe.txt:135-138`; the save's `faction_system` is unread) | push: "faction X (leader Y, n members)" | steer `set_ai_directive ally`, `steer_spending pp become_faction_leader`; `diplomacy_act leave_faction` | right and current (`strategy.md:207`, `:337`, `:437-440`) | fakegame holds a faction flag (`fakegame.py:525`) |

**Issues.** (a) `observation/mechanics.py:66-85` still renders peace-conference, faction-influence, collaboration and volunteer lines that the mod no longer emits: dead code that reads as coverage, and `docs/observation.md` rows 17, 26 and 28 still describe those lines as the source. (b) `on_join_faction` does not fire on `add_to_faction` (first audit 4.2), which is how most focus-driven joins happen; the weekly member count is the only catch.

## 47. Puppets and autonomy

Changing autonomy costs 50 PP base, annexing or breaking free 300 (`defines:226-228`); a puppet gains autonomy from war score (x0.6) and lend-lease to its overlord (`defines:216-218`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: puppet relation with autonomy level (`world_full.py:270-280`); live: `puppeted` event (`on_puppet`) | push: "overlord of ..." | - | right (`strategy.md:199`) | absent |

Autonomy progress is unread (`docs/observation.md` row 24). Low priority.

## 48. Lend-lease and licences

Deliveries every 30 days (`defines:649`); war score 0.003 per IC sent, -0.002 per IC received (`defines:849-851`). Licence: +20% research, -25% line speed base (`defines:664`, `:715`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: a lend-lease relation exists, with direction (`world_full.py:272`); amounts unread | pull | steer `set_ai_directive lend_lease` (`send_lend_lease_desire`) / mock / mock | right (`strategy.md:206`) | absent |

## 49. Volunteers and expeditionary forces

A sender needs 30 divisions; one volunteer division per 20 own (0.05) and per 20 target provinces; 14 days to transfer; 180-day cooldowns (`defines:136-141`, `:175-176`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save, inferred: own divisions standing in a non-enemy's land (`world.py:768-789`) | push: "Abroad, not at war with the owner ..." | steer `set_ai_directive volunteers` (`send_volunteers_desire`) / mock / mock | right (`strategy.md:205`); the 30-division floor is not mentioned, so a minor can raise the directive for nothing | absent |

## 50. Peace conferences, war score, truces

Numbers in `strategy.md:433-435` were checked against `defines:43`, `:49`, `:52-61`, `:840-851`, `:1550-1551` and match.

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: war score parts and casualties per war (`world_full.py:286-296`, `:311`); the conference itself: **no** (`on_peaceconference_started` unhooked; the `peace` mod line was removed) | pull (`view=diplomacy`); `annexed`, `puppeted` events after the fact | - / - / - (the AI bids) | mostly right; **one wording conflict** (below) | fakecampaign: a capitulated enemy's states all become the player's (`fakecampaign.py:154-159`) |

**Issues.** (a) `strategy.md:210` says "a state no-one else bids for is cheap", and `:434` says an uncontested bid "rises 0.15 per turn from 1.15 to a cap of 1.6". The define comments read "cost factor for each turn a bid has been uncontested" (`defines:59-61`): uncontested bids get dearer each turn. The two sentences pull in opposite directions; keep the second. (b) The peace conference is the moment a campaign's gains are decided and the model neither sees nor acts in it in any mode. Under `game_ai` the AI bids; in sovereign mode nobody does. (c) The fake campaign awards every state to the player, so offline conquest totals overstate what a real conference yields.

## 51. Victory points, surrender, capitulation, exile

**Numbers [V-file].** A country capitulates when the victory points it has lost pass its surrender limit: 80% base, x0.7 with no cores, never under 20% (`defines:396-398`), -30% with war support under 50% (section 35), -0.15 per percent of collaboration (`defines:503`). No surrender in the first 7 days of a war (`defines:452`). Capitulation passes 50% of stockpiles and fuel to the winner (`defines:656-657`). [V-wiki Warfare "Capitulation and defeat", 2023 text, agrees on 80% and both -30% modifiers.]

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live: own and each enemy's `surrender_progress` daily (`llm_bridge_telemetry.txt:72`, `:162`), capitulation events, state control changes with "core lost" critical (#241: `llm_bridge_on_actions.txt`, `logtail.py:76-78`); save: victory points per province with holder (`world.py:215`, `world_full.py:1017-1024`) | push: progress per war, own progress with marks at 25/50/75/90% that wake (`policy.py:58`), trend per month | steer front orders at VP states | **one error**: `strategy.md:292` defines surrender progress as "the share of the country's victory points, cores and states that the enemy holds". It is victory points only, measured against the limit | fakecampaign: progress grows from the division ratio alone (section 13); no victory points |

**Issues.** (a) Which victory points make up the progress (the model's or the enemy's) is pull-only (`view=occupation`); "the three cities that would finish France" is the human's first read of a war and is not pushed. (b) Guidance error above. (c) `doctrine.md` "A campaign ends the moment you lose the capital" is wrong: the capital is one large victory point and the supply source; capitulation is the limit.

---

# F. Intelligence and occupation

## 52. Intel levels, and whether the harness sees more than a player

**What a player sees [V-wiki Intel, tables; the template thresholds also V-file `defines:4075-4079`].** Four intel levels per country, 0-100%. Army: nothing at 0; total divisions within plus or minus 80% from 5%, narrowing; basic template info from 30%; divisions by template within plus or minus 100% from 50%; exact totals, manpower, stockpiles from 70%; exact templates from 80%. Civilian: factory counts plus or minus 50% from 10%, exact from 50%; completed focuses from 50%, the active focus from 70%; exact manpower and fuel from 70%. Navy: ship counts plus or minus 50% from 10%, missions from 50%, exact task forces from 70%, exact ships from 80%. Air: wing counts plus or minus 50% from 0, types from 30%, exact from 70%. On the map a player sees foreign divisions only in provinces next to its own units or land, or under radar and air recon.

**What the harness does [V-file].**

| Perception | Gate in the harness | Verdict |
|---|---|---|
| AI plans (`ai_strategy`) | own country only (`world.py:1341` passes `self.me`; `ai_intent.plans`) | fair (the player's own delegated AI). Note it never prints today: `data/ai_strategy_types.json` is `{}` on `origin/main`, so `load_types` returns nothing |
| Own `delayed_event`, own PP, own `theatres` (sovereign) | own block | fair |
| Guarantors and faction of a war target | whole-save regex for `guarantee={ first=.. second=TAG }` (`world.py:1217-1221`) | fair: guarantees are on every country's diplomacy screen |
| Foreign divisions on the map | those in provinces adjacent to own land or units (`world.py:641-660`), with template name | mostly fair; template names need 30% army intel in the ledger, the counter on the map shows the type |
| Enemy organisation and strength | only for divisions in a battle with one of the country's own (`world.py:1026-1039`) | fair (the battle window shows them) |
| Foreign totals by intel band | exact at 66%+, "~n" rounded to 5 or 10 at 33-66%, unknown below (`world.py:37`, `:596-600`, `:686-712`) | **too generous in the middle band**: the game shows a range of roughly plus or minus 50% at these levels and exact only from 70%; and exact production lines at 66% civilian intel have no ledger equivalent |
| Countries with no intel line | assumed 40% for all four kinds, flagged "(intel assumed)" (`world.py:40`, `:660-661`) | **generous**: real army intel on a peacetime neighbour is 5-12.5% (ideology base; live sample `army=12.5`), so the first week and any country outside "enemy, neighbour, major" (`llm_bridge_telemetry.txt:95-101`) gets a rounded true count |
| Each enemy's division total, daily | none: `num_divisions` in the enemy's scope (`llm_bridge_telemetry.txt:156`), printed "enemy N divisions" (`render.py:66`) and recommended by `world-conquest.md` ("watch the `divisions` figure for each war") | **exceeds**: exact only at 70%+ army intel in the game |
| Enemy divisions per state | every state an enemy controls, anywhere (`llm_bridge_divisions.txt:38-47`), exact count and how many are under half strength; brief prints the top five and a world total (`observation/forces.py:45-68`) | **exceeds**: this is fog of war lifted on the enemy's rear and on its divisions' condition |
| Enemy surrender progress | exact, daily | fair (the war screen shows it) |
| Foreign politics | ruling party always; parties, laws, spirits by civilian intel (`world_full.py:802-819`) | stricter than the game (the diplomacy screen shows popularity and spirits to anyone) |
| Foreign navy and air | by navy and air intel bands; exact task forces with location and mission at 66% (`world_full.py:832-873`) | generous at 66-80% (missions from 50%, exact task forces 70%, locations are not a ledger item) |
| World on_actions (annexed, puppeted, joined faction) | every country (`llm_bridge_on_actions.txt`, no limit) | fair (news) |
| Fired events | world list filtered by tag and name hints (`world.py:1299`) | small leak risk (section 39) |

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live, weekly: four levels per enemy, neighbour and major (`llm_bridge_telemetry.txt:93-108`) | push: used as the gate; levels pull (`view=intel`) | steer `steer_intelligence`, directives `spy_on` | right (`strategy.md:160-167`, `:413-414`) | absent (fakes give no intel line, so every country is "assumed 40%") |

**Issues.** Three fair-play items (enemy totals, rear-area counts, the middle band) and the default. They are separate issues in `mechanics-issues.md` because each has a different fix.

## 53. Agency, operatives, operations, cryptology

Numbers in `strategy.md:412` match `defines:3622-3632`. Network gain 0.4 a day per operative (`defines:3693`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: agency upgrades, operatives with mission and state, networks by country, operations finished (`world_full.py:317-356`, `:684`) | push: one Intelligence line (`world_full.py:949-955`); pull `view=intel` | steer `steer_intelligence` (4 kinds), directives `spy_on`, `sabotage`, `steal_tech` (`operative_mission`, `operative_operation`) / - / - | right (`strategy.md:160-167`) | absent |

**Issues.** Captured operatives and operations completed against the country are not events (`on_operative_captured`, `on_operation_completed` unhooked).

## 54. Occupation: resistance, compliance, garrisons, collaboration

**Numbers [V-file].** Resistance target 35% base, -10 at peace, -5 with a claim, +0.2 per point of stability lost, -0.5 per compliance point, +10 once the owner has capitulated (`defines:520-536`). Compliance +0.075 a day base (`defines:565`). A garrison loses 1.6% manpower and 2% equipment per attack (`defines:596-597`). A controller change halves compliance (`defines:517`).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| live, weekly: garrison manpower need, occupied state count (`llm_bridge_observe.txt:130-133`); save: resistance, target, compliance per state, occupation law (`world_full.py:979-1031`), resistance/compliance threshold modifiers per state with their effects (`state_modifiers.py`, #824, see section 56) | push: "garrison need n manpower in m occupied states" (`observation/mechanics.py:62-65`); per-state pull (`view=occupation`) | `set_occupation_law` (act, per country or state), `steer_production garrison` | right (`strategy.md:192-199`, `:427-429`) | absent (fakecampaign adds conquered states at full value) |

**Issues.** (a) Garrison need against free manpower is the pair that ended live run b; both are sensed and never set side by side ("garrison takes x of your y"). (b) The garrison template and its equipment shortfall are not shown. (c) `resistance_attack_log` still unread (first audit).

---

# G. The AI, the map, the screen

## 55. The game's own AI (the player's delegated AI)

`common/ai_strategy_plans/*` choose focuses and research; `common/ai_strategy/*` and the mod's generated files add weights. The harness steers with 100+ strategy types (`mod/ai_strategy/*.txt`: `put_unit_buffers`, `strategic_air_importance`, `research_tech`, `front_unit_request`, `prepare_for_war`, `declare_war`, `naval_dominance`, `equipment_market_buy`, `pp_spend_priority` and others; counted from the files).

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| save: own `ai_strategy` entries by calibrated type (`ai_intent.py:88`); own `is_ai` flag daily | push **when a type table exists; none does** (`data/ai_strategy_types.json` = `{}`) | every `steer_*`, directive, posture and front order | `strategy.md:477-481` right; "What the AI does badly at sea [community]" unverified | FakeAI: research every 60 days, a division every 10, wars only from `invade` (`fakecampaign.py:94-135`) |

**Issues.** (a) #235's AI-intent reader ships with an empty calibration table, so the "AI is weighing" lines have never printed; the calibration run (`ai_intent.calibration_lines`) needs one live session. (b) No steer has a read-back: `persistent_strategy` entries (the model's own vetoes) are in the same block and would prove a directive arrived (first audit 4.1). (c) Plan aborts (`common/ai_strategy_plans/*` `abort` blocks) are invisible.

## 56. States, provinces, strategic regions, control

| Sensed | In brief | Act g / i / s | Guidance | Fake game |
|---|---|---|---|---|
| map files and save: owner, controller per province, state buildings, manpower, victory points, hubs, rail (`world.py:192-240`); live: control changes for the player's states (#241) | push: border states with holder and terrain, named states (#240) | orders by state id or name | right (`strategy.md:15`) | `fakearmy.py`: a real map layer; a state flips when only one side stands in it |

**Issues.** State control events fire only when the player is ROOT or FROM (`llm_bridge_on_actions.txt`, `on_state_control_changed`): an ally's collapse next door is silent until a save.

**State modifiers (#824) [V-file].** What a player reads hovering a state. A 1.20 text save keeps four kinds inside each `states={ <id>={ ... } }` block (checked in R10_S1_1939, R10_S4c_1941, R10_S4e_1942, SOAK_ger-1939-42_leg2):

- `dynamic_modifier={ modifier={ modifier="X" tag="GER" value={ ... } enabled=yes days=43 } }`, from `add_dynamic_modifier` in state scope. `tag` is the effect's `scope`: the modifier works only for that country (`GER_blitzkrieg_modifier_lvl_3` sits on 111 enemy states in the 1942 save, for GER). `days` is written only when it is timed. `value` holds the current values of variable-driven lines in the definition's line order (`sabotaged_resources` 7 of 7); a definition of constants has none, or a stray single 0 (`international_city`). Effects come from `common/dynamic_modifiers`.
- `modifier={ local_non_core_manpower=0.25 added_modifier={ data=0 ... } }`, from `add_state_modifier`: no name, no source.
- `resistance={ ... resistance_modifiers={ "resistance_25" "resistance_50" } }`: the resistance and compliance thresholds reached, whose effects are the `state_modifier` blocks in `common/resistance_compliance_modifiers`, beside resistance, compliance, their speeds and target.
- `active_targeted_modifier={ GER={ ... added_modifier={ name="...|1Enemy Intel Network" ... } } }`: intelligence-network modifiers keyed by the country they apply to.

The save never records which focus, decision or event added a modifier, so the harness cannot say either. `state_modifiers.py` reads them (by the save's layout, with a token pass as the fallback; about 0.2 s on a 78 MB 1942 save, once per save). `view=state id=<n>` lists each visible modifier with its localised name, effects (current values for variable lines), `days_left` when timed and `applies_to` when scoped, plus the occupation numbers on states the country owns or controls. Visibility: dynamic and scripted modifiers on any state; resistance/compliance modifiers and numbers only on states the country owns or controls; intel-network modifiers only those that apply to the country. The observer brief adds one line, "State modifiers since the previous save", when one of the country's own states (owner or controller) or the states across its borders gains or loses a modifier between two saves; a timer counting down is not a change. Not covered: state category building slots and the effects of buildings (not modifiers in the save), and a live check that what the view lists matches the hover tooltip.

## 57. Alerts, map modes, tooltips, the ledger

A player's alert strip (idle factories, free slot, low supply, unassigned divisions, mission expiring, energy short) and map modes (supply, air, naval, resistance, weather) have no direct channel. The harness rebuilds some alerts from data: no focus, free research slot (`policy.py:226-231`), idle military factories (`render.py:194-198`), army without a front and division in no army in sovereign mode (`policy.py:345`). Since #832 the top-bar alerts come live from the state line and wake the model when an icon would appear and when it clears (`topbar_alerts.Watch`, called from `responder.line_alerts`): out of fuel and low fuel, free civilian and military factories and dockyards, low manpower (free under 15% of the army in the field, `MIN_MANPOWER_RATIO`) and each resource in shortfall.

**Issues.** Not rebuilt: unused building slots, unassigned air wings and ships in reserve, divisions without a leader, equipment-starved training queue, an expiring mission, low energy.

## 58. Time, difficulty, game rules

Telemetry cadence is the mod's (`cadence.py`, 6-hourly or daily); saves monthly or every `headless_save_days` = 7 (`config.py:313`). Game rules and difficulty (`common/game_rules`, `common/difficulty_settings`) change AI behaviour and bonuses and are not read or reported.

**Issues.** A run on a non-default difficulty or with historical focus off is indistinguishable in the transcript; the brief should carry one line from the save header.

---

## Coverage matrix and counts

One row per mechanic, at its best channel. `Act i/s` is yes when a non-simulator tool exists in independent or sovereign mode, whether or not it has been verified live.

| # | Mechanic | Sensed | Brief | Act under game_ai | Act i/s | Guidance | Fake game |
|---|---|---|---|---|---|---|---|
| 1 | Land combat resolution | save | push | steer | yes | ok | game numbers (`tactics/`) |
| 2 | Organisation and strength | save | push | steer | no | ok | own rule |
| 3 | Combat width, reserves, stacking | save | pull | steer | yes | wrong | game numbers (`tactics/`) |
| 4 | Terrain, rivers, forts | save | push | steer | yes | ok | game numbers (`tactics/`) |
| 5 | Weather, night, acclimatisation | save | pull | none | no | ok | own rule |
| 6 | Entrenchment and planning | save | pull | steer | yes | ok | none |
| 7 | Combat tactics | save | pull | none | no | thin | none |
| 8 | Encirclement, retreat, overrun | save | push | steer | yes | ok | game numbers (`tactics/`) |
| 9 | Supply and logistics | save | push | steer | yes | ok | own rule |
| 10 | Attrition, out of supply | save | push | steer | no | ok | own rule |
| 11 | Fuel | save | push | steer | yes | ok | none |
| 12 | Division design, designers | save | push | steer | yes | ok | own rule |
| 13 | Battle plans, front AI | save | push | steer | yes | ok | own rule |
| 14 | Leaders, command power, spirits | save | pull | steer | no | thin | none |
| 15 | Experience (XP pools) | none | no | steer | no | ok | own rule |
| 16 | Air warfare | save | push | steer | no | wrong | none |
| 17 | Naval warfare | save | push | steer | no | ok | none |
| 18 | Convoys, trade interdiction | save | push | steer | no | ok | none |
| 19 | Naval invasion, paradrop | none | no | steer | no | ok | none |
| 20 | Nuclear weapons, missiles | live | push | none | no | thin | none |
| 21 | Raids | none | no | none | no | missing | none |
| 22 | Production | live | push | steer | yes | ok | own rule |
| 23 | Energy and coal | none | no | none | no | missing | none |
| 24 | Construction, buildings | live | push | steer | yes | ok | own rule |
| 25 | Resources | live | push | none | no | ok | own rule |
| 26 | Trade and trade laws | save | push | act | yes | ok | own rule |
| 27 | International market | none | no | steer | no | missing | none |
| 28 | Research | live | push | steer | yes | ok | own rule |
| 29 | Doctrines and mastery | save | pull | steer | no | ok | none |
| 30 | Industrial organisations | save | pull | steer | no | ok | none |
| 31 | Special projects, scientists | save | pull | none | no | ok | none |
| 32 | Manpower, conscription | live | push | act | yes | ok | own rule |
| 33 | Political power | live | push | act | yes | ok | own rule |
| 34 | Stability | live | push | none | no | thin | own rule |
| 35 | War support | live | push | none | no | wrong | none |
| 36 | Laws, advisors, spirits | save | push | act | yes | ok | own rule |
| 37 | National focus | live | push | none | yes | ok | own rule |
| 38 | Decisions, missions | save | pull | act | yes | ok | own rule |
| 39 | Events | save | push | none | yes | thin | own rule |
| 40 | Ideology, elections, drift | save | pull | none | no | ok | none |
| 41 | Coups, civil wars | save | push | none | no | wrong | none |
| 42 | Balance of power | live | push | act | yes | ok | own rule |
| 43 | World tension | live | push | none | no | wrong | none |
| 44 | War goals, justification | live | push | steer | no | ok | own rule |
| 45 | Guarantees, pacts, access, embargo | save | push | act | uncertain | ok | none |
| 46 | Factions | live | push | steer | uncertain | ok | own rule |
| 47 | Puppets, autonomy | save | push | none | no | ok | none |
| 48 | Lend-lease, licences | save | pull | steer | no | ok | none |
| 49 | Volunteers, expeditionary forces | save | push | steer | no | ok | none |
| 50 | Peace conference, war score, truces | save | pull | none | no | wrong | own rule |
| 51 | Victory points, surrender, exile | live | push | steer | no | wrong | own rule |
| 52 | Intel levels | live | push | steer | no | ok | none |
| 53 | Agency, operatives, operations | save | push | steer | no | ok | none |
| 54 | Occupation, resistance, garrisons | live | push | act | yes | ok | none |
| 55 | The player's own AI | save | no | steer | no | ok | own rule |
| 56 | States, provinces, control | live | push | steer | yes | ok | own rule |
| 57 | Alerts, map modes, ledger | none | no | none | no | n/a | none |
| 58 | Time, difficulty, game rules | none | no | none | no | n/a | none |

**Answering requests.** Rows 45 and 46 read `uncertain`: the LLM can send its own guarantees, embargoes and faction acts, but when another country asks it for military access, docking or air base access, a call to arms or a faction invitation, the game's AI gives the answer. The LLM only weights that answer (`accept_requests` / `refuse_requests`, `diplo_action_acceptance`), and no run has yet shown the weight changing an answer.

**Counts over 58 mechanics.**

- Sensed: live 18, save only 33, not at all 7.
- Brief: pushed 38, pull only 12, absent 8.
- Actable under `game_ai`: faithful act 8, steer only 32, nothing 18.
- Actable in independent or sovereign mode: 22 yes, 2 uncertain, 34 no.
- Guidance: right 41, thin 5, wrong in at least one statement 7, missing 3, not applicable 2.
- Fake game: game numbers 4 (all in `tactics/`), its own rule 26, nothing 28.

**Decision-critical quantities that no channel senses** (inside mechanics the matrix counts as sensed): energy ratio and coal; air superiority per region; naval dominance per region; ships and convoys sunk; army, navy and air XP; planning bonus; fort levels; weather on a front; truces; justification days left; the peace conference; faction influence and initiative; MIO traits and funds; international market contracts; the surrender limit itself; which option the AI took in an event; game rules and difficulty.

**Perceptions that exceed a human's** (section 52): enemy division counts in rear states, each enemy's exact division total, the 33-66% intel band's precision, the 40% default.

---

## Appendix A. Where the wiki and the 1.20.1 install disagree

| Topic | Wiki (page, last edit) | Install | Use |
|---|---|---|---|
| Sea control | "naval supremacy" (Naval_warfare, 14 March 2026; Intel prints `unrecognized define NAVAL_SUPREMACY_INTEL_LOW`) | naval dominance, control at 0.60 (`defines:1733`, `:4097-4099`) | install |
| War score from casualties | 0.1 per 1,000 (Warfare, 19 November 2023) | 0.5 per 1,000 (`WAR_SCORE_LOSSES_RATIO`, `defines:840`) | install |
| Factions | page carries "may need to be updated" | `common/factions/*`, `NFactions` (`defines:4585-4637`) | install |
| Doctrines | Land_doctrine, Air_doctrine, Naval_doctrine edited after 1.17 but not checked line by line here | `common/doctrines/*`, `NDoctrines` (`defines:4707-4715`) | install for numbers |
| Volunteers, expeditionary forces | Warfare text from 2022-2023 | `defines:136-141`, `:175-176` | install |
| Energy consumption | Production gives outputs only | `defines:627-639` | install |

Where they agree and both were read: land combat dice and hit chances, combat width formula, stacking (5 + 3 per direction), air superiority penalty (-35%), the intel ledger thresholds, +2 political power a day, -1 a day for a running focus, the 80% surrender limit and its two -30% modifiers.

## Appendix B. What was and was not checked

- **Checked in the install:** every define cited by line; the terrain, resource, building-cost, economy-law, conscription-law and static-modifier values; the list of hooked on_actions against the mod file; the raid, doctrine, faction, special-project and strategic-location folders exist as described.
- **Checked in the harness:** every `file:line` was read, or located by a grep of definitions, in a snapshot of `1cc6941` exported to a scratch folder (the worktree itself was not touched). Tool lists and mode filters from `actions/catalog.py` and `agent/hybrid.py`.
- **Taken from the first audit, not re-verified:** live results (which tools worked or failed in runs b and c, the 1-in-123 `inspect_world` rate), the unread save blocks and their line numbers in the 1940 save, the `[DOC]` dynamic variables.
- **Not checked:** anything that needs a running game; the independent and sovereign click paths; mods; the 28 wiki names that had no archived page (most were my guesses at titles and their mechanics are covered on other pages; Special_forces and Patch_1.18 exist but only as challenge-page captures).
- **Offline run:** `python -m hoi4_harness.cli eval --no-llm defensive_war` (snapshot on `PYTHONPATH`, run directory in the scratchpad): "score 0.00 (baseline 0.00) ... reached 1940-03-13 in 15 turns and 0 model calls (15 on reflexes)". It confirms the mock loop runs without a model; it says nothing about play.
