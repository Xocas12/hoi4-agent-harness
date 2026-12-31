# Player surface checklist: what a human sees and does in HOI4 1.20, and what the LLM gets

Written 2026-12-16 against HOI4 1.20.2 (save `autosave.hoi4`, version "Operation Postern v1.20.2.0")
and this branch's code. It lists what a human player of HOI4 1.20 (all DLC) can **see** and **do**,
grouped by game area, and marks whether the harness gives the same thing to an LLM playing the
**baked plan**. That is the console-free mode: the LLM writes rules before launch, they are compiled
into mod script, and they run from `on_weekly`. Nothing is sent to the game while it runs.

> **Re-graded 2026-12-24** (parity audit, #408). The per-item checkboxes below are still the
> 12-16 marks (plus one section-25 line added with #395 on 12-19). The world tree, the fog/intel ledger (`fog.py`), the domain pages, the hooks views
> and the news work of #340-#401 landed after them, so many `[ ]` SEE items are now covered or
> partial. The re-grade read the code paths the model's prompt and looks actually use
> (`responder._tree_text`, `baked.LOOK_VIEWS` + `hooks.view_descriptions`, `world_file` pages,
> `world_news`, `war_ledger`, the mod's `LLMB|v5` lines, `tools.kinds()` and
> `live_routes.routes()`). Its per-section counts are in [Counts](#counts): **154 covered, 59
> partial, 61 missing of 274**, against 110 covered of 273 on 12-16.

## How this was judged

**Wiki source.** The live wiki (hoi4.paradoxwikis.com) answers automated clients with a "Client
Challenge" page, so every article was read from its newest Wayback Machine snapshot. Snapshot dates
run from 2025-10 to 2026-12-15, and most are from 2026. Each area cites the live URL. The
`Patch_1.20` article has no snapshot. The 1.20 patch came out with *To the Bitter End* (19 Nov 2026,
`Patches` article). Going by Paradox's release pages, it is a Romania focus pack plus "International
Cooperation", and it adds no new screen. The faction system is the post-1.17 one (initiative,
manifesto, goals, rules, faction research, faction military), checked against the 2026-12-14
snapshot of `Faction`.

**What "covered" means.** An item is `[x]` only when the baked-plan mode the person plays provides
it. Live console/click channels (`adapters/console.py` sending, `unit_orders.py`, `click_gui_button`)
do not count, because that mode may not use them. The LLM sees the game in two windows:

1. **Plan time (before launch):** the system prompt, the `baked.reference()` sheet (focus ids and
   prerequisites, law ids, advisors with slot and cost, decision ids, equipment ids, battalions and
   support companies, the states owned at the 1936 start, technology ids). A plan is only ever
   written for a new game, from its bookmark (#384): a game in progress keeps its plan. 12-16:
   `make_plan` was called without a `lookup`, so the plan was written without any save view.
   Since #406 it gets the world of the bookmark's start day (tier A, government, own country and
   the look views) when a text save of that day exists, and never the newest save; without one it
   is still written from the bookmark alone.
2. **Chat time (game running):** as written, this item describes `baked.chat_once` and
   `ask_looking`, removed from the chat in #687; the live chat path is `responder.Responder`
   (`chat_turn`, `speak_turn`). The prompt held the plan, the
   latest state line (pp, stab, ws, civ, mil, doc, owned, mp, techs, built_*,
   rslots, surr) and `WorldWatch.text`, which is `OwnView.brief` (`world.brief_lines` +
   `world_full.brief_lines`) followed by `world_public.brief`. The model can also look at up to
   4 × 6 views (`LOOK_VIEWS`) read from the newest save. Autosaves are monthly by default. A plan
   rewritten here **takes effect only at the next launch**. `GameNews` adds only "rule started",
   "focus changed" and "war: A and B".

Two limits of `baked.OwnView` (`src/hoi4_harness/baked.py`) shape many of the SEE lines below:

- (12-16; fixed by the fog/intel ledger, `fog.py`, 12-17.) It built the picture with
  `W.picture(found, tag, {}, layer)`, an **empty intel dict**, so every foreign army, navy, air,
  economy and politics figure came back "unknown". The save holds the intel
  ledger anyway (`countries.<TAG>.intel.intel`, a list indexed by `world_full.country_order`, with
  `civilian/army/navy/airforce` percent).
- It calls `W.query` without `odds`, `encirclement` or `history`, so the `odds`, `pockets` and
  `fronts` views answer "not available".

**DO classes** (for each DO item):

- **(a)** already a baked action (`baked.ACTIONS`, or `set_focus_path`). "(a, steer)" means the
  action is an AI weight: the game's AI carries it out, on its own timing.
- **(b)** doable with a script effect in a baked rule. The effect or trigger is named from
  `documentation/effects_documentation.md` and `triggers_documentation.md`. Many effects skip the
  costs or the consent a player faces. Where they do, the line says what the rule has to charge or
  check itself, the way `baked._order` already puts a law's political power cost into its condition.
  An effect that would force the human's consent is not acceptable.
- **(c)** only by steering the game AI: an `ai_strategy` type (`common/ai_strategy/_documentation.md`),
  or a flag-gated mod override of an `ai_will_do`/`ai_chance` or of an AI data file (`ai_equipment`,
  `ai_navy`, `peace_conference/ai_peace`, `ai_faction_theaters`), on the `focus_steer.py` pattern.
- **(d)** not possible without the UI or the console.

---

## 1. Top bar and alerts
Wiki: https://hoi4.paradoxwikis.com/User_interface , https://hoi4.paradoxwikis.com/Political_power , https://hoi4.paradoxwikis.com/Stability , https://hoi4.paradoxwikis.com/Command_power

- [x] Political power stock. SEE, top bar. `world_full.view_economy`/`view_politics` (`politics.political_power`).
- [ ] Political power daily gain and its breakdown (tooltip). SEE, top bar. Not in the save. Add the dynamic variable `political_power_growth` to `llm_bridge_emit_state` (`mod/llm_bridge/common/scripted_effects/llm_bridge_telemetry.txt`).
- [x] Stability and war support. SEE, top bar. State line `stab=`/`ws=`; `world_full.read_economy` (`stability`, `war_support` base).
- [ ] Stability and war support breakdown (bombing, casualties, convoys, offensive war). SEE, top-bar tooltip. Save `countries.<TAG>.being_bombed_support_penalty`, `heroes_dying_war_support_penalty`; triggers `has_bombing_war_support`, `has_casualties_war_support`, `has_convoys_war_support`.
- [x] Manpower available. SEE, top bar. State line `mp=`; `view_economy.manpower`.
- [ ] Manpower breakdown (in training, deployed, total recruitable, losses). SEE, top-bar tooltip. Save `countries.<TAG>.deployment.military_deployment_conveyor[].military_deployment_line[].military_deployment.army_manpower_need`; dynamic variables `max_available_manpower_k`, `amount_manpower_in_deployment_queue`, `deployed_army_manpower_k`, `casualties_k`.
- [x] Factory counts (civilian, military, dockyards). SEE, top bar. State line `civ/mil/doc`; brief "Industry" line (`world.World.factories`).
- [ ] Civilian factories free vs on consumer goods, trade and construction. SEE, top-bar tooltip. Not in the save as a split. Log the trigger/variable `num_of_available_civilian_factories` plus consumer goods weekly.
- [x] Fuel stock and capacity. SEE, top bar. `world_full.read_economy` (`fuel_status.fuel/max_fuel/fuel_gain/fuel_cost`), brief "Fuel" line.
- [ ] Logistics fulfilment (trucks/trains/convoys %). SEE, top bar. Trucks are in the `supply` view; trains and the fulfilment ratio are not. Save `supply_system_2.countries.<TAG>` (trains, wanted); dynamic variables `fuel_k`/`max_fuel_k` already cited in docs/perception-audit.md 4.4.
- [x] Convoys. SEE, top bar. `view_economy.convoys` (`countries.<TAG>.convoys`).
- [x] Command power. SEE, top bar. `view_economy.command_power`.
- [x] Army, navy and air experience. SEE, top bar. `templates.read_xp` (`experience_status`), brief templates line.
- [x] Nuclear bombs. SEE, top bar. `view_economy.nukes`.
- [ ] World tension percent (the globe). SEE, top bar. The mod already logs `LLMB|v5|tension|threat=` weekly (`llm_bridge_observe.txt`), but baked chat never reads it. Parse it in the live state reader, or sum the save's `threat.threat[].threat`.
- [x] World tension contributors (globe list: who did what). SEE, globe popup. `world_public.brief` ("World tension, newest last"), from the save's `threat` block.
- [ ] Alerts strip (no focus, idle research slot, idle factories, unused XP, low supply, decision available, army without commander, ...). SEE, alert icons. Some pieces exist (`view_research.idle_slots`, `economy_check` lines, supply line). Build one "alerts" line from the save: `focus.current` empty, `technology.slots.empty`, idle `military_lines`, XP over a threshold, `decision_status`.
- [ ] Message log / notifications (a unit arrived, a battle won, a state lost). SEE, message feed. Not in the save. Read the `evt` lines the mod already writes from on_actions (`on_state_control_changed`, `on_capitulation`, `on_naval_invasion`, `on_paradrop`, `on_nuke_drop`, `on_operative_captured`, `on_ruling_party_change`) in `baked.GameNews`, which today keeps only wars.
- [x] Date. SEE, top right. State line `date=`, save `date`.
- [ ] Game speed and pause. DO, top right. (d). In single player against a human the person holds the clock. Not needed.

## 2. Map and map modes
Wiki: https://hoi4.paradoxwikis.com/Map , https://hoi4.paradoxwikis.com/State , https://hoi4.paradoxwikis.com/Terrain , https://hoi4.paradoxwikis.com/Weather

- [ ] Owner and controller of any state on the world map. SEE, political map. `world.read_states`/`read_provinces` hold them for every state, but no view answers for an arbitrary state (`view=state` gives `held_by` only for border states). Add owner/controller to `view=state`.
- [x] Border states facing own land: holder and terrain. SEE, map. `world.query view=borders`.
- [ ] Terrain of any province (terrain map mode). SEE, terrain map mode. `mapdata.MapLayer.provinces[p].terrain` is loaded; show it in `view=state`.
- [ ] Rivers, straits, crossings. SEE, map. `WorldObserver.crossings` exists for the live mode and is not in `OwnView`. Wire `rivers.py`/`crossings` into `OwnView.query`.
- [ ] Ideology of every country (ideology map mode). SEE, ideology map mode. `world_public.Country.ruling_party` is parsed and not printed. Add it to `world_public.facts`.
- [x] Diplomacy map mode (relations of one country). SEE, diplomacy map mode. `world_public` `view=public id=TAG`; `world_full.view_diplomacy`.
- [x] Factions map mode. SEE, factions map mode. `world_public.facts` (faction lines); `world_full.view_faction`.
- [x] Resistance and compliance map modes. SEE, those map modes. `world_full.view_occupation` (states held by the country).
- [ ] Resource map mode (resources of each state). SEE, resource map mode. Save `states.<id>.resources` (for example `steel=8`). Not read.
- [ ] Population/manpower map mode. SEE, population map mode. `StatePicture.manpower/locked` (from `states.<id>.manpower_pool`) are read and not shown per state. Add them to `view=state`.
- [x] Infrastructure and railway map mode (own territory). SEE, infrastructure map mode. `world_full.view_supply` (railway levels, hubs); `StatePicture.infra`.
- [ ] Supply map mode (supply per province, hub flow). SEE, supply map mode. Not saved (computed). Only the per-division `supply` ratio is known (`condition.py`). Log a `supply` reading per front state from script.
- [ ] Strategic navy map mode (naval control, danger, mines, convoy routes per sea region). SEE, strategic navy map. Save `countries.<TAG>.strategic_navy.per_region_danger/per_region_mines/regional_convoys/per_region_access`. Not read.
- [x] Strategic air map mode (air superiority per region). SEE, strategic air map. `world._air_lines` → `airsup.estimate`. This is an estimate from wing counts, not the game's figure.
- [x] Operatives map mode (own network strength per state). SEE, operatives map. `world_full.read_networks` → `view_intel.networks`.
- [ ] Weather and temperature (mud, snow, storms, night). SEE, weather map/province tooltip. Save `weather.provinces.<id>.temperature`. Weather events are not saved. Not read.
- [ ] State details: category, building slots, cores and claims, demilitarised zone. SEE, state view. Save `states.<id>.state_category/extra_shared_slots/demilitarized`, `countries.<TAG>.cores`. Not shown.
- [x] Victory points held and lost. SEE, map. `world_full.view_occupation.victory_points`, `world._war_vp_lines`.

## 3. Units on the map, outliner, battles
Wiki: https://hoi4.paradoxwikis.com/Land_warfare , https://hoi4.paradoxwikis.com/Combat_tactics , https://hoi4.paradoxwikis.com/Division

- [x] Own divisions: position, template, organisation, strength, supply, entrenchment, experience, equipment shortfall. SEE, outliner/unit panel. `world.query view=divisions` (`condition.assess`), brief group lines.
- [x] Own battles: where, who, which side. SEE, battle icons. `world.query view=battles` (`battles.resolve`).
- [ ] Battle odds and combat detail (width, tactics, river/terrain penalties, attack vs defence). SEE, combat window. `frontodds` exists, but `OwnView.query` passes no `odds`. Pass `WorldObserver.front_odds` (or `frontodds.compute`) into `OwnView`.
- [x] Enemy divisions in contact (seen next to own units and land). SEE, map. `Picture.contact`, `view=state`/`view=country in_contact`.
- [ ] Foreign army size and templates at the intel level a human has. SEE, map/diplomacy/intel ledger. `OwnView` passes an empty intel dict, so it says "unknown". Read `countries.<me>.intel.intel[index]` (`civilian/army/navy/airforce`) from the save and pass it to `W.picture`.
- [ ] Encirclements and pockets. SEE, map. `pockets.py` exists, but `OwnView` gives `encirclement=None`. Wire it in.
- [ ] How the front moved since the last look. SEE, map. `frontreport` needs `history`, and `OwnView` has none. Keep a `WorldObserver`-style history across autosaves.
- [x] Naval and air losses (ships sunk, convoys lost). SEE, statistics/ledger. `losses.read` → brief.
- [ ] Land combat history (casualties per enemy and month). SEE, statistics. Save `combat_data_entry` (docs/perception-audit.md 4.3). Not read.

## 4. Politics, government, laws, advisors, spirits
Wiki: https://hoi4.paradoxwikis.com/Government , https://hoi4.paradoxwikis.com/Ideas , https://hoi4.paradoxwikis.com/Ideology , https://hoi4.paradoxwikis.com/Balance_of_power

- [x] Ruling party, party popularities, party leaders. SEE, politics screen. `world_full.view_politics` (own).
- [x] Elections allowed, last election, frequency. SEE, politics screen. `view_politics`.
- [x] Laws in force (economy, trade, conscription). SEE, politics screen. Brief "Laws" line (`world._own_laws`).
- [x] Law ids that can be taken. SEE, politics screen. `baked.reference` ("Laws (group: ids)"). Costs come only from refusals at compile time.
- [x] Hired advisors, designers, chiefs, high command, with traits. SEE, politics screen. `view_politics.advisors`.
- [x] Advisors that can be hired, with slot and cost. SEE, politics screen. `baked.reference` ("Advisors ... can hire").
- [ ] National spirits: what each does, and timed spirits' days left. SEE, politics screen. `view_politics.spirits` gives ids only. Save `politics.timed_idea[].days`; effects from `modcontext` ideas.
- [ ] Country leader and leader traits. SEE, politics screen. Save `character_manager` (`Characters`) has them via `politics.parties.<ideology>.country_leader.character`. Traits are not read.
- [ ] Balance of power: value, sides, trend, active range. SEE, politics screen (BoP bar). Save top-level `power_balance.power_balances[]` (`value`, `left_side`, `right_side`, `trending_side`). Not read.
- [x] Foreign ruling party. SEE, diplomacy screen. `view_politics` other tag, `world_public.Country.ruling_party` (not printed in the brief).
- [ ] Foreign party popularities, laws and advisors at the human's intel level. SEE, diplomacy screen. Depends on the intel ledger (section 3), which `OwnView` leaves empty.
- [x] Change economy, trade or conscription law. DO, politics screen. (a) `change_law`.
- [x] Hire an advisor, designer, theorist or chief. DO, politics screen. (a) `hire_advisor`.
- [x] Dismiss an advisor. DO, politics screen. (a) `fire_advisor`.
- [x] Take BoP, election and government decisions. DO, decisions screen. (a) `take_decision`, when the decision id is known.
- [ ] Release a nation from own cores (politics screen "Release"). DO, politics screen. (b) `release` / `release_puppet`. Releasing is free in the game too; check it with `is_core_of`/`owns_state`.

## 5. National focus
Wiki: https://hoi4.paradoxwikis.com/National_focus

- [x] Focus tree: ids, names, prerequisites. SEE, focus tree. `baked.reference` (`index.focuses_for`).
- [x] Current focus, progress, completed focuses. SEE, focus tree. `world_full.read_decisions` → `view_research` (`focus_current`, `focus_progress`, `focuses_done`); `world._path_lines`.
- [ ] Mutually exclusive branches, `available` conditions, bypasses, world-tension gates. SEE, focus tree tooltips. The sheet has prerequisites only. Add `mutually_exclusive`, `available` and `bypass` from `modcontext` to `baked.reference`.
- [ ] What each focus gives (completion reward). SEE, focus tooltip. Not in the sheet. Summarise `completion_reward` from the focus files.
- [x] The other player's current focus. SEE, focus tree of a foreign country. `world_public.brief` ("is working on the national focus ...").
- [ ] Continuous focuses (active one, palette). SEE, focus screen. Save `countries.<TAG>.continuous_focus_palette`. Not read.
- [x] Choose and order focuses. DO, focus tree. (a, steer) `set_focus_path` (`focus_steer.patch`: the focus file's `ai_will_do` weighted by flags). The AI still has to pick each focus. Live: `steer_patch.want` wants (#439).
- [ ] Choose a continuous focus. DO, focus screen. (c) flag-gated `ai_will_do` override in a copy of `common/continuous_focus`, as `focus_steer.py` does for trees.

## 6. Decisions and missions
Wiki: https://hoi4.paradoxwikis.com/Decisions

- [x] Decision ids the country may get. SEE, decisions screen. `baked.reference` (`ctx.decision_for`).
- [x] Active timed decisions and available targeted decisions. SEE, decisions screen. `read_decisions` (`decision_status.active_timed_decision/active_targeted_decision`) → `view_research`.
- [ ] Which decisions are available now, their cost, cooldown and effects. SEE, decisions screen. Save `decision_status.decisions_taken/decision_to_remove/decision_to_re_enable` (cooldowns). Costs and effects from `modcontext`. "Available now" needs a script probe (the `modgen.py`/`llm_bridge_probe.txt` pattern) logging `has_decision` plus the decision's `available` trigger.
- [ ] Active missions and their deadlines. SEE, decisions screen. Trigger `has_active_mission`; days left via `days_mission_timeout@<id>`. Not read.
- [x] Take a decision, targeted or not. DO, decisions screen. (a) `take_decision`.

## 7. Events and news events
Wiki: https://hoi4.paradoxwikis.com/Events

- [ ] Events the country receives, and the option taken. SEE, event pop-up. In baked mode the AI answers silently. Save `fired_event_names` (diff across saves), `countries.<TAG>.delayed_event` (events about to fire), country `flags` (dated). Use `modcontext/events.py` for titles and options (docs/perception-audit.md 4.7).
- [ ] News events (world news: Anschluss, Munich, pacts). SEE, news pop-up. Same source: diff `fired_event_names` for `news.*` ids, with localisation titles.
- [ ] Choose an event option. DO, event pop-up. (c) a flag-gated `ai_chance` override in mod copies of the event files (one `modifier = { factor = 1000 has_country_flag = llmb_evt_<id>_<n> }` per option), the same pattern as `focus_steer.py`. There is no effect that picks an option.

## 8. Research, doctrines, officer corps
Wiki: https://hoi4.paradoxwikis.com/Research , https://hoi4.paradoxwikis.com/Land_doctrine , https://hoi4.paradoxwikis.com/Officer_corps , https://hoi4.paradoxwikis.com/Experience

- [x] Research slots, what each slot researches and its points, idle slots. SEE, research screen. `world_full.read_research` → `view_research`; state line `rslots`, `techs`.
- [x] Technology ids. SEE, research screen. `baked.reference` ("Technologies").
- [ ] Tech tree shape: prerequisites, historical year, ahead-of-time penalty, days left. SEE, research screen. The sheet lists ids only. Add year and prerequisites from `index.technologies`. Days left are not saved (docs/perception-audit.md 4.8).
- [ ] Research bonuses held (limited-use bonuses from focuses and decisions). SEE, research screen. Save `technology.limited_use_bonus`, `limited_use_cost_reduction_bonus`. Not read.
- [x] Doctrines: grand doctrine, tracks, sub-doctrines, mastery. SEE, officer corps. `world_full.read_doctrines` → `view_research.doctrines`.
- [x] Generals, field marshals and admirals with skills and traits. SEE, officer corps / army panel. `world_full.read_commanders` → `view=commanders`.
- [ ] Army, navy and air spirits chosen and available. SEE, officer corps. Not read (the save's `ai` block has `desire_unlock_*_spirit`; the chosen spirits are ideas). Probe them with `has_idea`.
- [ ] Preferred tactic. SEE, officer corps. Save `countries.<TAG>.preferred_tactic`. Not read.
- [x] Pick research. DO, research screen. (a, steer) `steer_research level=first`. There is no exact queue: `set_technology` is free and not faithful.
- [ ] Pick a grand doctrine and sub-doctrines. DO, officer corps. (b) `set_grand_doctrine` / `set_sub_doctrine`, guarded by `has_army_experience` (and the navy/air ones), charging `army_experience = -<cost>`. Today only (a, steer) `steer_spending land_xp unlock_doctrine` exists, and it does not say which doctrine.
- [ ] Pick army, navy and air spirits. DO, officer corps. (a, steer) `steer_spending ... army_spirit` exists without a choice of spirit. (b) `add_ideas = <spirit>` guarded and charged in XP.
- [ ] Set the preferred tactic. DO, officer corps. (d). `unlock_tactic` only unlocks.
- [ ] Spend XP for research speed boosts. DO, research screen. (d).
- [ ] Recruit a new general or admiral, promote to field marshal, add traits. DO, officer corps. (b) `recruit_character` / `promote_leader` / `add_unit_leader_trait`, charging `add_command_power = -<cost>` behind `has_command_power`.

## 9. Production
Wiki: https://hoi4.paradoxwikis.com/Production , https://hoi4.paradoxwikis.com/Equipment

- [x] Production lines: equipment and factories. SEE, production screen. Brief "Industry" line (`world.read_production`); `view_economy`.
- [ ] Line efficiency, daily output, resource shortfall per line, priority, assigned MIO. SEE, production screen. Save `countries.<TAG>.production.military_lines[]` (`factory_efficiencies`, `speed`, `resources[].need`, `priority`, `industrial_manufacturer`) and `naval_lines[]`. Not read.
- [x] Equipment stockpile and equipment in service. SEE, logistics/stockpile screen. `world_full.read_equipment` → `view_economy`.
- [ ] Equipment need against stock (logistics screen balance and deficit). SEE, logistics screen. The mod logs `LLMB|v5|equip|stock/army/need` weekly (`llm_bridge_observe.txt`), and baked chat does not read it.
- [ ] Production licences held and granted. SEE, production/diplomacy. Save `production.production_licenses`. Not read.
- [x] Open a production line for an equipment or for one of the country's own variants. DO, production screen. (a) `add_production_line` / `set_production` (`add_equipment_production`).
- [x] Steer what the factories make. DO, production screen. (a, steer) `steer_production` (equipment, units, min_factories, variant, military_share, dockyard_share, air_balance, surplus).
- [ ] Change factories on an existing line, remove a line, reorder lines. DO, production screen. (d). No effect edits or removes a line; `set_production` editing is mouse-only. The nearest is (a, steer) `steer_production`.
- [ ] Switch a line to a newer variant while keeping its factories. DO, production screen. (d). (c) `production_upgrade_desire_offset`.
- [ ] Build ships and convoys on dockyards. DO, production screen. (a, steer) `production_target` by hull (`ship_hull_light`: `equipment_production_min_factories_archetype`) or by role (`screen_ship`, `convoy`, ...; planes by role, `fighter`, `cas`, `cv_fighter`: `equipment_production_min_factories`), live as op 21 (#412). Open until a live game shows the dockyards held (hull targets are documented but unused by vanilla). `add_production_line` with a hull/convoy equipment stays a launch-plan head start.
- [ ] Request a production licence. DO, diplomacy. (d), because the other side must accept. 1.20 has no button that grants one unasked: `grant_license` leans the AI to accept their requests (steered, #459).

## 10. Construction
Wiki: https://hoi4.paradoxwikis.com/Construction , https://hoi4.paradoxwikis.com/Infrastructure

- [ ] Construction queue: what is building, where, progress, order. SEE, construction screen. Save `countries.<TAG>.production.general_lines.building[]` (`building.template`, `building.location`, `produced`, `cost`, `priority`, `active_factories`). Not read.
- [ ] Buildings and free slots per state. SEE, construction screen/state view. Save `states.<id>.buildings.*.level`, `extra_shared_slots`, `state_category`. `StatePicture` keeps only civ/mil/dock/infra and shows totals.
- [x] States owned at the start, with ids. SEE, map. `baked.reference`.
- [x] Queue state buildings (civilian and military factories, dockyard, infrastructure, air base, AA, radar, refinery, energy and industrial infrastructure). DO, construction screen. (a) `queue_construction` (`add_building_construction`).
- [x] Queue province buildings (land fort, coastal fort, naval base, supply hub). DO, construction screen. (a) `queue_province_building`.
- [ ] Rocket site, nuclear reactor, experimental facilities, landmarks. DO, construction screen. (b) `add_building_construction = { type = rocket_site|nuclear_reactor|<facility> ... }`. The `BUILDINGS` enum in `actions/catalog.py` lacks them.
- [ ] Railways. DO, construction screen (path between two provinces). (b) `build_railway` builds instantly, so the rule must charge the civilian-factory time itself (not faithful as it stands). (c) the AI's own railway building.
- [ ] Reorder or cancel queued construction. DO, construction screen. (d).
- [ ] Deconstruct a building. DO, construction screen. (b) `remove_building`.

## 11. Trade and resources
Wiki: https://hoi4.paradoxwikis.com/Trade , https://hoi4.paradoxwikis.com/Resources

- [x] Own trade routes (partners, land or sea). SEE, trade screen. `world_full.read_trade` → `view_economy.trade_routes`.
- [ ] Resource production, consumption, imports, exports and net, per resource. SEE, trade screen/top bar. The mod logs `LLMB|v5|res|prod/cons/imp/exp/net` weekly, and baked chat does not read it.
- [ ] Possible trade partners and what they offer. SEE, trade screen. Not saved. Compute it from `states.<id>.resources` and owners.
- [x] Make or prefer trades with a country. DO, trade screen. (a, steer) `steer_market trade_desire` (`equipment_market_trade_desire`). The game AI trades by itself.
- [ ] Import a set amount of a resource from a country. DO, trade screen. (b) `create_import` (the trade still costs civilian factories). Check `has_resources_amount` first.
- [ ] Cancel a trade. DO, trade screen. (d).

## 12. International market (equipment)
Wiki: https://hoi4.paradoxwikis.com/International_market

- [ ] Market offers, prices, own and others' purchase contracts. SEE, market screen. Save top-level `equipment_market.contracts/requests` (`purchase_contract.contract_draft.seller/buyer/equipments`), country `equipment_market.market_stockpile`. Not read.
- [x] Buy or sell equipment on the market. DO, market screen. (a, steer) `steer_market buy/sell/buy_from/spend`.
- [ ] Market access rules and subsidies. DO, market screen. (b) `give_market_access`; subsidies (d).

## 13. Logistics, supply and fuel
Wiki: https://hoi4.paradoxwikis.com/Logistics , https://hoi4.paradoxwikis.com/Fuel , https://hoi4.paradoxwikis.com/Attrition_and_accidents

- [x] Supply hubs, railway levels, trucks, divisions under 70% supply. SEE, logistics/supply map. `world_full.view_supply`, brief "Supply" line (`supply.bottlenecks`).
- [x] Fuel stock, capacity, gain and use. SEE, logistics/top bar. `view_economy.fuel`.
- [ ] Trains (count, wanted, armoured trains). SEE, logistics screen. Save `supply_system_2.countries.<TAG>` (only `lost_trains` is read).
- [ ] Stockpile history graphs (30 days, 12 months, 7 years). SEE, stockpile screen. Save `countries.<TAG>.history.history_queue` (columns undecoded, docs/perception-audit.md 4.3).
- [x] Build supply hubs. DO, construction. (a) `queue_province_building supply_hub`.
- [x] Want more trucks or trains. DO, production. (a, steer) `steer_army trucks|trains` and (a) `add_production_line`.
- [ ] Motorise a supply hub. DO, logistics/map. (d).
- [x] Fuel discipline (stockpile before attacking). DO, n/a for a human (manual). (a, steer) `steer_army fuel` (`stockpile_fuel`).

## 14. Recruit and deploy
Wiki: https://hoi4.paradoxwikis.com/Army_planner

- [ ] Training queue (divisions in training, progress, equipment held). SEE, recruit & deploy. Save `countries.<TAG>.deployment.military_deployment_conveyor[]` (`name`, `amount`, `military_deployment_line[].military_deployment.training/equipment`). Not read.
- [x] Train more divisions of a kind. DO, recruit & deploy. (a, steer) `steer_army divisions|build|template|roles`. `create_unit` would be free equipment, so it is not used.
- [ ] Train a given number of a given template now, deploy early, set location. DO, recruit & deploy. (d).
- [ ] Reinforcement and upgrade priority. DO, recruit & deploy. (d).
- [ ] Disband or merge divisions. DO, army panel. (b) `delete_unit` (disbanding returns equipment in game; the effect does not, so it is not faithful). (d) for merging.

## 15. Division, tank, ship and aircraft designers; MIOs
Wiki: https://hoi4.paradoxwikis.com/Division_designer , https://hoi4.paradoxwikis.com/Tank_designer , https://hoi4.paradoxwikis.com/Ship_designer , https://hoi4.paradoxwikis.com/Aircraft_designer , https://hoi4.paradoxwikis.com/Military_industrial_organization

- [x] Own division templates: composition, divisions per template, obsolete ones. SEE, division designer. `world.query view=templates` (`templates.py`).
- [ ] Template stats (width, soft/hard attack, defence, org, speed, cost). SEE, division designer. Not computed. Derive from `index.sub_units` and the equipment stats.
- [x] Battalion and support company ids, equipment ids. SEE, designer lists. `baked.reference`.
- [ ] Own equipment variants (modules, stats, version). SEE, tank/ship/aircraft designer. Save top-level `equipments` (variants). `designers.py`/`WorldObserver.variants` read them for the live mode, and they are not offered in `OwnView`.
- [ ] MIOs: size, funds, points, unlocked traits, policies, assignments. SEE, MIO screen. Save `production.industrial_organisations.<mio>` (`size`, `funds`, `points`, `allowed_policies`, traits). `world_full.read_mios` keeps only names.
- [x] Create a division template. DO, division designer. (a) `design_division_template` (`division_template`).
- [ ] Edit an existing template (add or remove battalions). DO, division designer. (b) `add_units_to_division_template` (adds only), charging `army_experience = -<cost>` behind `has_army_experience`. Removing is (d).
- [ ] Design a tank, ship or plane variant. DO, designers. (b) `create_equipment_variant`, charging XP. Already written as `designers.plan_design`/console `design_equipment`, but left out of `baked.ACTIONS` because the parent design is read from a live save. Bake it with the parent from the start save. (c) `common/ai_equipment` design lists.
- [ ] Equipment priority on templates; variant upgrade of divisions. DO, division designer. (d).
- [ ] Unlock MIO traits. DO, MIO screen. (b) `complete_mio_trait` (free; check the MIO's points with a trigger and spend them). (c) MIO trait `ai_will_do` overrides.
- [ ] Set MIO policies; assign MIOs to lines and to research. DO, MIO/production/research. (d). (c) policy `ai_will_do` overrides; the AI assigns manufacturers itself.

## 16. Land warfare: armies, fronts, battle plans, orders
Wiki: https://hoi4.paradoxwikis.com/Battle_plan , https://hoi4.paradoxwikis.com/Command_group , https://hoi4.paradoxwikis.com/Commander , https://hoi4.paradoxwikis.com/Land_warfare

- [ ] Own armies, army groups and their fronts, battle plans and execution. SEE, army panel/map. Save `countries.<TAG>.theatres` (`front`, `order_instance`, `plan_value`, `our_power`, `enemy_power`, `execution_type`). Not read.
- [ ] Planning bonus and readiness per army. SEE, army panel. Unit-leader dynamic variables (`avg_unit_planning_ratio`, `unit_ratio_ready_for_plan`) via `every_army_leader` (docs/perception-audit.md 4.5).
- [x] Order a push, attack, probe, hold or reserve on the front at a state. DO, battle plan. (a, steer) `set_front_order` (`front_control`, `force_concentration_*`).
- [x] Offensive or defensive posture per theatre. DO, battle plan. (a, steer) `set_ai_posture`.
- [x] Invade or protect a country. DO, battle plan. (a, steer) `set_ai_directive invade|protect|contain`.
- [x] Naval invasion of a coastal state. DO, naval invasion planner. (a, steer) `set_front_order invade`.
- [ ] Draw front lines, offensive lines, spearheads, fallback lines, area defence. DO, battle plan. (d). (c) `front_control` and `area_priority` per state; the AI draws its own plans.
- [ ] Create armies and army groups, assign divisions and generals. DO, army panel. (d). No effect assigns a leader or a division to an army.
- [ ] Move one division, attack one province, strategic redeployment. DO, map. (d).
- [ ] Paradrop. DO, battle plan. (d). (c) paratrooper raid `ai_will_do` (section 20).
- [ ] Exercises (train an army). DO, army panel. (d).
- [ ] Garrison and coastal-defence orders. DO, battle plan. (a, steer) `steer_production garrison` (AI garrison weight); (c) `garrison`, `coast_defense`.
- [ ] Commander abilities (command power). DO, army panel. (d).
- [x] Border conflicts. DO, decisions. (a) `take_decision` for the border-war decisions. (b) `start_border_war` would bypass their conditions.

## 17. Naval warfare
Wiki: https://hoi4.paradoxwikis.com/Naval_warfare , https://hoi4.paradoxwikis.com/Naval_missions , https://hoi4.paradoxwikis.com/Naval_invasion , https://hoi4.paradoxwikis.com/Ship

- [x] Own fleets and task forces: ships by type, location, mission, organisation, strength, home base. SEE, navy panel. `world_full.read_fleets` → `view=navy`.
- [ ] Foreign fleets at the intel level a human has. SEE, map/intel ledger. `view_navy` filters by intel, and `OwnView`'s intel is empty (section 3).
- [ ] Naval superiority per sea region; invasion capacity and convoy use. SEE, strategic navy map, invasion planner. Save `strategic_navy` (section 2). Not read.
- [x] Fight for a sea region, raid convoys there, avoid it, base the strike force there. DO, navy panel. (a, steer) `set_region_order dominate|raid_convoys|avoid|home_base`.
- [x] Raid a country's convoys anywhere; graded sea-control weight. DO, navy panel. (a, steer) `steer_navy raiding|dominance`.
- [ ] Form task forces, choose missions (patrol, strike force, convoy escort, mine laying/sweeping, invasion support, hold), engagement level, repair priority, admirals. DO, navy panel. (d). (c) flag-gated `common/ai_navy` taskforce/fleet goal overrides.
- [ ] Shore bombardment. DO, navy panel. (d).
- [ ] Refit ships to a new design. DO, production. (d).

## 18. Air warfare
Wiki: https://hoi4.paradoxwikis.com/Air_warfare , https://hoi4.paradoxwikis.com/Air_missions , https://hoi4.paradoxwikis.com/Air_units

- [x] Own air wings: type, planes, base, mission, region, experience. SEE, air panel. `world_full.read_air` → `view=air`.
- [x] Air base overload. SEE, air base. `airsup.overloaded` → brief.
- [x] Air superiority per region (estimate). SEE, strategic air map. `world._air_lines`.
- [ ] Foreign air forces at the intel level a human has. SEE, intel ledger. Section 3.
- [ ] Aces. SEE, air panel. Not read.
- [x] Win the air over a region. DO, air panel. (a, steer) `set_region_order air_superiority`, `air_mission` (`steer_air` was its duplicate, removed in #412).
- [ ] Choose a mission by type (CAS, interception, strategic bombing, naval strike, port strike, logistics strike, recon, air supply, mines, kamikaze). DO, air panel. (d). (c) `strategic_air_importance` weights regions only, not missions.
- [ ] Re-base wings, assign carrier air groups, set the day/night schedule. DO, air panel. (d).

## 19. Intelligence agency, operatives, intel, espionage
Wiki: https://hoi4.paradoxwikis.com/Intelligence_agency , https://hoi4.paradoxwikis.com/Intel , https://hoi4.paradoxwikis.com/Operatives , https://hoi4.paradoxwikis.com/Missions , https://hoi4.paradoxwikis.com/Operations

- [x] Own agency: name, upgrades, slots, operatives (skill, traits, mission), recruitable operatives, captured, decryption targets, finished operations. SEE, agency screen. `world_full.read_agency` → `view=intel`.
- [x] Own intel networks: target, strength, states covered. SEE, agency/operatives map. `read_networks`.
- [ ] Intel ledger: civilian/army/navy/air intel percent per country. SEE, intel ledger. `view_intel.intel_levels_percent` is built from the intel dict, which is empty in `OwnView`. Read `countries.<me>.intel.intel[index]`; the mod also logs `LLMB|v5|intel|of=..|civ|army|navy|air` weekly.
- [ ] Foreign operatives working against the country (counter-intelligence results). SEE, agency. Not read. Save other countries' `intelligence_agency.operative[].mission` targeting me.
- [x] Agency upgrades and spending. DO, agency screen. (a, steer) `steer_intelligence branch|factories`.
- [ ] Create the agency; recruit operatives. DO, agency screen. (c): the AI creates the agency and recruits by itself (`intelligence_agency_usable_factories`). (b) `create_intelligence_agency` is free.
- [x] Build an intel network in a country; counter-intelligence, quiet network, root out resistance, control trade. DO, operatives. (a, steer) `set_ai_directive spy_on`; `steer_intelligence mission`.
- [ ] Other missions: boost ideology, propaganda, diplomatic pressure. DO, operatives. (c) `operative_mission` with those ids. `steer_intelligence mission` does not list them; add them to `STEER_INTEL_KINDS` ids.
- [x] Sabotage industry; steal technology. DO, operations. (a, steer) `set_ai_directive sabotage|steal_tech`.
- [ ] Other operations (coup d'état, infiltrate armed forces, collaboration, capture cipher, steal blueprints, boost resistance, and the unique ones). DO, operations. (c) `operative_operation` with the operation id; flag-gated `ai_will_do` in a copy of `common/operations`.
- [ ] Decrypt a country's cipher; activate decryption. DO, cryptology. (c) `decrypt_target`, `activate_crypto`.

## 20. Raids, railway guns, nuclear weapons
Wiki: https://hoi4.paradoxwikis.com/Raid , https://hoi4.paradoxwikis.com/Nuclear_bomb , https://hoi4.paradoxwikis.com/Land_units

- [ ] Raids planned and running, targets and success chances. SEE, raids screen. Save top-level `raids` (`targets`, instances). Not read.
- [ ] Railway guns: built, where, targets. SEE, army panel. Save `railway_gun_index` and the country's railway gun units. Not read.
- [x] Nuclear bombs held. SEE, top bar. `view_economy.nukes`.
- [ ] Launch an air, paratrooper or nuclear raid. DO, raids screen. (c) flag-gated `ai_will_do` in copies of `common/raids/*.txt`, plus `raid_target_country`.
- [ ] Build and deploy railway guns. DO, production/army. (a) `add_production_line` with the railway gun equipment; (c) `railway_gun_divisions_ratio`.
- [ ] Drop a nuclear bomb. DO, map (bomber mission). (b) `launch_nuke = { state = <id> use_nuke = yes }`, guarded by `has_tech`, enough strategic bombers (`has_deployed_air_force_size`) and air superiority. Otherwise (c) the AI's own use.

## 21. Special projects and scientists
Wiki: https://hoi4.paradoxwikis.com/Special_project , https://hoi4.paradoxwikis.com/Scientist

- [x] Active and completed projects, facilities, scientists, breakthrough points. SEE, special projects screen. `world_full.read_projects` → `view=projects`.
- [ ] Projects that can be started now; prototype reward choices pending. SEE, special projects screen. Save `program_status.project_pool.project.<id>` (`start`, `progress.prototype_state`); options from `common/special_projects/prototype_rewards`.
- [ ] Start a project in a facility with a scientist. DO, special projects screen. (c) flag-gated `ai_will_do` in copies of `common/special_projects/projects/*.txt`. (d) for the scientist choice.
- [ ] Choose a prototype reward. DO, special projects screen. (c) the reward split into one copy per option, gated on the pick (#554). Not (b) `complete_prototype_reward_option`: it grants an option whether or not the reward rolled, a reward the player does not get.
- [ ] Recruit a scientist. DO, scientists screen. (c) `recruit_scientist`.

## 22. Diplomacy
Wiki: https://hoi4.paradoxwikis.com/Diplomacy

- [x] Treaties of countries the save reads in full (guarantees, NAPs, access, docking, air base access, lend-lease, subjects, opinion, attitude). SEE, diplomacy screen. `world_full.read_relations` → `view=diplomacy`.
- [x] Public relations of every country (wars, guarantees, NAPs, subjects, access, embargoes). SEE, diplomacy/map. `world_public.facts`, `view=public`.
- [ ] Opinion of every country towards me, and why (opinion modifiers). SEE, diplomacy screen. `view_diplomacy.opinions` (|opinion| ≥ 50 only); modifiers not read.
- [ ] Diplomatic proposals pending from or to the country. SEE, pop-up. Save `countries.<TAG>.diplomacy.incoming_diplomatic_action`, `proposed_diplo_action`. Not read.
- [x] Declare war. DO, diplomacy. (a, steer) `set_ai_directive declare_war`. (b) `declare_war_on` behind `has_wargoal_against`.
- [x] Justify a war goal. DO, diplomacy. (a, steer) `set_ai_directive prepare_war`. The goal type and states are the AI's choice. (b) `create_wargoal` with the justification time (a timed flag) and the political power cost (`add_political_power = -<cost>`), plus `add_named_threat` for the tension.
- [x] Guarantee independence. DO, diplomacy. (a) `diplomacy_act guarantee` (`give_guarantee`).
- [x] Improve relations. DO, diplomacy. (a, steer) `set_ai_directive befriend`.
- [ ] Ask for or offer military access, docking rights, air base access. DO, diplomacy. (c) `diplo_action_desire` with `military_access`, `offer_military_access`, `docking_rights`, `offer_docking_rights`, `air_base_access`, `offer_air_base_access` (all in vanilla `common/ai_strategy`). `diplomacy_act` refuses them today. When the other side is the human, the request reaches them as the game's normal proposal.
- [ ] Non-aggression pact. DO, diplomacy. (c) `diplo_action_desire` (the id for a NAP is unverified). (b) `diplomatic_relation = { relation = non_aggression_pact }` forces consent, so it is acceptable only with an AI partner and never with the human.
- [ ] Issue or lift a trade embargo. DO, diplomacy. (b) `send_embargo` / `break_embargo` (unilateral, faithful).
- [ ] Call allies to arms; join an ally's war. DO, diplomacy. (c) `diplo_action_desire call_allies|join_allies`.
- [ ] Ask for or give control of an occupied state. DO, diplomacy. (b) `transfer_state`/`set_state_controller_to` skip consent, so only towards AI allies. Otherwise (d).
- [ ] Send an attaché. DO, diplomacy. (d). Only `recall_attache` exists.
- [ ] Boost party popularity (non-LaR) and stage a coup. DO, diplomacy. (c) `influence` / `topple_government` strategies; with LaR, operations (section 19).
- [ ] Market access. DO, diplomacy. (b) `give_market_access`; (c) `diplo_action_desire market_access_rights`.
- [x] Talk to the human player (promises, threats, deals). DO, chat. `responder.Responder` (`chat_turn`, `speak_turn`).

## 23. Factions (post-1.17 system, current in 1.20)
Wiki: https://hoi4.paradoxwikis.com/Faction

- [x] Faction template, leader, members, manifesto, goals and their status, rules, upgrade slots, research and manpower sharing. SEE, faction screen. `world_full.read_factions` → `view=faction`; `world_public.facts`.
- [ ] Faction influence (own share and rank), initiative points, contribution. SEE, faction screen. Save `faction_system.countries[<country index>].data.influence_status/contribution_gain/member_upgrades`. The mod's `fac` line was removed after a crash (`llm_bridge_observe.txt`).
- [ ] Faction power projection and global ranking. SEE, faction screen. Dynamic variable `faction_power_projection` and the triggers `faction_influence_score`/`_rank`. Not read.
- [ ] Faction theaters, theater commanders, joint research facilities, doctrine sharing. SEE, faction screen. Save `faction.upgrades`. Only `upgrade_slots` and `tech_sharing_group` are read.
- [x] Join or form an alliance with a country. DO, diplomacy. (a, steer) `set_ai_directive ally` (`alliance`).
- [x] Leave a faction. DO, faction screen. (a) `diplomacy_act leave_faction`.
- [ ] Create a faction (when the country rule allows it). DO, diplomacy. (b) `create_faction`, guarded by the rule (`has_country_flag`/`has_idea` from the focus) and the world-tension check (`threat`).
- [x] Become faction leader (200 PP). DO, faction screen. (a, steer) `steer_spending pp become_faction_leader`. (b) `set_faction_leader` with `add_political_power = -200`, guarded by the faction's leadership-change rule.
- [ ] Kick a member; dismantle the faction. DO, faction screen. (b) `remove_from_faction` / `dismantle_faction`.
- [ ] Choose short-, medium- and long-term faction goals. DO, faction screen. (b) `add_faction_goal` / `remove_faction_goal`, guarded by `is_faction_leader` or the goal-setting rule.
- [ ] Enact or remove faction rules (1 initiative). DO, faction screen. (b) `set_faction_rule` with `add_faction_initiative = -1`.
- [ ] Manpower contribution level (0/5/10/15%). DO, faction screen. (b) `set_faction_member_upgrade_min` (unverified whether it is the member's own setting); otherwise (d).
- [ ] Faction theaters and theater commanders. DO, faction screen. (c) `common/ai_faction_theaters`; otherwise (d).
- [ ] Joint research facility; supportive scientist. DO, faction screen. (d) `share_facility`, `lend_scientist`, `recall_scientist` through the command DLL (#1328); not run in a game yet.
- [x] Become spymaster. DO, faction intelligence. (a, steer) `steer_intelligence spymaster` (`become_spymaster`).

## 24. War goals and world tension
Wiki: https://hoi4.paradoxwikis.com/War_goal , https://hoi4.paradoxwikis.com/World_tension

- [x] Own war goals (type, target, states, expiry). SEE, diplomacy. `view_diplomacy.war_goals`.
- [ ] Justification in progress (target, days left). SEE, diplomacy. The mod logs `on_justifying_wargoal_pulse` (`llm_bridge_on_actions.txt`), and baked chat does not read it. Trigger `is_justifying_wargoal_against`.
- [ ] Others justifying a war goal against the country (the human's warning pop-up). SEE, notification. Save `countries.<OTHER>.diplomacy.wargoals` with `wargoaldata_recipient` = me; trigger `has_wargoal_against` in a weekly loop over `every_other_country`.
- [ ] World tension percent and the ideology thresholds it unlocks (guarantee, join faction, lend-lease, volunteers). SEE, globe/action tooltips. See section 1. The thresholds are on `Ideology`/`World_tension`; trigger `threat`.

## 25. Peace conference
Wiki: https://hoi4.paradoxwikis.com/Peace_conference

- [ ] The conference: war score, turn, demands made, contested demands, state values, war participation. SEE, conference screen. Save top-level `peace_conference` (empty outside one). The mod's `peace` line was removed (it errors outside a conference). Re-add it guarded by `is_in_peace_conference` (live test G). What a conference would split, the war score tallies and the conference lines are built (view `peace`, evt kinds 39/34/35, `pcn`).
- [ ] Conditional Surrender (offer, accept, refuse). SEE/DO, diplomacy screen. SEE built (#394): the State of the war says who could offer one now in the game's words; the view `peace` adds each war's raw war score and length; the war leader rules are listed as not checked. DO held: directives behind `HOI4_SURRENDER_DIRECTIVES`, off and unproven (live tests A, B, C).
- [ ] Make demands (take state, liberate, puppet, change government, take navy, DMZ, resource rights, reparations, dismantle industry), contest, forfeit, submit. DO, conference screen. **Built, live proof pending**: (c) the `peace_aims` order, flag-gated per-country desires in our own file of `common/peace_conference/ai_peace` (`peace.py`, `docs/features/peace.md`); aims add up and `clear` drops them (#394). The AI negotiates for the LLM's country; navy, DMZ, resource rights, reparations and dismantling are not steerable. Not yet seen in a live conference: a conference opens only when a whole war ends, and a capitulation is not one (rehearsal 5 had none for GER). Live tests F and H in `docs/peace-surrender-live-tests.md`. (d) directly.
- [ ] Faction peace-conference rules (cost modifiers). DO, faction screen. (b) `set_faction_rule` (section 23).

## 26. Occupation, resistance, compliance, collaboration, garrisons
Wiki: https://hoi4.paradoxwikis.com/Occupation , https://hoi4.paradoxwikis.com/Collaboration_government

- [x] Resistance and compliance of occupied states; own states held by others; occupation law. SEE, occupation map/screen. `world_full.view_occupation`.
- [ ] Garrison need and fill; resistance attacks. SEE, occupation screen. The mod logs `LLMB|v5|garrison|need/foreign/occupied` weekly (unread in baked). Save `occupation_status.resistance_attack_log`.
- [ ] Collaboration per enemy. SEE, intel/occupation. Save `countries.<TAG>.collaboration`; trigger `has_collaboration`.
- [x] Set occupation laws (default, per country, per state). DO, occupation screen. (a) `set_occupation_law`.
- [x] Garrison weight. DO, occupation screen. (a, steer) `steer_production garrison`.
- [ ] Choose garrison templates per state or country. DO, occupation screen. (d).
- [x] Root out resistance. DO, operatives. (a, steer) `steer_intelligence mission root_out_resistance`.
- [ ] Install a collaboration government. DO, decisions/occupation. (a) `take_decision` with the collaboration decision id, if the sheet lists it. Check with `has_collaboration`.

## 27. Subjects, autonomy, governments in exile
Wiki: https://hoi4.paradoxwikis.com/Puppet , https://hoi4.paradoxwikis.com/Governments_in_exile

- [x] Own subjects and their autonomy level. SEE, diplomacy. `read_relations` (`puppet.autonomy`); `world_public.facts`.
- [ ] Autonomy progress score of each subject (or of the country as a subject). SEE, diplomacy. Dynamic variable/trigger for autonomy (`has_autonomy_state`, `compare_autonomy_progress_ratio`). Not read.
- [ ] Governments in exile: legitimacy, exiled armies, host. SEE, politics screen. Save `diplomacy.exile_army_leaders`; trigger `has_legitimacy`, `is_exiled_in`. Not read.
- [ ] Reduce a subject's autonomy; integrate or annex a subject. DO, diplomacy. (b) `add_autonomy_ratio` (negative) / `annex_country`, charging the PP cost and guarded by the autonomy trigger.
- [ ] Release a subject. DO, diplomacy. None: the 1.20 diplomacy screen has no button that frees a subject (only reduce autonomy; the subject raises its own), so the plan refuses `release_subject` (#459).
- [ ] Request forces from a subject; garrison support. DO, diplomacy. (d) for forces; (c) `asking_foreign_garrison`.

## 28. Volunteers, lend-lease, expeditionary forces
Wiki: https://hoi4.paradoxwikis.com/Volunteers , https://hoi4.paradoxwikis.com/Lend-Lease , https://hoi4.paradoxwikis.com/Expeditionary_force

- [x] Volunteers sent and received, worldwide. SEE, diplomacy/map. `world_public.facts` (`volunteers_sent`, `volunteers_transfer`).
- [x] Own divisions abroad (volunteers or access). SEE, map. `world._abroad_lines`.
- [ ] Lend-lease flows (who sends what to whom). SEE, diplomacy/army planner. Own: relation `lend_lease` in `read_relations` (countries read in full only). Worldwide not read.
- [ ] Expeditionary forces sent and received. SEE, army panel. Divisions whose controller differs from their owner, in `countries.<TAG>.units.division`. Not read.
- [x] Send volunteers. DO, diplomacy. (a, steer) `set_ai_directive volunteers` (`send_volunteers_desire`).
- [ ] Recall volunteers. DO, diplomacy. (b) `recall_volunteers_from`.
- [ ] Air volunteers. DO, diplomacy. (c) uncertain whether `send_volunteers_desire` covers air. Otherwise (d).
- [x] Send lend-lease. DO, diplomacy. (a, steer) `set_ai_directive lend_lease` (`send_lend_lease_desire`).
- [ ] Send a set amount of a chosen equipment. DO, diplomacy (lend-lease window). (b) `send_equipment` (verify that it takes from the stockpile and uses convoys like lend-lease).
- [ ] Request lend-lease. DO, diplomacy. (d).
- [ ] Send, return or request expeditionary forces. DO, diplomacy. (d). `transfer_units_fraction` hands units over outright and is not the same thing.

## 29. Civil wars, ideologies, coups
Wiki: https://hoi4.paradoxwikis.com/Civil_war , https://hoi4.paradoxwikis.com/Ideology

- [x] Civil wars under way and their sides. SEE, map/news. `world_public.facts` ("civil war in ..."), `world._civil_war_line`.
- [ ] A country's slide towards civil war (ideology support against the ruling party, stability). SEE, diplomacy. Depends on the intel ledger (section 3) for foreign party support.
- [x] Change the country's own ideology through focuses and decisions. DO, focus/decisions. (a) `set_focus_path`, `take_decision`.
- [ ] Back one side of a foreign civil war. DO, diplomacy. (a, steer) `set_ai_directive volunteers|lend_lease` on the side's tag, once it exists (the inbox already waits for dynamic tags).
- [ ] Push a foreign ideology (boost ideology), coup. DO, operatives/diplomacy. (c), section 19/22.

## 30. Characters and traits
Wiki: https://hoi4.paradoxwikis.com/Commander , https://hoi4.paradoxwikis.com/Ideas

- [x] Commanders: rank, skill, attack, defence, planning, logistics, traits. SEE, officer corps. `view=commanders`.
- [x] Advisors hired, with traits. SEE, politics. `view_politics.advisors`.
- [ ] Commanders available to hire (the pool), with cost. SEE, officer corps. Not in the sheet. Add them from `common/characters` for the tag (`ctx.advisors` covers advisors only).
- [ ] Trait progress and experience of commanders. SEE, commander panel. `character_manager` unit leader `traits`/`experience`. Partly read.
- [ ] Assign a general to an army or an admiral to a fleet. DO, army/navy panel. (d).
- [ ] Assign trait choices (when a commander earns one). DO, commander panel. (b) `add_unit_leader_trait` (free; acceptable when the trait is the one earned).

---

## Counts

Re-graded 2026-12-24 (#408), per section. **Covered**: the model sees or does it as a human
would in a play-ai game. **Partial**: some of it (one part of a screen, a figure without its
breakdown, or an order that steers the AI without the human's exact control). **Missing**:
nothing reaches it. The last two columns count the checkboxes above as they stand (`[x]` /
`[ ]`, the 12-16 marks): the 12-16 table was 110 / 163 of 273, and section 25 gained its fourth
line (Conditional Surrender) with #395 on 12-19, hence 110 / 164 of 274.

| Area | Covered | Partial | Missing | `[x]` lines | `[ ]` lines |
|---|---|---|---|---|---|
| 1 Top bar and alerts | 13 | 5 | 2 | 11 | 9 |
| 2 Map and map modes | 11 | 5 | 2 | 8 | 10 |
| 3 Units, outliner, battles | 8 | 0 | 1 | 4 | 5 |
| 4 Politics and government | 14 | 1 | 1 | 11 | 5 |
| 5 National focus | 6 | 0 | 2 | 4 | 4 |
| 6 Decisions and missions | 4 | 1 | 0 | 3 | 2 |
| 7 Events and news | 2 | 1 | 0 | 0 | 3 |
| 8 Research, doctrines, officer corps | 5 | 2 | 7 | 5 | 9 |
| 9 Production | 7 | 3 | 1 | 4 | 7 |
| 10 Construction | 5 | 1 | 3 | 3 | 6 |
| 11 Trade and resources | 3 | 0 | 3 | 2 | 4 |
| 12 International market | 2 | 1 | 0 | 1 | 2 |
| 13 Logistics, supply, fuel | 5 | 1 | 2 | 5 | 3 |
| 14 Recruit and deploy | 1 | 0 | 4 | 1 | 4 |
| 15 Designers and MIOs | 6 | 4 | 1 | 3 | 8 |
| 16 Land warfare | 5 | 3 | 6 | 5 | 9 |
| 17 Naval warfare | 4 | 2 | 2 | 3 | 5 |
| 18 Air warfare | 5 | 1 | 2 | 4 | 4 |
| 19 Intelligence | 7 | 4 | 0 | 5 | 6 |
| 20 Raids, railway guns, nuclear | 2 | 2 | 2 | 1 | 5 |
| 21 Special projects | 2 | 1 | 2 | 1 | 4 |
| 22 Diplomacy | 10 | 4 | 3 | 7 | 10 |
| 23 Factions | 6 | 5 | 4 | 5 | 10 |
| 24 War goals and tension | 3 | 1 | 0 | 1 | 3 |
| 25 Peace conference | 1 | 2 | 1 | 0 | 4 |
| 26 Occupation | 5 | 2 | 1 | 4 | 4 |
| 27 Subjects and exile | 2 | 2 | 2 | 1 | 5 |
| 28 Volunteers, lend-lease, expeditions | 6 | 1 | 4 | 4 | 7 |
| 29 Civil wars and ideology | 2 | 3 | 0 | 2 | 3 |
| 30 Characters | 2 | 1 | 3 | 2 | 4 |
| **Total** | **154** | **59** | **61** | **110** | **164** |

**Covered counted strictly for a live game.** play-ai turns the live channel on by default
(#360/#364), and an order kind with no live route is then not offered while the game runs
(`tools.order_specs(live=True)`, `live_routes.filter_levers`). These kinds have no live route:
`take_decision`, `set_focus_path`, `hire_advisor` / `fire_advisor`, `set_occupation_law`,
`design_division_template`, `steer_air` (since removed as `air_mission`'s duplicate, #412) and
`add_production_line`. Nine `[x]` DO lines rest on
them alone and are plan-at-launch only (two more also name a live order: air superiority through
`set_region_order`, trucks and trains through `steer_army`). Counted strictly, covered is about
145. Waves 1-3 of the parity audit give these kinds live routes.

## Build list, in priority order

These are the gaps that matter most for an LLM playing a whole campaign against a human. Cheap
fixes that unlock many items come first. Then come the decisions that turn a war (events, peace,
diplomacy), then wartime control.

1. **Read the intel ledger in baked mode.** Done 12-17 (`fog.py`): `OwnView` used to pass `{}` as
   intel, so every foreign figure was "unknown"; the picture now reads the published ledger
   (`intel_from`).
2. **Give the plan-time call the save views.** Done for a start-day save (#406): a new game's plan
   gets the world and the look views of a text save of the bookmark's start day when one exists
   (never the newest save, #384); without one it is still written from the bookmark alone.
3. **Read the mod lines the game already writes.** World tension (`tension`), resource balance
   (`res`), equipment need against stock (`equip`), garrison need (`garrison`), intel (`intel`),
   and the on_action `evt` lines (state control changes, capitulations, invasions, nukes, captured
   operatives, party changes, justification pulses) go to game.log every week. Baked chat reads
   only the `state` line, and `GameNews` reads only wars. Covers top bar, logistics, trade,
   occupation and alerts.
4. **Events: see them and steer the choice.** The AI answers every event for the LLM's country
   silently (Munich, pacts, the political crises of each focus tree). Diff `fired_event_names` and
   `delayed_event` across saves for visibility, and generate flag-gated `ai_chance` overrides
   (the `focus_steer.py` pattern) so a rule can choose an option.
5. **Diplomacy that needs consent, via the AI's desire.** Add a steer for `diplo_action_desire`
   (military access, docking and air base rights, call allies, join allies, market access, NAP), plus
   (b) `send_embargo`/`break_embargo` and `recall_volunteers_from`. Military access and calls to
   arms decide whether a war can be fought at all.
6. **Threat awareness: war goals against the country.** Read `diplomacy.wargoals` of every country
   with `wargoaldata_recipient` = me, the justification pulses, and pending proposals
   (`incoming_diplomatic_action`). A human sees "X is justifying a war goal against you" at once.
7. **Wire the existing front tools into `OwnView`.** Odds (`frontodds`), pockets (`pockets.py`),
   front history (`frontreport`) and crossings already exist for the live observer and answer "not
   available" in baked mode. All the code is written.
8. **Peace conference.** No view and no control. Re-add the `peace` line behind
   `is_in_peace_conference` and steer demands with flag-gated `common/peace_conference/ai_peace`
   weights. A won war's whole payoff is decided there.
9. **Air missions by type and naval task forces.** Only region weights exist. CAS against strategic
   bombing, naval strike, convoy escort, mine warfare and task-force make-up need `common/ai_navy`
   overrides and region and mission weights, or stay with the AI. At least make it visible which
   missions the AI chose (already in the save: `air_wings[].mission`, `task_force.mission`).
10. **Equipment designs in the baked plan.** `designers.plan_design` (`create_equipment_variant`
    with an XP charge) exists but is left out of `baked.ACTIONS`. Bake it with the parent design
    from the start save, and add the variants view to `OwnView`. Tank, plane and ship designs are a
    large part of a human's edge from 1938 on.
11. **Doctrine choice.** (b) `set_grand_doctrine`/`set_sub_doctrine` with an XP charge, so the plan
    picks *which* doctrine rather than only "spend XP on doctrines".
12. **Construction queue, per-state buildings and production-line details.** Read
    `production.general_lines.building[]`, `states.<id>.buildings/extra_shared_slots/resources` and
    `military_lines[].factory_efficiencies/resources/industrial_manufacturer`, so the plan can see
    why output is low and where slots are free.
13. **1.17+ faction actions and influence.** Read `faction_system` (influence, initiative,
    contribution). Add (b) `add_faction_goal`, `set_faction_rule` (with `add_faction_initiative = -1`)
    and `set_faction_leader` (with the PP charge).
14. **The rest of espionage.** `operative_operation` steering for coups, collaboration,
    blueprints, ciphers and resistance, and `operative_mission` for boost ideology and propaganda.
    Intelligence wins wars against a human who reads the ledger.
15. **Special projects, raids and nuclear weapons.** Flag-gated `ai_will_do` overrides for project
    starts, prototype rewards and raids. A guarded (b) `launch_nuke` for the endgame.
16. **The whole-world map.** Owner and controller of any state, ruling ideology of every country,
    state resources, terrain and weather in `view=state`/`public`. Everything is in the save; only
    the views are missing.
17. **MIOs.** Read size, funds and traits; steer trait picks (`complete_mio_trait` or `ai_will_do`).
18. **Division template edits and stats.** Edit existing templates (`add_units_to_division_template`
    with an XP charge) and show width and attack values.
