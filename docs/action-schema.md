# The action catalog

The catalog is the agent's entire vocabulary. It is small on purpose: 59 verbs,
listed by `hoi4-harness actions` (add `--json` for schemas).

| Action | Category | Notes |
|---|---|---|
| `set_national_focus` | politics | One at a time |
| `start_research` | research | Fails when no slot is free |
| `queue_construction` | economy | Enum of buildings (state buildings; province buildings are `queue_province_building`) |
| `design_equipment` | economy | Designs a tank, ship or plane variant as the designer screen does (No Step Back / Man the Guns / By Blood Alone): the chassis, the modules by slot (checked against the slot, what a turret opens, the count limits, the unlocking technology), upgrade levels, an optional parent design; guarded by the DLC, every unlock and `has_<army\|navy\|air>_experience`, charged in the same `if` with the matching negative effect, a marker inside. The price is an upper bound (`docs/designers.md`). Console/inbox |
| `queue_province_building` | economy | Fortification, coastal fortification, naval base, supply hub in one province, under the game's own `free_building_slots` rule for that province; one guarded block per level, a marker each (`docs/interaction.md` row 74). Railways are not offered |
| `set_production` | economy | Declarative: total factories on a line. Edits a line that exists (by click, section 14b of `docs/live-session.md`), opens one only when none exists; a new line is guarded by `has_tech` of the technology that unlocks the equipment |
| `add_production_line` | economy | CONTESTED, only with `campaign_contested_production` (issue #161 step 1). Opens a NEW line with `add_equipment_production` for an equipment or one of your designs (`variant`, space-free name on the typed console), guarded by `has_tech` of the unlock, a marker logged inside; each confirmed line is recorded in the run's `contested_lines.jsonl` for `scripts/contested_report.py`. The game's AI may switch or delete it (`docs/contested-production.md`) |
| `change_production_equipment` | economy | Change the equipment of an existing line without duplicating it; by click, NOT live-verified |
| `design_division_template` | army | Creates a template (a new name; battalions one type per column, up to five support companies; each unit unlocked); free, guarded, marked. Editing is refused (it costs army experience on the screen). Console/inbox |
| `deploy_divisions` | army | Consumes equipment. Simulator only: a live game does not offer it (the deployment screen is mouse-only) |
| `set_army_order` | army | Confirmation-gated. Simulator only |
| `set_air_mission` | air | Simulator only (live: `air_mission`, `set_region_order`) |
| `set_naval_mission` | navy | Simulator only (live: `steer_navy`, `set_region_order`) |
| `hire_advisor` | politics | Costs political power; guarded by the advisor's own allowed, visible and available blocks, marker-verified |
| `take_decision` | politics | Console path guarded by the decision's own conditions and cost (`docs/mods.md`) |
| `click_gui_button` | politics | Presses a scripted GUI button: its click effect inside the window's and button's own conditions, through the inbox or the console (`docs/mods.md`) |
| `list_gui_buttons` | query | Read-only; the custom-window buttons a country can press, with when each can be pressed and refusal reasons. Needs `--mod-context` |
| `set_front_order` | steer | Steers the front at one state (push, attack, probe, hold, clear) through the game's own `front_control`; inbox or console (`docs/observation.md`) |
| `change_law` | politics | Economy, trade and conscription laws: the law's own allowed, visible and available blocks, the law you leave being allowed to go, and its political power cost, in one guarded effect; inbox or console (`docs/interaction.md`) |
| `fire_advisor` | politics | Dismisses a hired advisor whose role can be fired; free; guarded by `has_idea` of the role's token (`docs/interaction.md`) |
| `set_occupation_law` | politics | The default occupation law, or the override for one occupied country or one state (`state`); guarded by the law's visible and available blocks, no cost (`docs/interaction.md`) |
| `diplomacy_act` | politics | `guarantee` and `leave_faction`, the acts that need nobody's answer, each guarded; every act that needs an acceptance or takes time is refused with the reason and the faithful route (`docs/interaction.md`) |
| `steer_production` | steer | What the game's AI builds: equipment share, ship and plane mix, preferred building, garrison size, minimum factories per category, military/civilian and dockyard shares, air balance, stockpile surplus; `ai_strategy` blocks keyed on a country flag (`docs/interaction.md`) |
| `steer_intelligence` | steer | How the AI runs its agency: branch order, factories, untargeted operative missions, spymaster; as above |
| `steer_spending` | steer | What the AI spends experience (army, air, navy) and political power on; `ai_strategy` blocks keyed on a country flag (`docs/interaction.md`) |
| `steer_market` | steer | How the AI buys and sells equipment on the international market (archetype, seller, trade desire, spend); per-playset blocks |
| `steer_army` | steer | Which division templates and roles the AI builds, how many divisions, fuel stockpiling and supply trucks and trains |
| `steer_navy` | steer | Where the AI's navy seeks sea control (a sea region) and whose convoys its raiders hunt; per-playset blocks (`docs/interaction.md`) |
| `steer_research` | steer | Research one technology first when a slot is free; one `research_tech` block per technology |
| `send_message` | memory | Single-player chat with the person and other LLM countries; free, never touches the game (`docs/chat.md`) |
| `set_region_order` | steer | Steers the navy or air force by strategic region (dominate, raid_convoys, avoid, home_base, air_superiority) through the game's own AI; inbox or console (`docs/front-control.md`) |
| `inspect_world` | query | Read-only; the map, armies and every other panel (faction, intel, projects, navy, air, politics, economy, diplomacy, research, occupation, supply, commanders) from the newest text save, other countries through intel (`docs/observation.md`) |
| `list_designs` | query | Read-only; your own tank, ship or plane designs from the newest text save: name, type, version (the `parent` for `design_equipment`), modules, upgrades, obsolete, parent |
| `describe_design_option` | query | Read-only; what a designer offers, from the files: the overview, one chassis (slots, categories, limits, defaults, stats, upgrades), module (stats, resources, `xp_cost`, conversions, unlocking technology, fit), module category or upgrade |
| `read_guide` | query | Read-only; the play guide ([guidance.md](guidance.md)): `level` (basic, intermediate, advanced, expert), `section`, both or neither. With neither it lists the sections of the default level. Text for a DLC the game lacks is left out |
| `read_event` | query | Read-only; the event window open in the player's seat, read from the screen (Windows OCR) and matched to the playset's events: id, title, description, every option with its effects, the match confidence, how long it has been open; with `id` an event from the files. Independent campaign with the mouse (`docs/events.md`) |
| `choose_event_option` | events | Clicks one option of the open event window, as a person does, where the option's text was read; refused with nothing clicked when no window is open, it could not be matched, or the option is not shown to the country; verified by the window closing. NOT live-verified (`docs/events.md`) |
| `list_decisions` | query | Read-only; answered from the playset's files, never reaches the game. Needs `--mod-context` |
| `describe_action` | query | Read-only; a decision, focus, new tech or idea in full. Needs `--mod-context` |
| `diplomacy` | diplomacy | Confirmation-gated; includes `declare_war`. Simulator only: live, use `diplomacy_act` and `set_ai_directive` |
| `set_trade` | economy | Simulator only: no faithful effect for a resource trade |
| `set_game_speed` | clock | The harness normally owns this |
| `advance_time` | clock | Ends the turn |
| `note` | memory | Free; writes to the journal |
| `delegate_army_to_ai` | strategy | Hybrid control: the game's AI runs the army |
| `set_ai_posture` | strategy | Global, or one theater (the country a front faces, e.g. `SOV`) |
| `set_ai_directive` | strategy | Confirmation-gated; targets a country |
| `clear_ai_directives` | strategy | |
| `move_division` | army | By click, only with a camera fit and a mouse (`docs/unit-orders.md`); states are the coordinates |
| `attack_province` | army | As `move_division`; the target must border the attacker and hold the enemy |
| `draw_front_line` | army | Battle-plan front line through own states, by click; off unless `battle_plans = true`; NOT live-verified (`docs/unit-orders.md` section 7) |
| `draw_offensive` | army | Battle-plan offensive arrow from an own state into a hostile one; as above |
| `assign_battle_plan` | army | Select a recorded army and press assign-units (a recorded point); as above |
| `create_army` | army | Select the divisions in a state and press the create-army card (`army.create`); off unless `army_ui = true`; NOT live-verified (`docs/armies.md`) |
| `assign_divisions` | army | Select the divisions in a state and drop them on a recorded army's card; as above |
| `assign_army_front` | army | Army, front-line tool, one click on an enemy province on the border, then the pace: how an army is handed a front (#8); the next save confirms; as above |
| `draw_fallback_line` | army | Fallback line through a chain of own states (`c` tool); as above |
| `set_army_execution` | army | Careful, balanced or rush: `shift+s` and a recorded pace button; as above |
| `release_army` | army | `ctrl+h` with the army selected: its divisions come off the plan; as above |

The four `strategy` verbs are the hybrid vocabulary (`docs/hybrid-control.md`); the `steer` verbs extend it (`set_front_order`, `steer_production`, `steer_intelligence`, `steer_research`, `steer_navy`, `steer_spending`, `steer_market`, `steer_army`), and `set_ai_directive` also carries diplomacy (`prepare_war`, `declare_war`, `volunteers`, `lend_lease`, `ally`) and intelligence (`spy_on`, `sabotage`, `steal_tech`) intent.

## Design rules

**Few, coarse verbs.** One `queue_construction` with a building enum beats twelve
building-specific tools. Every tool is prompt tokens on every request and one more
thing to confuse a small model.

**Declarative, not gestural.** `set_production(equipment, factories)` says what
the world should look like. "Click the plus arrow four times" is the adapter's
problem, and it is the adapter that knows whether the click landed.

**Enums over free text** wherever the game has a fixed set, so a bad call is
rejected locally with a message naming what was allowed — cheap — instead of
costing a round trip.

**`note` is free.** Without somewhere to put reasoning that is not an action, a
model will smuggle it into arguments.

## Validation

`actions/validate.py` is a dependency-free validator covering exactly what the
catalog uses: type, required, enum, minimum/maximum, maxLength, array items,
nested objects, `additionalProperties: false`. Booleans are explicitly not
integers.

Error messages are the product here. Compare:

```
invalid input                                       # useless
queue_construction.building: 'space_elevator' is not one of
[civilian_factory, military_factory, dockyard, ...]  # recoverable
```

The second one gets fixed on the next tool round; the first burns a turn.

## Confirmation gate

Actions with `requires_confirmation=True` are irreversible or war-starting. In
dry-run mode (the default) they are refused with an explanation. With `--live`
they route through `env.confirm_hook`, which is a callable taking a
`confirm.Confirmation` (the call, the game date, the turn, and the model's own
rationale) and returning whether to proceed; with no hook set, they proceed.

`play --confirm` installs the one this repo ships: a terminal prompt showing the
action, its arguments and the rationale, answered `yes` / `no` / `always`. It is
off by default so unattended runs are never blocked, and with no input at all the
answer is no. Every decision, denial included, is written to the transcript as a
`confirmation` record — a run where a person blocked three invasions is not the
same run as one that never tried. Keep new irreversible actions on that list —
the model cannot undo a declaration of war, and neither can you.

## Adding an action

1. Add an `ActionSpec` to `actions/catalog.py`.
2. Implement it in the adapters that can perform it, and add the name to their
   `supported_actions`.

Adapters that cannot perform it need no change: they refuse it, the tool list they
advertise excludes it, and the agent never sees it.
