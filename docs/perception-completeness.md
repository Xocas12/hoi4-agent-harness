# Perception completeness: is the 225-row list everything a player can see?

Written 2026-12-27 against HOI4 1.20.2.1 ("Operation Postern") at
`C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV`, read only, with the owned DLC of
[perception-coverage.md](perception-coverage.md): La Resistance, Battle for the Bosporus, No Step
Back, By Blood Alone, Arms Against Tyranny, Gotterdammerung, No Compromise No Surrender, Poland:
United and Ready.

## The answer

No. [perception-coverage.md](perception-coverage.md) was built top-down: the alert strip, the
notification windows, the script documentation and earlier audits. Built the other way, from the
install's own lists of windows, map modes, popups, alert definitions, tooltip key families and map
icons, the enumeration below has **351 player-visible surfaces**. **315 map to an existing row**
and **36 do not**. The 36 come down to **18 things no row named**, now rows A68, B31-B34, D23-D24,
F26-F32 and G50-G53 of perception-coverage.md (16 gaps; F27 and G50 are read already but were on
no list, so they are partial).

The ones a player leans on most:

1. **G51 Diplomatic action acceptance**: the diplomacy screen says whether a country would accept
   an action and why. Nothing reads it.
2. **F26 Air results per strategic region**: the strategic air view shows damage done to divisions,
   trains, buildings and ships, and damage taken. The `air_missions` view has wings and missions
   but no results.
3. **B31 Generals wounded, ill or captured**: notification-centre entries and a captured-generals
   window. Nothing reads them.
4. **D24 Allied battle plans** (a map toggle) and **A68 battle plans with no divisions** (an alert defined in
   `common/alerts.txt` whose text sits in `core_l_english.yml`, so the alerts_l_english list the A
   rows were built from never had it).
5. **F31 Naval headquarters** (No Compromise, No Surrender): location, range and which task forces
   they cover. Only the admiral per headquarters is read.
6. **F28 Army HQs** (not applicable here since #1033, step 7 below), **F29 field officers and medals**, **F30 active general abilities**,
   **G52 faction theaters**, **G53 the resistance attack log**, **F32 the ship repair queue**,
   **D23 strategic locations**, **B32-B34** (doctrine milestone, a focus completed for us by
   another country, a special project facility captured).

There is also a gap in the other direction, below in "What the files cannot show": 15 B rows
(war declared, state lost, encircled and so on) have no source in the files at all, because the
game's message types are compiled into the executable.

## Method

1. **Windows (a).** Every `.gui` file under `interface/` was parsed (a brace-depth tokenizer) for
   its top-level window types: 188 files, 1,156 top-level windows. The 267 per-chassis blueprint
   files under `interface/equipmentdesigner/{tanks,planes,ships}` were skipped; they are artwork
   for the designers, which are counted once each. The 162 `.gfx` files hold sprites only; they
   were used to confirm map icon and map mode names, not counted. Most top-level windows are list
   entries (`*_entry`, `*_item`) of a parent screen, so windows were grouped into the screens and
   panels a player opens, and each panel that shows information of its own is one surface.
   Scripted GUIs (`common/scripted_guis`) and focus inlays (`common/focus_inlay_windows`) were
   tied to their decision category or focus tree to find their DLC.
2. **Map modes (b).** `common/map_modes` has no definitions in 1.20 (only `documentation.md`), so
   the modes are the engine's: the `MAPMODE_*_NAME` keys of `mapmode_l_english.yml` (18), the
   contextual modes other keys name (construction, fabricate claim, faction theater, intel, peace),
   and the toggles in `interface/mapmodes_interface.gui` (fog, radar, allied plans, day and night,
   counter colour, player counters).
3. **Notifications and popups (c).** `interface/eventwindow.gui` (four event windows),
   `interface/notifications/*.gui`, the 30 windows of `interface/popupwindow.gui`, the popups of the
   faction, peace and world-tension files, the `NOTIFICATION_*` and `*_POPUP_*` localisation keys,
   and every alert: the 67 lowercase and 3 uppercase `_instant` keys and the `_delayed`-only keys of
   `alerts_l_english.yml`, plus the 55 definitions in `common/alerts.txt`, matched to the A rows by
   their game key.
4. **Tooltips (d).** For the main screens, the localisation files that carry their tooltips
   (topbar, state, logistics, combat, unit, army, navy, production, trade, research, politics,
   diplomacy, intel ledger, war overview, theater, constructions, deployment, stats, resistance and
   occupation, peace, terrain, and the DLC-system files) were grouped by key prefix; each prefix
   family that carries information is one surface.
5. **The map (e).** The 56 top-level windows of `interface/mapicons.gui` (unit counters, battle,
   mission, intel, supply, building and other icons), the battle plan tools, and what the map
   renders without a window (front line, weather, terrain, borders, fog).
6. **Mapping.** A surface maps to a row when the row's item names the same information (not the
   same code). A surface whose information no row names is MISSING and points at the new row added
   for it. Several surfaces can point at one row (a screen, its tooltip family and its map icon).
   The status of each new row was set from the code, as for the other rows: grep of
   `src/hoi4_harness` for a reader and its view.
7. **DLC.** Excluded where the files gate the surface on a DLC not owned: the
   Thunder at Our Gates decision windows (Australia's cabinet trust, Indonesia's revolution) and Australia's focus inlay; the Graveyard
   of Empires windows (four for the Raj); To The Bitter End's Romanian diplomacy window; Peace For
   Our Time's Czechoslovak focus inlay. Kept where the owned set includes the gate: tank designer
   (No Step Back), plane designer (By Blood Alone), naval headquarters (No Compromise, No Surrender,
   `dlc_allowed` in `common/buildings/00_buildings.txt`), energy (Gotterdammerung).
   Correction (#1033): this step used to exclude the Man the Guns naval treaty window, ship designer
   and ship refit lines, because `dlc/dlc023_man_the_guns` is empty. The game ships that DLC to every
   player in `integrated_dlc/`, and the rig saves have its treaty flags and ship designs, so the
   three are player surfaces here: rows G56, G50 and F37. Army HQs (F28) went the other way: every
   headquarters unit needs Thunder at Our Gates (`common/units/hq_support.txt:32`), so F28 is not
   applicable on this install.
8. **Intel.** A surface is kept when a player sees it at some intel level; what it shows of another
   country stays limited by intel as in the existing rows (E14, E15, D19). Nothing here asks for
   more than the game shows.

The parser and the mapping table were scratch tools; this page is their output. To redo step 1,
walk `interface/` and print every `*windowType` block that sits directly in `guiTypes`.

## Excluded (not player-visible game state)

| Kind | Files |
|---|---|
| Front end, account, profile | `frontend*.gui`, `frontend_friends_view`, `matchmaking*`, `career_profile/*`, `pdx_online/*`, `pops_login`, `subscription_message_view`, `achievements`, `credits`, `load_screen`, `browser`, `social_view`, `integrity/*` |
| Multiplayer only | `chat`, `playerlobby`, `ingamelobby`, `hotjoin`, popups `oos_popup_window`, `connection_lost_popup_window`, `aicontroller_popup_window`, the players map mode and counters, map pings, observer alerts `is_observer`, `can_play_observed` |
| Debug and tools | `core.gui` (console, error log), `ai_trace`, `nudge` |
| Settings, menus, music | `settings`, `ingamemenu`, `messagesettings`, `msg_filters`, `playeraiprefs`, `music_station_*`, `musicplayer`, `menubar` save entries |
| Tutorials and hints | `tutorialscreen`, `international_market/markettutorialhint`, `military_industrial_organization/industrial_organization_tutorial` |
| Input and navigation, no information of its own | `findview`, `rightclickmenu`, `minimap`, `widgets/*`, `equipmentdesigner/persistent_design_popups`, `insigniaselection`, `factions/faction_customization`, confirmation popups (`confirmation_popup_window`, `default_confirmation_popup`, `release_country_dialog`, `air_wing_assignment_popup`, `dismiss_operative_popup`, `unlock_industrial_org_trait_popup`), counter colour toggle |
| Unused in 1.20 | `backend.gui` (prestige leftovers), `destroyedshipswindow.gui` (no windows), `political_goal_popup_window` (the pre-focus goals; no `common/goals`), `GER_inner_circle_hidden_scripted_gui.gui` (referenced nowhere in `common`) |
| DLC not owned | listed in Method, step 7 |

## What the files cannot show

`interface/messagetypes.txt` is a two-line stub in 1.20 (`file_version=10`); the message types the
game logs, pops up or puts on the map (war declared, state lost, encircled and so on) are compiled
into the executable, and their texts are spread over `core`, `diplomacy` and other localisation
files with no common key pattern. So this method cannot enumerate them, and these B rows have no
file-level source: B1, B2, B4, B5, B6, B7, B12, B15, B16, B17, B18, B21, B22, B26, B28. They are
not wrong; they are simply not checked by this audit in either direction. The same holds for any
message type the engine has that is in neither list. Listing them needs the in-game message
settings window (Messages in the menu bar), read on the rig by a person; that is left open.

Every other existing row is reached by at least one surface below.

## The MISSING list

| Row | Item | Surfaces that showed it |
|---|---|---|
| A68 | Battle plans with no divisions assigned | Alert icon `battleplans_with_no_divs` |
| B31 | Our general wounded, ill, captured or released; an enemy general captured | Captured generals window; Notification: our general wounded / fallen ill / captured / released; Notification: we captured an enemy general; Captured generals and rescue |
| B32 | Doctrine milestone or mastery reward unlocked | Notification: doctrine milestone unlocked / mastery reward unlocked |
| B33 | A focus completed for us by another country | Notification: a focus completed for us by another country |
| B34 | Special project facility captured | Popup: special project facility captured |
| D23 | Strategic locations | State view: strategic location of a province; Province tooltip: strategic location; Strategic locations |
| D24 | Allied battle plans on the map | Toggle: allied battle plans; Allied battle plans |
| F26 | Air results per strategic region: damage done and taken | Air: strategic region view (air superiority, damage done and received); Air damage done and received per region |
| F27 | Division templates: composition and the designer's numbers | Division designer: templates, composition, stats; Unit and equipment stats |
| F28 | Army HQs | Officer corps: Army HQ templates and deployment; Army HQ |
| F29 | Field officers, division medals and citations | Field officers (division commanders) and division medals |
| F30 | Active general abilities | General abilities list (command-power abilities); Active general abilities on counters |
| F31 | Naval headquarters: location, range, coverage | Naval headquarters roster (location, admiral, range); Naval headquarters; Naval headquarters |
| F32 | Ship repair queue and repair priority | Ship repair queue (naval repair window) |
| G50 | Equipment designs and variants with their stats | Equipment overview window (every equipment type: amount, stats); Tank designer (No Step Back); Plane designer (By Blood Alone); Equipment upgrade designer (XP upgrades of older equipment); Unit and equipment stats |
| G51 | Diplomatic action acceptance and its reasons | Diplomacy screen: action acceptance (will they accept, and why); Diplomatic action acceptance and conditions |
| G52 | Faction theaters and theater commanders | Faction theaters and theater commanders; Faction theater map |
| G53 | Resistance attack log (garrison log) | Garrison log (resistance attacks per state); Garrison log |

## Counts

| Group | Surfaces | Mapped to a row | MISSING | Excluded inside the list |
|---|---|---|---|---|
| (a) Screens and windows | 123 | 106 | 16 | 1 |
| (b) Map modes and toggles | 26 | 24 | 2 | 0 |
| (c) Notifications, popups, events, alert icons | 109 | 100 | 6 | 3 |
| (d) Tooltip key families | 55 | 47 | 8 | 0 |
| (e) On the main map | 42 | 38 | 4 | 0 |
| **All** | **355** | **315** | **36** | **4** |

351 player-visible surfaces (355 listed, less the alert strip and notification centre containers
and the two observer alerts). A surface pointing at several rows, one of them new, counts as
MISSING.

## The enumeration

### (a) Screens and windows

123 surfaces: 106 mapped, 16 MISSING, 1 excluded.

| # | Surface | Source in the install | Row |
|---|---|---|---|
| a1 | Top bar: political power, manpower, stability, war support | topbar.gui pol_power, manpower, stability, war_support | C1, C3, C6 |
| a2 | Top bar: army, navy, air experience | topbar.gui experience_value, navy_/air_experience_value | C11 |
| a3 | Top bar: command power | topbar.gui command_power_value | C10 |
| a4 | Top bar: factories with the owned/occupied/traded/damaged/subject split | topbar.gui industrial_capacity; TOPBAR_FACTORY_STATUS_\* | C7 |
| a5 | Top bar: convoys free and in use | topbar.gui convoys_count, convoys_ratio_bar | C12, F25 |
| a6 | Top bar: fuel | topbar.gui fuel_value, fuel_ratio_bar | C9 |
| a7 | Top bar: equipment days of stock (the equipment icon, '999d') | topbar.gui supply_value; LOGISTICS_ESTIMATED_\* | G21 |
| a8 | Top bar: nukes | topbar.gui nukes_value | C13 |
| a9 | Top bar: world tension and its sources | topbar.gui threat_value; THREAT_SOURCES, THREAT_\* | C14, B30 |
| a10 | Top bar: date and speed | topbar.gui DateText, button_speedstep\*; ingameclock.gui | C15 |
| a11 | Top bar: decisions to take / timing out counters | topbar.gui decisionview_amount_to_take_items, _timeout_items | A13, A14 |
| a12 | Top bar: intelligence operations prepared / available counters | topbar.gui intelview_ops_\* | G44 |
| a13 | Top bar: special project prototype rewards waiting | topbar.gui prototype_rewards_aquired | G26 |
| a14 | Top bar: international market contracts delivering / not delivering | topbar.gui delivering_contracts, non_delivering_contracts | G24 |
| a15 | Top bar: faction button with initiative | factions/topbarfactionbutton.gui; topbar.gui initiative_text | G43 |
| a16 | Top bar: energy (Gotterdammerung) | TOPBAR_ENERGY_\* | G28 |
| a17 | Alert strip | alerts.gui global_alerticon_window | excluded: container; each icon is an A row, cross-checked against common/alerts.txt in (c) |
| a18 | Diplomatic request stack | alerts.gui global_diplorequesticon_window; menubar.gui diplomessageicons_window | A67, B25 |
| a19 | Message log (history of the game's messages) | menubar.gui logtext, message_entry | B24 |
| a20 | Politics screen: government, parties, popularity, elections | countrypoliticsview.gui political_party_info_entry | G1 |
| a21 | Politics screen: laws in force and to take | countrypoliticsview.gui political_ideas_window | G2, G3 |
| a22 | Politics screen: advisors hired and hireable | countrypoliticsview.gui political_selectable_idea_entry_\*; advisorroleselectionview.gui | G4, G5 |
| a23 | Politics screen: national spirits | countrypoliticsview.gui country_politics_idea_category_entry | G6, G9 |
| a24 | Politics screen: country leader | countrypoliticsview.gui | G7 |
| a25 | Politics screen: MIO entries | countrypoliticsview.gui industrial_org_entry | G25 |
| a26 | Manage subjects window (autonomy, subject laws) | countrypoliticsview.gui manage_subjects_window | G35 |
| a27 | Exiles window (governments we host) | countrypoliticsview.gui exiles_window, exile_item | G46 |
| a28 | Collaboration governments | countrypoliticsview.gui collaboration_item | G36 |
| a29 | Manage occupied territory (occupation policy per country) | countrypoliticsview.gui manage_occupied_window | G45 |
| a30 | Balance of power bar | powerbalanceview.gui | G8 |
| a31 | Focus tree: current focus, progress, tree, exclusives | nationalfocusview.gui national_focus_item, progress_focus_item | G10, G11 |
| a32 | Continuous focuses | nationalfocusview.gui continuous_national_focus_item | G12 |
| a33 | Focus tree inlay windows (country panels inside the tree: GER, JAP, CZE, AST, SIA) | AST_/CZE_/GER_inner_circle/JAP_/SIA_khana \*.gui; common/focus_inlay_windows | G13 |
| a34 | Decisions screen: categories, decisions, targeted and timed decisions, missions | countrydecisionview.gui decision_item, targeted_decision_item, timed_decision_item | G13, G14 |
| a35 | Decision-category panels (scripted GUIs) of owned-DLC trees: SOV paranoia and propaganda, USA congress, SWE train the sheltered and rearmament, GER Reichskommissariats and Monroe doctrine, AUS anti-Anschluss, BUL and GRE internal factions, ETH/ITA war escalation, SIA movie theatre, SWI | \*_scripted_gui.gui; common/scripted_guis; common/decisions/categories scripted_gui= | G13 |
| a36 | Research screen: slots, progress, bonuses | countrytechnologyview.gui research_slot_entry, technology_idea_entry | G15, G16, G17 |
| a37 | Tech tree folders: researched, open, year, ahead-of-time penalty | countrytechtreeview.gui (46 windows) | G17 |
| a38 | Research sharing groups | countrytechnologyview.gui technology_sharing_entry | G17 |
| a39 | Doctrines screen (grand doctrines, sub-doctrines, mastery, rewards) | doctrines/doctrines_view.gui; countrydoctrinetreeview.gui | G17, A52 |
| a40 | Production screen: lines, efficiency, output, licences, resources per line | countryproductionlineview.gui production_military_line_entry, production_naval_line_entry, resource_strip_item | G20, A11, A12, A41, C16 |
| a41 | Production screen: consumer goods line | countryproductionlineview.gui production_consumergoods_line_entry | C8 |
| a42 | Production screen: railway gun lines | countryproductionlineview.gui production_railway_gun_line_entry | G20, F12 |
| a43 | Ship repair queue (naval repair window) | countryproductionlineview.gui navy_repair_window, naval_repair_queue_\* | **MISSING -> F32** |
| a44 | Equipment overview window (every equipment type: amount, stats) | equipmentoverview.gui; detailedwindows.gui shipswindow, planeswindow | **MISSING -> G50** |
| a45 | Tank designer (No Step Back) | tank_designer_view.gui; equipmentdesignerview.gui | **MISSING -> G50** |
| a46 | Plane designer (By Blood Alone) | plane_designer_view.gui | **MISSING -> G50** |
| a47 | Equipment upgrade designer (XP upgrades of older equipment) | equipmentupgradedesignerwindow.gui | **MISSING -> G50** |
| a48 | Division designer: templates, composition, stats | divisiondesignerview.gui countrydivisiondesignerview | **MISSING -> F27** |
| a49 | Construction screen: queue, progress, state buildings | countryconstructionsview.gui | G27, D5 |
| a50 | Construction screen: repair orders | countryconstructionsview.gui repair_order_window | G27, D20 |
| a51 | Construction screen: civilian factory use (consumer goods, traded, projects, contract payments) | countryconstructionsview.gui static_consumer_goods_entry, static_traded_factories_entry, static_project_factories_entry, static_contract_payment_entry | C8, G24, G26 |
| a52 | Trade screen: resources produced, imported, exported; routes | countrytradeview.gui | G22, G23, A62 |
| a53 | Trade screen: auto-import priority | countrytradeview.gui auto_import_priority_window | G23 |
| a54 | Logistics screen: equipment need, production, balance, stock days | countrylogisticsview.gui logistics_info_window | G21, A63 |
| a55 | Logistics screen: fuel window | countrylogisticsview.gui logistics_fuel_window | C9, A58 |
| a56 | Logistics screen: trucks and trains | countrylogisticsview.gui logistics_overview_land_other_entry | F22, F23, A66 |
| a57 | Deployment screen: training queue and conveyor lines | countrydeploymentview.gui military_deployment_conveyor_\* | F3, A10, A45 |
| a58 | Diplomacy screen: country list, relations strip | countrydiplomacyview.gui relation_strip_view, diplomacy_country_list_\* | G29, G30, G31, G32, G37 |
| a59 | Diplomacy screen: subject relations | countrydiplomacyview.gui subject_relation_strip_view | G35 |
| a60 | Diplomacy screen: war goals and justification | countrydiplomacyview.gui diplomacy_wargoal_entry, diplomacy_create_wargoal_entry | G33, G34, A21 |
| a61 | Diplomacy screen: lend-lease out and in | countrydiplomacyview.gui lend_lease_equipment_window, incoming_lend_lease_equipment_window | G30, B25 |
| a62 | Diplomacy screen: call to arms, join war, send expeditionaries | countrydiplomacyview.gui diplomacy_call_ally_war_entry, diplomacy_send_units_group_entry | B25, A50 |
| a63 | Diplomacy screen: licence requests | countrydiplomacyview.gui request_license_\*_entry | G31 |
| a64 | Diplomacy screen: stage coup, boost party | countrydiplomacyview.gui stage_coup_\*; operative.gui boost_party_popularity_mission_window | G44, A40 |
| a65 | Diplomacy screen: action acceptance (will they accept, and why) | countrydiplomacyview.gui diplomacy_action_info_window; diplomacy_l DIPLOMACY_\* | **MISSING -> G51** |
| a66 | Diplomacy screen: another country's government, leader and spirits | countrydiplomacyview.gui diplomacy_idea_\*, diplomacy_party_entry | G1, G6, G7 |
| a67 | Intel ledger of another country (army, navy, air, civilian tabs) | countryintelledger.gui country_intel_ledger_view | E14, E15 |
| a68 | Intel agency screen: upgrades, operatives, operations | countryintelligenceagencyview.gui | G44, A64 |
| a69 | Intel agency screen: cryptology | countryintelligenceagencyview.gui cryptology_country_entry | A65, G44 |
| a70 | Operative window (stats, traits, mission, status) | operativeleader.gui operative_leader_window, operative_status_window | G44, B20 |
| a71 | Operation overview (phases, resources, success chance) | operationoverview.gui | G44 |
| a72 | Occupation screen: occupied countries and states, laws, garrisons, resistance | countryoccupationview.gui | G45, D21, E6, A43, A51 |
| a73 | Garrison log (resistance attacks per state) | garrisonlogview.gui garrison_log_view, resistance_attack_item | **MISSING -> G53** |
| a74 | Officer corps: high command (army, navy, air chiefs, theorists) | countryofficercorpview.gui high_command_entry, \*_chief_entry, theorist_entry | G4 |
| a75 | Officer corps: spirits (division command, army, academy, naval, air) | countryofficercorpview.gui spirit_window, \*_spirit_entry | G18, A53 |
| a76 | Officer corps: generals and admirals roster | command_character_view.gui; unitleaderwindow.gui armyleaderwindow, navyleaderwindow | G19 |
| a77 | Officer corps: Army HQ templates and deployment | countryofficercorpview.gui armyhqtemplatewindow, named_hq_template_entry; ARMY_HQ_\* | **MISSING -> F28** |
| a78 | Officer corps: faction intelligence agency character | countryofficercorpview.gui faction_intel_agency_char_view_item | G43, G44 |
| a79 | Unit leader trait tree (army and navy) | armytraittreewindow.gui, navytraittreewindow.gui, traittreewindow_common.gui | G19, B19 |
| a80 | Captured generals window | unitleaderwindow.gui capturedarmyleaderwindow; CAPTURED_GENERALS_\*, LEADER_RESCUE_\* | **MISSING -> B31** |
| a81 | Field officers (division commanders) and division medals | unitleaderwindow.gui divisioncommanderwindow, division_medal_entry; unitview.gui medal_\* | **MISSING -> F29** |
| a82 | General abilities list (command-power abilities) | abilitylist.gui abilitylist_window; common/abilities | **MISSING -> F30** |
| a83 | Army panel: theatres, army groups, armies | unitview.gui armies_view; leadergroups.gui; theatreselector.gui | F4, A36 |
| a84 | Army panel: expeditionary forces container | unitview.gui expeditionary_force_container | A50, B29 |
| a85 | Division view: stats, equipment, subunits, history | unitview.gui army_division_view, army_division_stats_view, army_history_entry; divisions_summary.gui | F1, F2 |
| a86 | Army planning, entrenchment, acclimatisation | unitview.gui; PLAN_VALUE_\*, DIG_IN_\* | F5, F6 |
| a87 | Battle plan tools (fronts, offensive lines, invasions, paradrops) | battleplantools.gui; theater_l ORDER_\* | F4 |
| a88 | Land combat window (width, reserves, tactics, modifiers) | landcombat.gui landcombatview, tactics_list_view | F8, F9 |
| a89 | Combat log (past battles, losses by equipment and template) | combatlogview.gui combat_log_view | F10, G47 |
| a90 | Railway guns list and stats | railway_gun.gui | F12 |
| a91 | Air: air groups per region, wings, missions | airgroupview.gui; airselectionview.gui air_mission_entry_\* | F13, A34, A35 |
| a92 | Air: wing details and reorganisation (plane stats, pilots) | airwingdetails.gui, airwingreorganization.gui | F13 |
| a93 | Air: carrier air wing composition | carrierairwingcompositionwindow.gui | F13, F17 |
| a94 | Air: strategic region view (air superiority, damage done and received) | strategicairview.gui air_combat_damage_received; AIR_VIEW_DAMAGE_\* | D15, F14, F15, **MISSING -> F26** |
| a95 | Air: strategic rocket and gun emplacement priorities | airselectionview.gui strategic_rocket_priorities_window, strategic_gun_emplacement_priorities_window | F13 |
| a96 | Aces | acesview.gui | F16 |
| a97 | Navy: fleets, task forces, missions, automation (home base, repair priority, aggressiveness) | naviesview.gui naviesview_window, taskforce_view_entry | F17, A33 |
| a98 | Navy: task force composition editor | naviesview.gui task_force_composition_editor_window | F17 |
| a99 | Navy: ship history and sunk ships | naviesview.gui ship_history_entry, sunk_ship_entry; naval_losses.gui | F18, F19 |
| a100 | Navy: admiral window | navyleaderview.gui | G19 |
| a101 | Naval headquarters roster (location, admiral, range) | building_roster/building_roster.gui, naval_headquarter_item, naval_leader_module.gui (No Compromise, No Surrender) | **MISSING -> F31**, A59 |
| a102 | Sea region view (dominance, modifiers, mines, weather) | naval_strategic_region_view.gui navalregionview; NAVAL_DOMINANCE_\* | D16, D17, F21 |
| a103 | Naval combat window | navalcombat.gui | A28 |
| a104 | Naval combat results window | navalcombatresultswindow.gui | A37, F18 |
| a105 | State view: owner, controller, cores, claims | countrystateview.gui; STATE_OWNER_\*, STATE_CORE_\*, STATE_CLAIM_\* | D1, D6, E1 |
| a106 | State view: buildings, slots, category | countrystateview.gui state_building_entry, province_building_entry; UNLOCKED_SLOTS_\* | D5, E2, E8, D14, E3, D20 |
| a107 | State view: resources | countrystateview.gui state_resource_entry | D9, E7 |
| a108 | State view: population and manpower | countrystateview.gui; STATE_POPULATION_\*, LOCAL_MANPOWER_\* | D10, E13 |
| a109 | State view: resistance and compliance | countrystateview.gui state_resistance_status_container | D21, E6 |
| a110 | State view: state modifiers | countrystateview.gui state_view_dynamic_modifier_entry | D4, E5, E4 |
| a111 | State view: strategic location of a province | countrystateview.gui province_view_strategic_location_entry | **MISSING -> D23** |
| a112 | War overview: wars, participants, war score, surrender progress, casualties | waroverview.gui; WARSCORE_BREAKDOWN_\*, CAN_SURRENDER_\* | G38, G39, G40, G42, G47, C17 |
| a113 | Peace conference window | peaceconferencewindow.gui | G41, B8 |
| a114 | Faction screen: members, influence, initiative, goals, rules, manpower requests | factions/countryfactionview.gui | G43, A30, A31, A32, A61 |
| a115 | Faction research (shared facilities and scientists) | factions/faction_research.gui | G26, G43 |
| a116 | Faction theaters and theater commanders | factions/faction_ping_window.gui faction_theater_window; FACTION_THEATER_\* | **MISSING -> G52** |
| a117 | Faction creation and invitations | factions/new_faction_window.gui | G43, A30 |
| a118 | MIO list and detail (size, traits, policies) | military_industrial_organization/\*.gui | G25, A16 |
| a119 | International market (contracts, purchasable equipment, access, subsidies) | international_market/\*.gui | G24 |
| a120 | Special projects (facilities, projects, scientists, history) | special_projects/\*.gui | G26, B27 |
| a121 | Military raids (setup, instances, feedback, map details) | military_raids/\*.gui | A54, A55, A56, A57 |
| a122 | Statistics: equipment losses and production compared | naval_losses.gui; combatlogview.gui equipment tab | G48 |
| a123 | Game rules of the running game | savedgamerules.gui | G49 |

### (b) Map modes and map toggles

26 surfaces: 24 mapped, 2 MISSING.

| # | Surface | Source in the install | Row |
|---|---|---|---|
| b1 | Default map mode (owners, occupation, terrain) | MAPMODE_DEFAULT | D1, D2 |
| b2 | Terrain | MAPMODE_TERRAIN | D2 |
| b3 | States | MAPMODE_STATES | D1, D5 |
| b4 | Resource | MAPMODE_RESOURCES | D9, E7 |
| b5 | Infrastructure | MAPMODE_INFRASTRUCTURE | D11, E2 |
| b6 | Population | MAPMODE_MANPOWER | D10, E13 |
| b7 | Diplomacy (opinion, at war, faction) | MAPMODE_DIPLOMACY; MAPMODE_GOOD_OPINION, _BAD_OPINION, _ENEMY, _FACTION | G29, G38, G43 |
| b8 | Factions | MAPMODE_FACTIONS | G43 |
| b9 | Ideology | MAPMODE_IDEOLOGY | G1 |
| b10 | Supply | MAPMODE_SUPPLY_MAP_MODE | D12, F24, E10 |
| b11 | Supply areas | MAPMODE_SUPPLY_AREAS | D12 |
| b12 | Strategic air | MAPMODE_STRATEGIC_AIR | D15, F13 |
| b13 | Strategic navy | MAPMODE_STRATEGIC_NAVY | D16, F17 |
| b14 | Resistance | MAPMODE_RESISTANCE | D21, E6 |
| b15 | Compliance | MAPMODE_COMPLIANCE | D21, E6 |
| b16 | Operatives | MAPMODE_OPERATIVES | D22, G44 |
| b17 | Military raids | MAPMODE_RAIDS | A54, A55 |
| b18 | Construction (opened from the construction screen) | CONSTRUCTION_MAPMODE_\* | G27, D5 |
| b19 | Intelligence overlay (networks, operations, operatives, ciphers) | mapicons.gui intel_map_mode_map_icon | D22, G44, A65 |
| b20 | Peace conference map | mapicons.gui peace_cost_mapicon, peace_mapicon | G41 |
| b21 | War goal / fabricate claim target map | MAPMODE_FABRICATE_\* | G33 |
| b22 | Faction theater map | FACTION_THEATER_MAP_MODE_\* | **MISSING -> G52** |
| b23 | Toggle: fog of war | mapmodes_interface.gui button_fog | D19 |
| b24 | Toggle: radar coverage | mapmodes_interface.gui button_radar | D18 |
| b25 | Toggle: allied battle plans | mapmodes_interface.gui button_allied_plans | **MISSING -> D24** |
| b26 | Toggle: day and night | mapmodes_interface.gui day_night_toggle | D13 |

### (c) Notifications, popups, event windows and alert icons

109 surfaces: 100 mapped, 6 MISSING, 3 excluded.

| # | Surface | Source in the install | Row |
|---|---|---|---|
| c1 | Country event window | eventwindow.gui EventWindow | B23 |
| c2 | News event window | eventwindow.gui EventWindow_News | B24 |
| c3 | Operative event window | eventwindow.gui EventWindow_Operative | B20 |
| c4 | Leader event window | eventwindow.gui EventWindow_leader | B19 |
| c5 | Notification: our general wounded / fallen ill / captured / released | NOTIFICATION_OUR_GENERAL_\* | **MISSING -> B31** |
| c6 | Notification: we captured an enemy general | NOTIFICATION_WE_CAPTURED_GENERAL | **MISSING -> B31** |
| c7 | Notification: operation completed | OPERATION_COMPLETED_NOTIFICATION | B20 |
| c8 | Notification: doctrine milestone unlocked / mastery reward unlocked | NOTIFICATION_MILESTONE_UNLOCKED, NOTIFICATION_REWARD_UNLOCKED | **MISSING -> B32** |
| c9 | Notification: a focus completed for us by another country | notifications/externally_completed_focus.gui; FOCUS_SIDE_MESSAGE_UNLOCKED_\* | **MISSING -> B33** |
| c10 | Notification: national spirit expired | notifications/idea_expired_notification.gui | G6 |
| c11 | Notification: a decision we asked to be told about can be taken | DECISION_KEEP_NOTIFIED | A13 |
| c12 | Notification centre list | notifications/notification.gui notification_center | excluded: container; its entries are the notification rows above |
| c13 | Message popup (any message set to popup) | notifications/legacy_message_popup_window.gui | B24 |
| c14 | Popup: answer to our diplomatic request | popupwindow.gui diplomacy_standard_popup_window | A67, B10 |
| c15 | Popup: faction manpower request | popupwindow.gui diplomacy_foreign_manpower_popup_window | G43 |
| c16 | Popup: incoming lend-lease | popupwindow.gui diplomacy_incoming_lend_lease_popup_window | B25, G30 |
| c17 | Popup: scripted diplomatic action offered to us | popupwindow.gui diplomacy_scripted_popup_window | B25 |
| c18 | Popup: research finished | popupwindow.gui research_finished_popup_window | B14 |
| c19 | Popup: focus finished | popupwindow.gui focus_finished_popup_window | B13 |
| c20 | Popup: special project completed | popupwindow.gui project_research_completed; SPECIAL_PROJECT_COMPLETED_POPUP_\* | B27 |
| c21 | Popup: special project facility captured | popupwindow.gui facility_captured_popup_window | **MISSING -> B34** |
| c22 | Popup: a country capitulated, our share of its stockpile | popupwindow.gui surrendered_country_popup; SURRENDERED_DESC | B3 |
| c23 | Popup: we now host a government in exile | popupwindow.gui new_exiled_hosted_popup, exile_country_popup; NEW_EXILE_POPUP_\* | G46, B11 |
| c24 | Popup: peace conference summary | popupwindow.gui peace_summary_popup_window | B8, G41 |
| c25 | Popup: contested peace demands | peaceconferencewindow.gui biddings_popup_window; PEACE_BIDDINGS_POPUP_\* | G41 |
| c26 | Popup: world tension | worldtensionwindowpopup.gui world_tension_popup | B30, C14 |
| c27 | Popup: faction notice | factions/faction_popup.gui | G43, B9 |
| c28 | Popup: overrun | OVERRUN_POPUP | F11 |
| c29 | Raid feedback | military_raids/country_raids_view.gui raid_feedback_view | A56, A57 |
| c30 | Alert icon `ALERT_DIVISION_NO_EQUIPMENT` | alerts_l_english `_instant` | A63 |
| c31 | Alert icon `ALERT_OPERATIVE_READY_TO_RECRUIT` | alerts_l_english `_instant` | A64 |
| c32 | Alert icon `ALERT_TRADE_IMPORT_UNFULFILLED` | alerts_l_english `_instant` | A62 |
| c33 | Alert icon `air_reserve_unused` | alerts_l_english `_instant`, common/alerts.txt | A34 |
| c34 | Alert icon `air_wings_unassigned` | alerts_l_english `_instant`, common/alerts.txt | A35 |
| c35 | Alert icon `ally_pulling_its_expeditionaries` | alerts_l_english `_instant`, common/alerts.txt | A50 |
| c36 | Alert icon `available_wargoal` | alerts_l_english `_instant`, common/alerts.txt | A21 |
| c37 | Alert icon `base_low_supply` | alerts_l_english `_instant`, common/alerts.txt | A7 |
| c38 | Alert icon `base_very_low_supply` | alerts_l_english `_instant`, common/alerts.txt | A7 |
| c39 | Alert icon `battleplans_with_no_divs` | common/alerts.txt | **MISSING -> A68** |
| c40 | Alert icon `blocked_national_focus` | alerts_l_english `_instant`, common/alerts.txt | A27 |
| c41 | Alert icon `bop_timeout` | alerts_l_english `_delayed` only | A15 |
| c42 | Alert icon `border_conflict` | alerts_l_english `_instant`, common/alerts.txt | A48 |
| c43 | Alert icon `can_play_observed` | alerts_l_english `_instant` | excluded: observer mode (multiplayer) |
| c44 | Alert icon `dangerous_naval_invasion` | alerts_l_english `_instant`, common/alerts.txt | A3 |
| c45 | Alert icon `decision_new` | alerts_l_english `_instant` | A13 |
| c46 | Alert icon `decision_timeout` | alerts_l_english `_instant` | A14 |
| c47 | Alert icon `deployment_ready` | alerts_l_english `_instant`, common/alerts.txt | A10 |
| c48 | Alert icon `doctrine_unlock` | alerts_l_english `_instant`, common/alerts.txt | A52 |
| c49 | Alert icon `enemy_air_superiority` | alerts_l_english `_instant`, common/alerts.txt | A4 |
| c50 | Alert icon `enemy_crypto_is_broken` | common/alerts.txt | A65 |
| c51 | Alert icon `enemy_generate_wargoal` | alerts_l_english `_instant`, common/alerts.txt | A22 |
| c52 | Alert icon `exiled_units` | alerts_l_english `_instant`, common/alerts.txt | A39 |
| c53 | Alert icon `expeditionary_force` | common/alerts.txt | A50 |
| c54 | Alert icon `expensive_ships_low_str` | alerts_l_english `_instant`, common/alerts.txt | A33 |
| c55 | Alert icon `external_influences` | alerts_l_english `_instant`, common/alerts.txt | A40 |
| c56 | Alert icon `faction_assume_leadership_possible` | alerts_l_english `_instant`, common/alerts.txt | A31 |
| c57 | Alert icon `faction_can_select_goal` | alerts_l_english `_instant` | A61 |
| c58 | Alert icon `faction_generate_wargoal` | alerts_l_english `_instant`, common/alerts.txt | A23 |
| c59 | Alert icon `faction_member_near_assuming_leadership` | alerts_l_english `_instant`, common/alerts.txt | A32 |
| c60 | Alert icon `faction_possible_invite` | alerts_l_english `_instant`, common/alerts.txt | A30 |
| c61 | Alert icon `few_manpower` | alerts_l_english `_instant`, common/alerts.txt | A25 |
| c62 | Alert icon `free_civilian_factories` | alerts_l_english `_instant`, common/alerts.txt | A17 |
| c63 | Alert icon `free_military_factories` | alerts_l_english `_instant`, common/alerts.txt | A18 |
| c64 | Alert icon `free_naval_dockyards` | alerts_l_english `_instant`, common/alerts.txt | A19 |
| c65 | Alert icon `got_raided` | alerts_l_english `_instant` | A57 |
| c66 | Alert icon `headquarter_admiral` | alerts_l_english `_instant` | A59 |
| c67 | Alert icon `hostile_troops` | alerts_l_english `_instant`, common/alerts.txt | A1 |
| c68 | Alert icon `industrial_org_sizeup` | alerts_l_english `_instant` | A16 |
| c69 | Alert icon `is_at_war` | alerts_l_english `_instant` | A49 |
| c70 | Alert icon `is_observer` | alerts_l_english `_instant` | excluded: observer mode (multiplayer) |
| c71 | Alert icon `is_spotting` | alerts_l_english `_instant`, common/alerts.txt | A29 |
| c72 | Alert icon `lack_of_power` | alerts_l_english `_instant` | A60 |
| c73 | Alert icon `lack_of_resources` | alerts_l_english `_instant`, common/alerts.txt | A41 |
| c74 | Alert icon `losing_trains` | common/alerts.txt | A66 |
| c75 | Alert icon `low_supply` | alerts_l_english `_instant`, common/alerts.txt | A5 |
| c76 | Alert icon `naval_battle_results` | alerts_l_english `_instant`, common/alerts.txt | A37 |
| c77 | Alert icon `naval_combat` | alerts_l_english `_instant`, common/alerts.txt | A28 |
| c78 | Alert icon `naval_convoy_raiding_results` | alerts_l_english `_instant`, common/alerts.txt | A38 |
| c79 | Alert icon `naval_invasion` | alerts_l_english `_instant`, common/alerts.txt | A2 |
| c80 | Alert icon `no_crypto_is_being_decrypted` | common/alerts.txt | A65 |
| c81 | Alert icon `no_equipment_production` | common/alerts.txt | A63 |
| c82 | Alert icon `no_goal` | alerts_l_english `_instant` | A9 |
| c83 | Alert icon `no_research` | alerts_l_english `_instant` | A8 |
| c84 | Alert icon `non_payed_license` | alerts_l_english `_instant` | A12 |
| c85 | Alert icon `not_enough_garrison` | alerts_l_english `_instant`, common/alerts.txt | A51 |
| c86 | Alert icon `not_training_divisions` | alerts_l_english `_instant`, common/alerts.txt | A45 |
| c87 | Alert icon `officer_corps` | alerts_l_english `_instant`, common/alerts.txt | A53 |
| c88 | Alert icon `operative_ready_to_recruit` | common/alerts.txt | A64 |
| c89 | Alert icon `out_of_fuel` | alerts_l_english `_instant` | A58 |
| c90 | Alert icon `outdated_equipment` | alerts_l_english `_instant` | A44 |
| c91 | Alert icon `paused_diplomatic_actions` | alerts_l_english `_instant`, common/alerts.txt | A42 |
| c92 | Alert icon `pick_new_idea` | alerts_l_english `_instant`, common/alerts.txt | A20 |
| c93 | Alert icon `port_strike_results` | alerts_l_english `_instant` | A46 |
| c94 | Alert icon `production_no_template` | alerts_l_english `_instant`, common/alerts.txt | A11 |
| c95 | Alert icon `raid_available` | alerts_l_english `_instant` | A54 |
| c96 | Alert icon `raid_completed` | alerts_l_english `_instant` | A56 |
| c97 | Alert icon `raid_detected` | alerts_l_english `_instant` | A55 |
| c98 | Alert icon `raid_launchable` | alerts_l_english `_instant` | A54 |
| c99 | Alert icon `resistance` | alerts_l_english `_instant`, common/alerts.txt | A43 |
| c100 | Alert icon `select_focus` | common/alerts.txt | A9 |
| c101 | Alert icon `self_gain_autonomy` | alerts_l_english `_instant`, common/alerts.txt | A47 |
| c102 | Alert icon `self_lose_autonomy` | alerts_l_english `_instant`, common/alerts.txt | A47 |
| c103 | Alert icon `subject_gain_autonomy` | alerts_l_english `_instant`, common/alerts.txt | A47 |
| c104 | Alert icon `subject_lose_autonomy` | alerts_l_english `_instant`, common/alerts.txt | A47 |
| c105 | Alert icon `timed_activity_low_equipment` | alerts_l_english `_instant`, common/alerts.txt | A26 |
| c106 | Alert icon `trade_import_unfullfilled` | common/alerts.txt | A62 |
| c107 | Alert icon `unassigned_divisions` | alerts_l_english `_instant` | A36 |
| c108 | Alert icon `very_low_supply` | alerts_l_english `_instant`, common/alerts.txt | A6 |
| c109 | Alert icon `volunteer_transfer` | alerts_l_english `_instant`, common/alerts.txt | A24 |

### (d) Tooltip content groups of the main screens (localisation key families)

55 surfaces: 47 mapped, 8 MISSING.

| # | Surface | Source in the install | Row |
|---|---|---|---|
| d1 | Factory count breakdown | topbar TOPBAR_FACTORY_STATUS_\* | C7 |
| d2 | Political power, stability, war support breakdowns | topbar and politics tooltips | C2, C4, C5 |
| d3 | World tension sources | topbar THREAT_SOURCES_\*, THREAT_\* | C14, B30 |
| d4 | Energy demand and generation | topbar TOPBAR_ENERGY_\* | G28, A60 |
| d5 | State tooltips: owner, controller, cores, claims, contested | state_l STATE_OWNER_\*, STATE_CONTROLLER_\*, STATE_CORE_\*, STATE_CLAIM\* | D1, D6 |
| d6 | State tooltips: buildings and slots | state_l STATE_BUILDING_\*, UNLOCKED_SLOTS_\* | D5, E8 |
| d7 | State tooltips: population and manpower | state_l STATE_POPULATION_\*, LOCAL_MANPOWER_\* | D10 |
| d8 | State tooltips: occupation breakdown | state_l OCCUPATION_BREAKDOWN_\*, STATE_RESISTANCE | D21, E6 |
| d9 | Province tooltip: terrain, movement cost, combat modifiers | terrain_l TERRAIN_COMBAT_\*, MOVEMENT_COST | D2, F9 |
| d10 | Province tooltip: strategic location | buildings_l STRATEGIC_LOCATION_\* | **MISSING -> D23** |
| d11 | Logistics: need, production, balance, stock, days left | logistics_l LOGISTICS_NEED\*, _BALANCE, _ESTIMATED_\*, _STORAGE_\* | G21 |
| d12 | Logistics: fuel | logistics_l LOGISTICS_FUEL_\* | C9 |
| d13 | Land combat: width, reserves, tactics, battle modifiers | combat_l LAND_COMBAT_\*, COMBAT_\*, TACTIC\*, BM_\* | F9 |
| d14 | Naval combat: screening, carriers, piercing | combat_l NAVAL_COMBAT_\*, SCREENING_TOOLTIP_\*, CARRIER_EFFICIENCY_\* | A28 |
| d15 | Combat log entries | combat_l COMBAT_LOG_\* | F10 |
| d16 | Equipment captured in battle | combat_l EQUIPMENT_CAPTURED_\* | F10 |
| d17 | Border conflicts | combat_l BORDER_CONFLICT_\* | A48 |
| d18 | Front forces comparison (our and enemy strength on a front) | army_l FORCES_COMPARISON_\* | D19, F9 |
| d19 | Planning bonus | army_l PLAN_VALUE_\*; unit_l PLAN_PREPARATION_\* | F5 |
| d20 | Theatre groups and orders | army_l THEATER_GROUP_\*; theater_l ORDER_\* | F4 |
| d21 | Air overview per region | army_l AIR_OVERVIEW_\* | F13, D15 |
| d22 | Air damage done and received per region | core AIR_VIEW_DAMAGE_\* | **MISSING -> F26** |
| d23 | Task forces | unit_l TASK_FORCE_\* | F17 |
| d24 | Naval invasion preparation (ours) | unit_l NAVAL_INVASION_\*; combat_l NAVAL_INVASION_\* | F4 |
| d25 | Naval dominance | navy_l NAVAL_DOMINANCE_\* | D16 |
| d26 | Naval blockade | navy_l NAVAL_BLOCKADE_\* | D17 |
| d27 | Naval headquarters | navy_l NAVAL_HEADQUARTER_\*; army_l NAVAL_HEADQUARTER_\* | **MISSING -> F31** |
| d28 | Army HQ | unit_l ARMY_HQ_\*; combat_l ARMY_HQ_BADGE_TOOLTIP | **MISSING -> F28** |
| d29 | Unit leaders, traits, preferred tactics | unit_l UNIT_LEADER_\*; army_l PREFERRED_TACTIC_\* | G19 |
| d30 | Captured generals and rescue | army_l CAPTURED_GENERALS_\*, LEADER_RESCUE_\* | **MISSING -> B31** |
| d31 | Unit and equipment stats | stats_l STAT_ARMY_\*, STAT_NAVY_\*, STAT_AIR_\* | **MISSING -> G50**, **MISSING -> F27** |
| d32 | Production lines: efficiency, output, materials, licences | production_l PRODUCTION_LINE_\*, _EFFICIENCY_\*, LICENSED_EQUIPMENT_\* | G20, A12 |
| d33 | Civilian factory use and consumer goods | production_l PRODUCTION_CIVILIAN_\*, PRODUCTION_CONSUMER_\* | C8 |
| d34 | Trade: routes, factors, auto trade, convoys | trade_l TRADE_ROUTE_\*, TRADE_FACTOR_\*, TRADE_AUTO_\*, CONVOYS_USAGE_\* | G23, G22, F25 |
| d35 | Research: bonuses, progress, year, unlocks | research_l RESEARCH_BONUS_\*, _PROGRESS_\*, _YEAR_\*, _UNLOCKS_\* | G15, G16, G17 |
| d36 | Politics: advisors, ideas and costs, popularity | politics_l ADVISOR_CATEGORY_\*, POLITICS_IDEA_\*, IDEA_COST_\*, POLITICS_POPULARITY_\* | G1, G3, G4, G5 |
| d37 | Release nations and return territory | politics_l RELEASE_NATION_\*, RETURN_TERRITORY_\* | G35 |
| d38 | Diplomatic action acceptance and conditions | diplomacy_l DIPLOMACY_\* (and _NO_WAR_\* conditions) | **MISSING -> G51** |
| d39 | Intel ledger | intel_ledger_l INTEL_LEDGER_\*, ARMY_/NAVY_/AIR_/CIV_LEDGER_\*, MIN_INTEL_\* | E14, E15 |
| d40 | War score and surrender | waroverview_l WARSCORE_BREAKDOWN_\*, CAN_SURRENDER_\*, MANPOWER_LOSSES_\* | G39, G40, G47 |
| d41 | Construction and repair | constructions_l CONSTRUCTION_\*, REPAIR_ORDER_\*, REPAIR_SPEED_\* | G27 |
| d42 | Deployment and conveyors | deployment_l CONVEYOR_\*, DEPLOYMENT_\* | F3 |
| d43 | Resistance, compliance, garrisons, foreign support | resistance_and_occupation_l RESISTANCE_\*, COMPLIANCE_\*, OCCUPATION_\* | G45, D21 |
| d44 | Garrison log | resistance_and_occupation_l GARRISON_LOG_\* | **MISSING -> G53** |
| d45 | Peace conference costs and actions | peace_l PEACE_\* | G41 |
| d46 | MIOs | military_industrial_organization_l | G25 |
| d47 | International market | international_market_l | G24 |
| d48 | Special projects | special_projects_l | G26 |
| d49 | Factions | factions_l | G43 |
| d50 | Doctrines and mastery | doctrines_l | G17 |
| d51 | Raids | military_raids_l | A54 |
| d52 | Operatives and agency | operatives_l, intelligence_agencies_l | G44 |
| d53 | Government in exile | government_in_exile_l | G46 |
| d54 | Autonomy | autonomy_l | G35, A47 |
| d55 | Demilitarised zone | constructions_l CONSTRUCTION_MAPMODE_DEMILITARIZED_BLOCKED_TOOLTIP; peace_l PEACE_DEMILITARIZED_\* | D7 |

### (e) On the main map

42 surfaces: 38 mapped, 4 MISSING.

| # | Surface | Source in the install | Row |
|---|---|---|---|
| e1 | Land unit counters: own (count, org and strength bars, movement, combat) | mapicons.gui unit_counter | F1, F2, F7 |
| e2 | Land unit counters: foreign, as spotted | mapicons.gui unit_counter | E9, D19 |
| e3 | Naval unit counters | mapicons.gui unit_counter_navy | F17, F20 |
| e4 | Railway gun counters | mapicons.gui unit_counter_railway_gun | F12 |
| e5 | Air wing counters | mapicons.gui air_wing_counter | F13 |
| e6 | Active general abilities on counters | mapicons.gui active_ability_item | **MISSING -> F30** |
| e7 | Victory points | mapicons.gui victory_point_mapicon | D8, E12 |
| e8 | Capitals | mapicons.gui capital_mapicon | D1 |
| e9 | Resources | mapicons.gui resource_mapicon | D9, E7 |
| e10 | State modifier icons | mapicons.gui state_modifier_mapicon | D4, E5 |
| e11 | Construction in progress | mapicons.gui construction_info_mapicon | G27 |
| e12 | Air bases | mapicons.gui air_base_mapicon | E2 |
| e13 | Rocket sites | mapicons.gui rocket_site_mapicon | E2 |
| e14 | Gun emplacements and special project facilities | mapicons.gui gun_emplacement_mapicon, special_facility_mapicon | G26 |
| e15 | Naval bases | mapicons.gui naval_base_mapicon | E2 |
| e16 | Naval headquarters | mapicons.gui naval_headquarter_mapicon | **MISSING -> F31** |
| e17 | Land battles | mapicons.gui land_combat_mapicon | F8 |
| e18 | Naval battles and results | mapicons.gui naval_combat_mapicon, naval_combat_results_mapicon | A28, A37 |
| e19 | Air missions (ours and enemy) | mapicons.gui air_mission_mapicon | F13, F15 |
| e20 | Naval missions | mapicons.gui naval_mission_mapicon | F17 |
| e21 | Strategic locations | mapicons.gui strategic_location_mapicon | **MISSING -> D23** |
| e22 | Naval mines | mapicons.gui naval_mines_map_icon | F21 |
| e23 | Supply icons and supply nodes | mapicons.gui supply_mapicon, supply_node_map_icon | F24, D12 |
| e24 | Railways | mapicons.gui railway_map_icon | D11 |
| e25 | Straits and adjacency rules | mapicons.gui adjacency_rule_mapicon | D3 |
| e26 | Radar | mapicons.gui radar_mapicon | D18 |
| e27 | Decision targets on the map | mapicons.gui decision_mapicon_container | G13 |
| e28 | Resistance and compliance icons | mapicons.gui resistance_compliance_map_icon | D21, E6 |
| e29 | Intel icons: networks, counter-intelligence, operations, operatives | mapicons.gui intel_map_icon_more, counterintelligence_map_icon_entry, operation_map_icon_entry, operative_map_icon_entry | D22, G44 |
| e30 | Cryptology icons | mapicons.gui cryptology_map_icon | A65 |
| e31 | Intel ledger air and naval mission icons | mapicons.gui intel_ledger_\*_mission_entry | E14 |
| e32 | Peace conference cost icons | mapicons.gui peace_cost_mapicon, peace_resource_item | G41 |
| e33 | Raid icons | mapicons.gui raid_map_icon | A55, A56, A57 |
| e34 | Own battle plans: fronts, offensive lines, invasion and paradrop arrows | battleplantools.gui | F4 |
| e35 | Allied battle plans | mapmodes_interface.gui button_allied_plans | **MISSING -> D24** |
| e36 | Front line (contact line between armies) | rendered | A1, F4 |
| e37 | Enemy naval invasion arrows | rendered; alert_naval_invasion | A2 |
| e38 | Weather: rain, snow, mud, storms, sandstorms, night | rendered; common/weather.txt | D13, E11 |
| e39 | Terrain and rivers | rendered | D2, D3 |
| e40 | Borders, owner colours, occupation stripes | rendered | D1 |
| e41 | Fog of war | rendered | D19 |
| e42 | Air superiority shading per region | strategic air map mode | D15 |
