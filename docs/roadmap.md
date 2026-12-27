# Roadmap

The goal: an LLM plays a HOI4 1.20 country as a person would. It sees what a player sees and does
what a player can do, at the same cost, including mods' decisions, scripted GUIs and minigames.
It uses no console and puts nothing on screen. It also sends no mouse or keyboard input, to the
game or to anything else: an agent does not click, because the game may be the one the person is
playing ([no-input.md](no-input.md), #568). This page says how far that has got. Every line
points at an issue, a PR or a doc; nothing here is a date or a promise.

State as of 2026-12-25, after parity waves 0-4 (PRs #404-#462). The gap list behind the waves is
the 12-24 parity audit; its counts are in
[player-surface-checklist.md](player-surface-checklist.md#counts): 154 of 274 player-surface items
covered, 59 partial, 61 missing at the time of the audit, before waves 1-4 merged.

## Where it stands

- **Covered**: merged, with offline tests (fake game VM, fixture saves, the 1.20 install's files).
- **Steered**: the order sets a weight or an `ai_strategy`; the game's AI picks the moment, as
  the `ai_will_do` of a decision would. Not steered means the order runs the guarded effect
  itself and charges the screen's cost.
- **Live-verified**: seen working in a running 1.20 game.

| Area | Covered | Steered | Live-verified | Source |
|---|---|---|---|---|
| Telemetry: state line, focus, research, own wars | yes | - | yes | #1 |
| Live channel: orders reach a running game, conditional rules | yes | - | yes, for the kinds used in rehearsal 5 (front orders, production_target, postures, air_mission, directives); effects not read back | #349 |
| Directives aimed at a named country | yes | yes | targeting yes; behaviour change not seen | #7 |
| Advisors, occupation law, doctrines | yes | no | no | #424, #416 |
| Focus path | yes | yes (variable-gated `ai_will_do`) | no | #443, #439 |
| Event answers, announced events | yes | yes (variable-gated `ai_chance`) | no | #441, #437 |
| Weights for any focus, option, decision, continuous focus, ability, diplomatic action | yes | yes | no | #434, #457, #417, #451 |
| Decisions, scripted-GUI buttons, focus-inlay buttons (`press`) | yes | no | no | #430, #433, #428 |
| What each decision, window and minigame shows and allows (`you/surfaces.md`) | yes | - | no | #422, #429, #427 |
| The person's own playset (mods load, `llm_bridge` last) | yes | - | no | #436, #435 |
| Diplomacy: embargo, volunteers, attaché, guarantee, licence answers | yes | no | no | #431, #461, #418 |
| Diplomacy: other buttons (NAP, access, faction invites, autonomy...) | yes | yes; most targets unproven | no | #431, `diplo_live.STEER_ACTIONS` |
| Answering other countries' requests (military access, docking, air base access, call to arms, faction invites) | uncertain: the LLM never answers a request itself; the game's AI does | uncertain: `accept_requests` / `refuse_requests` only weight the AI's answer (`diplo_action_acceptance`) | uncertain: never seen live | `actions/catalog.py` AI_DIRECTIVES |
| Peace aims | yes | yes (variable-gated `ai_peace`) | no | #442, #440 |
| Conditional Surrender | shown | off behind `HOI4_SURRENDER_DIRECTIVES` | no | #395, #394 |
| Faction: goals, kick, dismantle, initiative, rules | yes | rules steered | no | #425, #462, #420 |
| Espionage: missions, operations, upgrades, decryption | yes | yes | no | #432, #413 |
| MIOs: traits, policies | yes | trait preference steered | no | #426, #415 |
| Raids, special projects, prototype choices | yes | yes | no | #423, #419 |
| Production targets for ships and planes | yes | yes | no | #421, #412 |
| Fronts: orders per named state | yes | yes | front orders acked live | #405, #349 |
| World lines: every war pair, government changes, faction joins | yes | - | no | #449, #446 |
| Replies to our requests, docking and air access | yes | - | no | #452, #450 |
| Own screens: armies, training, officers, tech tree | yes | - | no | #460, #448 |
| Opinion modifiers, tension thresholds, trains, weather, aces, railway guns | yes | - | no | #454, #447 |
| State line: PP gain, war support maluses, manpower in deployment | yes | - | no | #455, #453 |

## The no-input rule (2026-12-25, #568)

Every game action goes through an engine command (the command DLL: pause, speed and autosave are
confirmed in the rig, production and unit orders are being added) or through the mod. An action
with neither is the person's, or is not done. This reorders what comes next:

- A rehearsal starts with `play-ai --continue-save <SAVE>` (the game's `-continuelastsave`) and
  `hoi4-harness clock resume`, or with the person loading the save. No helper walks the menus.
  The flag's first live run is its own check.
- Anything that used to be reachable only by click (starting a new game, the lobby's game rules,
  an event window nobody steers, a relaunch after a memory leak) needs an engine command, a mod
  route or the person. Each is a row to add to the command catalog, not a click path.
- The hotkey and click adapters of the older single-LLM modes run against the fake game only.

## Next: verify the open live clauses

Each issue below is open only on its running-game clause; the code clauses are met with tests and
negative controls (see each issue's last comment). Rehearsal 8 in the isolated rig is the run that
checks them. The rig is described in [live-channel.md](live-channel.md) ("Scope arguments").

| Group | What the game must show | Issues |
|---|---|---|
| Direct live orders | ack `ok=1`, the cost charged once, the effect in the next save | #416, #418, #420, #413, #415, #419, #412 |
| Steered weights | a weight set mid-game changes the AI's next pick | #417, #439, #437, #440 |
| Surface layer | a vanilla decision and a `ROM_diplomacy` list-row press log `act ok=1`; the probe fills `you/surfaces.md` | #428, #427 |
| Mods | one Workshop mod loads before `llm_bridge`; a mod-only item is acked | #435 |
| Perception | the new lines and views show numbers that match the screen | #446, #450, #447, #448, #453 |
| Chat | rehearsal 7's fixes hold in a live rehearsal | #410 |

Two things sat behind switches until a live probe passed; scope arguments is now on:

- **Scope arguments** (#456, #458). On by default since rehearsal 8 passed ops 13 and 14 live:
  they take the state from a cell instead of one leaf per state (`HOI4_MB_SCOPE_ARGS=0` turns it
  off). Op 24 stays one leaf per province, since 1.20 takes no variable for `province =`. SOV's op
  file is 7.82 MB against the 12 MB guard (`OP_FILE_BUDGET`, #462); off it is 11.76 MB.
  Rehearsal 9 rechecks op 14's new marker and op 24 live
  ([live-channel.md](live-channel.md)).
- **Surrender directives** (#394). Live tests A/B/C in
  [peace-surrender-live-tests.md](peace-surrender-live-tests.md), then the switch.

Assumptions a live run should settle:

- A focus or event option with no weight block weighs 1. This is inferred from the install's
  special-project documentation, not stated for focuses or events (#451,
  [steer-patch.md](steer-patch.md), live test 8).
- `prefer_prototype_option` splits each choice reward into one copy per option, gated by weight on
  the pick (#554); an option takes no AI weight in 1.20 (#547). That the picked option is the one
  taken (the history line `option=<token>` under `prototype_reward=<reward>__llmb<k>`) is not yet
  seen in a game.
- `prefer_special_project` gates each project's `ai_will_do` on `ROOT` (the country), not `FROM`,
  which the game reads as the project there despite the documentation (#547). That a flagged
  project then starts next is checked in the rig, not yet seen.
- The guarantee price scales by `GUARANTEE_COST` per guarantee held; the exact scaling is the
  engine's (#461, `policy_effects.py`).
- The diplomacy steer targets marked unproven in `diplo_live.STEER_ACTIONS` (NAP, access, attaché,
  war goal, faction invite, licence request, autonomy, state control, manpower) come from the
  executable, not from a vanilla `ai_strategy` file (#418).

## Then: remaining parity gaps

Ranked by how soon a human opponent would notice (the audit's P0-P3).

1. **Op-file headroom.** Every new live kind adds to the per-country op file. With #456 on (the
   default), SOV has 4.2 MB left; with it off, 0.24 MB (#462).
2. **Directive behaviour** (#7): the right country gets the directive, but Sweden at weight 150
   did not act on it. A major and the strong weights are still to try.
3. **Low supply** is seen only from monthly saves; 1.20 has no trigger for it (audit W2;
   [observation.md](observation.md)).
4. **Production deficit.** The deficit window and the equipment the army still needs are not in
   the save ([features/production.md](features/production.md)). The mod's weekly `equip` lines
   carry stock, army and need ([observation.md](observation.md) row 48).
5. **Older open threads**, each partly built: custom GUIs (#136, now mostly the surface layer),
   balance of power (#135), observation (#139), direct control at a human's level (#137, #113),
   campaign memory growth (#157), a priority focus under `game_ai` (#302), the first plan's start
   year (#327), and the rehearsal 5-6 news and chat issues (#388, #390, #391, #396, #397, #398).
6. **Provider and cost checks**: a second provider passing conformance (#22); token accounting
   against a real invoice (#23).

## Not possible faithfully

No effect or AI hook does these at a player's price, so the harness does not pretend to. The
reasons are from the audit's "Stays (d)" list and Appendix B, and the docs named.

| Action | Why |
|---|---|
| Game speed | With a person playing the clock is theirs (`--player-clock`, play-ai's default with `--me`), and nothing touches it. Only where no person owns it and the command DLL is attached (`play-ai --command-dll`, #481) does the harness hold the clock while the model decides and offer it `game_clock`; the console (`gamespeed`, [headless.md](headless.md)) stays ruled out. |
| Create armies; paradrop targets; exercises | No effect orders these except cheats (`teleport_armies`), and no command route is confirmed for them. Moving a division left this row: `CMoveCommand` and `CStrategicRedeploymentCommand` are confirmed live ([unit-commands.md](unit-commands.md)). |
| Garrison templates | UI-only command; no effect sets one. |
| Reorder or cancel production lines; edit queued construction | No effect and no confirmed command; the AI does these ([features/production.md](features/production.md)). Adding factories to a line or opening a new line left this row: they go through the command route (#502, #536, `prodcmd.py`). |
| XP research boosts | No script route (audit R7). |
| Preferred tactic | No script route (audit R3). |
| Joint research facility | No script route (audit D8). |
| Refit, repair, shore bombardment; creating or merging task forces | Not reachable by script ([navy_page.py](../src/hoi4_harness/navy_page.py)). |
| One air wing's mission or base | No effect; the AI re-plans air every 4 days. `air_mission` per region instead. |
| MIO assignment to a line or research | No effect ([features/production.md](features/production.md)). |
| Requesting lend-lease | The engine's request action has no script route (audit D11). |
| Declaring war without a justified goal | A player needs the goal first; `justify_war_goal`, then a directive. |
| Reading stability's breakdown | No variable or trigger in 1.20 (#453). |
| Army motorization button | A UI-only order-group setting; no effect sets it. |
| Supply-node motorization priority | A UI-only per-hub setting; no effect sets it. |

A route out of this table — the game's own player/AI command objects, posted invisibly through the
command queue — is designed in [llm-control-design.md](llm-control-design.md), with the read-only
evidence (`scripts/hoi4_command_map.py`) and the live probes it needs. A row leaves this table only
when its route is built and a live probe passes; the four with no command route found
(XP research boosts, joint research facility, declaring war without a goal, reading stability) stay,
with the reason in the design.

## Later

- **Multiplayer and co-op**: the harness plays one country while a person plays another (#91), or
  alongside them (#31), without typing over them (#33).
- **Mods beyond vanilla**: the surface layer reads any playset (#436), but only vanilla fixtures
  test it (`ROM_diplomacy`, the focus inlays). Scripted diplomatic actions are empty in vanilla
  and only mods use them (audit G7).
- **Play quality**: the model-play epic (#183), sensing (#234), the 11-29 mechanics audit (#246),
  economy to the model with armies to the AI (#307), model-owned production (#161), and the
  learned micro controller (#85, parked).
