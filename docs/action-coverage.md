# Action coverage: every action a player or the game's AI takes, and how the LLM takes it

Written 2026-12-27 against `origin/main` 47ba262c, HOI4 1.20.2.1 (PE timestamp 1797266916), with the DLC owned on the rig: La Resistance, Battle for the Bosporus, No Step Back, By Blood Alone, Arms Against Tyranny, Gotterdammerung, No Compromise No Surrender, Poland: United and Ready. The game also ships Together for Victory, Death or Dishonor, Waking the Tiger and Man the Guns to everybody (`integrated_dlc/` of the install), so those are active too. Not owned: Thunder at Our Gates and the rest. Issue #1027.

The owner's rule: the LLM can take every action that a human player, or the game's own AI, can take for its country, at the same cost and no more. This page lists those actions bottom-up and grades how the LLM takes each one today. It mirrors [perception-coverage.md](perception-coverage.md), which does the same for what the LLM sees.

## How to read the columns

**Grade**: `exact` = the same command a player's click or the AI posts, or a script effect at the same cost and under the same conditions; `costlier` = a script effect that can charge more than a human pays (never less); `steer` = the LLM only weights the game's AI, which decides; `none` = no route; `excluded` = a DLC that is not owned, or work another agent owns (raids). A row's grade is its best route; the Route column names the others.

**Proof**: `live` = the route ran in a rig game and its effect was read back; `static` = the command's layout was read from the executable and the route posts it only with `unproven=<domain>` (docs/control-levels.md) until a rig run confirms it; `offline` = offline tests only; `none`.

**Commands**: the `CCommand` classes of hoi4.exe that carry the action (RTTI names, `hoi4_harness.cmdmap`; `NRaids::NNet::` and the other namespaces kept). An action with no class of its own (every diplomatic send is one `CDiplomaticActionCommand` with a different action object) lists none and says which row carries the class.

## Method

1. **Commands (a).** `cmdmap.command_map` over the installed hoi4.exe (read only): 462 classes derive from `CCommand`. Each is assigned to exactly one action row or to one non-action kind (network, lobby and session, chat, names and looks, screen state, the AI's bookkeeping); the assignment is `classes` in the JSON. Where a class was read further (layouts in `src/hoi4_harness/data/cmd_layouts.json`, the deserializer, validity and Execute slots), the row's note says so; the rest were assigned by name and by the screen that posts them.
2. **Interface (b).** Every `.gui` file under `interface/` was scanned for interactive controls (`buttonType`, `checkboxType`, `editBoxType`, `dropDownBoxType`): 188 files. The in-game screens with controls are tied to rows in [The interface](#the-interface-b); front end, settings, multiplayer, tutorial, debug and cosmetic files are excluded as in [perception-completeness.md](perception-completeness.md).
3. **The AI (c).** What the game's AI does for a country: the 109 classes the command map attributes to the AI's post wrapper (`posted_by` has `ai`), the `ai_strategy` types vanilla uses (`common/ai_strategy`, 123 types), and the effects documentation for script routes (what an effect skips is why a route is `none` rather than `exact`). The attribution undercounts: the AI researches and starts projects, yet `CSetResearchCommand` and `CStartProjectCommand` show no AI post site, so an action is listed when the player or the AI takes it.
4. **The harness (d).** Every order kind (`tools.kinds`, 64), the tools (`front_intent`, `game_clock`), the command routes (`prodcmd.ProductionRoute`, `deskcmd` Event, Diplomacy, Focus and Doctrine routes, `ordergroup`, `orderassign`, the micro controller), `live_routes`, the REFUSED lists, `tools.NOT_FAITHFUL`, `control_profile.DOMAINS` and docs/control-levels.md. Each grade was set from the code and the layout status, not from those docs' claims.

## Keeping it honest (#1027)

[action-coverage.json](action-coverage.json) holds every row and the class index. `tests/test_1027_action_coverage.py` fails when the doc and the JSON disagree on a row's grade or proof, when a command class of the 462 is unassigned or assigned twice, when an `exact`, `costlier` or `steer` row names no test file, or names one that does not exist or does not mention the row's `key` (its order kind or command class), when a `none` row names no reason, or when the Counts table is not the rows' counts (`python scripts/action_counts.py --write` rewrites it). A row moves up a grade only with its route and a test, and from `static` to `live` only with a rig run.

## Counts

| Area | Rows | Exact | Costlier | Steer | None | Excluded |
|---|---|---|---|---|---|---|
| Production | 13 | 6 | 2 | 0 | 5 | 0 |
| Construction | 7 | 3 | 0 | 0 | 4 | 0 |
| Research and doctrines | 5 | 3 | 0 | 1 | 1 | 0 |
| Focus, decisions and events | 9 | 5 | 0 | 2 | 2 | 0 |
| Politics | 11 | 5 | 0 | 2 | 4 | 0 |
| Diplomacy and factions | 36 | 15 | 0 | 14 | 7 | 0 |
| Trade and the market | 3 | 0 | 0 | 1 | 2 | 0 |
| Army organisation | 18 | 2 | 1 | 2 | 13 | 0 |
| Battle plans | 8 | 0 | 0 | 7 | 1 | 0 |
| Unit micro (audit only: the micro work owns it) | 5 | 4 | 0 | 0 | 1 | 0 |
| Navy | 10 | 1 | 0 | 2 | 7 | 0 |
| Air | 10 | 0 | 0 | 1 | 9 | 0 |
| Intelligence | 8 | 8 | 0 | 0 | 0 | 0 |
| Supply | 4 | 0 | 0 | 1 | 3 | 0 |
| Special projects and MIOs | 9 | 5 | 0 | 1 | 3 | 0 |
| Clock | 2 | 2 | 0 | 0 | 0 | 0 |
| Raids (excluded: the raids agent owns them) | 1 | 0 | 0 | 0 | 0 | 1 |
| **All** | **159** | **59** | **3** | **34** | **62** | **1** |

Of the exact rows, 50 are proven live, 7 are static (posted only as unproven) and 2 are tested offline only. Command classes: 462, of which 347 carry an action row and 115 are not actions (list below).

The mechanics guide's matrix (58 mechanics, under game_ai 8 faithful, 32 steer only, 18 nothing) counted mechanics, not actions, and predates the command routes. It is superseded here for actions.

## The biggest gaps, and the build order

Owner's priorities first, then what matters most to winning and is used most:

1. **X1 Start a special project** (exact, static until a rig run): `CStartProjectCommand` with `CAttachScientistCommand` (#1020).
2. **D24 Answer requests** (exact, static): `answer_request` answers a person's request by the popup's own command while the DLL holds the AI's answer back ([person-requests.md](person-requests.md), #1294); the rig run is what is left.
3. **R1 Research** (exact, static): `set_research` posts `CSetResearchCommand`, the research screen's command ([research-commands.md](research-commands.md), #1089); the rig run is what is left.
4. **AR2 air missions** (steer): `CStratAirSetMissionCommand`; then **AR1** wing bases. (N1 naval missions, regions and moves are exact since #1235 and #1460.)
5. **I4, I5 Spy missions and operations** (built as commands, not proven live: #1075, #1076): `CSetOperativeMissionCommand`, `CCreateOperationCommand` / `CLaunchOperationCommand`.
6. **A4 Training divisions** (steer), **PR7** conversion, **C3-C5** railways and the construction queue, **G6** garrison templates, **N2-N3** fleets, repair and refit, **D7/D12/D19** sends that are steered (a `CDiplomaticActionCommand` with each action object, as D3 does for three).

Battle plans (B rows) stay steer: the micro work moves the divisions, and drawing the AI's plan objects directly is after these.

## Production

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| PR1 | Open a production line | `CAddProductionLineCommand`, `CAddMassProductionsLineCommand` | exact | live | production=command: ProductionRoute posts CAddProductionLineCommand; add_production_line (mod effect add_equipment_production) is a head start the AI keeps or drops | - |
| PR2 | Set the factories on a line | `CAddProductionLineFactoriesCommand`, `CProductionLineInterfaceFactoriesScaleCommand`, `CAddMassFactoryAssignmentCommand` | exact | live | production=command: ProductionRoute and set_line_factories (CAddProductionLineFactoriesCommand, confirmed; the order needs unproven=production, #1348) | - |
| PR3 | Change what a line builds (equipment or variant) | `CSetProductionLineCommand` | exact | live | production=command: ProductionRoute (CSetProductionLineCommand, confirmed) | - |
| PR4 | Reorder production lines | `CChangeProductionLinePriorityCommand`, `CSetProductionLinePriorityCommand` | exact | live | production=command: move_line (CChangeProductionLinePriorityCommand, confirmed; unproven=production, #1348) | - |
| PR5 | Remove a production line | `CRemoveProductionLineCommand`, `CMassRemoveProductionsLineCommand`, `CRemoveAllProductionLineCommand` | exact | live | production=command: close_line (CRemoveProductionLineCommand, confirmed; unproven=production, #1348) | - |
| PR6 | Set a line's amount to produce | `CSetProductionLineAmountToProduceCommand` | exact | live | production=command: ProductionRoute (confirmed) | - |
| PR7 | Convert equipment on a line (conversion line) | `CSetProductionLineConvertCommand` | none | none | - | the AI posts it; no layout read, no effect |
| PR8 | Line placement and a carrier line's air wing composition | `CSetProductionLinePlacementCommand`, `CSetNavalProductionLineAirWingCompositionCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetProductionLinePlacementCommand |
| PR9 | Delete stockpiled equipment | `CStockpiledEquipmentDeleteCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CStockpiledEquipmentDeleteCommand |
| PR10 | Design an equipment variant (tank, ship, plane designer; the upgrade designer) | `CCreateEquipmentVariantCommand`, `CUpdateEquipmentVariantCommand` | costlier | offline | design_equipment: the variant effect with the designer's experience charged as an upper bound | can charge more than the designer asks; no command route |
| PR11 | Mark a variant obsolete, auto-upgrade, dynamic version | `CSetObsoleteEquipmentVariantCommand`, `CSetAutoUpgradedEquipmentVariantCommand`, `CSetUseDynamicVersionPositioningVariantCommand` | costlier | offline | design_equipment obsolete_older (older variants only, at design time) | no route for a standalone obsolete or auto-upgrade toggle |
| PR12 | Assign an MIO (manufacturer) to a production line | `CSetIndustrialManufacturerCommand` | none | none | - | NOT_FAITHFUL 'MIO assignment to a line or research'; the AI posts it |
| PR13 | Ship refit lines (refit ships to a newer design, their deployment target) | `CRemoveShipRefitProductionLineCommand`, `CSetShipRefitDeploymentTargetCommand` | none | none | - | Man the Guns is active here: the game ships it to everybody in integrated_dlc/ (dlc023_man_the_guns, with Together for Victory, Death or Dishonor and Waking the Tiger). No route today: no script effect refits a ship and the harness offers no order (tools.NOT_FAITHFUL 'Refit, repair'); the way in is the command DLL posting the refit line's command. The ship designer itself is PR10 |

## Construction

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| C1 | Queue a state building (factories, infrastructure, air base, AA, radar, refinery, energy) | `CAddConstructionCommand` | exact | live | queue_construction (add_building_construction: built by civilian factories as queued); construction_target, construction_level_target steer the AI's own queue | - |
| C2 | Queue a province building (fort, coastal fort, naval base, supply hub) | - | exact | live | queue_province_building (add_building_construction with province) | the same CAddConstructionCommand as C1 |
| C3 | Build a railway | `CBuildRailwayCommand` | none | none | - | queue_province_building refuses railways: the path is the screen's; the AI posts it |
| C4 | Upgrade a railway level | `CChangeRailwayConstructionLeveLCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CChangeRailwayConstructionLeveLCommand |
| C5 | Cancel or remove queued construction | `CRemoveConstructionCommand`, `CRemoveAllConstructionCommand` | none | none | - | NOT_FAITHFUL 'edit queued construction' |
| C6 | Remove a building level, replace a building, convert a factory | `CRemoveBuildingLevelCommand`, `CReplaceBuildingCommand`, `CConvertFactoryCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CRemoveBuildingLevelCommand |
| C7 | Dismantle a special project facility, or stop dismantling | `CDismantleFacilityCommand`, `CAbortDismantleFacilityCommand` | exact | live | projects=command: ProjectRoute posts CDismantleFacilityCommand, CAbortDismantleFacilityCommand for dismantle_facility (#1295) | 100 days; abort stops it; the end of the 100 days was not waited for |

## Research and doctrines

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| R1 | Pick a technology to research (and cancel one) | `CSetResearchCommand`, `CUnlockResearchCommand` | exact | live | research=command: set_research puts a technology in a slot, or changes the slot (ResearchRoute, CSetResearchCommand, #1089); steer_research (live) names the AI's next one | the AI never replaces a technology under way, it only fills empty slots (0x13a5bac); emptying a slot and paying experience for a technology (CUnlockResearchCommand) are not carried |
| R2 | Choose between exclusive technologies | `CSetXORResearchCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetXORResearchCommand |
| R3 | Take a grand doctrine | `NDoctrines::CUnlockGrandDoctrineCommand` | exact | static | doctrines=command: DoctrineRoute posts CUnlockGrandDoctrineCommand (unproven=doctrines); the mod's set_doctrine charges the base cost (no reductions: costlier) | - |
| R4 | Take a subdoctrine | `NDoctrines::CUnlockSubDoctrineCommand` | exact | static | as R3, CUnlockSubDoctrineCommand | - |
| R5 | Unlock faction doctrine sharing | `NFactions::CUnlockFolderDoctrineSharingCommand` | steer | offline | faction_initiative_priority unlock_doctrine_sharing | - |

## Focus, decisions and events

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| F1 | Pick a national focus | `CSetNationalFocusCommand` | exact | static | focus=decide: the pick gate makes the AI take the LLM's pick at the game's cost; focus=command: FocusRoute posts CSetNationalFocusCommand (unproven=focus) | - |
| F9 | Bypass a focus whose bypass holds | `CBypassNationalFocusCommand` | none | none | - | focus_bypass.py only judges whether a bypass holds |
| F2 | Cancel the running focus | `CDropCurrentNationalFocusCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CDropCurrentNationalFocusCommand |
| F3 | Pick or drop a continuous focus | `CSetContinuousFocusCommand`, `CDropContinuousFocusCommand` | steer | offline | steer_patch weight gate on each continuous focus steers the AI to it | - |
| F4 | Take a decision | `CSelectDecisionCommand` | exact | live | take_decision / press: the decision's own conditions, its cost charged, then its effect | - |
| F5 | Take a targeted decision | `CSelectTargetedDecisionCommand` | exact | live | take_decision with target | - |
| F6 | Press a button in a custom window or focus inlay | `CExecuteScriptedWindowEffect`, `CExecuteButtonCommand` | exact | live | press / click_gui_button | - |
| F7 | Answer an event | `CSelectEventOptionCommand` | exact | static | events=decide: answer_events gate (the AI takes the LLM's option); events=command: EventRoute posts CSelectEventOptionCommand for an event pending in a human slot (unproven=events) | an AI-run country's events are answered in the call that fires them, so the gate is the route there |
| F8 | Send a scripted diplomatic action | - | steer | offline | steer_patch weight gate on scripted_diplomatic_actions steers the AI to it | CDiplomaticActionCommand with a CScriptedDiplomaticAction |

## Politics

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| G1 | Change a law (economy, trade, conscription) | `CAddIdeaCommand`, `CReplaceIdeaCommand`, `CRemoveIdeaCommand` | exact | live | change_law: allowed and available checked, the law's political power charged | - |
| G2 | Hire an advisor, minister, designer or chief | `CAddAdvisorCommand`, `CReplaceAdvisorCommand` | exact | live | hire_advisor: political power charged | - |
| G3 | Dismiss an advisor | `CRemoveAdvisorCommand` | exact | live | fire_advisor | - |
| G4 | Take an army, navy or air spirit for experience | - | steer | offline | steer_spending land_xp army_spirit (and navy, air) | the same CAddIdeaCommand as G1 |
| G5 | Set occupation law (default, per country, per state) | `CSetDefaultCountryOccupationPolicyCommand`, `CSetOccupationPolicyCommand`, `CSetStateOverrideOccupationPolicyCommand` | exact | live | set_occupation_law | - |
| G6 | Set garrison templates and priority | `CSetCountryGarrisonTemplateCommand`, `CSetStateGarrisonTemplateCommand`, `CSetMainGarrisonTemplateCommand`, `CSetCountryGarrisonPriorityCommand` | none | none | - | NOT_FAITHFUL 'Garrison templates' |
| G7 | Release a country as a puppet or free nation | `CReleaseCountryCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CReleaseCountryCommand |
| G8 | Reinstate a government in exile | `CReinstateExileCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CReinstateExileCommand |
| G9 | Promote a character to leader, give or retire a role | `CPromoteToCountryLeaderCommand`, `CAddAdvisorRoleToCharacterCommand`, `CRetireCharacterCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CPromoteToCountryLeaderCommand |
| G10 | Recruit a scientist (political power) | `CRecruitScientistCommand` | exact | live | projects=command: ProjectRoute posts CRecruitScientistCommand for recruit_scientist (#1292) | at the screen's price; refused when the country cannot pay |
| G11 | Ask a subject for expeditionary forces, or for manpower | `CRequestExpeditionariesCommand`, `CAmendForeignManpowerActionCommand`, `NFactions::CUseFactionMemberManpower` | steer | offline | diplomacy_steer request_expeditionary_forces, request_foreign_manpower | - |

## Diplomacy and factions

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| D1 | Improve relations | - | steer | offline | diplomacy_steer improve_relation | every send is CDiplomaticActionCommand (D-rows list it once, D3) |
| D2 | Guarantee independence; revoke a guarantee | - | exact | live | diplomacy_act guarantee; revoke_guarantee (15 political power) | - |
| D3 | Offer a non-aggression pact | `CDiplomaticActionCommand` | exact | live | diplomacy=command: DiplomacyRoute posts CDiplomaticActionCommand(CNonAggressionPactAction); otherwise diplomacy_steer non_aggression_pact | - |
| D4 | Offer military access | - | exact | live | as D3, COfferMilitaryAccessAction (offer_military_access) | SWE's offer seen waiting with HAI (PSEND, 2027-01-01) |
| D5 | Request military access, docking rights or air base access | - | exact | live | diplomacy=command: send_request posts the screen's command (SendRoute, #1401); set_ai_directive ask_* / offer_* only leans the AI | military access, air bases and docking rights seen in force after an LLM country's request (PSEND and G3REQ, 2027-01-01) |
| D6 | Invite into our faction | - | exact | live | as D3, COfferJoinFactionAction (offer_join_faction) | ENG's invitation to COL arrived and COL's LLM refused it (G3REQ, 2027-01-01); none accepted by an LLM country was seen |
| D7 | Ask to join a faction | - | exact | live | as D5, CJoinFactionAction (send_request join_faction, #1496); set_ai_directive ally leans the AI | COL's request to GER went out and GER refused (G3REQ, 2027-01-01); none accepted or waiting in a save was seen |
| D8 | Leave a faction | - | exact | live | diplomacy_act leave_faction | - |
| D9 | Remove a member; dismantle the faction | - | exact | live | kick_from_faction, dismantle_faction | - |
| D10 | Call allies to war | - | none | none | - | no order names the call; the AI decides when to call. CDiplomaticActionCommand with a CCallAllyAction (D3 carries the class); the way in is DiplomacyRoute |
| D11 | Embargo a country, or lift it | - | exact | live | trade_embargo (100 political power scaled, the threshold held) | - |
| D12 | Send lend-lease | - | steer | offline | set_ai_directive lend_lease | - |
| D13 | Request lend-lease, amend incoming lend-lease | `CAmendIncomingLendLeaseActionCommand` | none | none | - | NOT_FAITHFUL 'Requesting lend-lease' |
| D14 | Send volunteers; recall them | - | steer | offline | set_ai_directive volunteers (send); recall_volunteers is exact | - |
| D15 | Send or return an expeditionary force | - | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL |
| D16 | Request a licence, cancel one, grant one | - | steer | offline | diplomacy_steer request_licensed_production; grant_license leans the answer | - |
| D17 | Send an attache; recall it | - | steer | offline | diplomacy_steer send_attache; recall_attache is exact | - |
| D18 | Justify a war goal | - | steer | offline | diplomacy_steer generate_wargoal, set_ai_directive prepare_war | create_wargoal would skip the justification time: refused |
| D19 | Declare war | - | steer | offline | set_ai_directive declare_war | - |
| D20 | Boost party popularity, stage a coup | - | none | none | - | no steer listed for these two actions |
| D21 | Ask for or give control of a state | - | steer | offline | diplomacy_steer ask_for_state_control, give_state_control | - |
| D22 | Raise our autonomy, reduce a subject's | `CPromoteAutonomyCommand`, `CRemoveAutonomyCommand` | steer | offline | diplomacy_steer increase_autonomy, reduce_autonomy | - |
| D23 | Transfer spymaster or an agency head to an ally | - | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL |
| D24 | Answer a request (access, docking, air base, call to arms, faction, lend-lease, licence, peace) | `CIncomingDiplomaticActionActingCommand` | exact | live | diplomacy=command: answer_request answers by the popup's own command while the DLL holds the AI's answer back (HeldRequestRoute): a person's request of any kind (#1294; fallback RequestRoute, #1028: the matching proposal, or the automatic response of D34) and any country's request of the kinds without an order (#1329). The other kinds of a country the AI runs are answered by diplomacy_steer accept / refuse, a decisive standing value per sender | owner priority 2. Exact per request; one left 25 game days goes to the game's AI. A call to arms the faction's rules accept by themselves never waits. docs/person-requests.md; seen live: refusing and accepting by id, and ahead; lend-lease asked for, volunteers, expeditionary forces, licence access and a peace proposal were never sent in a live run |
| D25 | Naval blockade (Battle for the Bosporus action) | - | steer | offline | naval_blockade (at launch, not live) | - |
| D26 | Peace conference bids and turns | `CEndTurnPeaceConferenceCommand`, `CPassPeaceConferenceCommand`, `CDonePeaceConferenceCommand` | steer | live | peace_aims: the AI bids for the LLM's aims at the conference's price | - |
| D27 | Offer or accept peace (surrender) | - | steer | offline | accept_surrender / refuse_surrender directives | - |
| D28 | Create a faction | `CCreateFactionCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CCreateFactionCommand |
| D29 | Add a faction goal | `NFactions::CAddFactionGoalCommand` | exact | live | add_faction_goal | - |
| D30 | Change a faction rule | `NFactions::CSetFactionRuleCommand`, `NFactions::CEraseFactionRuleCommand` | steer | live | set_faction_rule (the AI pays 1 initiative) | - |
| D31 | Faction upgrades | `NFactions::CSetFactionUpgradeCommand` | steer | offline | faction_initiative_priority program | - |
| D32 | Faction theaters and the faction commander | `NFactions::CCreateFactionTheater`, `NFactions::CModifyFactionTheater`, `NFactions::CClearFactionTheater`, `NFactions::CFactionSetCommanderCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting NFactions::CCreateFactionTheater |
| D33 | Faction intelligence advisor slots | `NFactions::CUpdateIntelligenceAdvisorSlotCommand`, `NFactions::CRemoveIntelligenceAdvisorFromSlotCommand` | exact | live | run_agency take_faction_post, ask_for_faction_post, appoint_post_advisor, leave_faction_post (intelligence=command) | taking the operations post and asking an ally for it (P8R); leaving a post (P8ADV) and putting an advisor in one (P8ADV2); the requests for the other two posts wait for their own layouts (#1287, #1300) |
| D34 | Set automatic responses: always accept or decline one kind of foreign request, or all of them | `CSetAutoDiplomaticResponseCommand` | exact | live | diplomacy=command: answer_request sets and clears CSetAutoDiplomaticResponseCommand for the LLM's country (RequestRoute, #1028) | the diplomacy screen's Auto Responses. Execute 0x11917a0 writes the country's map by action id (+0x360, saved as diplo_action_acceptance); a request's Execute (0x1190fe0 -> 0xda60b0) reads the recipient's map before the request is queued, whoever runs the recipient. Per kind, not per sender |
| D35 | Share a special project facility with the faction, or take it back | `NFactions::CAddFactionProgramCommand`, `NFactions::CRemoveFactionProgramCommand` | exact | live | projects=command: ProjectRoute posts CAddFactionProgramCommand, CRemoveFactionProgramCommand for share_facility (#1328) | 1 faction initiative, 3 facilities at most |
| D36 | Lend a scientist to an ally's shared facility, or call them home | `NFactions::CFactionAttachScientistCommand`, `NFactions::CFactionUnattachScientistCommand` | exact | live | projects=command: ProjectRoute posts CFactionAttachScientistCommand for lend_scientist and CFactionUnattachScientistCommand for recall_scientist (#1328) | 25 political power, one per country and facility, 3 at most; 10 days to come home, for the last one that joined the facility only: the game loses the others (#1403) |

## Trade and the market

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| T1 | Trade for resources | `CCreateTradeCommand` | none | none | - | trade law is G1 |
| T2 | Auto-import settings | `CSetAutoImportAcceptedShortageCommand`, `CSetAutoImportBudgetCommand`, `CSetAutoImportEnabledCommand`, `CSetAutoImportFuelToppingCommand`, `CSetAutoImportPrioritizeFuelCommand`, `CSetAutoImportPriorityCommand` (+1) | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetAutoImportAcceptedShortageCommand |
| T3 | Buy and sell on the international market | `NInternationalMarket::CMarketStockpileEquipmentTransferCommand`, `NInternationalMarket::CMarketStockpileClearCommand`, `NInternationalMarket::COverrideMarketEquipmentPriceLevelsCommand`, `NInternationalMarket::CSetMarketRequestAutomationOptionsCommand` | steer | offline | steer_market | - |

## Army organisation

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| A1 | Create a division template | `CCreateDivisionTemplateCommand` | exact | offline | design_division_template (creating is free, as in the designer) | hidden while the live channel is on (list arguments) |
| A2 | Edit a division template | `CUpdateDivisionTemplateCommand` | costlier | offline | edit_template: add only, the designer's experience as an upper bound | removing or swapping battalions has no route |
| A3 | Delete, obsolete or reorder templates | `CRemoveDivisionTemplateCommand`, `CSetObsoleteDivisionTemplateCommand`, `CReorderTemplateListCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CRemoveDivisionTemplateCommand |
| A4 | Train divisions (deployment lines) | `CCreateConveyorCommand`, `CCreateConveyorExtendedCommand`, `CAddConveyorLineCommand`, `CDeployConveyorCommand`, `CDeployConveyorLineCommand`, `CRemoveConveyorCommand` (+10) | steer | offline | steer_army build, divisions, roles | mapped by name: the 'conveyor' family is the deployment queue (not read further) |
| A18 | Change a division's template | `CSetArmyTemplateCommand` | none | none | - | the AI posts it |
| A5 | Disband a division | `CDeleteUnitCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CDeleteUnitCommand |
| A6 | Armies, army groups, theaters: create, assign, merge, split | `CArmyGroupCommand`, `COrderGroupCommand`, `CAssignToArmyGroupCommand`, `CRemoveFromArmyGroupCommand`, `CMergeArmiesCommand`, `COrderMembersFairSplitCommand` (+8) | exact | static | micro=command: ordergroup.py (COrderGroupCommand, class tests), orderassign.py (COrderAssignCommand) | only creating a group and putting divisions in it are built; owner: micro |
| A7 | Assign a general or field marshal | `CSetArmyLeaderCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetArmyLeaderCommand |
| A8 | A general's preferred tactic | `CSetArmyLeaderPreferredTacticCommand`, `CSetPreferredTacticCommand` | none | none | - | NOT_FAITHFUL 'Preferred tactic' |
| A9 | Leader traits, promotion, new leaders | `CLearnTraitCommand`, `CPromoteUnitLeaderCommand`, `CCreateUnitLeaderCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CLearnTraitCommand |
| A10 | Division medals and field officers | `CGiveMedalCommand`, `CUpgradeDivisionOfficerCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CGiveMedalCommand |
| A11 | Deploy or withdraw an army HQ | `CDeployArmyHqCommand`, `CWithdrawArmyHqCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CDeployArmyHqCommand |
| A12 | Reinforcement and upgrade priority | `CSetCountryReinforcementPriorityCommand`, `CSetCountryUpgradePriorityCommand`, `CSetArmyToConsolidateForUnit`, `CSetSupplyReinforcementPriorityCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetCountryReinforcementPriorityCommand |
| A13 | Army deception (fake template) | `CSetArmyFakeTemplateCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetArmyFakeTemplateCommand |
| A14 | Use a general's ability | `CTriggerAbilityCommand` | steer | offline | ability weights (steer_patch kind ability, fronts) | - |
| A15 | Exercises (army training) | `COrderSetTrainingCommand` | none | none | - | NOT_FAITHFUL 'exercises' |
| A16 | Army motorization, cohesion, execution style, leader proximity | `CSetOrderGroupMotorizationCommand`, `CSetOrderGroupCohesionTypeCommand`, `CSetOrderGroupExecutionTypeCommand`, `CSetOrderGroupLeaderProximityCommand` | none | none | - | CSetOrderGroupExecutionTypeCommand has a static layout, no route; NOT_FAITHFUL 'Army motorization button' |
| A17 | Railway guns | `CAssignRailwayGunToOrdersGroup`, `CUnassignRailwayGunFromOrdersGroup`, `CRailwayGunManualOrderCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CAssignRailwayGunToOrdersGroup |

## Battle plans

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| B1 | Draw a front line | `COrderNewFrontCommand` | steer | live | set_front_order, front_intent, set_ai_posture | - |
| B2 | Draw an offensive arrow | `COrderSetPathCommand` | steer | live | set_front_order push/attack/exploit | - |
| B3 | Draw a fallback line | `COrderNewFallbackCommand`, `COrderReplaceFallbackCommands`, `CSetSelectedArmyGroupFallback` | steer | live | set_front_order hold / front_intent pull back | - |
| B4 | Execute or stop a plan | `COrderExecuteCommand` | steer | live | set_front_order hold switches the attack off | COrderExecuteCommand has a static layout, unused |
| B5 | Delete, edit, connect and split plans | `COrderDeleteCommand`, `COrderDeleteAllCommand`, `COrderReshapeCommand`, `COrderConnectCommand`, `COrderReconnectCommand`, `COrderInsertFrontCommand` (+15) | steer | live | the AI draws and edits its plans; set_front_order weights them | COrderAssign/Unassign are micro's (A6) |
| B6 | Naval invasion plan | `CAddNavalInvasionTargetCommand`, `COrderSetInvasionSourceCommand`, `CRemoveNavalInvasionTargetCommand` | steer | live | set_front_order invade, naval_invasion_priority, invasion_sea_control | - |
| B7 | Paradrop plan | `COrderSetParadropSourceCommand`, `COrderSetParadropTargetCommand`, `COrderDeleteAirborneNavalCommand` | none | none | - | NOT_FAITHFUL 'paradrop targets' |
| B8 | Area defense orders | `CCreateAreaDefenseCommand`, `CEditAreaDefenseStateCommand`, `CSetAreaDefenseSettingCommand` | steer | offline | set_front_order reserve / hold in a state | - |

## Unit micro (audit only: the micro work owns it)

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| U1 | Move divisions | `CMoveCommand`, `CMassMoveCommand`, `CMassCancelMovementCommand` | exact | live | micro=command: front intent moves post CMoveCommand | owner: micro |
| U2 | Strategic redeployment | `CStrategicRedeploymentCommand` | exact | live | micro=command | owner: micro |
| U3 | Attack and support attack | `CSupportAttackCommand` | exact | static | micro=command (static layout) | owner: micro |
| U4 | Cancel a move, stop a retreat | `CCancelMovementCommand`, `CCancelRunningAwayCommand` | exact | static | micro=command (CCancelMovementCommand static) | owner: micro |
| U5 | Naval transport of land units | `CTransportUnitCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CTransportUnitCommand; owner: micro |

## Navy

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| N1 | A fleet's mission, regions and target | `CNavalMissionSetTypeCommand`, `CNavalMissionSetRegionsCommand`, `CNavalMissionAddRegionCommand`, `CNavalMissionRemoveRegionCommand`, `CNavalMissionSetTargetCommand`, `CNavalMissionMoveCommand` (+2) | exact | live | navy=command: fleet_order mission, add_region, remove_region, set_regions, move (CNavalMissionSetTypeCommand, CNavalMissionAddRegionCommand, CNavalMissionRemoveRegionCommand, CNavalMissionSetRegionsCommand, CNavalMissionMoveCommand; confirmed in P1b, P10R3/P10R4 and P11b, #1235, #1460); also set_region_order, naval_mission_priority, steer_navy, coast_defense, navy_reflex | a fleet's target (CNavalMissionSetTargetCommand) and the mass moves have no order; the move's arrival and a move in a sea war with the AI filter on are not seen live |
| N2 | Create, merge, split and reorganise fleets and task forces | `CCreateFleetCommand`, `CMergeNaviesCommand`, `CReorganizeShipsCommand`, `CMoveShipsCommand`, `CNavyDetachShipsAndMergeCommand`, `CRestructureShipsToTaskforceCompositions` (+4) | none | none | - | NOT_FAITHFUL 'creating or merging task forces' |
| N3 | Repair and refit ships, the repair queue | `CNavyRepairNowCommand`, `CNavyRepairModeCommand`, `CNavyDetachShipsAndRepairCommand`, `CNavyDetachShipsAndRefitCommand`, `CNavyCancelRepairCommand`, `CNavyCancelRefitCommand` (+9) | none | none | - | NOT_FAITHFUL 'Refit, repair' |
| N4 | Engagement level, disengage, cancel activity | `CSetNavyEngagementCommand`, `CDisengageFromNavalCombatCommand`, `CNavyCancelActivityCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetNavyEngagementCommand |
| N5 | A fleet's home base | `CSetFleetHomeBaseCommand`, `CAutomateHomebaseForFleetCommand` | steer | live | set_region_order home_base | - |
| N6 | Admirals and naval headquarters | `CSetFleetLeaderCommand`, `CAssignAdmiralToNavyHeadquarter`, `CRemoveAdmiralFromNavyHeadquarter`, `CSetNavyTheaterGroupForCommand`, `CSetNavyTheaterGroupImportantCommand`, `CReorderNavyTheaterGroupCommand` (+1) | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetFleetLeaderCommand |
| N7 | Reserve fleet, pride of the fleet, carrier stance, replenishment | `CSetAsReserveFleetCommand`, `CSetPrideOfTheFleetCommand`, `CSetCarrierDefensiveStance`, `CSetCarrierStickyMissionAreaCommand`, `CNavySetUnderwayReplenishmentCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetAsReserveFleetCommand |
| N8 | Keep the navy out of a region | `CSetNavalRegionAccessCommand` | steer | live | set_region_order avoid | - |
| N10 | Ship captains (No Compromise, No Surrender) | `CUpgradeShipCaptainCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CUpgradeShipCaptainCommand |
| N9 | Scuttle a ship; where new ships deploy | `CDeleteShipCommand`, `CSetNavalDeploymentTargetCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CDeleteShipCommand |

## Air

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| AR1 | Base an air wing, move it between regions | `CDeployAirWingCommand`, `CStratAirTransferCommand`, `CStratAirCancelTransferCommand`, `CMoveAirWingAndAirGroupToAirTheatreCommand`, `CMoveAirWingToAirGroupCommand`, `CMoveAirGroupAndAirTheatreToFreeCommand` | none | none | - | NOT_FAITHFUL 'One air wing's mission or base' |
| AR2 | An air wing's mission | `CStratAirSetMissionCommand`, `CStratAirEnableMissionCommand` | steer | live | air_mission by region; set_region_order air_superiority | steer-only lever in the owner's next priority |
| AR3 | Aggression and day or night | `CStratAirChangeAggressivnessCommand`, `CStratAirDayNightCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CStratAirChangeAggressivnessCommand |
| AR4 | Split or merge wings | `CStratAirSplitCommand`, `CStratAirConsolidateCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CStratAirSplitCommand |
| AR5 | Assign an ace | `CAssignAceCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CAssignAceCommand |
| AR6 | Disband a wing | `CDeleteAirWingCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CDeleteAirWingCommand |
| AR7 | Attach a wing to an army | `CAttachAirWingToArmyCommand`, `CDetachAirWingFromArmyCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CAttachAirWingToArmyCommand |
| AR8 | Bombing priority | `CToggleBombingPriorityCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CToggleBombingPriorityCommand |
| AR9 | Wing reinforcement priority, preference and equipment niche | `CSetWingReinforcementPriorityCommand`, `CSetWingReinforcementPreferenceCommand`, `CSetWingEquipmentNicheCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetWingReinforcementPriorityCommand |
| AR10 | Move air equipment to reserves, ground crews | `CStratAirMoveEquipmentCommand`, `CStratAirMoveEquipmentToReservesCommand`, `CMoreGroundCrewsCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CStratAirMoveEquipmentCommand |

## Intelligence

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| I1 | Found the intelligence agency | `CIntelligenceAgencyCreationCommand`, `CIntelligenceAgencyCancelCreationCommand` | exact | live | run_agency found, cancel_founding (intelligence=command) | without the command route the AI founds it; steer_intelligence factories weighs its spending |
| I2 | Agency upgrades | `CIntelligenceAgencyQueueUpgradeCommand`, `CIntelligenceAgencyUpgradeCommand`, `CIntelligenceAgencyCancelUpgradeCommand` | exact | live | run_agency queue_upgrade, unqueue_upgrade, cancel_upgrade (intelligence=command) | without the command route: agency_upgrade, steer_intelligence branch (steer, live) |
| I3 | Recruit an operative | `CRecruitOperativeCommand` | exact | live | recruit_operative: only into a slot the game opened (create_operative_leader bypass_recruitment) | at intelligence=command hire_operative picks the operative (live) |
| I4 | An operative's mission | `CSetOperativeMissionCommand` | exact | live | set_operative_mission (intelligence=command) | all eight missions; without the command route: spy_mission (steer, live) |
| I5 | Run an operation | `CCreateOperationCommand`, `CLaunchOperationCommand`, `CDeleteOperationCommand`, `CSetOperationTargetCommand`, `CReserveOperativeForOperationCommand`, `CSetOperationAutoCommenceCommand` (+2) | exact | live | prepare_operation, crew_operation, launch_operation, cancel_operation, change_operation, run_agency operations_priority (intelligence=command) | an operation that needs a token was prepared, not launched, and the end of a rescue was not seen; without the command route: spy_operation (steer, live) |
| I6 | Decrypt a cipher, activate the bonuses | `CStartStopDecryptionCommand`, `CActivateActiveDecryptionBonuses` | exact | live | run_decryption (intelligence=command) | without the command route: decrypt_cipher (steer, live) |
| I7 | Dismiss an operative | `CDismissOperativeCommand` | exact | live | dismiss_operative (intelligence=command) | by the command only: no script effect does it |
| I8 | Become spymaster | `CBecomeSpyMasterCommand` | exact | live | run_agency become_spy_master, ask_for_spy_master (intelligence=command) | without the command route: steer_intelligence spymaster (steer, offline) |

## Supply

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| S1 | Supply hub motorization | `CUpdateSupplyNodeCountrySettingsCommand` | none | none | - | NOT_FAITHFUL 'Supply-node motorization priority' |
| S2 | Move the supply capital | `CSetSupplyCapitalNodeCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetSupplyCapitalNodeCommand |
| S3 | Truck buffer, fuel priority, timed activity priority | `CSetSupplyTruckBufferRatioCommand`, `CSetFuelPriorityCommand`, `CSetTimedActivityDistributionPriorityCommand` | steer | offline | steer_army fuel (fuel only) | - |
| S4 | Scorched earth on a state | `CSetScorchedStateCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetScorchedStateCommand |

## Special projects and MIOs

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| X1 | Start a special project in a facility | `CStartProjectCommand` | exact | live | projects=command: ProjectRoute posts CStartProjectCommand, after CAttachScientistCommand when the facility has no lead (#1020); otherwise prefer_special_project steers | owner priority 1 |
| X2 | Attach or remove a scientist | `CAttachScientistCommand`, `CUnattachScientistCommand` | exact | live | projects=command: ProjectRoute posts CAttachScientistCommand, CUnattachScientistCommand for assign_scientist, remove_scientist (#1292) | the lead scientist; the supporting ones of a faction have no order |
| X3 | Stop a special project | `CStopProjectCommand` | exact | live | projects=command: ProjectRoute posts CStopProjectCommand for cancel_special_project (#1292) | 10 days until the facility is free |
| X4 | Pick a prototype reward option | `CPrototypeRewardOptionCommand` | exact | offline | prefer_prototype_option: the reward can only come with the picked option when the game rolls it | not verified in a game |
| X5 | Take an MIO trait, queue traits | `CUnlockIndustrialOrganisationTrait`, `CAddIndustrialOrgTraitToQueueCommand`, `CMoveIndustrialOrgTraitInQueueCommand`, `CRemoveIndustrialOrgTraitFromQueueCommand`, `CSetIndustrialOrgTraitsInQueueCommand` | exact | live | unlock_mio_trait, prefer_mio_trait: spends the MIO's own points | - |
| X6 | Attach an MIO policy | `CAttachPolicyToIndustrialOrgCommand` | steer | live | attach_mio_policy (the AI attaches it) | - |
| X7 | An MIO's task or research assignment | `CSetIndustrialOrganisationTaskCommand` | none | none | - | NOT_FAITHFUL 'MIO assignment to a line or research' |
| X8 | MIO auto-update designs | `CSetAutoUpdateDesignsForIndustrialOrgCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetAutoUpdateDesignsForIndustrialOrgCommand |
| X9 | Assign a design team | `CSetDesignTeamCommand` | none | none | - | no route today: no script effect does it and the harness offers no order; the way in is the command DLL posting CSetDesignTeamCommand |

## Clock

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| K1 | Pause and resume | `CPauseGame` | exact | live | game_clock (timing=command, the harness owns the clock) | - |
| K2 | Game speed | `CSetGameSpeedCommand`, `CIncreaseGameSpeedCommand`, `CDecreaseGameSpeedCommand` | exact | live | game_clock set_speed | - |

## Raids (excluded: the raids agent owns them)

| # | Action | Commands | Grade | Proof | Route today | Notes |
|---|---|---|---|---|---|---|
| RD1 | Raids: create, launch, cancel, settings; nuclear strikes | `NRaids::NNet::CCreateRaidCommand`, `NRaids::NNet::CExecuteRaidCommand`, `NRaids::NNet::CCancelRaidCommand`, `NRaids::NNet::CRemoveRaidCommand`, `NRaids::NNet::CSetRaidAutoComplete`, `NRaids::NNet::CSetRaidAutoLaunchOption` (+8) | excluded | none | raid_priority steers | owned by the raids agent; owner: raids. Gaps kept by decision (12-31): CRemoveRaidCommand (execute 0x1bce360 only hides a raid report from one country, cosmetic) and CSetCountryRaidsPriorityCommand (0x11ec300 writes the save's raids.countries priority, use unclear) have no route |

## The command classes (a)

Every class is in `classes` of the JSON with its row or kind and the command map's `posted_by`. The non-action kinds:

- **network** (20): `CCheckSyncCommand`, `CCheckSyncResponseCommand`, `CChunkReceived`, `CClientChecksumCommand`, `CClientOutOfSyncCommand`, `CClientPingCommand`, `CHourlyTickCommand`, `CMarkModifiedClientCommand`, `CPostHotJoinCommand`, `CQuit`, `CReadyAfterHotJoinCommand`, `CRequestGameStateSynchCommand`, `CRequestGameStateTransferCommand`, `CSendChunk`, `CSendPingCommand`, `CSetCoopHotJoinOptions`, `CSetGameUniqueId`, `CSetMPDebugSettings`, `CSetRandomSeed`, `CStartFileTransfer`
- **lobby and session** (23): `CAddHumanCommand`, `CAddPlayerCommand`, `CAskToCoopWithCountryCommand`, `CAutosave`, `CChangeCountryControllerCommand`, `CClearAllControllersCommand`, `CRemovePlayerCommand`, `CReopenLobbyCommand`, `CRequestReadyStatus`, `CResetCustomDifficultyMultipliers`, `CResetGameRules`, `CSelectBookmarkCommand`, `CSetAchievementsOK`, `CSetCountryControllerCommand`, `CSetCountryControllerTypeCommand`, `CSetCustomDifficultyMultiplier`, `CSetDLCsCommand`, `CSetDifficulty`, `CSetGamePlayOptions`, `CSetGameRuleOption`, `CSetReadyStatus`, `CStartGameCommand`, `CUpdateProfileBadgeCommand`
- **chat** (10): `CChatBuffer::CSendChatMessage`, `CChatBuffer::CWriteToChatBuffer`, `CChatCommand`, `CChatNewChannelCommand`, `CChatRequestSyncCommand`, `CChatSyncAllCommand`, `CChatUserJoinedChannelCommand`, `CChatUserJoinedCommand`, `CChatUserLeftChannelCommand`, `CChatUserLeftCommand`
- **names and looks** (37): `CAddProductionLineName`, `CAddProductionLineOrderedName`, `CAddProductionLineUnorderedName`, `CChangeAirGroupInsigniaCommand`, `CChangeProductionLineNamePriorityCommand`, `CRailwayGunSetNameCommand`, `CRemoveProductionLineName`, `CRenameAirGroupCommand`, `CRenameAirTheatreCommand`, `CRenameEquipmentVariantCommand`, `CReorderAirTheatersCommand`, `CSetAirWingNameCommand`, `CSetConveyorNameCommand`, `CSetDeploymentLineNameCommand`, `CSetDivisionNameCommand`, `CSetDivisionTemplateSymbolCommand`, `CSetEquipmentVariantHighlightCommand`, `CSetEquipmentVariantNameListCommand`, `CSetEquipmentVariantNicheIconCommand`, `CSetEquipmentVariantOverrideModelCommand`, `CSetEquipmentVariantOverrideSpriteCommand`, `CSetFleetIconAndColorCommand`, `CSetFleetNameCommand`, `CSetIntelligenceAgencyLogoCommand`, `CSetIntelligenceAgencyNameCommand`, `CSetIntelligenceAgencyRandomHistoricalNameCommand`, `CSetNavyTheaterGroupNameCommand`, `CSetOperativeCodenameCommand`, `CSetOrderGroupIconAndColorCommand`, `CSetOrderGroupNameCommand`, `CSetOrderGroupOrdersInstanceNamesCommand`, `CSetShipNameCommand`, `CSetTaskForceIconAndColorCommand`, `CSetTheaterGroupNameCommand`, `CSetTheatreCommand`, `CSetUnitNameCommand`, `NFactions::CSetFactionIconAndColor`
- **screen state, no game effect** (21): `CDispatchNavalCombatResultsCommand`, `CHideDecryptionCommand`, `CIgnoreAllAvailableDecisionCommand`, `CIgnoreDecisionCommand`, `CIgnoreTargetedDecisionCommand`, `CMarkSunkShipInfoAsReadCommand`, `CNavyClearAccidentReportsCommand`, `COnRulingPartyChangeActionCommand`, `CProductionLineInterfaceToggleExpandAllCommand`, `CProductionLineInterfaceToggleExpandCommand`, `CQueueUnitActionCommand`, `CReorderPinnedStrategicRegionCommand`, `CResetUnreadPrototypeRewardsCounterCommand`, `CSelectionGroupCommand`, `CSetPlayerAiPrefsCommand`, `CTogglePinnedStrategicRegionCommand`, `CUpdateLeaderSeenAdvisorRolesCountCommand`, `CUpdateLeaderSeenTraitsCountCommand`, `NFactions::CSetFactionPingExecutionType`, `NFactions::CSetFactionTheaterPinVisibility`, `ShowScriptedDiplomaticActionSendPopupCommand`
- **the game's AI's own bookkeeping** (4): `CAiDiscardForceConcentrationTargetCommand`, `CAiOnFailedInvasionCommand`, `CAiStoreForceConcentrationTargetCommand`, `CAiStoreTotalWantedNrDivisionsCommand`

The AI posts 109 classes. Of those, 75 sit in a row the LLM can only steer or cannot take: `CAddConveyorLineCommand` (A4), `CAddNavalInvasionTargetCommand` (B6), `CAssignAceCommand` (AR5), `CAssignAdmiralToNavyHeadquarter` (N6), `CAutomateHomebaseForFleetCommand` (N5), `CBuildRailwayCommand` (C3), `CChangeConveyorTemplateCommand` (A4), `CChangeRailwayConstructionLeveLCommand` (C4), `CCreateAreaDefenseCommand` (B8), `CCreateConveyorExtendedCommand` (A4), `CCreateFleetCommand` (N2), `CDeleteAirWingCommand` (AR6), `CDeleteUnitCommand` (A5), `CDeployAirWingCommand` (AR1), `CDeployArmyHqCommand` (A11), `CDeployConveyorLineCommand` (A4), `CDisengageFromNavalCombatCommand` (N4), `CEditAreaDefenseStateCommand` (B8), `CMergeNaviesCommand` (N2), `CNavyCancelRepairCommand` (N3), `CNavyDetachShipsAndRefitCommand` (N3), `CNavyRepairModeCommand` (N3), `CNavyRepairNowCommand` (N3), `COrderAssignCommand` (B5), `COrderBlockSectionsCommand` (B5), `COrderDeleteAllCommand` (B5), `COrderDeleteCommand` (B5), `COrderEditRootCommand` (B5), `COrderExecuteCommand` (B4), `COrderNewFallbackCommand` (B3), `COrderNewFrontCommand` (B1), `COrderRemoveRootCommands` (B5), `COrderReplaceFallbackCommands` (B3), `COrderReplaceRootCommands` (B5), `COrderSetInvasionSourceCommand` (B6), `COrderSetPathCommand` (B2), `COrderSetTrainingCommand` (A15), `COrderUnassignCommand` (B5), `CRemoveConveyorLineCommand` (A4), `CRemoveDivisionTemplateCommand` (A3), `CRemoveNavalInvasionTargetCommand` (B6), `CRestructureShipsToTaskforceCompositions` (N2), `CSetAreaDefenseSettingCommand` (B8), `CSetArmyLeaderCommand` (A7), `CSetArmyLeaderPreferredTacticCommand` (A8), `CSetArmyTemplateCommand` (A18), `CSetAsReserveFleetCommand` (N7), `CSetConveyorLocationCommand` (A4), `CSetFleetCommand` (N2), `CSetFleetHomeBaseCommand` (N5), `CSetFleetLeaderCommand` (N6), `CSetIndustrialManufacturerCommand` (PR12), `CSetIndustrialOrganisationTaskCommand` (X7), `CSetMainGarrisonTemplateCommand` (G6), `CSetNavalRegionAccessCommand` (N8), `CSetNavyEngagementCommand` (N4), `CSetObsoleteDivisionTemplateCommand` (A3), `CSetOrderGroupCohesionTypeCommand` (A16), `CSetOrderGroupExecutionTypeCommand` (A16), `CSetPrideOfTheFleetCommand` (N7), `CSetProductionLineConvertCommand` (PR7), `CSetScorchedStateCommand` (S4), `CSetTaskForceAutoReinforcementCommand` (N2), `CSetTaskForceCompositionRequirementsCommand` (N2), `CSetTheaterGroupPriorityCommand` (N6), `CSetWingReinforcementPriorityCommand` (AR9), `CStratAirConsolidateCommand` (AR4), `CStratAirEnableMissionCommand` (AR2), `CStratAirSetMissionCommand` (AR2), `CStratAirTransferCommand` (AR1), `CTransportUnitCommand` (U5), `CTriggerAbilityCommand` (A14), `CWithdrawArmyHqCommand` (A11), `NFactions::CFactionSetCommanderCommand` (D32), `NInternationalMarket::CMarketStockpileEquipmentTransferCommand` (T3).

## The interface (b)

In-game screens with controls (count of controls in the file), and the rows their controls are:

| Screen | Rows |
|---|---|
| countryproductionlineview.gui (179) | PR1-PR9, PR12 |
| naviesview.gui (93) | N1-N10 |
| countrydiplomacyview.gui (93) | D1-D25 |
| unitview.gui (92) | A5-A18, U1-U5, N2-N4 |
| unitleaderwindow.gui (83), leadergroups.gui, traittreewindow_common.gui, armytraittreewindow.gui, navytraittreewindow.gui | A7-A9, N6 |
| equipmentupgradedesignerwindow.gui (76), tank_designer_view.gui, plane_designer_view.gui, equipmentdesignerview.gui | PR10, PR11 |
| airselectionview.gui (61), strategicairview.gui (58), airwingreorganization.gui, airgroupview.gui, airwingdetails.gui, acesview.gui, carrierairwingcompositionwindow.gui | AR1-AR10, PR8 |
| factions/countryfactionview.gui (55), new_faction_window.gui, faction_research.gui | D9, D28-D33, R5 |
| theatreselector.gui (54) | A6 |
| countryofficercorpview.gui (49), doctrines/doctrines_view.gui, countrydoctrinetreeview.gui | R3, R4, A11, G4 |
| divisiondesignerview.gui (44) | A1-A3 |
| battleplantools.gui (40) | B1-B8 |
| topbar.gui (39) | K1, K2 (the rest open screens) |
| peaceconferencewindow.gui (35) | D26 |
| countrydeploymentview.gui (35) | A4 |
| countrypoliticsview.gui (34), advisorroleselectionview.gui | G1-G9 |
| countryconstructionsview.gui (28) | C1-C6 |
| countryintelligenceagencyview.gui (27), operativeleader.gui, operative.gui, operationoverview.gui | I1-I8 |
| countryoccupationview.gui (25), garrisonlogview.gui | G5, G6 |
| nationalfocusview.gui (24) | F1-F3, F9 |
| countrylogisticsview.gui (24) | S1-S4, C3, C4 |
| countryarmyview.gui (24) | A6, A12 |
| military_raids/country_raids_view.gui (23), raid_map_details_window.gui | RD1 |
| countrytechtreeview.gui (23), countrytechnologyview.gui | R1, R2 |
| countrytradeview.gui (19) | T1, T2 |
| special_projects/*.gui (37) | X1-X4, C7, G10 |
| military_industrial_organization/*.gui (37) | X5-X9, PR12 |
| countrydecisionview.gui (13) | F4, F5 |
| international_market/*.gui (44) | T3 |
| railway_gun.gui (11) | A17 |
| eventwindow.gui (6) | F7 |
| popupwindow.gui (51) | D24 (requests), confirmations of other rows |
| scripted GUIs: JAP_imperial_influence, CZE_industry_focus, ast_right_vs_left_campaign, GER_inner_circle, ROM_diplomacy | F6 (ROM_diplomacy.gui is To The Bitter End: excluded) |
| navalcombat.gui, navalcombatresultswindow.gui, naval_strategic_region_view.gui, naval_losses.gui | N4, N1 |
| landcombat.gui, combatlogview.gui | U3 (the rest is information) |
| worldtensionwindowpopup.gui, powerbalanceview.gui, abilitylist.gui | information; A14 for abilities |

Excluded (no country action): `nudge`, `settings`, `tutorialscreen`, `frontend*`, `matchmaking*`, `social_view`, `career_profile/*`, `pdx_online/*`, `ingamemenu`, `menubar` (save and menus), `mapmodes_interface` and `mapicons` (map display; the battle plan tools are B), `chat`, `playerlobby`, `ingamelobby`, `hotjoin`, `msg_filters`, `messagesettings`, `playeraiprefs`, `core`, `ai_trace`, `insigniaselection`, `factions/faction_customization`, `factions/faction_ping_window`, `music*`, `credits`, `browser`, `widgets/*`, `minimap`, `findview`, `rightclickmenu` (it opens the same orders), `savedgamerules`, `countryintelledger` (information).

## The AI's strategies (c)

`ai_strategy` types vanilla uses, by the rows they weigh (the harness's steer orders write the same types: modgen.STRATEGIES, steering.py):

| ai_strategy types | Rows |
|---|---|
| role_ratio, unit_ratio, template_prio, build_army, force_build_armies, ai_wanted_divisions_factor, garrison, min_wanted_supply_trains, min_wanted_supply_trucks, railway_gun_divisions_ratio, spare_unit_factor | A1-A4, A17, S3 |
| equipment_production_factor, equipment_production_min_factories(_archetype), equipment_variant_production_factor, production_upgrade_desire_offset, added_military_to_civilian_factory_ratio, dockyard_to_military_factory_ratio, air_factory_balance, equipment_production_surplus_management, equipment_stockpile_surplus_ratio, save_equipment | PR1-PR6 |
| build_building, building_target, building_level_target, factory_build_score_factor | C1, C2 |
| research_weight_factor | R1 |
| land_xp_spend_priority, air_xp_spend_priority, navy_xp_spend_priority, pp_spend_priority, pp_spend_amount | G1-G4, R3, R4, PR10 |
| alliance, befriend, antagonize, protect, support, contain, ignore, consider_weak, conquer, invade, prepare_for_war, declare_war, avoid_starting_wars, dont_join_wars_with, ignore_claim, topple_government | D1-D19 |
| diplo_action_desire, send_volunteers_desire, send_lend_lease_desire, asking_foreign_garrison | D1-D22 |
| diplo_action_acceptance | D24 |
| front, front_control, front_unit_request, front_armor_score, area_priority, force_concentration_*, theatre_distribution_demand_increase, put_unit_buffers, dont_defend_ally_borders, force_defend_ally_borders, invasion_unit_request, naval_invasion_focus, naval_invasion_support_priority, naval_invasion_dominance_weight, rush, rush_weak, careful, balanced, ignore_army_incompetence | B1-B8 |
| naval_dominance, naval_avoid_region, naval_convoy_raid_region, convoy_raiding_target, strike_force_home_base, naval_mission_threshold | N1, N5, N8 |
| strategic_air_importance | AR2 |
| operative_mission, operative_operation, operation_equipment_priority, intelligence_agency_usable_factories, intelligence_agency_branch_desire_factor, agency_ai_*, become_spymaster, become_head_of_* | I1-I8 |
| equipment_market_* | T3 |
| spent_faction_initiative_priority | D30, D31, R5 |
| recruit_scientist | G10 |
| scorched_earth_prio | S4 |
| garrison_reinforcement_priority | A12, G6 |
| raid_target_country | RD1 |

