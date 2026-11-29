# hoi4-agent-harness: issues from the mechanics audit (HOI4 1.20.1)

> Where things are: this guide and `mechanics-issues.md` were written in a working folder next to the first audit (now `docs/perception-audit.md`) and to text copies of 100 wiki pages. The wiki copies are not committed; they came from Internet Archive snapshots of hoi4.paradoxwikis.com (2025-2026 captures), listed by page in the guide where cited.

Date: 2026-11-29. Source: `mechanics-guide.md` beside this file (section numbers below refer to it). Repo citations are `origin/main` = `1cc6941`; `defines:N` is `common/defines/00_defines.lua` line N in the 1.20.1 install. Each item is written to be filed as one GitHub issue. Effort: S under a day, M 2-4 days, L a week or more.

Items already in the first audit's roadmap (`perception-audit.md` section 6) and still open are marked **(carried)** and kept short. Everything else is new.

Claim labels: **[V-file]** read in the cited file; **[V-wiki]** on the archived wiki page; **[INF]** inference; **needs live** = cannot be settled without a running game.

## Priority order

| # | Title | Kind | Effort |
|---|---|---|---|
| 1 | Energy and coal (1.17+) are missing from telemetry, brief, tools, guidance and fakes | sensing, guidance | M |
| 2 | Fair play: the `div` line counts enemy divisions in every enemy-held state | fair play | S |
| 3 | Fair play: the `war` line gives each enemy's exact division total at any intel | fair play | S |
| 4 | Fair play: the middle intel band and the 40% default are more precise than the game | fair play | S-M |
| 5 | Guidance: ten wrong or missing statements in `strategy.md` and `doctrine.md` | guidance | S |
| 6 | War support under 50% lowers the surrender limit by 30%; the brief does not say so | sensing, guidance | S |
| 7 | AI-intent lines never print: the type table is empty | sensing | S (one live session) |
| 8 | A model-owned country has no air force, navy, diplomacy, trade, doctrine or peace conference | acting | L |
| 9 | Air superiority per region is not sensed | sensing | M |
| 10 | Naval dominance, ships sunk and convoys sunk are not sensed | sensing | M |
| 11 | Fuel is save-only and shown without a rate | sensing | S |
| 12 | Own templates and the three XP pools are never shown | sensing | S-M |
| 13 | `fakesave.py` building costs are wrong for six of eight buildings | simulation | S |
| 14 | The mock economy diverges from the game where the eval scores it | simulation | M |
| 15 | Fake campaign: offensives are free and conquest takes every state | simulation | S-M |
| 16 | `tactics/`: breakthrough rule is not the game's; no entrenchment or planning | simulation | M |
| 17 | Stale docs and dead renderers for mod lines removed on 11-22 | docs | S |
| 18 | War pre-flight lacks truces, tension gates and justification time | sensing | S-M |
| 19 | Unhooked on_actions: government change, landings, peace conference, nuke, operative | sensing | S-M |
| 20 | Push the victory points that decide each war | sensing | S |
| 21 | Garrison need beside free manpower; where manpower is | sensing | S |
| 22 | Supply: compute the bottleneck; railways cannot be built | sensing, acting | M |
| 23 | Naval invasion: no pre-flight, no readiness, no alarm | sensing | S-M |
| 24 | Battles: flag over-width, stacking and forts; read fort levels | sensing | S-M |
| 25 | Days left on research and focus | sensing | S |
| 26 | Tell the model which mechanics exist and are out of reach (raids, nukes, market, projects) | guidance | S |
| 27 | An expiring mission should wake the model | sensing | S |
| 28 | Extend the sensing-audit tool to the facts in this list | tooling | S-M |
| 29 | `steer_spending ... unlock_doctrine` after the 1.17 doctrine rebuild | acting | S (needs live) |
| 30 | Smaller items | mixed | S each |

---

## 1. Energy and coal (1.17+) are missing from telemetry, brief, tools, guidance and fakes

**Mechanic.** Energy (guide section 23).

**What is wrong.** Since 1.17 factories are powered or unpowered. Coal is the seventh resource and the energy source. The harness has no trace of either.

**Evidence [V-file].**
- Install: `ENERGY_RESOURCE = "coal"` (`defines:24`); 10 base energy plus 9 per coal (`defines:627-628`); consumption 0.25 a factory scaling 0.0225 with factory count to 6.6 (`defines:629-631`); powered output 5 / 4.5 / 2.5 against 4 / 3.5 / 2.0 unpowered (`defines:633-639`). `common/resources/00_resources.txt` lists coal. Economy laws change `factory_energy_consumption` (civilian -30%, low mobilisation -15%, war economy +25%: `common/ideas/_economic.txt`). `energy_infrastructure` and `industrial_infrastructure` buildings at 12,000 (`common/buildings/00_buildings.txt:713-730`). Script access: `energy_ratio` (`documentation/triggers_documentation.md:2707`, `dynamic_variables_documentation.md:304`); resource variables accept `coal` (`triggers_documentation.md:7515`).
- Harness: the weekly `res` lines cover six resources (`mod/llm_bridge/common/scripted_effects/llm_bridge_observe.txt:41-76`); `steering.py:292` `RESOURCES` has no coal; `actions/catalog.py:44-54` has no energy building; `guidance/strategy.md:187` names six importable resources; `git grep -i -w coal` and `git grep -i energy` on `origin/main` find only a technology id.
- Wiki: Production (edited 18 September 2026) gives the powered and unpowered outputs and says coal keeps factories powered; Patch_1.17 says the top bar's factory display shows coal and energy. Neither explains how consumption scales; the defines do.

**Proposed fix.**
1. Mod: add a seventh `res` line for coal and one `energy` line (`energy_ratio` x100) to `llm_bridge_emit_observe`. Console-check both tokens first (the 11-22 crash came from an unchecked block in this file).
2. Reader: `adapters/logtail.py` (new kind, `ModObserved.energy`), `observation/mechanics.py` (print "energy 82%: factories unpowered, output about -20%" when under 100%; nothing when full).
3. Tools: add `energy_infrastructure`, `industrial_infrastructure` to `steering.BUILDINGS` and `catalog.BUILDINGS`; add coal to `steering.RESOURCES`.
4. Guidance: a short "Energy" block in `strategy.md` Part 2 with the numbers above, and coal in the resource list at `:187`.
5. Fakes: `adapters/mock.py:380` uses 4.5 unconditionally; leave it, but say in the docstring that it is the powered rate.

**Effort.** M (S for mod and reader, S for guidance, the live check is the rest).

**Verify live.** Start as a coal-poor country (Italy or Japan 1936). Console: `eval_effect ITA = { log = "[?energy_ratio]" }` prints a number under 1; the top bar shows the same shortfall; the next weekly batch carries `energy` and `r=coal`; the brief prints the line. Then import coal and watch it clear.

## 2. Fair play: the `div` line counts enemy divisions in every enemy-held state

**Mechanic.** Fog of war (section 52).

**What is wrong.** `llm_bridge_emit_front` iterates every state whose controller is at war with the player, not only states at the front, and prints the exact number of enemy divisions there and how many are under half strength. The brief prints the five largest and a world total. A player sees enemy divisions only next to its own units or land, or under radar and air recon, and never their strength outside a battle.

**Evidence [V-file].** `mod/.../llm_bridge_divisions.txt:38-47` (the `OR`: `CONTROLLER = { has_war_with = ROOT }` alone qualifies a state), `:60-66` (`foe`, `foe_weak`); `observation/forces.py:45-68` (ranked by size, "... N more state(s): own x, foe y"). The file's own comment (`:20-22`) says "those the enemy controls, and the player's own states that touch an enemy-controlled one". At war with the UK that is India, Egypt and Britain.

**Proposed fix.** Limit the enemy branch to states that touch a state the player controls (`any_neighbor_state = { is_controlled_by = ROOT }`) or that hold one of the player's divisions; drop `foe_weak` unless the state also holds a division of the player's (contact). Keep the old behaviour behind a debug flag for the operator's own review tools. Files: `llm_bridge_divisions.txt`, `fakearmy.py` (it prints the same picture by the same rule), `observation/forces.py` (the "massing" wording at `:5`), `docs/unit-orders.md`.

**Effort.** S.

**Verify live.** At war with a country that has divisions overseas: the `div` lines list only border states; `divend n=` drops accordingly.

## 3. Fair play: the `war` line gives each enemy's exact division total at any intel

**Mechanic.** Intel (section 52).

**What is wrong.** Each day, for each enemy, the mod logs `num_divisions` evaluated in the enemy's scope and the brief prints "enemy N divisions". `world-conquest.md` tells the model to steer by it. In the game the total is hidden at 0% army intel, within plus or minus 80% from 5%, and exact only from 70% [V-wiki Intel "Army intel effects"]. A live sample had `army=12.5` on a neighbour.

**Evidence [V-file].** `llm_bridge_telemetry.txt:152-166` (`set_variable = { llmb_war_divs = num_divisions }` inside `every_enemy_country`); `observation/render.py:66`, `:98-103`; `guidance/world-conquest.md` ("watch the `divisions` figure for each war in the brief").

**Proposed fix.** Keep the line (the operator's reports use it) and gate what the brief prints with the same army-intel reading the save panels use: exact at 70%+, a range below, "unknown" under 5%. `observation/render.py` (`_war_line`, `war_lines`), using `state.intel`; move the thresholds into one place shared with `world.py` (issue 4).

**Effort.** S.

**Verify.** Offline: a brief built from a state with `intel = {ENG: {army: 0.12}}` prints a range, not the number.

## 4. Fair play: the middle intel band and the 40% default are more precise than the game

**Mechanic.** Intel (section 52).

**What is wrong.** (a) Between 33% and 66% the harness prints the true number rounded to 5 or 10 ("~140"); the game shows a range that is still about plus or minus 50% wide at those levels and exact from 70% (templates 80%). (b) "Exact" starts at 66%, the game's at 70% (navy ships 80%). (c) A country with no intel line is assumed 40% in all four kinds, which lands in the estimate band; real peacetime army intel on a neighbour is 5-12.5%. The fakes never emit an intel line, so offline every foreign country is at the assumed 40%.

**Evidence.** `world.py:37` (`EXACT, ESTIMATE = 0.66, 0.33`), `:40` (`DEFAULT_INTEL = 0.4`), `:596-600` (`_about`), `:660-661`, `:686-712`; `world_full.py:748-757`, `:832-873`. Game: `defines:4075-4079` (`ARMY_MIN_INTEL_TO_SHOW_BASIC_TEMPLATE_INFO` 0.3, `ARMY_TEMPLATE_UNIT_COUNT_INTEL_MIN` 0.5 and `_MAX` 0.7, range 1.0 at the lowest, exact template info 0.8) [V-file]; the full tables are on the wiki Intel page [V-wiki].

**Proposed fix.** One module of thresholds per kind, taken from `NIntel` in the defines (read at start through `identifiers.py`, with the 1.20 values as fallback). Replace `_about` with a deterministic range whose width follows the game's "range at lowest intel, narrowing to exact" rule (a hash of tag and save date picks where the true value sits inside the range, so two looks at one save agree, as the doc promises). Default for a country with no line: unknown, not 40%. Files: `world.py`, `world_full.py`, `docs/observation.md` (the band table).

**Effort.** S-M.

**Verify.** Unit test with the wiki's rows as cases: army intel 0.12 gives a range at least plus or minus 60% wide; 0.72 gives the exact count; 0.75 does not give exact templates.

## 5. Guidance: ten wrong or missing statements

**Mechanic.** Several. File: `src/hoi4_harness/guidance/strategy.md` unless named; regenerate `.claude/skills/hoi4-strategy` after.

| Line | Says | Install or wiki says | Label |
|---|---|---|---|
| `:344` | "Width over the limit costs 1% per point" | 1% per **percent** over (`COMBAT_OVER_WIDTH_PENALTY` -1 "per %", `defines:1111`); 2% a point on a 50-width mountain | V-file, V-wiki Land_battle |
| `:409` | stacking: "more than 5 divisions on a side" | 5, plus 3 per extra attack direction (`COMBAT_STACKING_EXTRA`, `defines:1109`) | V-file |
| `:128` | superiority "gives its ground troops an attack and defence bonus ... brings the enemy's reinforcement and entrenchment down" | a penalty on the enemy's defense and breakthrough, to -35%, and speed -30% (`defines:951`, `:958`); the attack bonus is close air support, to +25% (`defines:1016`) | V-file, V-wiki Air_warfare |
| `:375` | "A war with a claim or core raises world tension by 10, one without by 14" | 10 with a casus belli (a war goal), 14 without (`defines:144-145`); claims and cores change annexation tension (`defines:146-148`) | V-file |
| `:292` | surrender progress is "the share of the country's victory points, cores and states that the enemy holds" | victory points lost, against the surrender limit | V-wiki Warfare; `defines:396-398` |
| `:210` vs `:434` | "a state no-one else bids for is cheap" against "an uncontested bid rises 0.15 per turn" | the uncontested factor grows each turn (`defines:59-61`); drop the first sentence | V-file |
| `:347-353` | Low Mobilisation has no requirement; Total Mobilisation "at war and over 80%" | Low needs war support over 15%; Total also needs an enemy with over half your industry (`common/ideas/_economic.txt:144`, `:709`) | V-file |
| `:78-79` | stability and war support, no numbers | stability over 50%: to +20% output, -20% consumer goods, +10% PP; under: to -50% output, -20% PP. War support under 50%: -50% mobilisation speed, -95% command power, -30% surrender limit (`common/modifiers/00_static_modifiers.txt:327-353`) | V-file |
| `:105` | "convoys cannot pass through a region the enemy controls" | no define or wiki text found for a hard block; soften to "are hunted" until checked | INF, needs live |
| `doctrine.md` | "A campaign ends the moment you lose the capital" | the capital is one victory point and the supply source; a country capitulates at its surrender limit | V-file |

Also add: the 4-division base cap per naval invasion (`defines:1678`), the 30-division floor for volunteers (`defines:141`), -1 PP a day while a focus runs [V-wiki National_focus], and the energy block (issue 1).

**Effort.** S. **Verify.** A test that greps the pack for each corrected sentence, next to the existing guidance tests.

## 6. War support under 50% lowers the surrender limit by 30%; the brief does not say so

**Mechanic.** War support, capitulation (sections 35, 51).

**What is wrong.** `war_support_bad_modifier` carries `surrender_limit = -0.3` (`common/modifiers/00_static_modifiers.txt:348-353`) [V-file; V-wiki Warfare]. A country at low war support capitulates with far less land lost. The brief shows war support as a bare percentage and own surrender progress with no limit and no cause. Live run b ended in a German capitulation the briefs had not foreseen (first audit, headline 5.3) [INF: whether low war support was the cause there was not checked].

**Evidence.** `observation/render.py:119-128` (war support printed alone), `observation/delta.py:50-57`.

**Proposed fix.** When at war and war support is under 50%, append to the header line: "war support 38%: under 50%, your surrender limit is lowered (to as low as 50% of victory points) and command power almost stops". Stability under 50% likewise ("factory output cut, to -50%"). Files: `observation/render.py`, `observation/delta.py`, a wake when either crosses 50% downward in `agent/policy.py`.

**Effort.** S. **Verify.** Offline brief test at 0.49 and 0.51; live: compare the wording with the war support tooltip once.

## 7. AI-intent lines never print: the type table is empty

**Mechanic.** The player's own AI (section 55).

**Evidence [V-file].** `src/hoi4_harness/data/ai_strategy_types.json` is `{}`; `world.py:1339-1343` prints nothing when `load_types` is empty; `ai_intent.py:118-136` has the calibration lines and reader ready.

**Proposed fix.** Run the calibration once on 1.20.1 (`ai_intent.calibration_lines()` through the console on TIB toward BHU, save, `calibrate`, `save_types`), commit the table, and add a start-up log line when the installed version has no table. Add the read-back the first audit asked for: the model's own `avoid_war` shows as a negative entry (**carried**, roadmap item 9).

**Effort.** S plus one live session. **Verify live.** The brief of the next wake carries "The game's AI is weighing ...".

## 8. A model-owned country has no air force, navy, diplomacy, trade, doctrine or peace conference

**Mechanic.** Acting in `independent` and `sovereign` (sections 16, 17, 25, 29, 44, 50).

**What is wrong.** With `human_ai` off nothing runs what the model cannot reach. `MOCK_ONLY` (`actions/catalog.py:69-70`) holds `set_air_mission`, `set_naval_mission`, `set_trade`, `diplomacy`, `deploy_divisions`. `diplomacy_act` refuses justify and declare (`catalog.py:971-980`). No tool picks a doctrine, a general, a project or a peace bid. `sovereign.md` admits the air and navy part; it still says the model runs "diplomacy".

**Proposed fix (in order of value).** (a) Per-domain delegation that exists in the game: leave navy and air to the AI by keeping those domains on `game_ai` while the model owns the economy (the control map, `control.py`, already has domains; check whether `human_ai` can be partial through the mod's `ai_strategy` weights or whether the answer is "sovereign = economy only, the AI keeps war and diplomacy"). (b) Console effects for what is faithful: `create_wargoal` with the justification's PP and time charged by the harness; resource trade has no effect, so say so in the prompt. (c) Fix `sovereign.md` to list what nobody runs. Files: `control.py`, `agent/hybrid.py`, `adapters/console.py`, `guidance/sovereign.md`, `economy.py`.

**Effort.** L. **Verify live.** A sovereign run's 1939 save shows wings on missions and task forces at sea.

## 9. Air superiority per region is not sensed **(carried, extended)**

**Mechanic.** Air (section 16). No trigger exposes it. **Fix.** Estimate from the save: own and allied wings by region and mission are read (`world_full.py:544-563`); enemy wings in the same `strategic_air` block can be counted **only** where the player would see the region's colour (regions its own wings fly in or it borders), reported as the game's three colours (under 40%, 40-60%, over 60%), never as plane counts. Also flag an air base loaded past 200 x level (`defines:746`; `world_full.py:721`). Files: `world_full.py`, `world.py` brief lines. **Effort.** M. **Verify live.** Compare three regions with the air map mode.

## 10. Naval dominance, ships sunk and convoys sunk are not sensed **(carried, extended)**

**Mechanic.** Navy, convoys (sections 17, 18). **Fix.** Read the country's own `strategic_navy` block (per-region danger, mines, convoys) and the top-level `history.sunk_ship` and `sunk_convoys_history` (first audit 4.3), filtered to the player as owner or killer. Push one line when anything was sunk since the last save and one per region the model ordered (`set_region_order`). Dominance itself: `documentation/dynamic_variables_documentation.md` should be searched for a per-region variable before any estimate is built [not done here]. Files: `world_full.py`, `world.py`, `regions.py`. **Effort.** M.

## 11. Fuel is save-only and shown without a rate

**Mechanic.** Fuel (section 11). **Evidence.** `adapters/logtail.py:130-132`; `world_full.py:567-576` parses `fuel_gain` and `fuel_cost` and `:963-967` prints only stock and capacity; trends cover manpower and surrender (`logtail.py:125`). **Fix.** Add `fuel_k`, `max_fuel_k` to the state line (**carried**, console-check first); print "fuel 561k of 762k, -3.1k a day, 180 days" from gain and cost; add fuel to `TREND_FIELDS`; wake under 25% (`FUEL_PENALTY_START_RATIO`, `defines:1238`). **Effort.** S. **Verify live.** The number matches the top bar tooltip.

## 12. Own templates and the three XP pools are never shown

**Mechanic.** Division design, experience (sections 12, 15). **Evidence.** Templates are read by name and armour share only (`world.py:249-308`); `experience_status` unread; no XP field in `GameState` beyond fakegame's (`fakegame.py:419`). **Fix.** `view=templates` and one brief line at war start: per template, battalions, width, how many divisions use it. Army, navy, air XP on the header line from the save (`experience_status`) or the documented `army_experience` variable. Files: `world.py`, `world_full.py`, `observation/render.py`, `actions/catalog.py` (view enum). **Effort.** S-M.

## 13. `fakesave.py` building costs are wrong for six of eight buildings

**Mechanic.** Construction (section 24). **Evidence [V-file].** `fakesave.py:22-25`: dockyard 7,200, infrastructure 3,000, air base 1,000, anti-air 1,000, radar 1,000, synthetic refinery 7,200. Install `common/buildings/00_buildings.txt` `base_cost`: 6,400, 6,000, 1,250, 2,500, 3,375, 14,500. The docstring calls them "the real queue's `cost`". **Fix.** Correct the table and add a test that compares it with the install when `HOI4_GAME_DIR` is set. **Effort.** S.

## 14. The mock economy diverges from the game where the eval scores it

**Mechanic.** PP, production, manpower (sections 22, 32, 33). **Evidence [V-file].** `adapters/mock.py:341` PP +1 a day (game +2, `defines:728`); `:342` manpower +120 + 10 per civilian factory a day, never reduced by losses; `:378-381` efficiency +0.004 a day to 1.0 with a 35% floor (game: start 10%, cap 50%, `defines:636`, `:640`; retention on change `defines:643-645`); `:373` oil inert; `:358-362` one construction at a time. `eval/scenarios.py` scores factories, divisions and a 10,000 stockpile on these rules. **Fix.** Either bring the four numbers to the defines (PP 2, efficiency 10% to 50% with the retention rule, 15 factories per project, manpower from a conscription share) and re-baseline, or state in `docs/evaluation.md` that scenario scores measure loop behaviour, not play quality. The first is preferable: baselines exist to be regenerated (`--write-baseline`). **Effort.** M. **Verify.** `eval --no-llm` baselines change; `economy_ramp` reaches 20 civilian factories on a game-like date.

## 15. Fake campaign: offensives are free and conquest takes every state

**Mechanic.** Front AI, peace (sections 13, 50). **Evidence [V-file].** `fakecampaign.py:137-143` (surrender rate x1.5 on offensive, x0.7 on defensive, no loss term), `:154-159` (all states to the player, a quarter of the enemy's divisions added). **Fix.** Add an attrition term for attacking at a ratio under about 1.5 (own divisions lost), and a peace share under 100% when allies fought. **Effort.** S-M.

## 16. `tactics/`: breakthrough rule is not the game's; no entrenchment or planning

**Mechanic.** Land combat (sections 1, 6). **Evidence [V-file].** `tactics/combat.py:54-58` (`eff = max(defense - breakthrough, 0.25 defense)`; in the game breakthrough is the attacker's own pool against the defender's attacks, and the hit chance is 10% or 40%, `defines:925-926`); `tactics/data/constants.json` has no `dig_in` or `planning` key and is labelled 1.19.5 (the values I re-read are unchanged in 1.20.1: dice, modifiers, widths, terrain attack, river, stacking, supply penalties). **Fix.** Replace the hit rule with the game's two-tier one (attacks against the defense or breakthrough pool, 10% then 40%); add entrenchment (+2% a level, `defines:946`) and planning (+2% a day to 30%, `defines:1030-1033`); relabel the constants 1.20.1. Re-run the benches in `scripts/tactics_*`. **Effort.** M.

## 17. Stale docs and dead renderers for mod lines removed on 11-22

**Evidence [V-file].** `llm_bridge_observe.txt:135-138` says the peace, faction, volunteer and collaboration blocks were removed; `observation/mechanics.py:66-85`, `:107-124` still render them; `docs/observation.md` rows 17, 26, 28 name those lines as the source and rows 7, 27, 33, 48, 67 still say "unverified live" (the first audit verified them in the log); row 49 says the market is "not feasible"; `docs/events.md:18` says the save lists no pending events while `save_events.py` reads `delayed_event`. **Fix.** Delete the dead branches or guard them with a comment naming the missing emitter; correct the rows. **Effort.** S.

## 18. War pre-flight lacks truces, tension gates and justification time

**Mechanic.** Diplomacy (sections 43-45). **Evidence.** `env.py:546-556` reports guarantors and faction only; `git grep -i truce src` finds nothing; justification days are not shown. **Fix.** Add to the pre-flight: a truce with the target (the save's relation block; key to be confirmed on a real save), the tension a democracy needs for the act [V-wiki World_tension], and the justification's expected PP and time (`defines:113-118`). **Effort.** S-M.

## 19. Unhooked on_actions: government change, landings, peace conference, nuke, operative **(carried, narrowed)**

#238 and #241 hooked wars, justification, annexation, puppeting, faction joins and state control. Still unhooked [V-file `mod/.../llm_bridge_on_actions.txt`]: `on_government_change`, `on_ruling_party_change`, `on_naval_invasion`, `on_paradrop`, `on_peaceconference_started` and `_ended`, `on_nuke_drop`, `on_operative_captured`, `on_war` end (`on_peace`). **Fix.** Same pattern as kinds 21-27 (`adapters/logtail.py:70-78`); a landing against the player is critical. **Effort.** S-M. **Verify live.** Spanish civil war end and the first Japanese landing in China each produce a line.

## 20. Push the victory points that decide each war

**Mechanic.** Capitulation (section 51). **Evidence.** `world_full.py:1017-1024` builds held and lost victory points; only `view=occupation` shows them. **Fix.** For each enemy with a front: "to capitulate FRA: Paris 50, Lyon 15, Marseille 15 (held by FRA)", limited to provinces the player can see on the map (victory points are public). For the player: the largest ones at risk. **Effort.** S.

## 21. Garrison need beside free manpower; where manpower is

**Mechanic.** Manpower, occupation (sections 32, 54). **Fix.** One line: "manpower 163k free; garrisons need 198k (short 35k); field army 2.1M; in training 80k" using `garrison_manpower_need` (already logged) and the documented variables the first audit listed (**carried**). **Effort.** S.

## 22. Supply: compute the bottleneck; railways cannot be built

**Mechanic.** Supply (section 9). **Evidence.** Rail level per province is read (`world.py:215`); no path is computed; `catalog.py:44-56` has no `rail_way`. **Fix.** For each hub that feeds hungry divisions, walk the rail graph to the capital and report the lowest level on the way; add a `queue_railway(from, to)` console tool. **Effort.** M.

## 23. Naval invasion: no pre-flight, no readiness, no alarm

**Mechanic.** Section 19. **Fix.** On `set_front_order invade`: check the state is coastal and report the 4-division cap (`defines:1678`) and 60 days (`defines:1676`); alarm on `on_naval_invasion` against the player (issue 19). **Effort.** S-M.

## 24. Battles: flag over-width, stacking and forts; read fort levels

**Mechanic.** Sections 3, 4. **Fix.** From the save's battle (units, terrain, directions) compute width used against available and the stacking count; read `bunker` levels in `read_provinces`; warn when a push order targets a state with level 5+ forts. Files: `battles.py`, `world.py`, `front_orders.py`. **Effort.** S-M.

## 25. Days left on research and focus

**Mechanic.** Sections 28, 37. **Fix.** Estimate from `research_points` gained between two saves; focus from `focus.progress` and the tree's cost x 7 (`defines:3615`). **Effort.** S.

## 26. Tell the model which mechanics exist and are out of reach

**Mechanic.** Raids, nukes, missiles, international market, special projects, MIOs, leaders (sections 14, 20, 21, 27, 30, 31). **Fix.** One generated paragraph per run from the action set ("exists in this game, nobody can do it in this run: ..."), in `agent/prompts.py`, so the model does not plan around them. **Effort.** S.

## 27. An expiring mission should wake the model

**Mechanic.** Decisions (section 38). **Evidence.** `world_full.py:477` reads `days_left`; no wake rule uses it. **Effort.** S.

## 28. Extend the sensing-audit tool to the facts in this list

**Evidence.** `sensing_audit.py:61-81` checks four fact kinds (wars, laws, guarantees given, capitulated). **Fix.** Add: guarantors of directive targets, fuel under 25%, energy under 100%, war support and stability under 50%, own states lost, ships sunk. **Effort.** S-M.

## 29. `steer_spending ... unlock_doctrine` after the 1.17 doctrine rebuild

**Evidence.** `actions/catalog.py:1075-1077` offers `unlock_doctrine` as an XP spend priority; doctrines now cost mastery (`defines:4707-4715`). Whether the 1.20 AI reads `land_xp_spend_priority unlock_doctrine` is unknown [INF]. **Fix.** Check `common/ai_strategy/_documentation.md` and one live look; drop or rename. **Effort.** S, needs live.

## 30. Smaller items

- `save_events.relevant` filters the world's fired events by tag and name hints (`world.py:1276-1299`): confirm no private event of another country can match; restrict to news events and the player's own namespace.
- State control events fire only for the player's states (`llm_bridge_on_actions.txt`): add faction mates' capitals.
- No brief line for game rules and difficulty (section 58): read the save header.
- Enemy pockets are not reported (section 8).
- The equipment gap covers land archetypes only (section 22): add trains, convoys, fighters.
- Free building slots per state are not shown (section 24).
- `strategy.md:468` "heavy weapons in the regimental row": check against `common/units` [not verified here].
- `on_join_faction` does not fire on `add_to_faction` (first audit): the weekly member count is the only catch; diff the save's faction list.

---

## What I could not check

- Anything that needs a running game: every new token proposed above (`energy_ratio`, `resource_*@coal`, `fuel_k`), the hard-block question for convoys, whether the AI still reads `unlock_doctrine`.
- Wiki pages with no usable archived copy are listed in `hoi4-wiki/INDEX.md`; for those mechanics the install was the only source.
- The live-verification status of the independent and sovereign click paths was taken from the first audit and the docs, not re-tested.
