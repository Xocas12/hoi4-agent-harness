# Espionage (#14)

Module: `src/hoi4_harness/espionage.py` (plugin `espionage` in `hooks.PLUGINS`). Tests:
`tests/test_espionage.py`.

## What the model sees

View `intelligence_agency` (pasted into the prompt, kept under 14k characters):

- no id: its own agency as the agency screen shows it: name, founded or not, upgrades with their
  levels, the upgrade in progress and its days, operative slots (total, free, days toward the next),
  counter-intelligence, every operative (skill, traits, status, mission with target/state/ideology,
  or the operation it is on), the recruitment pool, captured operatives, cipher targets with
  progress, whether fully decrypted (and when) and which one the department has selected,
  operations under way (target, start and days, or `preparing` while the equipment and factories
  are gathered; phases; what they cost) and the ones finished per target, its intel networks (target, strength, active
  nodes), and its intel ledger on other countries (civilian/army/navy/air percent, the other player
  first, then countries it has a network in, then by intel);
- `id=TAG`: its intel on that country with what the game shows at that level (exact from 70%,
  navy 80%; a range from 5%; nothing below: `intel.py`'s bands), its network there, its operatives,
  operations, finished operations and cipher against it;
- `id=operations` / `id=upgrades` / `id=missions`: what the playset offers (operations with
  operatives, network strength, days and equipment; upgrades by branch with levels done and the
  civilian factories they take; missions and whether the game's AI ever runs them);
- `id=<operation id>` / `id=<upgrade id>`: one in full (conditions, effects per level).

A government header line gives the agency at a glance. Another country's agency, operatives and
operations are never shown: no screen shows them.

Save paths (1.20 autosave, 1939, checked 12-16): `countries/<TAG>/intelligence_agency`
(`is_created`, `upgrades`, `upgrade`, `upgrade_progress`, `operative`, `recruitment`, `captured`,
`cryptology/targets`, `defense`, `max_operative_count`, `usable_operative_slots`,
`elapsed_days_for_next_slot`), `countries/<TAG>/operations/{running,finished}` (a `running` entry
with `completed=yes` is a finished run kept for its record), `countries/<TAG>/intel/intel` (entry
0 unused, entry i is the (i-1)th country of `countries`, the same convention as
`strategic_operatives/strategic_operative/<i>` that `world_full.read_networks` reads). On the real
save GER's ledger put France at 100% civilian intel (four collaboration operations finished there)
and England's read 36% civilian intel on Italy, where its only network is. That is consistent
with the convention, not a proof of it.

Two fields mean something other than their names suggest, checked across every agency of the
12-16 autosave: `usable_operative_slots` is the agency's slots and equals the operatives it holds
(captured ones included), so the free slots are that minus the operatives; and a cipher target is
fully decrypted when it has a `date`, while `decryption=yes` marks the target the department has
selected (exactly one per country, plus GER's decrypted SOV cipher). A running operation without a
`date` is still being prepared.

## What the model can order

All five are plan orders (`hooks.order`). None emits a game effect: each sets or clears a country
flag, and the plan's mod file `common/ai_strategy/llmb_<TAG>_espionage.txt` holds one
`ai_strategy` block per order and level, `allowed = { tag = <TAG> }`, on while the flag is set
(`abort_when_not_enabled = yes`). Block and flag names carry the tag
(`llmb_esp_<TAG>_<kind><hash>_<level>`): every AI country's file is loaded together, and two
countries giving the same order must not define the same block. The game's own AI then does the work through the game's rules and
pays what a player pays: operatives' time and risk, network strength, equipment, civilian factories
and days. `level` is `more` (default), `much_more`, or `stop` (same arguments) to end it.

| order | strategies written | ends when |
|---|---|---|
| `spy_mission` {mission, target, states} | `operative_mission` `mission_target` `state` `priority` | stop |
| `spy_operation` {operation, target, states, regions, times} | `operative_operation` `operation_target` `state` `region`; `operation_equipment_priority 100`; `operative_mission build_intel_network` on the target | `num_finished_operations < times` fails |
| `agency_upgrade` {upgrade} | `intelligence_agency_branch_desire_factor` (its branch), `agency_ai_base_num_factories_factor`, `agency_ai_per_upgrade_factories_factor` | `has_done_agency_upgrade` |
| `decrypt_cipher` {target} | `decrypt_target id = TAG` | `is_fully_decrypted` |
| `recruit_operative` | none: always refused, with the reason | |

Refused, with the reason in the error:

- recruiting an operative or founding the agency: the game's AI does both by itself;
  `create_intelligence_agency` skips the 30 days and 5 factories of founding (`AGENCY_CREATION_DAYS`,
  `AGENCY_CREATION_FACTORIES`), `create_operative_leader` adds an operative no slot paid for;
- `upgrade_intelligence_agency`, `add_decryption`: skip the time and factories; not used;
- missions whose AI scorer names no target in the playset (vanilla 1.20: `quiet_network`,
  `boost_ideology`, `control_trade`, `diplomatic_pressure`): the scorer file says "a scorer has to
  yield a target or the mission will be ignored", so a steer would do nothing;
- `root_out_resistance` against another country (its scorer targets only `this`);
- `decrypt_cipher` with `activate`: `activate_crypto` has no syntax, value scale or use in the
  game's files;
- unknown operations, upgrades, missions, tags; your own country as a target (except
  counter-intelligence).

## Where each key was proven (game 1.20 files, read only)

- `operative_mission` (`mission`, `mission_target`, `state`, `priority`), `operative_operation`
  (`operation`, `operation_target`, `state`, `region`, `priority`), `intelligence_agency_branch_desire_factor`,
  `agency_ai_base_num_factories_factor`, `agency_ai_per_upgrade_factories_factor`,
  `operation_equipment_priority`, `decrypt_target`: `common/ai_strategy/_documentation.md`
  ("Related to intelligence" and their sections).
- Uses in the game's files: `common/ai_strategy/operatives_default.txt` (`operative_mission`, value
  100, `abort_when_not_enabled`), `generic_operation_strats.txt` (operation 900 + equipment priority
  100 + network 800), `GER_operation_strats.txt` (`allowed = { tag = GER }`, operation 1200, network
  1000), `default.txt` `more_upgrades_as_spymaster` (pace -50 / -25).
- `decrypt_target` takes the country as `id`: `documentation/dynamic_variables_documentation.md`
  (`ai_strategy_decrypt_target` "against country") and `common/scorers/country/ai_decryption_scorer.txt`,
  which adds `FROM.ai_strategy_decrypt_target@THIS` to each target's score (base 100).
- Missions and their targets: `common/scorers/country/operative_mission_scorer.txt`.
- Triggers `has_done_agency_upgrade`, `is_fully_decrypted`, `num_finished_operations`:
  `documentation/triggers_documentation.md`.
- Operations: `common/operations/*.txt` (`days`, `network_strength`, `operatives`, `equipment`,
  `visible`, `available`, `requirements`, `risk_chance`). Upgrades:
  `common/intelligence_agency_upgrades/intelligence_agency_upgrades.txt` (branches, `level`,
  `modifiers_during_progress civilian_factory_use`, `available`).
- Defines quoted in refusals: `common/defines/00_defines.lua` (`AGENCY_CREATION_DAYS`,
  `AGENCY_UPGRADE_DAYS`, `AGENCY_CREATION_FACTORIES`, `AGENCY_UPGRADE_PER_OPERATIVE_SLOT`,
  `MAX_OPERATIVE_SLOT_FROM_AGENCY_UPGRADES` (1: upgrades open at most one slot),
  `AGENCY_OPERATIVE_RECRUITMENT_TIME`).
- Branch desire values (1000 / 2500): `intelligence_agency_branch_desire_factor` is a percent on the
  AI's weight, and `default.txt`'s `add_intelligence_agency_normal_upgrade_prio` already gives every
  country +100 (operative) to +2000 (crypto); a smaller value would not move a named upgrade.

## Limits

- Steering, not command: the AI picks which free operative goes, when, and (for `agency_upgrade`)
  which upgrade of the branch comes first; a sibling upgrade may come before the one named. The
  values are a starting point from the game's own files, not measured in a live game.
- Founding the agency and recruiting cannot be hurried by any order.
- An `operative_mission` ai_strategy only takes the ids of `script_enum_operative_mission_type`
  (`common/script_enums.txt`; 1.20: `build_intel_network`, `counter_intelligence`,
  `quiet_network`, `root_out_resistance`, `control_trade`). `propaganda`, `boost_ideology` and
  `diplomatic_pressure` have scorers but no ai_strategy can name them, so `spy_mission` refuses
  them and the live table has no block for them (#511).
- The AI only weighs the targets a scorer names: `build_intel_network` and `propaganda` look at
  enemies, enemies of allies, neighbours and majors; `counter_intelligence` at faction members,
  subjects, the overlord and itself; `ai_decryption_target_scorer` at the same set as
  `build_intel_network`. An order on another target compiles but the game ignores it (whether a
  `mission_target` outside the scorer's set is ever used is not proven either way;
  `generic_operation_strats.txt` sets one on any operation target).
- `stop` must repeat the order's arguments (target, states, times...): they name the steer.
- Several `agency_upgrade` orders each write the pace factors; if the game sums strategies of one
  type (not checked), the pace quickens with each.
- The ledger's percentages are the save's; a few entries exceed 100 and are shown as 100.
- Foreign operatives working against the country (beyond the `captured` list) are not read.
- Overlaps on purpose with older steering: `steer_intelligence` (branch weight, agency factories,
  untargeted missions) and the `spy_on` / `sabotage` / `steal_tech` directives stay as they are.
  The new orders add targets, states, any operation of the playset, a named upgrade with an end,
  and decryption.
