# Industry, production and MIOs (#12, #17)

Modules: `src/hoi4_harness/production.py` and `src/hoi4_harness/mio.py` (plugins in
`hooks.PLUGINS`), with two helpers that are not plugins: `industry_save.py` (reads the save) and
`industry_files.py` (reads the game files). Tests: `tests/test_production.py`.

## What the model can see

All three views read the newest text save; only the model's own country is shown, which is what a
player of that country sees on these screens.

| view | shows | drill-down |
|---|---|---|
| `construction` | factories in the states you control (civilian, military, dockyards); the construction queue (building, state or province, progress `produced/cost`, civilian factories on it, levels, days left at the current speed); civilian factories on construction; every owned or controlled state with its buildings and shared slots (used/total, free), the 45 with the most free slots; resources produced, imported, exported | `id=<state id>`: owner and controller, category, how the slot total is made up, each building against its cap, province buildings, the state's resource output, what is queued there |
| `production` | each production line: design (type and design name, maker if foreign), factories active/requested, average factory efficiency, output (IC a day and units a day), priority, the MIO assigned, any resource shortfall; licences held and given; the equipment stockpile | `id=<line id>`: every factory's efficiency, resources used, unit cost, progress on the current unit |
| `mio` | each MIO the player can see (one whose `visible` is an `IF` naming the country and a focus it has not completed is left out, as GER's Skoda MIOs before `GER_integrate_czech_manufacturers`): name, size, funds, unspent trait points, traits taken out of the tree's total, the lines it is assigned to, the traits it can take now when it has a point | `id=<MIO token>`: the whole trait tree (bonuses, parents, exclusions, status: completed / can be taken / needs ... / closed by ...), the equipment it covers, its allowed policies with their political-power price and cooldown, a preference set by the plan |

Two header lines join the government header: factory counts, queue and line counts, and the MIOs
holding unspent trait points. Sizes on the 1939 SOV autosave: construction 4.7k characters,
production 4.7k, mio 3.4k, one MIO's tree 5.2k.

### Where the facts come from

Save (`industry_save.py`, layout checked on the 1939 SOV/GER autosave):

- `countries/<TAG>/production`: `military_lines`, `naval_lines` (`equipment_variant_index`,
  `active_factories`, `requested_factories`, `factory_efficiencies`, `speed`, `cost`, `priority`,
  `resources/need`, `industrial_manufacturer`), `general_lines/building` (`building/template`,
  `building/location`, `produced`, `cost`, `speed`, `active_factories`, `amount`), `equipments`,
  `production_licenses/owned_license` (`giver`, `equipment`), `industrial_organisations`
  (`funds`, `size`, `points`, `unlocked/trait`, `allowed_policies`, `flags`), `policies`
  (`cost`, `cooldown`);
- `countries/<TAG>/resources`: `produced`, `imported`, `exported`, `origin` (per state, after
  modifiers); `countries/<TAG>/technology/technologies`;
- top-level `equipments` (design id -> type, `name`, `creator`), `states` (`owner`, `controller`,
  `state_category`, `extra_shared_slots`, `buildings/*/level`), `provinces` (province buildings),
  and every `owned_license` whose `giver` is the country (licences given).

In the save, `size` = traits unlocked + `points` for all 3,103 MIOs (13 of them with unspent points).

Game files (`industry_files.py`, `mio.py`): `common/buildings` (`level_cap`: `state_max`,
`province_max`, `shares_slots`), `common/state_category` (`local_building_slots`),
`common/technologies` and `common/ideas` (`global_building_slots_factor`),
`common/military_industrial_organization/organizations` (`include`, `trait`, `add_trait`,
`override_trait`, `remove_trait`, `any_parent` / `all_parents` / `parent`, `mutually_exclusive`,
`equipment_bonus`, `production_bonus`, `organization_modifier`, `ai_will_do`),
`localisation/english` (names, one level of `$key$` resolved). The organisation files are walked
without the bridge mod, so our own patched copy is never read as the original.

## What the model can do

| order | compiles to | why it is faithful |
|---|---|---|
| `construction_target {building, count}` | `set_variable = { llmb_bt_<building> = N }`, and a block in `common/ai_strategy/llmb_<TAG>_production.txt` with `ai_strategy = { type = building_target id = <building> value = N }`, `enable = { check_variable = { var = llmb_bt_<building> value = N compare = equals } }` | the AI running the country builds it with civilian factories over time, as a player would; nothing is built by script |
| `construction_level_target {building, location, level}` | `set_variable = { llmb_blt_<building>_<location> = L }` and `ai_strategy = { type = building_level_target id = <building> target = <location> value = L }` | as above; the game queues the missing levels before its other construction |
| `production_target {equipment, factories}` (#342, #412) | `set_variable = { llmb_pt_<id> = N }` and one strategy, same gating. A land family or a ship hull: `ai_strategy = { type = equipment_production_min_factories_archetype id = <family> value = N }`; `<family>` is the equipment's `archetype` (`medium_tank_chassis_2` -> `medium_tank_chassis`, `ship_hull_light_2` -> `ship_hull_light`), so an equipment and its family are one target. Families derived in `duplicate_archetypes` (x_tank_chassis.txt: `medium_tank_destroyer_chassis`) count as families, as vanilla's GER.txt uses them, live too (#412). A ship or plane role (`screen_ship`, `capital_ship`, `submarine`, `carrier`, `convoy`, `fighter`, `heavy_fighter`, `interceptor`, `cas`, `tactical_bomber`, `strategic_bomber`, `naval_bomber`, `scout_plane`, `maritime_patrol_plane`, `suicide`, `cv_fighter`, `cv_cas`, `cv_naval_bomber`, `cv_suicide`, `cv_interceptor`; words such as destroyer or battleship are read as their role): `ai_strategy = { type = equipment_production_min_factories id = <role> value = N }`, the type strategy vanilla uses for convoys (8 uses) and planes (ENG.txt, GER.txt: fighter, cas, cv_fighter, cv_naval_bomber, ...). A plane equipment or airframe family names its role (`CAS_equipment_1` and `small_plane_cas_airframe` -> `cas`, a `cv_` airframe -> `cv_<role>`), because one airframe carries several roles; a convoy is the role `convoy`. `support_ship` is refused (#483): 1.20 lists it in `script_enum_equipment_category` but rejects it as this strategy's id (27 `Malformed token: support_ship` lines in rehearsal 8's error.log); support and repair ships are targeted by hull (`support_ship_hull`, `repair_ship_hull`). `tests/test_483_*.py` checks every generated min_factories id against the ids the install takes (`production.install_strategy_ids`: the equipment-category enum and `ai_type` values, less `MALFORMED_TYPE_IDS`, the ids a running game has rejected; a newly rejected id must be added there from error.log). Unverified live: the archetype strategy on ship hulls and the `cv_cas`, `cv_suicide` and `cv_interceptor` roles (documented ids, `ai_type` in the equipment files; vanilla never uses them with `min_factories`) | the AI running the country assigns the factories (dockyards, for ships and convoys) and keeps them there, and builds the newest researched version of the family, as its own production does. A role target and `steer_production kind=min_factories` on the same role add up (the game adds active strategies). This is how a plan sets production: `set_production` never compiles in a plan (no production screen), and a line opened by `add_production_line` is the AI's to keep, which in the runs measured with `scripts/contested_report.py` it was not (CHI 1939: both lines removed, after 8 days and after 1 day) |
| `prefer_mio_trait {mio, trait}` | `if = { limit = { any_military_industrial_organization = { is_military_industrial_organization = <token> is_mio_available = yes NOT = { is_mio_trait_completed = <trait> } ... } } every_military_industrial_organization = { limit = { is_military_industrial_organization = <token> } set_mio_flag = { flag = llmb_pref_<trait> value = 1 } } <click marker> }`, and a patched copy of the file defining the MIO where every trait's `ai_will_do` gets `modifier = { factor = 0 has_mio_flag = llmb_pref_<trait> NOT = { is_mio_trait_completed = <trait> } ... }` off the way to the trait and `factor = 10` on it. Live (#415): mailbox op `mio.unlock_mio_trait` sets the MIO's one live flag `llmb_live` to the trait's row in the playset's sorted trait table, which every trait on the way to it is weighted on (`factor = 1000`) | the MIO still spends its own points, which only come from size-ups paid by its funds; the guard is the MIO screen's (the country's own MIO, visible and available, the trait still open) |
| `unlock_mio_trait` | the same as `prefer_mio_trait` (plan and live) | `complete_mio_trait` adds the trait and one size (effects documentation), so the point a player spends stays unspent; no effect takes a point away (`add_mio_size`: "Input value cannot be negative"). Steered: the MIO's AI spends its next point on the way to the trait |
| `attach_mio_policy {mio, policy}` | guarded as above plus `has_mio_policy = <policy>`, it sets the MIO's flag `llmb_pol` to the policy's row in the sorted policy table; every policy file is patched so the flagged MIO's AI attaches that policy and no other. Live (#415): mailbox op `mio.attach_mio_policy` | no effect attaches a policy; the AI running the country attaches it, paying 25 political power (`DEFAULT_INITIAL_POLICY_ATTACH_COST`) and waiting the 180-day cooldown, as a player does. Steered |

A later order for the same building (or building and place) replaces the target, since the
variable holds one value; `clear: true` sets it to 0, or clears the MIO flag. Only targets that
compile get a strategy block. The MIO file is overridden whole (it starts with
`patched_header("mio", TAG)`), so `install` removes it when a plan stops preferring traits and
`uninstall` removes it with the plan.

### Where each script key was checked (game 1.20)

- `building_target`, `building_level_target`: `common/ai_strategy/_documentation.md` (syntax,
  `target` = state id or province id); used in `common/ai_strategy/BUL.txt`, `CHI.txt`, `ENG.txt`.
- `equipment_production_min_factories_archetype`: `common/ai_strategy/_documentation.md`
  ("Forces the AI to allocate this many factories to production of equipment belonging to this
  specific archetype"; it does not check how many factories exist); used with archetype ids in
  `common/ai_strategy/CZE.txt` and `default.txt`. `archetype = ...` on each equipment:
  `common/units/equipment` (all 261 buildable equipments of 1.20 have one).
- `allowed = { original_tag = X }`, `abort_when_not_enabled = yes`: `common/ai_strategy/ENG.txt`
  (89 uses of the latter).
- `check_variable` in a strategy's `enable`: `common/ai_strategy/ETH.txt` (e.g. line 154);
  syntax `triggers_documentation.md` `## check_variable`; the long form with
  `compare = equals` is in `common/characters/AST.txt` (line 164). Equality, not the short
  `var = N` form, because `_documentation.md` says the values of active strategies with the same
  building and target are ADDED: two targets of one building must never both be on. `set_variable`:
  `effects_documentation.md` `## set_variable`.
- `set_mio_flag` (`flag`/`value`), `clr_mio_flag`: `effects_documentation.md`; `has_mio_flag`,
  `is_mio_trait_completed`: `triggers_documentation.md` (INDUSTRIAL_ORG scope).
- The country's own MIO: `every_military_industrial_organization` (`effects_documentation.md`)
  limited by `is_military_industrial_organization`, guarded by `any_military_industrial_organization`,
  `is_mio_available`, `has_mio_policy` (`triggers_documentation.md`). Not `mio:<token>`, which
  for a generic MIO many countries have does not say whose.
- The live loop (#415): `for_loop_effect` (the op's `repeat`), `modify_mio_flag`
  (`effects_documentation.md`): the flag is set to 1 on the first pass and raised by 1 on each
  later one, so it ends at the row the mailbox carried.
- `override_trait` with any trait field, trait `ai_will_do`: `organizations/_documentation.md`;
  trait `ai_will_do = { base = 2 }` in `00_generic_organization.txt` and `CZE_organization.txt`.
- `complete_mio_trait`, `add_mio_size`: `effects_documentation.md` (why `unlock_mio_trait` is refused).
- Defines (`common/defines/00_defines.lua`, `NIndustrialOrganisation`):
  `ASSIGN_INDUSTRIAL_MANUFACTURER_PP_COST_PER_DAY = 0.0`, `DEFAULT_INITIAL_POLICY_ATTACH_COST = 25`,
  `UNLOCKED_TRAITS_PER_SIZE_UP = 1`; `NAI.INDUSTRIAL_ORG_TRAIT_UNLOCK_RANDOMNESS = 3` (the AI picks
  among its top three traits, which is why the traits off the way get `factor = 0`, not a boost
  for the one wanted).

## The production ledger: did an order take effect (#570)

Module: `src/hoi4_harness/prod_ledger.py`. Tests: `tests/test_570_production_ledger.py`.

Rehearsal 8 acked every `production_target` and still had no rifles from 1942-04 to 1944-09: an
ack says the mod set its minimum, not that factories moved. The ledger keeps, per LLM country, in
`<run>/<tag>/production_ledger.json`:

- every production order from `deliver.jsonl`: family, factories, who gave it (a plan rule, the
  decision desk, a launch-plan rule when the mod logs it done), the route (the mod's minimum; what
  the command route did on the lines, from `decisions.jsonl`), and the ack: the game date of the
  mod's `mb|ack ... op=21` line, paired with the `dequeued` row by its arguments. An order that
  never reached the game says why (in rehearsal 9 every `medium_tank` order stayed in the plan:
  "not in the prod.families table");
- a monthly sample from the log's weekly `equip` lines (stock, in the army, needed; fill = army
  over need) and `res` lines (made, used, traded, net);
- from each text save read: lines per family (factories requested and active, best priority,
  output a day = IC speed over unit cost) and each line's resource shortfall (`need` above 0);
- per order a verdict against the saves from its ack to the next order on the same family:
  met (with the days it took, bounded by the saves read), partly, not met (with why: the lines ask
  for fewer, or lines higher in the list take the factories), or not judged when no save was read.
  Active factories count, not requested ones.

Surfaces: `views/production.md` in the model's tree (under 60 lines), a "Production over the war"
section at the end of `debrief.md` (per-family table: stock, fill, months empty while short, the
orders' verdicts), and the `production_watch` planner tool, with which the model sets its own
alerts (a family's fill under N percent, checked monthly; an order not in effect N days after its
ack, checked on each save). The harness sets none.

After a game: `hoi4-harness production-ledger --run <session>/<tag> --tag GER --log game.log
--save autosave.hoi4`.

## Limits

- Lists are capped so a big country's screen stays small: 45 states, 30 queued constructions,
  40 production lines, 40 stockpile designs; the rest is counted (`*_not_shown`).
- A MIO's `visible` is only judged in the vanilla shape above; any other shape counts as visible.
- A preferred MIO's traits that had no `ai_will_do` get `ai_will_do = { base = 1 <modifiers> }`.
  Vanilla's `base = 2` on its special traits reads as a multiplier on the bonus-weighted score
  (`ai_bonus_weights`), so `base = 1` should change nothing while the flag is unset, but that is
  not proven: if a trait's `ai_will_do` replaced the bonus weighting, every country with that MIO
  (or, for a generic MIO, every MIO that includes it) would weigh those traits differently.
- `construction_level_target` checks that a province belongs to some state; not that the
  building fits there (a naval base inland): the game's AI then just does not build it.

- Nothing here was run in the game: the strategy blocks and the MIO weights are the documented
  syntax, not an observed effect. Whether `has_mio_flag` is read inside a trait's `ai_will_do` (the
  documentation gives that block's scope for the MIO's own `ai_will_do`, "current MIO scope", and
  not for a trait's) is unverified. If the AI weighs every available trait 0 it may hold its point.
- A preference whose trait an exclusive one has closed stops weighing once that trait is taken;
  an ancestor closed that way (with no other way through) is not detected.
- The MIO file override is whole-file: two LLM countries preferring traits of MIOs defined in the
  same file (`00_generic_organization.txt` for the generic MIOs of minors) would overwrite each
  other's copy; the last install wins.
- Shared slots are the category's slots times (1 + `global_building_slots_factor` of researched
  technologies and held ideas), rounded down, plus `extra_shared_slots`. Other modifiers
  (occupation, a decision's `local_building_slots`) are not counted, and the game's rounding is not
  documented.
- Not in the save, so not shown: civilian factories on consumer goods and trade, equipment the
  army still needs (the stockpile is what is in store), the funds needed for the next MIO size,
  an attached MIO policy (none was attached in the save checked; any MIO key with `polic` in it
  other than `allowed_policies` is shown raw).
- No effect for: reordering or cancelling queued construction, changing a line's factories,
  assigning a MIO to an existing line or to research (the AI does these). Queuing one building
  directly is the existing `queue_construction` / `queue_province_building` order, and a new line
  is `add_production_line`.
