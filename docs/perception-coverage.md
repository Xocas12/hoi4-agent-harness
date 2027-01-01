# Perception coverage: what a human player sees, and what reaches the LLM

Written 2026-12-27 against `origin/main` 4ac871bf, HOI4 1.20 with the DLC owned on the rig (La
Resistance, Battle for the Bosporus, No Step Back, By Blood Alone, Arms Against Tyranny,
Gotterdammerung, No Compromise No Surrender, Poland: United and Ready) and the four the game ships
to everybody in `integrated_dlc/` (Together for Victory, Death or Dishonor, Waking the Tiger, Man the
Guns); not Thunder at Our Gates, To the Bitter End and the rest. Until #1033 this page said that Man
the Guns and Waking the Tiger were missing, from their empty folders under `dlc/`. The owner's rule: the harness reads absolutely everything a human in the same
seat could see, live where the human sees it live, pushed where the human gets a popup or an alert,
and nothing more (intel levels and fog of war hold).

Sources of the human list: the install's `localisation/english/alerts_l_english.yml` (every alert
icon of the strip, 67 `_instant` keys plus the diplomatic-request stack), `interface/alerts.gui`,
`interface/notifications/*.gui`, `documentation/dynamic_variables_documentation.md` and
`triggers_documentation.md` (what script can read), and the earlier audits
([player-surface-checklist.md](player-surface-checklist.md), [mechanics-guide.md](mechanics-guide.md)
"Coverage matrix", [perception-audit.md](perception-audit.md), [interaction.md](interaction.md)).
Every status below was checked against the code, not taken from those docs.

That list was built top-down and under-samples screens, tooltips and map modes. A bottom-up
enumeration of the install (every in-game window in `interface/*.gui`, the map modes, the
notification and popup windows, the alert definitions in `common/alerts.txt`, the tooltip key
families and the map icons) is in [perception-completeness.md](perception-completeness.md); the 18
items it found with no row are A68, B31-B34, D23-D24, F26-F32 and G50-G53. A later pass over the 1.17
to 1.20 additions (#1033) added F33-F37 and G54-G56.

## How to read the columns

**Sensed**: `live` = a mod log line (`LLMB|v5|<kind>`, `mod/llm_bridge/common/*`) or a live sight
op (`world_sight.py`, `look view=now`), seconds to a game day old; `save` = parsed from the newest
save, which on the rig is the monthly autosave (up to ~31 game days old); `files` = from the game
files, not the running game; `none`; `elsewhere` = being built now by another agent.

**Reaches**: `push` = in every prompt (`responder._tree_text`: the situation, the war ledger, the
world news, the world tree INDEX with its Now lines and Alerts strip); `wake` = an alert of severity
2 or more that wakes the model (perception lanes, `responder.line_alerts`, tree detectors through
`alerts.run`); `note` = a severity-1 alert, listed but never a wake; `pull` = only through a `look`
view or a world-tree page; `none`.

A row is **covered** when it is sensed and reaches the model the way a human gets it (a popup or
alert icon as a wake or push, a screen as at least a pull) and at the human's freshness. A row
sensed only from the save where the human sees it live, or pulled where the human gets an alert, is
**partial**. Nothing sensed or nothing reaching the model is a **gap**. A surface the files gate on a
DLC this install does not own is **not applicable**: nothing can be sensed here, the row names the file
and line of the gate, and it says that the harness does not support the surface for a player who owns
that DLC.

**Save age (#1082).** A row read from the save counts as covered only if the text says how old
the number is (the save's date) and the route gives it within a game week. With `--fresh-save
on_demand` the harness asks the game for a fresh save before it plans on one more than a week old.
`--fresh-save` is off by default in every game, unattended included (#1199), so the save can be
up to a month old: such a row is **partial: save age**, even when its text is tested. The fresh
save itself never ran in a real game before #1199 (the responder's call failed every time), so
"covered with fresh saves on" below is what the rows would be, unproven live until a soak runs
with the setting on.

Paths are relative to `src/hoi4_harness/` unless they start with `mod/`.

## Keeping it honest (#857)

[perception-coverage.json](perception-coverage.json) holds every row below with its `sensed`,
`reaches` and `status`, and the `tests` that prove it: for a covered row, tests that assert the text
the model is shown (an alert's text, a prompt block, a look answer, a world-tree page) holds the
facts a human sees: who, where, what, how much. A test that only checks a mod hook exists or a line
parses does not count. A partial row names a test or says what is `untested`.
`tests/test_857_perception_coverage.py` fails when the doc and the JSON disagree, when a covered row
has no test or names one that does not exist, or when the Counts table is not the rows' counts
(`python scripts/perception_counts.py --write` rewrites it), and prints the counts in CI.

A row moves to covered only with such a test. Live proof is the drill: `scripts/perception_drill.py`
fires each hookable event in a scratch game through the inbox (no input, no console), then looks for
the expected facts in game.log, the responder's `timeline.jsonl` and the world tree, and writes
pass/fail per row (`--dry-run` lists the drills). It needs the rig with a scratch game; it has not
run yet.

## In progress elsewhere (not built here)

| Item | Owner |
|---|---|
| Save reader speed (`adapters/savegame.py`, `world_public.py`, `world_full.py`, `WorldFile` build/render) | save-reader agent |
| Chat reply speed | chat agent (#816, PR #820) |
| Responder startup speed | startup agent |
| Front micro | micro agent |

## A. The alert strip (alerts_l_english.yml)

| # | Alert (game key) | Sensed | Reaches | Where | Status / notes |
|---|---|---|---|---|---|
| A1 | Hostile troops in or next to our land (`hostile_troops`) | live | wake | `perception._front_change` (`enemy_contact` urgent, `front_opened`), daily `div` lines `mod/.../llm_bridge_divisions.txt:43` | covered; fog: over-counts (F1) |
| A2 | Naval invasion spotted, before it lands (`naval_invasion`) | none | none | no human-equivalent route: `has_naval_invasion_against_state` (triggers_documentation.md:4444) sees every planned invasion, while the game shows the ones its intel detects (`INVASION_REPORT_EXPERATION_DAYS`); building it would show the model more than a player. The landing itself is A3 | gap (no route without over-sight, #935) |
| A3 | Dangerous naval invasion (`dangerous_naval_invasion`) | live | wake | `country_watch.py`: mod `llm_bridge_country_watch.txt` `cwinv` (has_naval_invasion_against_state, activated) daily -> urgent alert with invader and state; INVASION LANDING on the Factories line | covered (live check open: the `cw` line runs live (12-27 drill) but no invasion against GER came up, so `cwinv` is unseen, #935) |
| A4 | Enemy air superiority over our units (`enemy_air_superiority`) | save | wake | `air_page.detect` `air_superiority_lost` (estimate from wing counts, `airsup.py`) | partial: monthly, not the game's figure |
| A5 | Low supply (`low_supply`) | save | push | INDEX strip "Supply:" brief line (`world_file._alerts_of`, `condition.py`) | partial: monthly |
| A6 | Very low supply (`very_low_supply`) | save | push | as A5 | partial: monthly |
| A7 | Air or naval base low supply (`base_low_supply`, `base_very_low_supply`) | none | none | no route: no 1.20 script variable or trigger reads a base's or a region's supply, and the save keeps no supply per region; the supply map is on screen, so a command-DLL memory read is the only human-equivalent route left (not built) Static work toward that read, unverified and not wired: [supply-memory.md](supply-memory.md) (the alert's two define globals and the engine's supply-level function, 1.20.2.1) | gap (no route, round 2) |
| A8 | Idle research slot (`no_research`) | live | wake | `idle_research.py`: the state line's `rslots` against the probe's `research` lines, each game day -> wake with idle and running, and when it clears; the save's INDEX line stays | covered (rig drill 2026-12-27: the `rslots` and `research` lines it reads expand live; no idle slot came up in the run, so the wake itself is test-only, #946) |
| A9 | No national focus (`no_goal`) | live | push | probe `mod/.../llm_bridge_probe.txt`; INDEX alert strip "no national focus selected" (`world_file.alerts`) when the day's probe shows no focus | covered (#1052) |
| A10 | Divisions ready to deploy (`deployment_ready`) | save | pull | `training_view.py`: `alert_strip` "Deploy Units: you have units ready for deployment: 2 x Infantry Division (training done, waiting in the queue)" when a division's training bar is full (#1139) | partial: save age; live check open: whether the icon also lights past the 0.2 early-deploy training (text tested, #1139) |
| A11 | Production line with no template / equipment (`production_no_template`) | save | push | `production_templates.py`: the save's military lines (equipment type via `equipments`) against the country's division templates' battalions and companies, with each land sub-unit's `need` (common/units) and each type's `archetype` (common/units/equipment) -> header line (hooks.government) in every prompt naming the line and its factories; planes, ships, convoys and trains never count | partial: from the save, up to a month old; a design counts under its chassis' archetype, so a tank destroyer on a chassis a tank template uses is not flagged (#963) |
| A12 | Licence not paid (`non_payed_license`) | save | pull | `production.py` view `production`: each licence held with civilian factories lent and needed (`lended_cic`, `required_cic`), and `alert_strip` "Not Paid Licenses: there are countries not lending civilian factories for licensed production: ITA (1 of 2 lent)" for the holders of ours, and the ones we do not pay (#1143) | partial: save age (text tested, #1143) |
| A13 | New decision available (`decision_new`) | live | push | surface probe news note `surface_page.py:352` | covered |
| A14 | Decision or mission about to time out (`decision_timeout`) | save | wake | `dlc_page` `mission_due` | partial: save age (text tested, #1128) |
| A15 | Balance of power timeout (`bop_timeout`) | save | wake | A14's route (`dlc_page` `mission_due`): the alert lists the missions of a balance-of-power decision category (the category a `common/bop` file names); A14 takes every decision with `days_mission_timeout`, whatever its category, so a BoP mission is a mission there (1.20: one, `ETH_retake_territory_mission` in `ETH_centralization_balance_of_power_category`); the BoP events the alert lists are answered on the event route as they open | partial: monthly, as A14; the text says "mission ... fails in N days" and does not call it a balance-of-power mission |
| A16 | MIO grew a size, trait point free (`industrial_org_sizeup`) | live | wake | `event_lines` `k=mio_size` (#837, `on_mio_size_increased`, the MIO named); unspent points stay `dlc_page` `mio_points` (save) | covered |
| A17 | Idle civilian factories (`free_civilian_factories`) | live | wake | state line `avail_civ`; live state line, `topbar_alerts.Watch` from `responder.line_alerts` (#832) wakes on appear and clear; Factories line "civilian factories free N" (#831) | covered |
| A18 | Idle military factories (`free_military_factories`) | live | wake | state line `avail_mil`; live state line, `topbar_alerts.Watch` from `responder.line_alerts` (#832); Factories line "IDLE N military factories" | covered |
| A19 | Idle dockyards (`free_naval_dockyards`) | live | wake | state line `avail_doc`; as A18 | covered |
| A20 | Advisor or law can be picked (`pick_new_idea`) | live | wake | `picks.py`: per-country probe written at install, daily; chat note "you can now take: ..." when a pick becomes available and affordable, and a wake "Alert strip: you can take something new: ..." at most once a game week with what is still takeable (`picks.detect`) | covered (#1110) |
| A21 | A war goal is available (`available_wargoal`) | live | wake | `wargoal_ready.py`: the mod (`llm_bridge_wargoal_ready_on_actions.txt`) keeps the targets a harness country justifies against (`on_justifying_wargoal_pulse`) and logs `wgr` once, the day it holds a war goal (`has_wargoal_against`) against one it is not at war with; `responder.line_alerts` wakes "Alert strip: Available war goal: <name (TAG)>..." (`alert_available_wargoal_instant`); type and expiry from the save in view `claims` (`diplomacy_claims.py`) | partial: the war goal's type and expiry are not read live (no trigger gives them; view claims has them from the save), and a war goal granted by an event or focus without a justification is seen only in the save (live check open: a wgr line the day a justification completes) |
| A22 | An enemy justifies against us (`enemy_generate_wargoal`) | live | wake | evt 22, `perception._event` | covered |
| A23 | A faction member is being justified against (`faction_generate_wargoal`) | live | wake | evt 22 `detail=faction` (`mod/.../llm_bridge_world_on_actions.txt` on_justifying_wargoal_pulse), `perception._event`, once per justification (#835) | covered |
| A24 | Volunteers arrive or leave (`volunteer_transfer`) | live | wake | `dlc_page.LINE_KINDS` volunteers_* | covered |
| A25 | Low manpower (`few_manpower`) | live | wake | live state line, `topbar_alerts.Watch` from `responder.line_alerts` (#832): free manpower (`mpf_k`) under 15% of the army in the field (`dep_k`, `MIN_MANPOWER_RATIO`) | covered (the ratio's denominator is a reading of the define; a live check confirms it) |
| A26 | Raid or operation short of equipment (`timed_activity_low_equipment`) | none | none | no route: no 1.20 trigger or variable reads a timed diplomatic activity's equipment share, and the save field for it is not known | gap (no route, round 2) |
| A27 | Focus blocked (`blocked_national_focus`) | live | wake | `focus_stall.py`: a per-country effect written with the plan (hooks.mod_files, `llmb_<TAG>_focus_progress.txt`) logs the running focus and its progress to the nearest 5% each game day (`focus_progress` ladder) -> wake when one focus stands at one step for 10 game days, with the focus, its progress and since when; cleared when it moves or another focus runs | covered: a focus of more than 200 days could read as stalled; a focus cancelled while stalled leaves no clear line (#964); live check 2026-12-27: the `fprog` line runs (108 lines in 15 min, GER_ascension_of_speer 0 to 60), no focus stood still 10 days so the wake is unseen live |
| A28 | Naval combat under way (`naval_combat`) | save | wake | `navy_page.detect` `naval_battle` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| A29 | Our ships spotted / enemy ships spotted (`is_spotting`) | save | wake | `navy_page` `enemy_fleet_spotted` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| A30 | We can invite a country to the faction (`faction_possible_invite`) | none | none | no route: the alert names countries we can invite (`ALERT_FACTION_POSSIBLE_INVITE_COUNTRY`). Which ones the game lists turns on its faction-invite acceptance, the engine's AI evaluation that G51 reads, so A30 waits on G51's route. Listing every country that passes `can_be_invited` would name countries the game leaves out | gap |
| A31 | We can take faction leadership (`faction_assume_leadership_possible`) | save | pull | `faction_detail.py` influence | partial |
| A32 | A member is near taking our leadership (`faction_member_near_assuming_leadership`) | save | pull | as A31 | partial |
| A33 | Expensive ships at low strength (`expensive_ships_low_str`) | save | pull | `air_navy.py` task forces | partial: no wake (#1165): "expensive" is `NAVY_EXPENSIVE_IC = 5500` (00_defines.lua NNavy), but the low-strength cut the alert uses is not a define (only `REPAIR_AND_RETURN_UNIT_DYING_STR = 0.2`, an AI repair rule), so the alert cannot be reproduced |
| A34 | Air wings in reserve unused (`air_reserve_unused`) | save | wake | `air_idle_alert.py` (#1165): planes in the stockpile (`production.equipments`, names with plane/airframe/fighter/bomber) where the last save had none wake the model with the strip's words and the save date | partial: save age (a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| A35 | Air wings unassigned (`air_wings_unassigned`) | save | wake | `air_idle_alert.py` (#1165): a wing newly with no mission or no region (as the air page's idle line) wakes the model with the strip's words, the wing and the save date | partial: save age (a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| A36 | Divisions not in an army (`unassigned_divisions`) | save | wake | `unassigned_alert.detect` (a tree detector, `alerts.run`): our divisions (`units.division`) that no army names (`theatres.theatre.orders_group.member.unit`) and the previous save did not have wake "Alert strip: Unassigned divisions: We have some divisions not assigned to any command group: N in no army (M new, at <provinces>)" (`alert_unassigned_divisions_instant`/`_delayed`), the save's date in the line; checked on the 1944-12 rig save (USA 19 of 227, JAP 18 of 268); `armies_view.py` view `armies` for the armies | partial: save age (the save's date is in the wake line; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| A37 | Naval battle results (`naval_battle_results`) | save | wake | `navy_page` `naval_battle`; live ship losses `an|navy|lost` wake | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); ship losses are also live (`an|navy|lost`) |
| A38 | Convoy raiding results (`naval_convoy_raiding_results`) | save | wake | `navy_page` `convoy_losses` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| A39 | Exiled units (`exiled_units`) | live | wake | `dlc_page` `exiled` | covered |
| A40 | Foreign influence: coup staged, party boosted against us (`external_influences`) | live | wake | `country_watch.py`: `is_target_of_coup` daily -> wake | partial: the coup only, not who stages it nor a party boost (no trigger names them), #935 |
| A41 | Lack of resources (`lack_of_resources`) | live | wake | daily `rs_<r>` (`resource@<r>`); live state line, `topbar_alerts.Watch` from `responder.line_alerts` (#832) per resource; Factories line "SHORT OF oil -12" | covered |
| A42 | Diplomatic actions paused (`paused_diplomatic_actions`) | live | wake | `diplo_paused.py`: the daily state line's `pp` under 1 with the improve-relations actions the newest save lists for the country (`improve_relation={ first=ME second=X }`) -> wake naming the countries and the save's date; cleared when political power is back or no action runs | partial: political power is live, the list of running actions is from the save (no trigger says an improve-relations action runs), so an action started since the save is not named (#965) |
| A43 | High resistance (`resistance`) | save | wake | `dlc_page` `resistance` | partial: monthly |
| A44 | Outdated equipment (`outdated_equipment`) | save | wake | `outdated_alert.detect` (a tree detector, `alerts.run`): a military or naval line of ours whose design (`equipment_variant_index`) has the game's own outdated mark (`obsolete=yes` on its top-level `equipments` entry: set by Decommission, `PRODUCTION_VARIANT_OBSOLETE_NO_DESC`, and by the game on older models) that the previous save did not have wakes "Alert strip: Outdated equipment in production: We are producing the following outdated equipment: <design (line, factories)>" (`alert_outdated_equipment_instant`/`_delayed`); checked on the 1944-12 rig save (GER: infantry_equipment_2 on 11 factories, Graf Zeppelin, Bismarck); found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: from the save, up to a month late where the strip is live; whether the strip also lists a line with no factories is not known, and the text says such a line is listed |
| A45 | Not training divisions (`not_training_divisions`) | save | pull | `training_view.py`: `alert_strip` "No Divisions in basic training: you are currently not training any new divisions" when no division is in training (#1139) | partial: save age (text tested, #1139) |
| A46 | Port strike results (`port_strike_results`) | none | none | - | gap |
| A47 | Autonomy gained or lost, ours or a subject's (`*_autonomy`) | live | wake | `autonomy_watch.py`: on_action written with the plan from the playset's `common/autonomous_states` (`on_subject_autonomy_level_change`, `has_autonomy_state` per state, either side a harness country) -> wake "Autonomy level changed: Slovakia, your subject, is now at level Reichskommissariat" or "... you are now German Reich's subject at level Puppet", names as the game gives them, the level by its English name | covered (#1052; live check open: the on_action has not run in a game since the level was added, and that has_autonomy_state already holds the new state when it fires is unseen) |
| A48 | Border conflict (`border_conflict`) | live | wake | `event_lines` `k=border_war` / `border_war_with` / `border_war_lost` (#836): daily look, a wake for the countries in it, World news for everyone | covered |
| A49 | At war (`is_at_war`) | live | push | war ledger (`war_ledger.py`) | covered |
| A50 | An ally pulls its expeditionaries (`ally_pulling_its_expeditionaries`) | live | wake | `country_watch.py`: `received_expeditionary_forces` per sender daily -> wake when a sender's forces are gone | partial: said when they have left, not when the recall starts, #935 |
| A51 | Not enough garrison (`not_enough_garrison`) | live | push | daily `gneed_k` (`garrison_manpower_need`) on the Factories line (#831) | partial: the need is pushed; the shortfall the alert names has no script variable |
| A52 | A doctrine can be unlocked (`doctrine_unlock`) | save | pull | view `officer_corps` (`country_screens.doctrine_unlock`): `alert_strip` "Doctrines available: you can unlock new doctrines: Mobile Infantry (50 army experience), ..." from the pools and the save's folders and tracks, conditions beyond always = yes marked not checked (#1139) | partial: save age (held doctrines); live check open: the save's empty-track layout (text tested, #1139) |
| A53 | Officer corps spirit or advisor available (`officer_corps`) | live | wake | `picks.py`: an officer-corps spirit (or advisor) that becomes available and affordable is a chat note "you can now take: spirit ..." and, at most once a game week, a wake "Alert strip: you can take something new (officer corps included): ..." | covered (#1110) |
| A54 | Raid available / launchable (`raid_available`, `raid_launchable`) | save | pull | `projects_raids.py` raids view: `alert_strip` "Raids available: the following raids can be created: ..." (a unit qualifies, command power and bomb in hand) and "Raids ready to launch: ..." (your raids in phase PREPARED) (#1139) | partial: save age; live check open: whether raid_available also needs a target in reach (text tested, #1139) |
| A55 | Raid detected against us (`raid_detected`) | save | wake | `projects_raids.detect_raids` (#855): raider, raid type, target | partial: save, up to a month old |
| A56 | Our raid completed (`raid_completed`) | save | wake | `projects_raids.detect_raids` (#855): type, target, outcome | partial: save, up to a month old |
| A57 | We got raided (`got_raided`) | save | wake | `projects_raids.detect_raids` (#855): target, type, outcome; raider only when detected | partial: save, up to a month old |
| A58 | Out of fuel: army, air, navy (`out_of_fuel`) | live | wake | daily `fuel_k`, `max_fuel_k`, `fuelr`; live state line, `topbar_alerts.Watch` from `responder.line_alerts` (#832): urgent at empty, a wake under 25% kept open until over 35% (`FUEL_PENALTY_START_RATIO` and buffer) | covered (the country's stock stands in for each army's) |
| A59 | Admiral missing at a naval HQ (`headquarter_admiral`) | save | wake | `hq_admiral_alert.detect` (a tree detector, `alerts.run`): a naval headquarters of ours without an admiral (`naval_headquarter_status.buildings` with no `navy_leader_building_module.character`) that the previous save did not have wakes "Alert strip: An admiral can be assigned to the naval headquarters: <province (state)>" (`alert_headquarter_admiral_instant`); view `naval_headquarters` (F31) lists them; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: save age (the save's date is in the wake line, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); live check open: no rig save has a headquarters without an admiral |
| A60 | Lack of power, energy (`lack_of_power`, Gotterdammerung) | live | wake | `country_watch.py`: `energy_ratio` daily -> wake under 100% and when it clears; energy on the Factories line | covered (rig drill 2026-12-27: the `cw` line expands live and the brief's Factories line read `energy 100% of demand (coal balance +181, 382 produced)`, then convoy danger 7%, mine danger 0%, trains 456; energy stayed at 100%, so the wake itself is test-only; owner to compare with the energy tooltip, #935) |
| A61 | Faction can pick a goal (`faction_can_select_goal`) | save | pull | `faction_detail.py` | partial |
| A62 | Imports not fulfilled (`TRADE_IMPORT_UNFULFILLED`) | save | pull | not read: the save has no trade-route block (only `next_trade_route_update_country_idx` and `cached_active_trade_route_count` at the top, and each country's `resources.imported` totals), checked on 1.20 saves of 1941-05, 1943-07, 1944-12; the documentation has `resource_imported` (totals) and no variable for what was requested (#1143) | partial: the save holds imports received, not the amounts requested; no documented script variable for them |
| A63 | Divisions without equipment (`DIVISION_NO_EQUIPMENT`) | live | push | weekly `equip` lines, INDEX "equipment short in the field" | covered |
| A64 | Operative ready to recruit (`OPERATIVE_READY_TO_RECRUIT`) | live | note | `spy_page` `operative_slot` | partial |
| A65 | No cipher being decrypted / enemy cipher broken (crypto) | live | wake | `spy_page` `cipher_decrypted` (`on_fully_decrypted_cipher`) | partial: idle decryption not alerted |
| A66 | Losing trains (`ALERT_LOSING_TRAINS`) | live | wake | `country_watch.py`: `num_equipment@train_equipment` daily -> wake when the count drops | covered (rig drill 2026-12-27: `trains=454` then `456` read live for GER; owner to compare with the logistics screen's train count, #935) |
| A67 | Diplomatic requests waiting (the request icon stack) | live | wake | answered requests live (#844: evt 60/61, `diplo` access/lend-lease/guarantee lines, `perception._granted`); pending ones `dlc_page` `proposal` when the count rises between saves; `proposals` view | partial: the game offers no hook for a refused request or for docking, air access and licence requests (no on_action in common/on_actions/_documentation.md); they are seen only in the save |
| A68 | Battle plans with no divisions assigned (`alert_battleplans_with_no_divs`, common/alerts.txt) | save | wake | `armies_view.detect_empty_plans` (a tree detector, `alerts.run`): a front or offensive of one of our armies with no division scheduled on it (`order_instance` without `scheduled_member`) wakes "Alert strip: Battle plans without divisions: <army>: <order> ..."; view `armies` lists them under `plans_without_divisions`. Fallback lines are left out (they hold no divisions until used: 18 of 18 on the 1944-12 rig save). No script trigger reads a battle plan, so the save is the only route; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: from the save, up to a month late where the icon is live |

## B. Popups, notifications and news (what the game interrupts the player with)

| # | Notification | Sensed | Reaches | Where | Status / notes |
|---|---|---|---|---|---|
| B1 | War declared on us | live | wake | evt 1, urgent lane | covered |
| B2 | Wars declared between others (interest tags) | live | wake | evt 1/21, world news | covered |
| B3 | A country capitulates | live | wake | evt 2 | covered |
| B4 | State lost / taken (ours, interest tags) | live | wake | `ctl` lines `perception.py:620-805` | covered |
| B5 | Core state lost | live | wake | evt 27 urgent | covered |
| B6 | Enemy naval landing / paradrop in our state | live | wake | evt 30/32 urgent | covered |
| B7 | Nuclear bomb dropped | live | wake | `perception._event` evt 36 with dropper, state, owner, controller (`nuclear.py`, #818): urgent on us or an ally, wake in our wars or by an ally, a note and a World news line between others (#937) | covered (#818, #937) |
| B8 | Peace conference opens / ends | live | push | evt 34/35/39, world news; contents save only (`peace.py`) | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) for the contents; the conference opening and ending are live |
| B9 | Annexed, puppeted, faction joined / left / created | live | wake | evt 23/24/25, `diplo` lines | covered |
| B10 | Guarantee, NAP, access, lend-lease made | live | push | `mod/.../llm_bridge_world.txt:214-327`, world news | covered |
| B11 | Government changed (party, coup, exile) | live | wake | evt 38, `dlc` coup/exiled | covered |
| B12 | Civil war breaks out | live | wake | `event_lines` `k=civil_war` (#836): daily look for `has_civil_war`, World news for everyone, a wake for its own country and its interest | covered |
| B13 | Focus completed | live | push | probe lines, `logtail` focus_complete | covered |
| B14 | Research completed | live | push | state-line counter `techs` | covered |
| B15 | Construction completed | live | push | state-line counters `built_*` ("construction complete: 1 civilian factory"); `construction_watch.py`: on a day the `total_constructed_*` counters moved, each owned state's levels against the kept ones (on_action written with the plan) -> note "Construction complete: civilian factory in Brandenburg (now 5)" | covered (#1125; live check open: the line has not run in a game yet) |
| B16 | Division deployed / ship or wing delivered | live | note | `country_watch.py`: `num_divisions`, `num_ships` daily -> a note when either rises; `wing_watch.py`: `num_deployed_planes` daily (on_action written with the plan) -> note "100 planes delivered to the air force (now 1,250 deployed)" | partial: a note, not the popup's wake; wings delivered read since #1110, live check open |
| B17 | Our units encircled | save | wake | `front_alerts` `pocket_forming` (save) | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); cut off is the harness's reading (no land path to the capital or a naval base), not the game's own encirclement flag |
| B18 | Land battle won / lost, casualties | live | wake | `event_lines` `k=battle` (#830): each result a note and own World news line, a lost naval battle or three land losses in a day wake; casualties per battle not read | partial: the game offers no hook for a battle's casualties, enemy or place (on_army_leader_won_combat / _lost_combat scope only the leader, common/on_actions/_documentation.md:78-81); per-battle casualties stay unread |
| B19 | General gains a trait, promotion, ace born | live | note | `event_lines` `k=level_up` and `k=ace` (#837): skill levels and aces born or killed live; a trait gained has no hook and stays `officer_view.py` (save) | partial |
| B20 | Our operative captured / killed / operation done | live | wake | `spy_page` (spy on_actions) | covered |
| B21 | Enemy operative caught in our country | live | wake | evt 37, `spy_page` | covered |
| B22 | We are strategically bombed | live | wake | `bomb_alerts` (#829) names the state and the damaged buildings; `air_page` `enemy_air_mission` (save); live war-support malus `wsb` pushed | covered (#829) |
| B23 | Event popup for our country (title, text, options) | live | push | `event_steer` `evopen` lines, INDEX strip; `look event`: each option with what its tooltip says it does, without `hidden_effect` or `ai_chance`, and only events the country can meet (`effect_words.py`, #1314) | covered |
| B24 | News events (world news) | live | push | `world_news.py` | covered |
| B25 | Incoming request: faction invite, access, call to arms, lend-lease, peace / surrender offer | live | wake | evt 60 `on_offer_join_faction`, evt 61 `on_call_allies`, `diplo` access/lend-lease/guarantee lines, `perception._event` / `_granted` (#844): who asked, answered or not, the lever | partial: the game offers no hook for peace or surrender offers or for a refused request (no on_action in common/on_actions/_documentation.md); they are seen only in the save. Seen live 2026-12-27: evt 60 fires at the offer (GER to BUL, keyed `offer`) and evt 61 at calls the game's AI made for GER (SPR, D04); both woke the LLM (#844). A forced `add_to_faction = SWE` posted before launch logged evt 60 (GER, SWE) then evt 61 the next day: the hook fires on add_to_faction too |
| B26 | Election held | live | wake | `event_lines` `k=election` (#836, `on_new_term_election`); the result is the party line | covered |
| B27 | Special project finished, MIO trait unlocked | live | wake | `event_lines` `k=project_done` (#837, `on_project_completion`, the project named); a MIO trait unlocked stays `dlc_page` (save) | partial |
| B28 | Balance of power range entered | live | wake | `dlc` `k=bop` | covered |
| B29 | Volunteers sent / recalled | live | wake | dlc volunteers | covered |
| B30 | World tension changes | live | pull | weekly `tension` line, tension view | partial |
| B31 | Our general wounded, ill, captured or released; an enemy general captured (notification centre, captured generals window) | live | wake | `generals_watch.py`: mod `llm_bridge_generals.txt` daily (`gn` per army leader with the `wounded` or `sick` trait or `is_general_captured`, `gnby` per captor from `has_any_general_captured_by`, `gncap` for enemy generals we hold) -> `responder.line_alerts` wakes: wounded, fallen ill, captured (captor named when it settles), released, an enemy general captured (named only when no other country holds that country's generals); recovery as a note; the captured generals window as view `captured_generals`; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | covered (live check open: the effect has not run in a game yet; whether a captured general is still in its owner's `every_army_leader` and `[THIS.GetName]` expands there is unseen) |
| B32 | Doctrine milestone or mastery reward unlocked (notification) | live | wake | `doctrine_watch.py`: mod `llm_bridge_doctrines.txt` daily (generated from `common/doctrines` by `doctrine_watch.static_text`: the mastery level reached per subdoctrine by nested `has_mastery_level`, 95 subdoctrines and 474 rewards in 1.20, and `has_completed_track` for the 14 tracks) -> `responder.line_alerts` wakes "Notification: Mastery Reward Unlocked: <subdoctrine> reward N of M" and "Notification: Doctrine Milestone Unlocked: the <track> track is complete"; the first reading after a load is the baseline; the mastery itself stays in view `officer_corps` (G18); found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | covered; live check 2026-12-27 (drill6): 1,269 `dm` lines in 15 min, every level a number; dive bombers 1 to 2 on 1942-07-21 woke the model the next day, Concentrated Drops 1 to 2 reached the planner as "Notification: Mastery Reward Unlocked: Concentrated Drops reward 2 of 5" (#993); owner screen check: that the level steps the same day the in-game notification comes |
| B33 | A focus completed for us by another country (`notifications/externally_completed_focus.gui`) | live | wake | `focus_external.py`: mod `llm_bridge_b33_focus_done.txt` (generated with the probe from the playset's focus trees by `modgen.write_probe`) counts our completed focuses daily and logs them all when the count moved; `responder.line_alerts` wakes "Notification: Focus completed for us: <focus>, without our own focus work" for a new one that was not the focus the probe saw us working on; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: the originator the notification names is not read (no trigger gives it), a focus our own event completed reads the same, and the first change after a harness start is its baseline (live check open) |
| B34 | Special project facility captured (`popupwindow.gui facility_captured_popup_window`) | live | wake | `facility_watch.py`: mod on_action `llm_bridge_facility_on_actions.txt` (`on_state_control_changed` when a harness country is the new or old controller; `any_province_building_level` for the four facility buildings in the state) -> `responder.line_alerts` wakes "Popup: Facility Captured in <state>: <TAG> took our <facility>" or "Popup: Captured <facility> in <state> from <TAG>"; a flip between two other countries says nothing; G26 lists the facilities; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: the prototype progress lost (the popup's `$LOST_PROGRESS$`) is not read, no script value gives it; live check 2026-12-27 (drill6): inbox flips of Moscow (219, land) and Vorpommern (62, air) and a real SOV capture of Brandenburg (64, land) each logged a `fac` line with the right building and woke GER's planner with the popup text (#994); the popup itself is unseen |

## C. Top bar

| # | Item | Sensed | Reaches | Where | Status / notes |
|---|---|---|---|---|---|
| C1 | Political power and daily gain | live | push | state line `pp`, `ppg`; `observation/render._pp_detail` | covered (no gain breakdown) |
| C2 | Political power gain breakdown (tooltip) | live | pull | the totals behind the tooltip: `political_power_gain`, `political_power_factor` (view `modifiers`, `country_screens.py`), the daily gain `ppg` on the state line; the list of sources (laws, spirits, dynamic modifiers, advisor and leader traits) rebuilt from the save and the playset's files, shown only when it adds up to the live total within 0.002, otherwise the total marked incomplete with the unexplained part (`pp_sources.py`, #1135) | partial: save age (the sources are the save's holdings); live check open: does `modifier@political_power_gain` add up to them |
| C3 | Stability, war support | live | push | state line | covered |
| C4 | Stability breakdown | live | pull | the totals behind the tooltip: `stability_factor`, `stability_weekly`, `party_popularity_stability_factor` (view `modifiers`); the list of sources rebuilt and gated as for C2 (`pp_sources.py`, #1135) | partial: save age (the sources are the save's holdings); live check open: does `modifier@stability_factor` add up to them |
| C5 | War support breakdown | live | push | `wsb`, `wsc`, `wsv` (`render._ws_detail`) | partial: maluses only (text tested, #1110) |
| C6 | Manpower and its breakdown | live | push | `mpf_k`, `mp_k`, `mpdep_k`, `dep_k` | covered |
| C7 | Factories civ / mil / dock | live | push | state line | covered |
| C8 | Civilian factory use (consumer goods, trade, construction, free) | live | push | Factories line: free (`avail_civ`) and free for a new construction (`civp`) (#831) | partial: consumer goods and the trade split have no script variable |
| C9 | Fuel stock, capacity, gain | live | push | Factories line "fuel Nk of Mk (r%, +x.xk/day)" from `fuel_k`, `max_fuel_k`, `fuelr` (#831); the economy look adds the fuel the oil left after use gives, from the defines, before modifiers (`fuel_link.py`, #1317) | covered |
| C10 | Command power and daily gain | live | push | Factories line "command power N (+x/day)" from `cp`, `cpg` (`command_power_daily`) (#831) | covered |
| C11 | Army, navy, air experience | live | push | Factories line "experience army, navy, air" from `xpa`, `xpn`, `xpr` (#831) | covered |
| C12 | Convoys | live | push | Factories line "convoys N" from `convoys` (#831) | covered |
| C13 | Nuclear bombs held | save | pull | `projects_raids.py` nukes view | partial: save age (text tested, #1128) |
| C14 | World tension | live | push | Factories line "world tension N%" from daily `tension` (`global.threat`) (#831) | covered |
| C15 | Date and speed | live | push | INDEX header | covered |
| C16 | Resource shortfall icon | live | wake | as A41 | covered |
| C17 | Casualties (ledger shortcut) | live | push | Factories line "casualties Nk" from `cas_k` (#831) | covered |

## D. Map, tooltips: own country and the world map

| # | Item | Sensed | Reaches | Where | Status / notes |
|---|---|---|---|---|---|
| D1 | Owner and controller of any state | live | pull | `ctl` lines, `look view=now id=map`, `world_sight` | covered |
| D2 | Terrain per province | files | pull | `mapdata`, `look view=state` | covered |
| D3 | Rivers and strait crossings | files | pull | `rivers.py` in `odds`: each approach's river crossing (small or large, for how many divisions) in the attack odds brief and view, and "every approach crosses a river" | partial: rivers in the attack odds only, no straits (text tested, #1110) |
| D4 | State modifiers (own states) | save | push | `state_modifiers.py`: view `state` (name, effects, days left, scope) and the brief line "State modifiers since the previous save" (own and border states, every prompt) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| D5 | State category, building slots (own) | save | pull | `production._state_line` | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| D6 | Cores and claims | save | pull | `diplomacy_claims.py` | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| D7 | Demilitarised zone | save | push | `state_facts.py`: the save's `demilitarized` per state; the header lists the demilitarised zones on the map, view `state` says it per state | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| D8 | Victory points | save | pull | `world_full.view_occupation` | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); own victory points held and lost |
| D9 | Resources per state (own) | live | pull | sights `r_*` (`resource@`), `world_sight._state_row`; save construction view | covered (#829) |
| D10 | Population / manpower per state | live | pull | sights `pop_k` | covered |
| D11 | Infrastructure, railways, hubs | live | pull | sights `infra`, `rail`, `hub` | covered |
| D12 | Supply map: supply per province, hub flow | none | none | no route: no state or province supply variable in 1.20 (`num_of_supply_nodes` is a country count) and the save keeps no supply per province; `supply.py` stays a rail estimate. Command-DLL memory is the only route left (not built) Static work, unverified and not wired: [supply-memory.md](supply-memory.md) | gap (no route, round 2) |
| D13 | Weather: mud, snow, rain, storms, temperature | save | pull | `world_public.weather_view` | partial: monthly; night none |
| D14 | Forts and coastal forts | live | pull | sights `fort`, `cfort` | covered |
| D15 | Air superiority per strategic region (game's figure) | save | pull | `airsup.py` estimate | partial: not the game's number |
| D16 | Naval dominance per sea region | live | wake | `an|navy|ctl` for watched regions only (`navy_page.py:315`) | partial |
| D17 | Sea danger, mines, convoy routes | live | push | `country_watch.py`: `convoy_threat`, `mine_threat` daily on the Factories line | partial: country-wide danger, not per sea region; convoy routes not read, #935 |
| D18 | Radar coverage, AA | live | pull | building levels only | partial |
| D19 | Enemy divisions spotted by recon, radar, allies | none | none | no route without over-sight: the save gives every foreign division's province but not what recon, radar or allies reveal; `micro/foe_sight.py` (#840) gates by adjacency only, which shows less, not this | gap (no route, round 2) |
| D20 | Strategic bombing damage on our states | live | wake | daily `bomb` lines (`mod/.../llm_bridge_bombing.txt`), `bomb_alerts.BombWatch` via `responder.line_alerts`; sights `*_d` | covered (#829): wakes when a state's damage rises, names the state and the damaged buildings |
| D21 | Resistance and compliance of our occupied states | live | pull | sights `res`, `comp` (controller only) | covered |
| D22 | Operative networks per state | save | pull | `world_full.read_networks` | partial: per country, not per state; save age (text tested, #1128) |
| D23 | Strategic locations: the province icon and the building limits they raise | files | pull | `strategic_locations.py` view `strategic_locations`: each location (natural harbour, defensive chokepoint, defensible coastline, favourable approach) with its province, state and the max building levels it raises, from `common/strategic_locations` and the states' `strategic_province_location` in `history/states` (24 in 15 states in 1.20; no vanilla event or focus adds one later, so the files are the map); the icon is on every province, so no fog applies; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | covered |
| D24 | Allied battle plans on the map (the allied plans toggle) | save | pull | `armies_view.py` view `allied_plans`: each faction partner's front lines, offensive arrows and fallback lines from its `theatres` in the save, whom they face and the states they run between; no army names, commanders or division counts (the toggle draws lines), a country outside the faction refused; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |

## E. Other countries' states, as the map and intel views show them (owner priority)

| # | Item | Sensed | Reaches | Where | Status / notes |
|---|---|---|---|---|---|
| E1 | Owner, controller, cores | live | pull | sights | covered |
| E2 | Building levels: factories, dockyards, infra, air base, AA, radar, hub, rail, port, forts | live | pull | sights `civ` ... `port` | covered |
| E3 | Bombing damage to those buildings (damaged levels) | live | pull | sights `civ_d` ... `radar_d` (`damaged_building_level@`), `world_sight._state_row` `damaged` | covered (#829) |
| E4 | Fallout and nuke damage | save | pull | what a bomb does (`nuclear.EFFECT`, in the alert text) and the states struck, read from the save on the nuclear page (#818); fallout days per state are a state modifier in view `state` (#824) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); the damage is the game's rule (nuclear.EFFECT), not per-state figures |
| E5 | State modifiers | save | pull | `state_modifiers.py`: view `state` for any state (dynamic and scripted modifiers; another country's resistance and intel networks hidden); border states in the brief line | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); another country's resistance and intel networks hidden, as on its state view |
| E6 | Resistance and compliance of states others occupy | live | pull | sights `res`, `comp` for every state; shown where the controller is not the owner | covered (#829) |
| E7 | Resources a foreign state produces | live | pull | sights `r_*` (`resource@`) | covered (#829) |
| E8 | State category and building slots of a foreign state | save | pull | `state_facts.py`: view `state` for any state: `state_category`, slots from `common/state_category` + `extra_shared_slots`, used by `shares_slots` buildings | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); slots added by technology and laws are not in the state block (#939) |
| E9 | Divisions in a foreign state | live | pull | sights `foe`, `other`, cut by `micro/foe_sight.fog_count` (#1150): in a state we control, the count; in an enemy state next to ours, the live border count (`divisions_in_border_state` per state of ours beside it, llm_bridge_border_count.txt), one number or a range; else a save read at most 3 game days old, the intel range, or "present" with no number | partial: the border count is not yet checked live (RIG_QUEUE P11); a state that borders only an ally's line, and recon, radar and allies' sight, are not added (D19) |
| E10 | Supply in a foreign state | none | none | no route: as D12, no supply figure per state for any country Static work, unverified and not wired: [supply-memory.md](supply-memory.md) | gap (no route, round 2) |
| E11 | Weather in a foreign state | save | pull | weather view | partial |
| E12 | Victory points of a foreign state | save | pull | map, occupation view | partial |
| E13 | Population | live | pull | sights `pop_k` | covered |
| E14 | Country intel ledger (army, navy, air, civilian percent) | live | pull | weekly `intelb`, `you/intel.md`, `fog.py` | covered |
| E15 | Foreign country numbers at intel level (factories, divisions, manpower, stability, war support) | live | pull | `sightc` through `fog.show` | covered |

## F. Units, battles, air, navy, logistics

| # | Item | Sensed | Reaches | Where | Status / notes |
|---|---|---|---|---|---|
| F1 | Own divisions: org, strength, supply, entrenchment, XP, equipment | save | pull | `condition.py`, divisions view | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); organisation and strength shares are estimates against the template (the divisions view says so) |
| F2 | Own divisions weak or low org now | live | pull | sights `own_weak`, `own_org` | covered |
| F3 | Training and deployment queue | save | pull | `training_view.py` | partial: save age (text tested, #1128) |
| F4 | Armies, army groups, commanders, orders | save | pull | `armies_view.py` | partial |
| F5 | Planning bonus per army | live | push | `army_cards.py`: mod `llm_bridge_armies_live.txt` (on_daily, every army leader) -> view `army_cards`; the war block of every prompt names each army in combat with its planning | covered (rig drill 2026-12-27: the `al` lines expand live, names included, e.g. `name=Walther Nehring` with `ent=0.59207`; kind is 1 or 2, #838) |
| F6 | Average entrenchment, combat progress, acclimatisation per army | live | push | `army_cards.py` as F5: entrenchment, combat progress (attack/defence), acclimatisation in view `army_cards`; entrenchment and combat progress in the war block | covered (rig drill 2026-12-27: the `al` lines expand live, names included, e.g. `name=Walther Nehring` with `ent=0.59207`; kind is 1 or 2, #838) |
| F7 | Encirclement and pockets | save | wake | `front_alerts` `pocket_forming` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); cut off is the harness's reading, as B17 |
| F8 | Battles in progress | save | pull | `battles.py` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); who is winning is an estimate (battles.py), not the game's progress bar |
| F9 | Battle odds, width, tactics, terrain and river penalties | save | pull | `frontodds.py` estimate | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); the odds are the harness's estimate (frontodds.py), not the game's combat figures |
| F10 | Battle results and casualties per battle | live | push | `event_lines` `k=battle` (#830): won/lost per general and admiral in the World news; no enemy, place or casualties (the hooks scope neither) | partial: the game offers no hook for a battle's enemy, place or casualties (the combat on_actions scope only the leader, common/on_actions/_documentation.md:78-81) |
| F11 | Retreat, overrun | none | none | no route: 1.20 has no on_action or trigger for a division retreating or being overrun (common/on_actions/_documentation.md, triggers_documentation.md) | gap (no route, round 2) |
| F12 | Railway guns | save | pull | railway_guns view | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| F13 | Air wings by region and mission, efficiency | save | pull | `air_navy.py` / `air_page.py`: air.md lists own wings by strategic region with planes, type, mission and mission efficiency ("Karelia (33): 100 fighter air superiority (1 wing at 80% efficiency)"), idle planes, bases against capacity | partial: save age (text tested, #1110) |
| F14 | Plane losses | live | wake | `an | air | lost`, `air_page.LossTally` | partial: where the planes were lost is save-only (not live-readable, #1051) |
| F15 | Enemy air missions over us | save | wake | `air_page` `enemy_air_mission` | partial |
| F16 | Aces | save | pull | `read_aces` | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); own aces only, as the air screen shows |
| F17 | Fleets and task forces, missions | save | pull | `air_navy.py:792` | partial |
| F18 | Ships lost | live | wake | `an|navy|lost` | covered |
| F19 | Convoys sunk | save | wake | `navy_page` `convoy_losses` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| F20 | Enemy fleets spotted | save | pull | `air_navy` spotted | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| F21 | Mines | live | push | `country_watch.py`: `has_mined` ours on each enemy's coast and each enemy's on ours, at-least ladders, on the Factories line | partial: per country in steps, not per sea region, #935 |
| F22 | Trucks have / wanted | save | pull | supply view | partial: save age (text tested, #1128) |
| F23 | Trains have / wanted | live | push | `country_watch.py`: the cw line's `trains` (num_equipment@train_equipment) and `trainsw`, the trains needed (`get_supply_vehicles_temp = { type = train need = yes }` in a limit, triggers_documentation.md:3016), on the brief's Factories line as "trains 410 of 520 needed" (#1143). The save holds the stock but not the trains needed (supply_system_2 keeps wanted_supply_trucks only; checked on 1.20 saves of 1941-05, 1943-07, 1944-12) | partial: live check open: trainsw from a trigger in a limit, not yet read in a running game |
| F24 | Supply hubs, out-of-supply divisions | save | pull | supply view | partial |
| F25 | Convoy use for supply and trade | none | none | no route: 1.20 reads convoys owned (`num_of_convoys`, the top bar) and `convoy_threat` (D17), not convoys used for supply or trade | gap (no route, round 2) |
| F26 | Air results per strategic region: damage done to divisions, trains, buildings, ships, and damage taken | none | none | no route built: no trigger or variable reads a strategic region's air results (the STRATEGIC_REGION scope has only hidden_trigger and meta_trigger); the save keeps them per country under `strategic_air.<TAG>.history.<region>.history_queue` as unlabelled 89-number records, monthly (12) and yearly (5) only, while the screen shows the last sortie and the last day; decoding the 89 fields against `AIR_VIEW_DAMAGE_*` needs a rig comparison with the strategic air view, and guessed fields would show the model wrong numbers; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | gap (no route without a rig decode of the save's air history) |
| F27 | Division templates: composition and the designer's numbers (width, attack, defence, org, speed, cost) | save | pull | `template_designer.py` view `templates_detail` (the save's templates with the unit and equipment files); no row listed it before; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: from the save, up to a month old |
| F28 | Army HQs: templates, which armies have one deployed, an HQ in combat | none | none | gated: every headquarters unit has `required_dlc = { "Thunder at Our Gates" }` (common/units/hq_support.txt:32, 18 units), which this install does not own, so no army here can have one; for an owner of that DLC the harness has no route yet: no trigger, effect or variable reads an army HQ, the command DLL reads none, and no rig save has one deployed (`countryofficercorpview.gui armyhqtemplatewindow`, `ARMY_HQ_*`); found by the completeness audit ([perception-completeness.md](perception-completeness.md)), gate checked for #1033, issue #996 | not applicable on this install (Thunder at Our Gates is not owned); not supported by the harness for an owner of that DLC |
| F29 | Field officers, division medals and citations | save | pull | `division_honours.py` view `division_honours`: per division the medals granted (name from `unit_medals_l_english.yml`, date, the operation or army) from `units.division[].army_history.unit_medals.history.history_queue` and the field officer's experience (`held_officer.experience`), the division named as the game names it; another country refused; checked on the 1944-12 rig save (ENG: 130 divisions listed); found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); citations earned but not yet granted are not read |
| F30 | Active general abilities (command power abilities, shown on the unit counters) | none | none | no route: no trigger reads an active ability (`has_ability` is an unlocked one: vanilla's own `allowed = { has_ability = siege_artillery }`, common/abilities/generic_leader_abilities.txt:168), no variable counts them, and the save keeps no ability state on a unit leader (no `abilit*` key in the 1944-12 rig save); only a command-DLL memory read would see them; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | gap (no route without a new DLL read) |
| F31 | Naval headquarters: location, range, the task forces they cover (No Compromise, No Surrender) | save | pull | `naval_hq.py` view `naval_headquarters`: our headquarters from `naval_headquarter_status` (province, state, region), the admiral (`air_navy.read_admirals`), the task forces whose `naval_headquarter` names it, and the reach (its region and two rings, NAVAL_HEADQUARTER_ADJACENCY = 2); another country's roster refused; A59 is the missing-admiral alert; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| F32 | Ship repair queue and repair priority | save | pull | `naval_hq.py` view `ship_repairs`: each naval base's dockyard repair priority (NAVY_DOCKYARD_REPAIR_POLICY_0..3; a base the save writes without one is on the default, which the save does not name) and the ships repairing there with class, task force and strength (`strategic_navy.naval_base.<province>.ships_in_repair`); ship names are not read; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); the default priority and ship names are not read |
| F33 | Task force orders: engagement rule, repair rule, carrier defensive stance | save | pull | `fleet_details.py` view `task_force_orders`: each of our task forces with its fleet, ship count, mission and engagement rule (`mission.navy_engagement_rule` 0..4 as the engagement button's five settings, `SHIP_ENGAGEMENT_BUTTON_AGGRESSIVENESS_1..5`); another country refused; as the game names them: (`NAVY_CARRIER_DEFENSIVE_STANCE`, localisation/english/core_l_english.yml:1555), (`CARRIER_OFFENSIVE_STANCE_DEFAULT_INDEX`, common/defines/00_defines.lua:1555); found against the 1.20.2.1 install (#1033) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); the repair rule (`repair_mode` holds 0, 3 and 5 on the 1944-12 rig save against the button's four levels) and the carrier defensive stance (not in the save) are not read |
| F34 | Pride of the fleet: which ship, and when the last one was lost | save | pull | `fleet_details.py` view `pride_of_the_fleet`: the ship (`pride_of_the_fleet`), its class, design and task force, and when the last one was lost (`pride_of_the_fleet_date_lost`); checked on the 1944-12 rig save (GER: the Graf Zeppelin carrier, the last lost 1942.11.24); as the game names them: (`PRIDE_OF_THE_FLEET_COUNTRY_BONUS`, localisation/english/unit_l_english.yml:178); found against the 1.20.2.1 install (#1033) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); the ship's own name is not read (the save holds a name list and an order, not the name) |
| F35 | Ship captains and their medals (Thunder at Our Gates) | none | none | the pack's own description sells them (`DLC_DESCRIPTION_dlc052`, localisation/english/subscription_l_english.yml:116) and the gate is in the engine, not in script; the harness does not read or award them for an owner of that DLC; found against the 1.20.2.1 install (#1033) | not applicable on this install (Thunder at Our Gates is not owned); not supported by the harness for an owner of that DLC |
| F36 | Saved task force compositions | none | none | no route found: the 1944-12 rig save has only the AI's `ai_taskforce_composition`, and none of the rig saves had a player's template to look for (`TASK_FORCE_COMPOSITION_*`, localisation/english/unit_l_english.yml:134); found against the 1.20.2.1 install (#1033) | gap (needs a rig save with a saved composition) |
| F37 | Ship refits under way: the ship, the design it is getting, progress | save | pull | `fleet_details.py` view `task_force_orders`, `refits`: each ship detached to refit (`detached_activity` moving_to_refit or refitting), named by its detached task force, the design it is getting (`refit_equipment_variant`) and the progress of its refit line (`refit_production_line`: produced of cost); checked on the 1944-12 rig save (CAN: HMCS St. Laurent to Basic Destroyer, 87%); as the game names them: (`NAVY_REFIT_PROGRESS_LIST_ENTRY`, localisation/english/core_l_english.yml:1500); found against the 1.20.2.1 install (#1033) | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |

## G. Screens

| # | Item | Sensed | Reaches | Where | Status / notes |
|---|---|---|---|---|---|
| G1 | Ruling party, popularities, elections | live | wake | `party_watch.py`: mod `llm_bridge_party_watch.txt` `pw` (party_popularity_100 per ideology, has_government, days_until_next_election) daily on change for majors, neighbours, enemies and faction members -> view `parties` with next election date; wake (major) or note on a government change, a non-ruling party past 50%, an election; other countries from the save via `world_full.read_politics` (view `politics`). Fog: none, the pie and ruling party show at any intel (INTEL_TO_SHOW_IDEAS 0) | partial: four vanilla ideologies only; countries outside the watch list are monthly from the save; countries are named as the game names them (#1007); live check 2026-12-27: 128 `pw` lines in 15 min, Italy's government change woke GER's planner; drill6: `name=` expands ("German Reich", "United Kingdom", none unexpanded in 129 lines); the 50% and election alerts and a named alert text are unseen live |
| G2 | Laws in force | save | pull | `read_politics` | partial: save age (text tested, #1128) |
| G3 | Laws that can be taken, with costs | live | pull | `picks.py` view `picks`: every law by category with cost, effects, held / can take / not enough to pay / greyed out with what it needs | covered (rig drill 2026-12-27: the `pick` law lines and `pickend` expand live; owner to compare with the politics screen, #851; costs are base costs, no cost_factor) |
| G4 | Advisors hired, with traits | save | pull | `leader_info.py` | partial: save age (text tested, #1128) |
| G5 | Advisors that can be hired, with costs | live | pull | `picks.py` view `picks`: advisors by slot with cost, traits and state | covered (live check open, #851; costs are base costs, no cost_factor) |
| G6 | National spirits, effects, days left | save | pull | `spirits.py` | partial: save age (text tested, #1128) |
| G7 | Country leader and traits | save | pull | `leader_info.py` | partial: save age (text tested, #1128) |
| G8 | Balance of power value, range, trend | live | wake | probe, `dlc_page` | covered |
| G9 | Country modifier totals (tooltip sums) | live | pull | `country_screens.py`: mod `llm_bridge_screens_live.txt` (`modifier@` by category, daily) -> view `modifiers` | covered (rig drill 2026-12-27: the `cmod` totals expand live, e.g. `political_power_gain` under `cat=politics`; owner to compare with the tooltips, #847) |
| G10 | Focus current, progress, days left | live | push | probe (which focus runs) and focus_stall.py's daily `fprog` line (progress to the nearest 5%), read by `adapters/logtail.py` into `raw.focus_progress`; now.md "Focus: GER_oil (about 35% done, 46d left)", days left from today's progress and the tree's cost (`env._focus_left`) | covered (#1110; days left at base speed: focus-speed modifiers are not applied) |
| G11 | Focus tree, exclusives, bypass, rewards | files | pull | `focus_info.py`, `focus_bypass.py` | covered |
| G12 | Continuous focuses | live | pull | surface probe | partial: no text test |
| G13 | Decisions available now with cost | live | pull | `surface_page.py` | covered |
| G14 | Timed decisions and missions, days left | save | wake | `missions.py`, `dlc_page` | partial: save age (text tested, #1128) |
| G15 | Research slots and progress | live | push | probe, `rslots` | covered |
| G16 | Research days left | save | push | `country_screens.py` view `research_slots`; brief line with days left per slot | partial: from the save, an estimate at the save's points a day |
| G17 | Research bonuses, doctrines, mastery | save | pull | `tech_view.py` (`tech id=` also says what a technology does and names what it unlocks, base stats for non-modular equipment, #1315), `read_doctrines`; view `doctrines` (`doctrine_view.py`, #1318): each folder's grand doctrines and each track's sub-doctrines the screen lists (visible tag and DLC tests applied), with experience cost, effects in words, milestones and mastery rewards with the mastery each needs, held ones with their mastery; cost reductions not applied | partial: save age (text tested, #1128) |
| G18 | Officer corps spirits | live | pull | `country_screens.py` view `officer_corps` (experience live, doctrines and mastery from the save, spirits); spirits held or takeable live in view `picks` | partial: doctrines and mastery from the save |
| G19 | Generals and admirals with traits | save | pull | `officer_view.py` | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| G20 | Production lines, efficiency, output, licences | save | pull | `production.py` | partial: save age (text tested, #1128) |
| G21 | Stockpile and equipment needed | live | push | weekly `equip` | covered |
| G22 | Resources produced, imported, exported | live | pull | weekly `res` (six resources); view `trade` (every resource: produced, imported, exported, needed, balance, who sells what is short, #1244) | partial: the view is save age |
| G23 | Trade routes, who buys from us | save | pull | `world_file` trade routes; view `trade` (deals both ways, land or sea, convoys, #1244) | partial: save age (text tested, #1128) |
| G24 | International market contracts | save | note | `dlc/market.md`, `dlc_page` market | partial: save age (text tested, #1128) |
| G25 | MIOs: size, funds, traits | save | pull | `mio.py` | partial: save age (text tested, #1128) |
| G26 | Special projects, scientists | save | pull | `projects_raids.py` | partial: save age (text tested, #1128) |
| G27 | Construction queue and progress | save | pull | `production.py:152` (`construction id=<building>`: what a level gives and costs, its tooltip, #1316) | partial: save age (text tested, #1128) |
| G28 | Energy and coal (Gotterdammerung) | live | push | `country_watch.py`: `energy_ratio`, `resource@coal`, `resource_produced@coal` daily on the Factories line | covered (rig drill 2026-12-27: energy and coal on the brief's Factories line, read live, #935) |
| G29 | Opinion and its modifiers | save | pull | `world_extras_view.py` opinions | partial |
| G30 | Guarantees, NAP, access, lend-lease of any country | live | push | `diplo` lines, world news; save `public` view | covered |
| G31 | Docking rights, licences, embargoes | save | pull | `world_public.py:45-51` | partial: save age (the save's date is on every look, #1140; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| G32 | Truces | save | pull | `world_public.py:313` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| G33 | War goals held and justified | save | pull | `diplomacy_claims.py`; a war goal expiring unused wakes live (`event_lines` `k=wargoal_expired`, #836) | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live); justifications under way are live from game.log, and an unused war goal expiring wakes live |
| G34 | Justification days left | none | none | no route: `is_justifying_wargoal_against` answers yes or no; no variable or save field holds the days left | gap (no route, round 2) |
| G35 | Puppets, autonomy | live | wake | `dlc` autonomy | covered |
| G36 | Collaboration government | save | pull | `dlc/occupation.md` | partial |
| G37 | Attaches sent and received | live | note | `country_screens.py`: `has_attache_from` both ways, daily -> view `attaches`; a chat note when one arrives or goes | covered (live check open, #847) |
| G38 | Wars, participants | live | push | war ledger | covered |
| G39 | War score and its parts | save | pull | `world_full._war_item` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| G40 | Surrender progress, own and enemies | live | push | `surr`, INDEX strip | covered |
| G41 | Peace conference contents | save | pull | `peace.py` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| G42 | Conditional surrender options | live | pull | `surrender.py` | covered |
| G43 | Faction members, influence, initiative, goals, rules | save | pull | `faction_detail.py` | partial: save age (the save's date is on every look and every wake line, #1130; a fresh save within a game week only with --fresh-save on, never yet run in a real game: depends on #1199, unproven live) |
| G44 | Intel agency, operatives, operations, ciphers | save | pull | `espionage.py` | partial |
| G45 | Occupation laws, resistance, garrisons | save | pull | `world_full.py:1184` | partial |
| G46 | Government in exile | live | wake | `dlc` exile lines | covered |
| G47 | Statistics: casualties by war and enemy | save | pull | war casualties | partial |
| G48 | Statistics: production and losses compared | live | pull | `country_watch.py` view `production_totals` (`total_equipment_produced_*`, weekly) | partial: own production totals; losses are the casualty rows, no comparison with others, #935 |
| G49 | Game rules and difficulty | save | pull | `game_rules_info.py` | covered |
| G50 | Equipment designs and variants with their stats (tank, ship and plane designers, equipment overview, upgrade designer) | save | pull | `designs.py` view `designs` (designs with modules and stats, older-style variants, unlocked chassis and modules); no row listed it before; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | partial: from the save, up to a month old |
| G51 | Diplomatic action acceptance: whether they would accept, and the reasons the tooltip lists | none | none | no route: the acceptance and the reasons the tooltip lists are the engine's AI evaluation (with each AI's `diplo_action_acceptance` strategies), computed when the screen asks; no trigger or variable gives it (`can_declare_war_on`, `has_opinion`, `threat` are single inputs, not the score), the save does not keep it, and the command DLL reads no diplomacy; rebuilding it from the AI strategy files would show the model the AI's hidden strategies, more than the tooltip; only a new DLL call of the game's own evaluation would match the screen; `diplo_live.py` steers the AI's answer; found by the completeness audit ([perception-completeness.md](perception-completeness.md)) Static reading (1.20.2.1, never called): the sum is `0x1197d50(action, reasons, for_ui, full)`, which the send window calls as (action, list, 1, 1) behind the action's vtable +0xd0 gate; side effects of each action's vtable +0x220 are not cleared. Built since (#1475): `look view=likely_answers` has the DLL make the window's own call with the window's arguments on the game's main thread; static, so off without `diplomacy-unproven` until the rig shows it harmless and right | gap (the DLL read is built, not seen live) |
| G52 | Faction theaters and theater commanders | none | none | no route found: the save keeps only `faction_theaters={ 0 }` index references on armies (247 on the 1944-12 rig save), no theater definitions or commanders in the faction block; no trigger reads a theater; `common/ai_faction_theaters` is the AI's planning data, more than the window shows; needs a rig save of a faction with theaters set up (`faction_theater_window`, `FACTION_THEATER_*`); found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | gap (needs a rig save with faction theaters) |
| G53 | Resistance attack log (garrison log) | none | none | no route: no trigger or on_action fires on a resistance attack, the save keeps no garrison log (its `log={` blocks are statistics under `country_reports`), and the command DLL reads none; G45 has resistance per state (`garrisonlogview.gui`, `GARRISON_LOG_*`); found by the completeness audit ([perception-completeness.md](perception-completeness.md)) | gap (no route without a new DLL read) |
| G54 | Automatic Importing: on or off, factory budget, oil first | save | pull | `trade_treaty.py` view `auto_importing`: on or off, the factory budget, "Prioritize oil when fuel is low" and, while on, whether oil goes first now and that manual trades are blocked (`resources.auto_import_*`); own country only; as the game names them: (`TRADE_AUTO_IMPORT_DESC`, localisation/english/trade_l_english.yml:160); found against the 1.20.2.1 install (#1033) | partial: from the save, up to a month old; the import priority order and accepted shortages are not read (no key in the 1944-12 rig save) |
| G55 | Automatic responses to foreign diplomatic requests (always accept, always decline) | none | none | no route found: no key for them in the 1944-12 rig save, no trigger reads them (`DIPLOMACY_AUTO_ACCEPT`, localisation/english/diplomacy_l_english.yml:17); found against the 1.20.2.1 install (#1033) | gap (needs a rig save with one set) |
| G56 | Naval treaty: who is in it | save | pull | `trade_treaty.py` view `naval_treaty`: the members the window lists (`global.MTG_naval_treaty_members`, which vanilla fills with every country meeting `has_naval_treaty_trigger`: one of the four `MTG_naval_treaty_*` ideas, read from each country's `politics`) and the signatories flag; open to every country, so no fog; found against the 1.20.2.1 install (#1033) | partial: from the save, up to a month old (live check open: no rig save has members, the treaty was abandoned by 1939 on the ones read) |

## Where the model sees more than a human

- **F1 (fog, fixed #1150).** `look view=now` counts a state as visible when it borders one of ours
  or a faction member's, and the mod gives the enemy and neutral division count for the whole state
  (`mod/llm_bridge/common/scripted_effects/llm_bridge_sight.txt:106-142`). Since #1150 the answer
  cuts it (`micro/foe_sight.fog_count`): the count for a state we control; for an enemy state
  next to ours the live border count (`llm_bridge_border_count.txt`); else a fresh save read, the
  intel range, or presence with no number (the harness never treats that as one or none).
- **F2 (fog, fixed #1150).** The daily `div` lines give the `foe` count for every enemy-held state
  that borders ours (`llm_bridge_divisions.txt:43-48`). logtail and live_front cut it the same way
  before any reader sees it, so the brief, the delta, tier A, the look, the order refusals and the
  harness's own readers (micro, tactics, front intent, alerts) all get the cut value
  (`tests/test_1150_fog_state_counts.py`).
- **F3 (settled, not over-sight, #937).** `view_politics` for another country lists its ideas,
  advisors among them, at any intel level (`world_full.py`), as the game does:
  `INTEL_TO_SHOW_IDEAS = { 0.0, 0.0, 0.0, 0.0 }` (`common/defines/00_defines.lua`). `leader_info.py`
  said otherwise; its docstring is corrected (`tests/test_937_nuke_oversight.py`). Owner check
  left: open another country's politics screen at low intel and see its advisors.
- **F4 (fixed, #937).** Every nuke anywhere woke every LLM country (`nuclear.lane` never returned
  less than wake, and urgent for any harness country's bomb). Now a bomb on us or an ally, or our
  own, is urgent; one an ally dropped or one in a war of ours wakes; one between others is a note
  and a World news line, heard once as a player hears it (`tests/test_937_nuke_oversight.py`).

## Counts

251 items (A 68 alerts, B 34 notifications, C 17 top bar, D 24 map, E 15 foreign states, F 37
units, G 56 screens). As of the newest change to this file:

| | Items | Covered | Partial | Gap | Elsewhere | Not applicable |
|---|---|---|---|---|---|---|
| A Alert strip | 68 | 25 | 38 | 5 | 0 | 0 |
| B Notifications | 34 | 24 | 10 | 0 | 0 | 0 |
| C Top bar | 17 | 12 | 5 | 0 | 0 | 0 |
| D Map, own | 24 | 9 | 13 | 2 | 0 | 0 |
| E Foreign states | 15 | 8 | 6 | 1 | 0 | 0 |
| F Units, air, navy, logistics | 37 | 4 | 26 | 5 | 0 | 2 |
| G Screens | 56 | 18 | 33 | 5 | 0 | 0 |
| **All** | **251** | **100** | **131** | **18** | **0** | **2** |

Sensed at all: 231 of 251. Reaching the model at all: 231. Pushed or waking: 125.

Covered with fresh saves on: 164 of 251 (depends on #1199, unproven live). Covered at the defaults (--fresh-save off): 100. Rows held back only by the save's age: 64.

Most partials are save-only (up to a month old) where the human sees the thing live, or a pull where
the human gets an alert icon. Recount with `python scripts/perception_counts.py` after editing a row.

History: 2026-12-27 audit at 4ac871bf: 61 covered, 101 partial, 59 gap, 4 elsewhere (sensed 174,
reaching 167, pushed or waking 68). #829 (bombing damage, resources, occupation): D9, D20, E3, E6,
E7, B22 to covered. #857 (enforcement): A9, A47, B15, F14, G10, G12 back to partial, because no test asserts the
text the model is shown for them; B6 and B21 kept covered with new text tests.
Completeness audit (perception-completeness.md): 18 rows added, 16 gap and 2 partial (F27, G50: read
already, listed nowhere).
1.17 to 1.20 pass (#1033): 8 rows added, 7 gap and 1 not applicable; F28 from gap to not applicable.

## Gaps ranked by how much a player leans on them in war

Alerts and interruptions first, then the map and tooltip information a player reads during a war.

| Rank | Gap (rows) | Route | Package |
|---|---|---|---|
| 1 | Bombing damage to buildings in our states and foreign states; a wake when ours are bombed (D20, E3, B22) | state scope `damaged_building_level@<b>`, `days_since_last_strategic_bombing` | P2, done in #829 |
| 2 | Out of fuel; idle civilian, military and naval factories (A58, A17, A18, A19, C8) | `fuel_ratio`, `num_of_available_*_factories` on the state line | P1 |
| 3 | Battle won or lost by our generals and admirals; results (B18, F10) | unhooked `on_army_leader_won_combat` / `_lost_combat`, `on_navy_leader_*` | P3 |
| 4 | Planning bonus, entrenchment, combat progress, acclimatisation per army (F5, F6) | unit-leader scope `avg_unit_planning_ratio`, `avg_unit_entrenchment_ratio`, `avg_combat_status` | P4 |
| 5 | Live fuel, command power, convoys, casualties, tension pushed every prompt (C9, C10, C12, C14, C17, A41, A51) | already logged; the responder path drops them | P1 |
| 6 | A faction member is being justified against (A23) | done (#835) | P5 |
| 7 | Incoming requests live: faction invites, call to arms (B25, A67) | done for answered requests (#844); refused ones fire no hook | P5 |
| 8 | Resistance and compliance of states others occupy (E6) | sights log them only for our states | P2, done in #829 |
| 9 | Election held, civil war, border war lost, war goal expired (B26, B12, A48, G33) | unhooked `on_new_term_election`, `on_border_war_lost`, `on_wargoal_expire` | P3 |
| 10 | MIO size up, project done, leader level-up, aces, pride of the fleet sunk, live (A16, B27, B19) | unhooked `on_mio_size_increased`, `on_project_completion`, `on_unit_leader_level_up`, `on_ace_*`, `on_pride_of_the_fleet_sunk` | P3 |
| 11 | Resources and building slots of a foreign state (E7, E8) | `resource@<r>` in state scope | P2: resources done in #829; slots open (no script variable found) |
| 12 | Raids against us detected / got raided as wakes (A55, A57) | done from the save (#855); live needs a raid hook (none in 1.20) | P6 |
| 13 | Naval invasion spotted before it lands (A2, A3) | no trigger or on_action found; needs research | open |
| 14 | Laws and advisors that can be taken, with costs (A20, G3, G5) | files + save PP | P7 |
| 15 | Supply map: supply per province, hub flow (D12, E10) | no script variable found | open |

### Work packages (disjoint files, buildable in parallel)

| Package | Rows | Files it owns |
|---|---|---|
| P1 Top bar live | A17-A19, A25, A41, A51, A58, C8-C10, C12, C14, C17 | `mod/.../scripted_effects/llm_bridge_telemetry.txt` (state line fields), `adapters/logtail.py` (FIELDS, NOT_EMITTED), `observation/render.py`, new `topbar_alerts.py`, one call in `responder.line_alerts` |
| P2 State damage and occupation (own and foreign) | D20, E3, E6, E7, E8, B22 | `mod/.../scripted_effects/llm_bridge_sight.txt` (sights line), `world_sight.py` (parse, render), new `mod/.../scripted_effects/llm_bridge_bombing.txt` + `mod/.../on_actions/llm_bridge_bombing_on_actions.txt`, new `bomb_alerts.py`, one call in `responder.line_alerts`. Shares `llm_bridge_sight.txt` with the state-modifiers agent: coordinate or land after it |
| P3 Unhooked on_actions | B12, B18, B19, B26, B27, A16, A48, F10, G33 | new `mod/.../on_actions/llm_bridge_events2_on_actions.txt`, new `event_lines.py`, one call in `responder.line_alerts`, `world_news.py` items |
| P4 Army readings | F5, F6 | new `mod/.../scripted_effects/llm_bridge_armies_live.txt` (every_army_leader), new view module via `hooks.view` |
| P5 Faction and request wakes | A23, A30, B25, A67 | `perception._event` (evt 22 for faction members), `mod/.../on_actions/llm_bridge_world_on_actions.txt` (`on_offer_join_faction` log, `on_call_allies`) |
| P6 Save detectors to wakes | A55, A57, A46, A44 | `projects_raids.py`, `dlc_page.py` detectors |
| P7 Screens pull | A20, G3, G5, G9, G16, G18, G37 | new views via `hooks.view` |

Fog fixes F1 and F2 touch `llm_bridge_sight.txt` and `llm_bridge_divisions.txt`, which the front
micro reads; they need the micro agent's agreement and are left open here.
