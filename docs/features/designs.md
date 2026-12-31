# Equipment designs and division templates (checklist items 10 and 18)

Two plugin modules (`hooks.PLUGINS`): `src/hoi4_harness/designs.py` and
`src/hoi4_harness/template_designer.py`. Tests: `tests/test_designs.py`.

## What the model can see

**`designs`** (no id, about 9-11k characters on a 1939 save):

- per designer (tank / ship / plane): whether the designer exists in this playset (DLC), the
  experience pool it spends, every current (not obsolete) own design as one line with its summed
  stats, the default designs by id, and how many obsolete designs are hidden;
- the chassis and the modules (by category) the country's research has unlocked;
- older-style designs (a named variant of an equipment type with upgrade levels, no modules).

`id=<design name>` (or `type vN`): slot by slot the module, its add/multiply stats and the unlocked
alternatives for that slot, empty slots, upgrade levels, parent, version, and the summed stats.
`id=<chassis | module | category | upgrade>`: what the files say of it
(`designers.describe_option`) plus whether it is unlocked.

**`templates_detail`** (no id, about 3-4k characters): every own template with its composition and
width, soft attack, hard attack, defence, breakthrough, organisation, HP, speed, equipment IC of
one division and manpower; and the battalions and support companies the country can add now.
`id=<template name>`: the column layout, each sub-unit's share and the equipment it was computed
with, and the edit prices with the current army experience.

## What the model can do

- **`design_equipment`** (kind, base, name, modules, upgrades, parent, obsolete_older): the
  console channel's checks and price (`designers.plan_design`: slots, turret-opened categories,
  count limits, unlocks, upgrade requirements; experience per changed slot from the defines plus
  the module's `xp_cost`, upgrades from `linear_cost` or the base/ramp defines, an upper bound),
  now baked. It compiles to
  `if = { limit = { has_dlc = ".." has_tech = .. has_<pool>_experience > N } create_equipment_variant = { .. } <pool>_experience = -N log = "LLMB|v5|click|.." }`.
  The marker is inside the guard, so the rule retries weekly until the game lets it through.
- **`edit_template`** (template, add_battalions [{type, count}], add_support [types]): compiles to
  `if = { limit = { has_template = ".." has_tech = .. has_army_experience > N-0.01 } add_units_to_division_template = { template_name = ".." regiments = { <type> = <column> .. } support = { <type> = 0 } } army_experience = -N log = .. }`.
  Battalions go where a player puts them: a column of the same type with room, then a column of
  the same group, then a new column. Price: `BASE_DIVISION_BRIGADE_CHANGE_COST` (5) a battalion,
  plus `BASE_DIVISION_BRIGADE_GROUP_COST` (20) for each new column, `BASE_DIVISION_SUPPORT_SLOT_COST`
  (10) a support company; reported as an upper bound.
- `edit_template` refuses a template name the country has twice (two such names exist in the
  1939 autosave): `has_template` and the effect go by name, so the game could change the other
  one, whose layout and price differ. `obsolete_older` takes true/false/yes/no, written or not.
- A new template stays `design_division_template` (already in `baked.ACTIONS`); not duplicated.
- Both reach only the plan written before launch. In a running game templates change with
  `set_template`, which also removes and renames ([template commands](../template-commands.md)); it is
  off until its commands have been seen in a game.

## Files read

- Save (newest, text): `equipments` (entries `creator="<TAG>"`: designs with `modules`, older-style
  named variants, and one entry per researched type), `division_templates` (with each battalion's
  `x`/`y`), `countries.<TAG>.technology.technologies`, `countries.<TAG>.experience_status`.
- Game files through the playset's layered walk: `common/units/*.txt` (`sub_units`),
  `common/units/equipment/*.txt`, `.../modules/*`, `.../upgrades/*`, `common/technologies`
  (`enable_equipments`, `enable_equipment_modules`, `enable_subunits`), `common/defines/*.lua`.
- Orders get no save of their own: the `@government` hook remembers the save the world watch read
  last for the country (`designs.remember`), and the orders read that one.

## Script keys, and where they were proven (game 1.20 install)

| key | where |
| --- | --- |
| `create_equipment_variant` (`name`, `type`, `parent_version`, `obsolete`, `mark_older_equipment_obsolete`, `modules`, `upgrades`) | `documentation/effects_documentation.md` (## create_equipment_variant); used in `history/countries/GER - Germany.txt` with `modules = {}` and `upgrades = {}` |
| `add_units_to_division_template` (`template_name`, `regiments = { <type> = <column> }`, repeated keys, `support`) | `effects_documentation.md`; `common/decisions/GER.txt` (with `army_experience = -15` in the same decision), `common/national_focus/denmark.txt` (`infantry = 2` repeated), `common/decisions/ETH.txt` (`support = { military_police = 0 }`) |
| `army_experience`, `navy_experience`, `air_experience` = -N | `effects_documentation.md`; `common/decisions/DEN.txt` (all three = -5), `BUL.txt` (-50) |
| `has_army_experience`, `has_navy_experience`, `has_air_experience` > N | `triggers_documentation.md`; `common/decisions/DEN.txt`, `CHI_decisions.txt` |
| `has_template = "<name>"` | `triggers_documentation.md`; `common/decisions/AFG.txt`, `DEN.txt` |
| `has_tech`, `has_dlc` | as the console channel's designer already uses them |
| `BASE_DIVISION_BRIGADE_GROUP_COST` 20, `BASE_DIVISION_BRIGADE_CHANGE_COST` 5, `BASE_DIVISION_SUPPORT_SLOT_COST` 10, `MAX_DIVISION_BRIGADE_WIDTH/HEIGHT` 5, `MAX_DIVISION_SUPPORT_HEIGHT` 5 | `common/defines/00_defines.lua` lines 864-887 |
| `allow_in_non_army_hq = no`, `required_dlc` on sub-units | `common/units/hq_support.txt` |
| `transport`, `affects_speed`, sub-unit `soft_attack = -0.5` etc. | `common/units/artillery.txt`, `artillery_brigade.txt`, `infantry.txt` |

Checked on a copy of the newest autosave (1939.10, SOV and GER): both views render (SOV designs
10.6k, templates 3.6k characters); a GER design from "Panzer IV" and a GER edit of
"Infanterie-Division" compile; an anti-tank company without anti-tank guns, an Army HQ battalion
in a division and an archetype as a chassis are refused.

## Limits

- Stats are the designer's sum (chassis + module and upgrade adds, times one plus module and
  upgrade multipliers), and the template numbers are sums over sub-units with the newest equipment
  of each kind the country has. Country modifiers (doctrines, research bonuses, spirits, design
  company, high command), modules' `add_average_stats`, the plane thrust/weight and ship formulas,
  armour/piercing and terrain are not in them: the screen is the authority, and the views say so.
- Experience prices are upper bounds (see `docs/designers.md` for the equipment rule). The template
  price assumes the defines' "regiment slot" cost applies to every new column; the game may ask
  less. The game's AI pays half for its own template changes (`DIVISION_TEMPLATE_XP_COST_FACTOR`
  0.5, AI-controlled countries); the plan pays the full player price.
- Removing or swapping battalions has no game effect (`add_units_to_division_template` only adds),
  so it is refused; a different shape is a new template.
- The template's layout is read at compile time. The game's own AI can still change the template
  before the rule runs; a battalion aimed at a column that has filled up meanwhile may not be added
  while the experience is still taken. No trigger tests column room.
- Template and design names are ASCII here (letters, digits, space, `_-.'()` for templates; the
  console's rule for designs). The save stores some names in a single-byte code page, which the
  reader decodes with replacement characters, so such a template cannot be named in an order.
- The `designs` overview lists the newest 30 current designs per designer and counts the rest;
  `templates_detail` gives numbers for 40 templates and names the rest. Each is reachable by id.
- Older-style designs are shown, not made: `design_equipment` makes modular designs only.
- A design order in a repeating rule would make the design (and pay for it) again each time.
- Without a save read yet, `design_equipment` can only start from the chassis' default modules and
  `edit_template` refuses.
