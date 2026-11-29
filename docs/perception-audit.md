# hoi4-agent-harness: perception and interaction audit (HOI4 1.20.1)

Date: 2026-11-29. Read-only audit. Nothing in the repo, the game or the run directories was changed; the game was not launched.

## 0. How to read this

**Sources read**

- Repo at `origin/main` = `4ba9e00` (the worktree `C:/dev/hoi4-wt` changed branch under me during the audit, from `feat/234-ai-intentions` to `feat/234-trends`, so a peer session is working there; every repo citation below is to `origin/main` unless a commit is named).
- Game install `C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV`, version `1.20.1.0` (`launcher-settings.json:5`): `documentation/*.md`, `common/on_actions/`, `common/ai_strategy/_documentation.md`, `common/ai_strategy_plans/`.
- Tonight's `logs/game.log` (90,507 lines, run `grand-1129c-ger`, 1936-01-01 to 1940-05-18).
- Text save `GER_1940_05_07_02.hoi4` (4,319,577 lines), block by block.
- `runs/grand-1129b-ger/transcript.jsonl` (83 wakes, 1936-01 to 1942-06) and `runs/grand-1129c-ger/transcript.jsonl` (40 wakes, 1936-01 to 1940-05).

**Claim labels used throughout**

- **[V-file]** verified by reading the cited file.
- **[V-log]** verified in tonight's `game.log`. **[V-save]** verified in the 1940 save. **[V-run]** verified in a transcript.
- **[DOC]** the token exists in the 1.20 `documentation/` at the cited line, but I found no evidence it has run in a live game. Paradox script fails silently, and one block of documented tokens already crashed the game on 2026-11-22 (`llm_bridge_observe.txt`, closing comment), so every [DOC] item needs a console-invoked live check before it is hooked to a pulse.
- **[INF]** my inference.

---

## 1. Headline findings

1. **The AI's intentions are readable live, by name, without calibrating save type numbers.** `documentation/dynamic_variables_documentation.md:68-126` documents country-scope variables `ai_strategy_declare_war`, `ai_strategy_prepare_for_war`, `ai_strategy_conquer`, `ai_strategy_invade`, `ai_strategy_antagonize`, `ai_strategy_contain`, `ai_strategy_protect`, `ai_strategy_befriend`, `ai_strategy_alliance`, `ai_strategy_support`, `ai_strategy_ignore`, `ai_strategy_send_volunteers_desire` (and 8 more), each "ai strategy value X against country. Example: `GER.ai_strategy_declare_war@ENG`". Plus `ai_attitude_*_weight@TAG` (:25-61), `ai_wants_divisions` (:128), `ai_irrationality` (:64). Nothing in `src/`, `mod/` or `docs/` on `origin/main` uses them (git grep, zero hits), and no vanilla script does either, so they are [DOC]. This is the same data #234 item 1 is extracting from the save through a calibration (`ai_intent.py`, commit `c661439`), but daily instead of monthly and already named. The calibration idea still serves as the live check: plant one strategy with a distinctive value by console and read the variable back.

2. **The worst decision of run c was made on information the harness had and did not show.** On 1939-06-23 the model raised `declare_war POL` while holding `avoid_war FRA` and `avoid_war ENG`. The brief's diplomacy line that day was `Diplomacy: faction axis (leader GER, 2 members)`. On 1939-07-26 the war on Poland pulled in the UK, France and 14 others within the hour [V-log: 17 "German Reich is declaring war on ..." lines at `1939.07.26.02-03`]. Guarantees are parsed from the save already (`world_full.py:778` `view_diplomacy`; observation.md row 18) but only surface if the model asks for `view=diplomacy`, and it never did. The model's own words on 1939-08-07: "The Poland war-goal cascade pulled in France, England and their colonies plus Denmark and Lithuania at once".

3. **`inspect_world` is effectively unused: 1 call in 123 wakes.** Run b: one call (`view=fronts`) in 83 wakes; run c: zero in 40 [V-run]. The loop does answer reads inside the same wake (`agent/loop.py:537`, `:597`; `max_tool_rounds_per_turn = 3`, `config.py:183`), so this is not a plumbing limit. In practice the model perceives only what the brief pushes. Eighteen views of pull-only data are close to invisible. Anything decision-critical must be pushed, or pushed as an alert that names the view to open.

4. **The mod hooks 5 of the 84 on_actions the game documents.** Hooked: `on_startup`, `on_daily`, `on_weekly`, `on_declare_war`, `on_capitulation` (`mod/llm_bridge/common/on_actions/llm_bridge_on_actions.txt`). `on_declare_war` logged 3 events for Germany in run c (POL, LIT, EST) while the game created 21 war relations for it [V-log]. Vanilla itself logs from `on_war_relation_added` (`common/on_actions/09_aat_on_actions.txt:1014-1017`: `log = "[ROOT.GetName] is declaring war on [FROM.GetName]"`), which proves that hook fires in 1.20 with ROOT = attacker, FROM = defender, and that 129 such lines are already sitting unparsed in tonight's log. The US entry on 1940-05-18 ("German Reich is declaring war on United States") has no mod event at all.

5. **Where political power goes is already recoverable from the state lines.** Run c's log has 28 one-day PP drops of more than 10 (for example 1937-05-05: 180.0 to 32.7, 1939-07-30: 112.6 to 2.2, 1940-05-17: 74.6 to 0.8) [V-log]. The brief folds these into "net +1.0/day over 30 days, after what the AI spent". Adding `political_power_growth` (`dynamic_variables_documentation.md:758`) to the state line separates income from spending; naming the purchase is a diff of `politics.ideas` or a generated `has_idea` probe on the day of a drop. In run b the model guessed twice at a cause it could not see (quotes in section 5).

6. **The save holds at least thirteen material blocks nobody reads**, several of which the docs call absent or empty: finished-combat casualties (`combat_data_entry`, 518 entries), the tension ledger with labels (`threat`), sunk ships and convoys, scheduled future events per country (`delayed_event`), the fired-event list, the international market's contracts (3,465 lines; observation.md row 49 says "empty in every save checked"), faction influence and initiative (`faction_system`; row 17 says "not decoded"), the AI's own battle plans (`theatres`), its PP saving target (`ai.pp_spend_amount`). Details in section 4.3.

7. **Token budget is not the constraint.** A wake costs about 45K input tokens of which the brief is 2.0-2.6K (median) and 3.4K at most; 26.1K is a static cached prefix [V-run, section 5.1]. The brief could double without moving cost by more than about 6%. What is scarce is the model's attention inside the brief, and about a quarter of the late-war brief is stale or self-contradicting text (section 5.2).

8. **There is no lever on the national focus under `game_ai`,** and the AI's focus order comes from `common/ai_strategy_plans/*` (`ai_national_focuses`, `focus_factors`), whose plans have `abort` triggers. `German_historical` aborts if Sweden turns communist (`GER_historical_strategy_plan.txt:27-31`); in run c Sweden was communist ("Folkrepubliken Sverige" in the log, and the model's note of 1940-03-06 "SWE's communist-but-Allied status still unexplained"). Whether the plan was still active was invisible. [INF: I did not confirm from the save which plan was active.]

---

## 2. Perception inventory: what a human sees vs what the harness sees

`docs/observation.md` already carries a 75-row table by screen. I checked it against the code, tonight's log and the 1940 save rather than rebuild it. Its structure holds. The corrections and additions are below, then a channel-level coverage table.

### 2.1 Corrections to `docs/observation.md`

| Row | Doc says | What I found |
|---|---|---|
| 7, 27, 48, 67 (resources, tension, equipment gap, garrison) | "built (mod, unverified live)" | **Verified live tonight.** `res` 1,368 lines, `tension` 228, `equip` 2,508, `garrison` 228, all with real values (e.g. `res|r=tungsten|prod=12|cons=53.4493|imp=43.4493|exp=2|net=-4`) [V-log]. The doc's "unverified live" is stale. |
| 33 (intel ledger) | "UNVERIFIED live: `ROOT.army_intel@THIS`" | **Verified.** 4,406 `intel` lines with values (`of=BRM|civ=18.75|army=12.5|navy=12.5|air=12.5`) [V-log]. |
| 17, 26, 28, 68 (faction influence, volunteers, peace conference, collaboration) | "partial (mod, unverified live)" | **Not emitted at all.** Those blocks were removed from `llm_bridge_observe.txt` after the 2026-11-22 crash (its closing comment); zero `fac`/`vol`/`peace`/`collab` lines tonight [V-log]. The doc's sources section and row statuses still describe them as live. Status should be "not perceived". |
| 17 (faction initiative, level) | "save's `faction_system` keys are not decoded" | Readable: per member `influence_status` (5 indexed values), `initiative=0.46125`, `contribution`, `member_upgrades`, `war_score_breakdown`, `completed_faction_goals={ faction_goal_one_germany ... }` [V-save, line 691104]. |
| 49 (international market) | "not feasible ... `equipment_market` is empty in every save checked" | Top-level `equipment_market` is 3,465 lines here: `contracts.purchase_contract` with `seller`, `buyer`, equipment, `prices`, delivery `efficiency`, `sunk_convoys` [V-save, line 658419]. Country block has `market_stockpile`, `price_levels`, `subsidies` [line 714045]. Feasible from the save. |
| 58 (armies, army groups, theatres) | "not built" | Built for sovereign mode only (`armies.py`); not shown under `game_ai`, where it would be the AI's battle plans. `theatres` is 2,110 lines for GER: 14 fronts, 25 `order_instance`, each group with `plan_value`, `our_power`, `enemy_power`, `execution_type` [V-save, line 753395]. |
| events | `docs/events.md`: "Does the save list pending events? No" | Partly wrong. Each country block has `delayed_event={ event="GER_inner_circle_himmler.02" days=8 ... }` (scheduled, not yet fired) [V-save, line 721824], and the save has top-level `fired_event_names` and `pending_events` (empty in this save) [line 2259-2261]. An open window is still not in the save. |
| 22 (own surrender progress) | (added by #230) | Verified live: `surr=2.99` on the state line [V-log]. |

### 2.2 Coverage by channel

Staleness: **daily** = mod state tick (6 h tonight in run b, daily in c); **weekly** = `on_weekly`; **save** = age of the newest text save, 0-31 days (the brief of 1940-05-06 used the save of 05-01; the brief of 1939-08-21 repeated the battles of the 08-07 brief word for word because no newer save existed [V-run]).

| Area (what a person sees) | Live from the mod | From the save | OCR | Not perceived |
|---|---|---|---|---|
| Top bar: PP, stability, war support, manpower, factories | daily (`llm_bridge_telemetry.txt:75`) | - | - | PP income vs spend; war-support components; manpower cap, in training, in the field |
| Own surrender progress; enemies' | daily (`surr=`; war lines) | - | - | what the progress is made of (which VPs) |
| Resources, equipment gap, tension, garrison need | weekly (`llm_bridge_observe.txt:36`) | stockpile, trade routes | - | who raised tension and why (in save `threat`, unread) |
| Focus and research in progress | daily probe (`llm_bridge_probe.txt`, generated) | completed list, slots | - | days left on research (row 39); whether the AI's plan is still active; what it will take next |
| Laws, spirits, advisors, parties | - | save (`politics.ideas`) | - | cost of the next law; changes between saves, live |
| Decisions | - | `decision_status` (active, timed) | - | which are available now and their cost, live (`days_decision_timeout@`, `has_decision` exist [DOC]) |
| Events | - | - | independent mode only, not live-verified (`docs/events.md`) | under `game_ai`: every event the AI answers, and which option |
| Diplomacy: wars | daily war line per enemy; 3 of 21 declarations as events | `war_relation`, score parts | - | why a war started; who joined through whom; peace, annexation, puppeting as events |
| Diplomacy: guarantees, pacts, access, opinion | - | save, **pull only** (`view=diplomacy`) | - | not in the brief; no warning when a directive target is guaranteed |
| War goals and justification | - | `diplomacy.wargoals` (pull only) | - | justification in progress and days left (`is_justifying_wargoal_against` exists [DOC]); `available_wargoals`, `proposed_diplo_action` unread |
| AI intentions | - | being built (`c661439`, save calibration) | - | everything, today |
| Intel on others | weekly levels | intel-gated country view | - | - |
| Own army: divisions, condition | per-state counts daily, at war (`llm_bridge_divisions.txt`) | full, save-aged | - | max org and strength (the save lacks it; `unit_organization` 0-1 exists in division scope, triggers :7764); per-army status |
| Front movement | per-state own/foe counts | `frontreport.py`, save to save | - | controller changes between saves as events (`on_state_control_changed` unhooked) |
| Battles | - | `combat` block, in flight only | - | finished battles' losses (`combat_data_entry`, unread); casualties totals (`casualties_k` [DOC]) |
| AI's battle plans | - | sovereign mode only | - | under `game_ai`: fronts, offensives, `force_concentration_target` |
| Navy | - | task forces, one brief line | - | sunk ships, convoys lost, region danger, naval control, strength ratio (all available, section 4) |
| Air | - | wings and missions, one brief line | - | air superiority per region (no trigger exists: `has_air_superiority` is absent from triggers doc [V-file]); bombing damage |
| Occupation | weekly totals | per-state resistance, compliance (pull) | - | garrison losses (`resistance_attack_log`, 334 entries, unread) |
| Supply | - | hubs, rail, per-division ratio | - | per-province supply flow (row 54; map mode only) |
| Production, construction | counters daily | lines, queue | - | - |
| MIOs, special projects | - | names; projects built | - | MIO traits, funds, policies (variables exist, `dynamic_variables_documentation.md:1067-1089`) |
| International market | - | - | - | contracts and prices (in save, unread) |
| Balance of power | probe `bop` lines exist | save | - | no country with a BoP was played tonight; zero `bop` lines [V-log] |
| Peace conference | - | - | - | all of it; `pc_current_score` errors outside a conference (observe.txt comment) |
| Faction (1.17 system) | - | members, goals, rules | - | influence, initiative (in save, unread) |
| Alerts strip, map modes, tooltips | - | - | - | all (only the screen has them) |

### 2.3 What the brief actually pushed (run c, 1940-05-06, 10,377 chars)

Present: top bar, focus, research, per-enemy war lines, resources, equipment gap, tension, garrison, front picture by state id, AI control and directives, completions, directive effects, campaign block, forces (save of 05-01), two battles, industry, laws, territorial focuses, six border states, four countries by intel, one line each for diplomacy, intelligence, fleet and air, fuel, front report per enemy, standing orders, steering, six chat messages, DLC line.

Absent in all 123 briefs [V-run, word search]: casualties, air superiority, ships or convoys sunk, bombing, opinions, resistance or compliance, lend-lease, the market, guarantees on anyone but oneself, justification progress.

---

## 3. Interaction inventory: what a human can do vs the harness

Tools are in `src/hoi4_harness/actions/catalog.py` (59 specs). Mode filtering is `agent/hybrid.py:37-78`. `MOCK_ONLY` (`catalog.py:69-70`): `deploy_divisions`, `set_trade`, `set_army_order`, `set_air_mission`, `set_naval_mission`, `diplomacy` have no live executor.

| Human action | `game_ai` (tonight) | `independent` / `sovereign` | Gap |
|---|---|---|---|
| Pick national focus | none (`set_national_focus` is in `GAME_AI_OWNED`, `hybrid.py:57`) | `set_national_focus` (keyboard) | **No steer.** `ai_strategy_plans` with `focus_factors` gated on a flag would give one (section 4.6) |
| Research | `steer_research` (first / clear) | `start_research` (mouse, live-verified 11-19) | - |
| Construction | `steer_production` shares | `queue_construction`, `queue_province_building` (console) | - |
| Production lines | `steer_production`, `add_production_line` (2 of 4 failed in run b) | click path, not live-verified | - |
| Templates, equipment design | `steer_army` template/roles | `design_division_template`, `design_equipment` | not live-verified |
| Recruit and deploy | `steer_army` divisions/build | `deploy_divisions` mock only | deploy has no live path |
| Laws, advisors | `change_law`, `hire_advisor`, `fire_advisor` | same | cost and affordability not shown before the call |
| Decisions | `take_decision`, `list_decisions` (2 of 2 failed in run b) | same | - |
| Scripted GUI buttons | `click_gui_button`, `list_gui_buttons` | same | not live-verified (#136) |
| Events | none; the AI answers | `read_event`, `choose_event_option` (OCR), not live-verified | under `game_ai`: no veto, no visibility |
| Guarantee, leave faction | `diplomacy_act` (live-verified, FIN) | same | - |
| Justify, declare, ally, lend-lease, volunteers | `set_ai_directive` (prepare_war, declare_war, avoid_war, ally, lend_lease, volunteers) | `diplomacy` mock only | no direct act; no consequence check before raising |
| Improve relations, NAP, access, embargo, licences, attaché, boost party, coup | partly `befriend` / `steer_spending pp relation` | none live | no live path in any mode |
| Call allies, join wars, peace conference choices | none | none | none in any mode |
| Front posture, front orders | `set_ai_posture`, `set_front_order`, `set_region_order` | - | effect "not observable with this reader" in every brief of run c |
| Battle plans, division orders | - | `draw_front_line`, `draw_offensive`, `move_division`, `attack_province`, `assign_army_front`... | fake game only; need camera record |
| Generals, army spirits, doctrines | `steer_spending` land_xp/air_xp/navy_xp | none | no direct act |
| Navy missions, air missions | `steer_navy`, `steer_air`, `set_region_order` | mock only | no direct act in any mode |
| Naval invasion, paradrop | `set_front_order invade` | none | - |
| Intelligence | `steer_intelligence`; directives spy_on, sabotage, steal_tech | none | no direct operative or operation control |
| Occupation law | `set_occupation_law` | same | - |
| Trade, market | `steer_market` (rejected twice in run c) | `set_trade` mock only | - |
| Special projects, MIO traits, raids, nukes | none | none | none in any mode |
| Clock | harness-owned (`advance_time`) | same | - |

Tool use tonight [V-run]: run b `note` 82, `advance_time` 82, `set_front_order` 31, `set_ai_posture` 20, `steer_production` 19, `set_ai_directive` 13, `steer_spending` 12, `steer_army` 7, `send_message` 6, `clear_ai_directives` 5, `add_production_line` 4, `set_occupation_law` 4, `take_decision` 2, `inspect_world` 1, `steer_market` 1. Never used in either run: `change_law`, `hire_advisor`, `diplomacy_act`, `steer_intelligence`, `steer_navy`, `steer_air`, `steer_research`, `set_region_order`, `list_decisions`.

The interaction gap that cost most tonight is not a missing tool. Every steer returns `"unchecked": ["whether the AI has a free slot or the means"]`, and the next briefs say `effect not observable with this reader (fronts unknown)`. The model acts and never learns whether the act did anything. Perception of the AI's response (section 4.1) is what closes it.

---

## 4. Mechanisms, gap by gap

Ranked within each gap by fidelity, then effort.

### 4.1 The AI's intentions (#234 item 1)

1. **Mod telemetry, named and live** [DOC]. For each enemy, neighbour and major (the same limit `llm_bridge_emit_intel` uses, `llm_bridge_telemetry.txt:93`): `set_temp_variable = { x = ROOT.ai_strategy_declare_war@THIS }` and siblings (`dynamic_variables_documentation.md:68-126`), one `intent` line per country with a non-zero value. Add `is_justifying_wargoal_against` (triggers :5858), `has_wargoal_against` (:5134), `can_declare_war_on` (:1961) as 0/1 flags. Wake when `declare_war` or `prepare_for_war` toward a country first goes positive, or a justification starts.
   Live check (2 minutes, console): `eval_effect TIB = { add_ai_strategy = { type = declare_war id = BHU value = 3117 } }` then an effect logging `TIB.ai_strategy_declare_war@BHU`; expect 3117. This is `ai_intent.py`'s calibration host and target reused.
   Risk: the `@THIS` target form worked for intel tonight, so the form is sound; the variables themselves are untested. Do not put them on `on_weekly` until the console call has run clean (the 11-22 crash came from exactly this kind of block).
2. **Save, calibrated** (in progress, `c661439`). Covers what the variables do not: non-country strategies and `persistent_strategy`. Also read from the same block [V-save, line 758797]: `pp_spend_priority`, `pp_spend_amount={ 36.5 70 }`, `num_wanted_divisions`, `force_concentration_target={ target=6287 from=3277 progress=10.94 }`, `desire_unlock_land_doctrine` and the other `desire_*`, `allowed_strategy_plans`. The model's own vetoes are visible there as `persistent_strategy={ type=6 id=10 value=-2000 }` and `id=11`, which is a ready-made check that a directive reached the AI.
3. **Console** `ai_pp_log` ("Prints AI use of PP to log", `console_commands_documentation.md:290`) and `ai_idea_desire_log` (:282) are not marked "Not available in release build" (unlike `ai_dump` :258, `ai_trace` :299, `ai_research_log` :294). Which log they write to, and in what format, is unverified; `logs/ai.log` exists and is 0 bytes tonight. Worth one live look.

### 4.2 Why a war started, and the world's events (#234 item 4)

**On_actions in 1.20** (`common/on_actions/_documentation.md:7-113`, 84 names). Hooked: `on_startup`, `on_daily`, `on_weekly`, `on_declare_war`, `on_capitulation`. Unhooked and useful, with scopes from the vanilla comments [V-file]:

| on_action | Scope (vanilla comment) | Use |
|---|---|---|
| `on_war_relation_added` | ROOT attacker, FROM defender (`00_on_actions.txt:4946-4949`); fires "ALWAYS" (`09_aat:1014`) | every war pair, including joiners. Log the cause with triggers at that moment: `FROM = { is_guaranteed_by = X }` (:5705), same faction, same `original_tag` (civil war) |
| `on_war` | ROOT country that went to war (`:4922`) | first entry into any war |
| `on_peace` | used in `07_nsb:1268`, `08_bba:346`, `09_aat:1641` | wars ending |
| `on_annex`, `on_puppet`, `on_release_as_puppet`, `on_civil_war_end` | ROOT winner or subject, FROM the other (`:1628`, `:1554`, `:1592`, `:1410`) | map changes with a cause |
| `on_capitulation_immediate`, `on_uncapitulation` | `:1191`, `:1178` | - |
| `on_state_control_changed` | ROOT new controller, FROM old, FROM.FROM state (`:5165`) | **the front between saves** as events; limit to states the harness owns, cores or holds, and VP states, or the log floods |
| `on_join_faction`, `on_offer_join_faction`, `on_leave_faction`, `on_create_faction`, `on_faction_formed` | `:511-917` (note at `:649`: `on_join_faction` does not fire on `add_to_faction`) | alliances forming |
| `on_government_change`, `on_ruling_party_change`, `on_coup_succeeded`, `on_new_term_election` | `:1309`, `:5821`, `:1394`, `:215` | the "communist Sweden" class of surprise |
| `on_justifying_wargoal_pulse` | daily while justifying, FROM target (`:349-352`) | someone is justifying on you; log once per pair (flag) |
| `on_wargoal_expire` | `:378` | - |
| `on_naval_invasion`, `on_paradrop`, `on_units_paradropped_in_state` | ROOT invader, state scopes (`:5785`, `:5813`, `:5896`) | landings against you: wake |
| `on_nuke_drop`, `on_pride_of_the_fleet_sunk` | - | - |
| `on_army_leader_won_combat`, `on_army_leader_lost_combat` | FROM owner country (`:5671`, `:5691`) | finished battles live; volume unknown |
| `on_peaceconference_started`, `on_peaceconference_ended` | ROOT winner, FROM loser (`_documentation.md:26-28`) | the only safe window to read `pc_*` |
| `on_send_volunteers`, `on_subject_*`, `on_government_exiled`, `on_operation_completed`, `on_operative_captured`, `on_monthly` | documented | - |

No on_action exists for: focus, research or construction completion, an event firing, a decision taken, a law changed [V-file, the full list]. Those stay derived.

**Free today, no mod change:** parse vanilla's "X is declaring war on Y" lines. They carry localized names, including cosmetic ones ("Polish Peasant Republic", "Folkrepubliken Sverige"), so the mod's own `on_war_relation_added` line with tags is the right fix; the vanilla line is the proof it will work.

### 4.3 Save blocks that exist and are unread [all V-save, `GER_1940_05_07_02.hoi4`; line = where the block starts]

| Block | Line | Holds | Closes |
|---|---|---|---|
| `combat_data_entry` | 4254271 (65,292 lines) | 518 finished combats: `date`, `province`, `attacker`/`defender` with `tags`, `manpower_lost`, `equipment_lost`, `equipment_captured_by_enemy`, `defensive_victory`, `player_is_attacker` | casualties per enemy, front and month; loss exchange ratio |
| `threat` | 4229849 | per entry `threat`, `tag`, `date`, `label` ("Anschluss" 9.73, "Germany Demanded Sudetenland" 2.42, "Expand Claims in Baltic" 4.995) | who drives tension; what each of your focuses cost |
| `history.sunk_ship` | 4230927 | name, `country`, `killer_country`, type, `date`, `location` | naval losses |
| `sunk_convoys_history` | 4231303 | `month`, `convoys`, `killer_country`, `owner` | convoy war |
| `naval_combat_result` | 4231821 | per ship hits and damage | naval battle results |
| country `strategic_navy` | 759103 | `per_region_danger`, `per_region_mines`, `regional_convoys`, `per_region_access` | where the sea is contested |
| country `delayed_event` | 721824 | `event="GER_inner_circle_goebbels.02"`, `days`, `months` | events about to fire |
| `fired_event_names` | 2259 | every fired event id (world) | events fired since the last save, by diff. [INF: may list only `fire_only_once` events; unverified] |
| `equipment_market` | 658419 | contracts: seller, buyer, equipment, prices, convoy efficiency | observation.md row 49 |
| `faction_system` | 691104 | influence, initiative, contribution, completed goals | row 17 |
| country `theatres` | 753395 | fronts, `order_instance`, `plan_value`, `our_power`, `enemy_power`, `execution_type` | the AI's battle plans under `game_ai` |
| country `ai` (non-strategy keys) | 758797 | `pp_spend_amount`, `num_wanted_divisions`, `force_concentration_target`, `desire_*` | AI's saving target, division goal, where it is massing |
| country `diplomacy` | 756578 | `proposed_diplo_action` (4, with `take_state_focus`), `available_wargoals`, `border_friction_claim` (433), `incoming_diplomatic_action` | pending diplomacy |
| country `occupation_status.resistance_attack_log` | 760035 | 334 entries: state, manpower and equipment lost, date | garrison bleed (the 267,667 garrison need of run b) |
| country `deployment` | 756205 | training lines, amounts, reserved manpower | manpower in training |
| country `being_bombed_support_penalty`, `heroes_dying_war_support_penalty` | 721822 | -0.02758, -0.01345 | why war support moves |
| country `experience_status` | 756147 | army/navy/air XP and daily gain | - |
| country `country_reports`, `history.history_queue` | 776162, 776230 | cumulative construction and production by type; three ring buffers (30 daily, 12 monthly, 1 total) of 5 numbers | the ledger. [INF: the columns are undecoded] |
| country `flags` | 721558 | 198 lines of dated flags | what events and focuses set, by diff between saves |

Cost: my line-by-line Python scan of the whole 80 MB file took 13.2 s; the harness reports 3-7 s. The top-level layout is very uneven (`countries` 3.35M lines, `character_manager` 410K, `equipments` 86K, `weather` 81K, `combat_data_entry` 65K), so an offset index built in one pass and block-level seeks would make each extra block nearly free (#234 item 8).

### 4.4 Political power, manpower, trends (#234 items 2 and 3)

- **PP ledger.** Harness side, from the lines already logged: a one-tick drop larger than the tick's gain is a purchase (28 in run c). Mod side, add to the state line `political_power_growth` (`dynamic_variables_documentation.md:758`; trigger at `triggers_documentation.md:7325`) [DOC], so a negative net is split into "income is negative" and "the AI bought something". Name the purchase: diff `politics.ideas` across saves (exists), or extend the generated probe (`modgen.py`, pattern of `llm_bridge_probe.txt`) with `has_idea` (:4070) for the law and advisor ideas, run only on a tick where PP fell. `days_decision_timeout@<decision>` (:242) covers timed decisions.
- **Manpower.** State line has `mp`. Add [DOC]: `max_available_manpower_k` (:487), `amount_manpower_in_deployment_queue` (:152), `deployed_army_manpower_k` (:278), `casualties_k` (:194); and on each `war` line the enemy's `casualties_k`. The projection (slope, months to zero, against garrison need) is harness arithmetic and is what `feat/234-trends` appears to be building.
- **War support.** `has_casualties_war_support` (:412), `has_bombing_war_support` (:408), `has_convoys_war_support` (:426) [DOC].
- **Strength.** `enemies_strength_ratio` (:300), `alliance_strength_ratio` (:145), `enemies_naval_strength_ratio` (:293), `convoy_threat` (:217), `mine_threat` (:499), `convoys_destroyed` (:221), `num_ships_with_type@carrier` (:687), `num_deployed_planes_with_type@fighter` (:557), `fuel_k` / `max_fuel_k` (:392, :490), `command_power` (:201), `army_experience` (:175) [DOC]. `fuel_k` would end the brief's "fuel unknown" on the log reader.

### 4.5 The front between saves (#234 item 5)

1. `on_state_control_changed` (section 4.2): exact, event-driven.
2. Enrich the `div` line (`llm_bridge_divisions.txt`): it counts `unit_strength < 0.5`; add `unit_organization < 0.3` (triggers :7764), which the save cannot give as a ratio at all (condition.py estimates it from the best copy of the template). Print `[THIS.GetName]` for the state (loc_objects :644-655) so the brief stops saying "state 99 [DEN]".
3. Per-army status through `every_army_leader` (effects :3726) with unit-leader variables (`dynamic_variables_documentation.md:1199-1396`): `num_units`, `num_units_in_combat`, `num_units_offensive_combats`, `num_units_defensive_combats`, `avg_combat_status`, `avg_offensive_combat_status`, `unit_ratio_ready_for_plan`, `avg_unit_planning_ratio`, `avg_unit_entrenchment_ratio`, `num_battle_plans` [DOC]. This is the live version of the army panel and tells the model whether a `push` order turned into attacks.
4. A fresh `savegame` at each wartime wake (the console command the harness already sends, `adapters/console.py:1338`), so the save-derived half of the brief is 0 days old instead of up to 31.

### 4.6 Steering the focus [DOC + INF]

`common/ai_strategy_plans/GER_historical_strategy_plan.txt` shows the shape: `enable = { ... has_country_flag = GER_AI_RANDOM_FASCIST ... }` (:8-26), `abort = { ... }` (:27), `ai_national_focuses = { ... }` (:105), `focus_factors = { GER_remilitarize_the_rhineland = 1.0 GER_prioritize_economic_growth = 0 ... }` (:239). A generated plan per country, enabled by a harness flag, with `focus_factors` the model sets, is the same flag-gated pattern as every other steer. Unverified: how two enabled plans combine, and whether factors can change after load (they are static script, so "prefer branch X" would be one generated plan per branch, like the targets). This would have addressed "two years waiting for Anschluss" (`docs/results/live-2026-11-29.md`).

### 4.7 Events the AI answers silently (#234 item 6)

1. Save diffs: `fired_event_names`, country `flags`, `politics.ideas` and `timed_idea`, matched to the event's options through `modcontext/events.py` (which already parses options and effects). Gives "event X fired; option 2 inferred from flag Y". Month-grained.
2. `delayed_event`: foresight, exact.
3. Console `debug_dumpevents` ("Dump Event data to game log", :581) and `debug_events` (:590): release-available; content unverified.
4. Overriding vanilla event files to add `log` to options: possible, fragile against patches and other mods. Not recommended.

### 4.8 What only the screen has

Air superiority by region, supply flow by province (row 54), research days left (row 39), the alerts strip, the peace conference table. Route: the console can drive the screen deterministically, `window open <gui name>` (:1939), `mapmode <int>` (:1180), `goto_state` (:998), `goto_province` (:988); then `adapters/ocr.py` on a rectangle computed from the `.gui` file (`uilayout.py` does this for research). Unverified: the gui names `window` accepts and the mapmode numbers. Needs the game window in front, so only in runs that own the PC. Lowest priority: everything in 4.1-4.7 is cheaper and exact.

### 4.9 An on-demand script probe

Console `eval_effect` with a `log` already round-trips within a call (tonight's steers: `eval_effect GER = { ... log = "LLMB|v5|click|s3be7fc4d7f" }`, 22 `click` lines) [V-log, V-run]. The same channel can answer questions: a whitelisted read-only effect per question (one state, one country pair, one army), logged under a nonce and returned as the tool result. This turns every [DOC] variable above into something the model can ask for without a new telemetry line, and it is how to live-test each token before hooking it to a pulse. `print_variables` (effects :5134) dumps a whole scope to a file (`logs/variable_dumps/` exists).

---

## 5. Model side

### 5.1 Budget per wake [V-run]

| | run b (83 wakes) | run c (40 wakes) |
|---|---|---|
| Brief tokens, min / median / max | 738 / 2,559 / 3,418 | 1,562 / 1,983 / 2,866 |
| Brief chars, min / median / max | 2,950 / 10,235 / 13,672 | 6,248 / 7,940 / 11,462 |
| Static prefix tokens (system, tools, guidance) | 26,091 | 26,121 |
| Turn tokens (brief + notes + rest) | 7,079 median | 6,567 median |
| Provider-reported input per call | 46,442 median (79,643 max) | 45,307 median |
| Output per call | 2,485 median | 1,843 median |
| Calls per wake | 1.0 | 1.0 |

The brief is about 5% of input. About 28K of each call is cache-read (`cached_input_tokens: 28329` in the samples). [INF: the roughly 12K between prefix + turn and the reported input is the claude-cli wrapper's own prompt.]

### 5.2 What is wrong with the brief as text (run c, 1940-05-06, quoted)

- **Contradicts itself.** Line 2: `fuel unknown | convoys unknown`. Further down: `Fuel 561,352 of 762,000; convoys 301`.
- **Denies what it shows.** `(not observable with this adapter: production, construction, fronts, completed_focuses, fuel, convoys, delegated_armies)` (`observation/render.py:237`) sits above an Industry line, a front picture and a front report.
- **Tells the model its acts cannot be checked.** `avoid_war SOV, raised 1587d ago: effect not observable with this reader (fronts unknown)` and `+ 9 more`, every wake (`observation/directives.py:122`).
- **Stale directive.** `prepare_war CZE` still standing 685 days after it was raised, long after Czechoslovakia was gone.
- **Dead enemies as live wars.** `AT WAR with EST ... surrender progress 100%`, `AT WAR with POL ... 100%`, two of the four headline war lines.
- **Unnamed states.** `CONTACT state 99 [DEN]: own 51 | foe 19`, while the save section below names Jutland. The model set an order on `'state': '978'` on 1939-08-21.
- **Unresolved text.** `War with [GER.GetTheUSSRName]`. Availability shown as trigger names: `its availability checks is_subject, controls_state, has_army_manpower`.
- **Inconsistent.** `Front vs SWE: in contact: yours 0 against 0` beside a battle `Fyn: GER attack 6 div vs SWE/DEN 10 div`.
- **Old chat.** Six messages from 1937-02 to 1938-01, about 1,800 characters, in a 1940 brief (`chat.py:172`).
- **Age shown once.** "save of 1940-05-01" is in one header; the sections below it carry no age, and the 1939-08-21 brief reprinted 14-day-old battles as current.

### 5.3 Moments the model lacked what it needed [V-run, quoted]

| Date, run | The model's words | What was missing |
|---|---|---|
| 1939-06-23, c | "raising it now in parallel with prepare_war POL" (`declare_war POL`, with `avoid_war FRA`/`ENG` standing) | POL's guarantors; the conflict with its own vetoes |
| 1939-08-07, c | "The Poland war-goal cascade pulled in France, England and their colonies plus Denmark and Lithuania at once" | same, after the fact |
| 1939-08-15, b | "per the established pattern (war goals auto-fire when the focus itself goes current) I'll wait" | the AI's `declare_war` plan toward SOV; three weeks later: "SOV war just started (score +0)" |
| 1939-12-07, b | "pushed military_share more and divisions more to use the 2M manpower surplus" | a manpower projection: 2.6M (1939-05) to 0 (1941-12) |
| 1940-03-06, c | "SWE's communist-but-Allied status still unexplained" | government changes and faction joins as events |
| 1940-11-29, b | "steer_market buy tungsten more was tried 1940-10-25, effect unclear" | read-back of a steer |
| 1941-08-06, b | "D01 is an unknown new belligerent (likely a minor exile/colonial tag ...)" | dynamic tag naming (fixed by #221) |
| 1941-10-08, b | "Manpower crisis (163k vs 198k garrison need) ... the 150PP law fix is unreachable" | the trend was first noted 1940-10-04, 12 months and 1.1M men earlier, as "still declining" |
| 1942-02-20, b | "PP crashed to 2 ... down from 138 on 1942-01-16 ... likely the AI spending heavily on war justifications/decisions we can't see" | the PP ledger |
| 1942-03-06, b | "likely drained by the AI justifying the pile of no-border 'coalition noise' wars" | same; a guess, and it treats distant belligerents as noise with no data on them |
| 1942-06-07, b | "the garrison need of 11,773 in '0 occupied states' — contradictory" | - |
| 1936-11 to 1937-07, b | six wakes waiting for "150 PP" for War Economy; the AI took the law itself | law cost; the AI's `pp_spend_amount` target; `ai_idea_desire` |

### 5.4 Presenting a full world without drowning the model

1. **Three tiers, and say which tier a fact is in.** *Always pushed* (under 1.5K tokens): top bar with trends and runways, wars that are alive, the AI's top intents, alerts. *Pushed on change*: anything that differs from the last wake (new guarantor, law changed, PP purchase, state lost, plan aborted, event fired). *Pull*: the 18 views. Tonight tier 2 barely exists and tier 3 is unused.
2. **Alerts carry their own drill-down.** Since the model does not pull, the harness should attach the relevant view to the brief when a rule fires (a front lost ground: attach `fronts` for that enemy; a war plan appears: attach `diplomacy` for the target). This is `inspect_world` called by a rule instead of by the model.
3. **Pre-flight on acts.** `set_ai_directive declare_war|prepare_war|invade X` returns before it is raised: X's guarantors, faction, the strength ratio, and any standing `avoid_war` it contradicts. A read the model cannot skip.
4. **Close the loop on every steer.** Next brief: the AI's own number for it (the `ai_strategy_*` value, or the `persistent_strategy` entry in the save) and one observed consequence, or "no change in N days".
5. **Trends as numbers with a horizon,** not adjectives: "manpower 1.31M, -62k/month over 6 months, 21 months to zero; garrison takes 178k".
6. **Delete before adding.** Section 5.2 is about a quarter of the late-war brief.
7. **Why pull is unused** [INF]: each read costs a full extra 45K-token round; the tool text says "The result comes back on your next call" (`catalog.py:437`), which can read as "next wake"; `advance_time` is refused when sent with a read (`loop.py:605-618`). A cheaper pattern is a `look` argument on `advance_time`'s predecessor round, or simply rule-driven attachment (point 2).

---

## 6. Roadmap: top 15

Effort: S = under a day, M = 2-4 days, L = a week or more. "Live check" is the acceptance step in a running game.

| # | Item | Closes | Mechanism | Files | Effort | Risk | Live check |
|---|---|---|---|---|---|---|---|
| 1 | **Pre-flight and guarantor line on war directives** | the POL-ENG-FRA cascade; #225's blind spot | harness only: guarantees and faction from the save (already parsed), checked when a war directive is raised and shown for every war-plan target in the brief | `env.py` (directive validation), `world_full.py:778`, `observation/render.py`, `observation/directives.py` | S | none (no game change) | replay run c 1939-06-23 offline; live: raise `declare_war` at a guaranteed country and read the refusal text |
| 2 | **AI intent line from `ai_strategy_*@TAG`** | #234-1; the USSR war of run b | new mod effect `llm_bridge_emit_intent`, console-invoked first, weekly after; wake on a new war plan | new `mod/.../llm_bridge_intent.txt`, on_actions, `adapters/logtail.py`, `types.py`, `render.py`, `bridge_check.py` | M | [DOC] tokens; crash precedent on 11-22 | plant `add_ai_strategy declare_war` value 3117 on TIB toward BHU, read 3117 back; then check GER's own `avoid_war` reads -2000 |
| 3 | **Hook `on_war_relation_added` and the war/peace/annex family** | #234-4; 3 of 21 war relations seen | on_actions with tag logs and a cause computed by trigger at that instant | `llm_bridge_on_actions.txt`, `llm_bridge_telemetry.txt`, `logtail.py` (event kinds), `render.py` | S-M | log volume: limit to harness, its enemies, neighbours, majors | start 1936, wait for the Spanish civil war: one line per pair, tags right; compare count with vanilla's "is declaring war" lines |
| 4 | **Brief hygiene** (section 5.2, all ten) | contradictions, stale text, unnamed states | harness only | `observation/render.py:237`, `directives.py`, `forces.py`, `chat.py:172`, `pathchoice.py:615`, `world.py:833` | S | none | diff a regenerated brief for 1940-05-06 against tonight's |
| 5 | **PP ledger** | #234-2; "decisions we can't see" | drops from state lines (works today); add `political_power_growth`; name purchases by ideas diff, then a `has_idea` probe | `llm_bridge_telemetry.txt:75`, `modgen.py`, `logtail.py`, `observation/delta.py`, `render.py` | S-M | [DOC] one variable; overlaps `feat/234-trends` | hire an advisor by console: the next brief names it and its cost |
| 6 | **Trends and runways with wakes** | #234-3; manpower falling for 12 months before it was called a crisis | harness arithmetic on logged series; mod adds `max_available_manpower_k`, deployment queue, `casualties_k`, war-support parts | `logtail.py`, `types.py`, `delta.py`, `render.py`, `agent/policy.py` (wake rules), telemetry | S | in progress on `feat/234-trends` | replay run b: the 1940-10 brief must show a runway and wake before 1941-07 |
| 7 | **Fresh save at each wartime wake, and block-indexed parsing** | staleness up to 31 days; #234-8 | `savegame` before the brief when at war or the save is over N days old; one-pass offset index, seek per block | `campaign/runner.py`, `campaign/saves.py`, `world.py:43`, `adapters/savegame.py` | M | console needs the keyboard (tonight's run ended on `PersonActive`); disk churn on OneDrive | brief header shows save age 0 at a war wake; parse time logged before and after |
| 8 | **Read the unread save blocks, casualties first** | casualties, tension causes, naval and convoy losses, AI plans, market, faction | section 4.3; start with `combat_data_entry`, `threat`, `sunk_*`, `delayed_event`, `ai` non-strategy keys | `world_full.py`, `battles.py`, `frontreport.py`, `world.py` | M | undecoded columns in `history_queue`; id-to-equipment mapping | totals against the in-game war overview and ledger, by eye, once |
| 9 | **Close the loop on steers and directives** | "effect unclear", "not observable with this reader" | per standing act: the AI's value for it (item 2, or `persistent_strategy`) plus one observed consequence | `observation/directives.py`, `steering.py`, `ai_intent.py` | M | depends on 2 | raise `avoid_war X`: the brief shows -2000 received |
| 10 | **`on_state_control_changed` and an org-aware `div` line** | #234-5 | on_action limited to own, core and VP states; `unit_organization < 0.3` counts; state names in the line | `llm_bridge_on_actions.txt`, `llm_bridge_divisions.txt`, `logtail.py:493`, `forces.py` | S-M | volume in a large war | lose a border state: an event within the day, a wake when it is a core |
| 11 | **Rule-driven drill-downs** | pull is unused (1 in 123) | when an alert fires, attach the matching `inspect_world` view to the brief, capped | `env.py`, `agent/policy.py`, `world.py:924` | S-M | brief growth; cap per wake | a front loses ground: the brief carries that front's view with no model call |
| 12 | **`query_game`: on-demand script probe** | every [DOC] variable becomes askable; the live-test rig for new tokens | whitelisted read-only effect by console with a nonce, answer returned in the same round | `adapters/console.py`, `actions/catalog.py`, `env.py`, new mod effects | M | a bad token can crash; whitelist only tokens that passed a live check | ask a state's controller, resistance and own/foe divisions; compare with the screen |
| 13 | **Naval and air picture in the brief** | one line today for 70 ships and 3,963 planes | save: sunk ships, convoys, `per_region_danger`; mod: `convoy_threat`, `enemies_naval_strength_ratio`, `num_ships_with_type@`, `has_bombing_war_support` | `world_full.py:832`, `:854`, `render.py`, telemetry | M | no air-superiority trigger exists; that part stays unknown without the screen | sink a convoy (or wait): the next brief counts it |
| 14 | **Focus steering and plan status** | no focus lever under `game_ai`; plan aborts unseen | generated `ai_strategy_plans` gated on flags with `focus_factors`; report whether the vanilla plan's `abort` holds (evaluate its triggers from the save or by probe) | `modgen.py`, new `mod/.../common/ai_strategy_plans/`, `steering.py`, `catalog.py`, `hybrid.py` | M-L | how plans combine is unverified | flag a branch on a fresh 1936 start: the AI's next focus follows it |
| 15 | **Sensing audit tool** | #234-7; a regression metric for all of the above | for each brief in a run: facts in the same-date save and log that the brief omitted (new wars, guarantors of targets, PP purchases, laws, runway, states lost) | new `eval/sense_audit.py`, `cli.py`, reuse `review.py` | M | defining "material" | run on `grand-1129b-ger`: it must flag 1939-08-15 (SOV), 1940-10 (manpower), 1942-02 (PP) |

Deferred on purpose: OCR of map modes and windows (4.8), silent-event option inference (4.7), army-leader status lines (4.5.3), `ai_pp_log` (4.1.3). Each is worth one live look before any build.

**Order.** 1 and 4 are harness-only and safe to ship before the next run. 3, 5, 6 and 10 are small mod changes on proven patterns. 2 is the highest-value item but must go through a console check first; 12 makes that check, and every later one, a tool call instead of a session.

---

## 7. What I verified and what I did not

**Verified against files:** every `documentation/` line number cited (read with a script that indexes headings); the on_action list and vanilla scopes; the console command list and which entries say "Not available in release build"; all save blocks in 4.3 by reading the lines; the telemetry counts and PP drops in `game.log`; brief sizes, tool counts and all quotes from the transcripts; repo citations by `git grep` / `git show` on `origin/main`.

**Not verified (needs a live game):** that any [DOC] variable expands and returns what its description says, above all `ai_strategy_*@TAG`; what `ai_pp_log`, `ai_idea_desire_log`, `debug_dumpevents`, `history_logger` write and where; `window`'s gui names and `mapmode` numbers; how multiple `ai_strategy_plans` combine; the log volume of `on_state_control_changed` and the army-leader combat hooks; whether `fired_event_names` lists every event or only fire-once ones; the meaning of the `history_queue` and `country_reports.log` columns.

**Inferences, marked [INF] in place:** which plan the AI was on in run c; why the model does not pull; the 12K-token gap in reported input; that save ids 10 and 11 in `persistent_strategy` are France and the UK.

**Out of scope, not examined:** the independent and sovereign click paths beyond their documented status; multiplayer, rival and co-op modes; the Expert AI base.
