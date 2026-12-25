# Faction detail, game rules, leader, special projects, raids and nukes

Plugin modules (listed in `hooks.PLUGINS`): `faction_detail`, `game_rules_info`, `leader_info`,
`projects_raids`, with the shared save reader `savescan`. Checked 12-16 against the 1.20.2
install and two text autosaves (GER 1939, SPR 1937).

## What the model can now see

| view | no id | id |
|---|---|---|
| `faction_detail` | your faction: members, leader, manifest and goals by name with category and status, completed goals, rules, power projection from effects; for each member its influence, share and rank, and for the top six and you the sources (war score, events, industry, contribution, leader bonus), initiative and contribution; the 40% share that taking the lead needs | `TAG`: that country's faction (influence only if you are a member); a faction goal id: what completes it and what it gives |
| `rules` | difficulty, ironman, Historical Focus on or off and what that means, every rule changed from its default with the option's description, the rest at default in one line, the AI behaviour rules left at Default | a rule id: every option with its description, which one this game has and the default |
| `leader` | your leader, ideology and traits with their modifiers; political advisors and theorists, the three chiefs and the high command, each with traits, effects and hire cost | `TAG`: that country's leader, ideology and traits (no advisors: the diplomacy screen does not show them); a trait id: its effects |
| `special_projects` | facilities (type, province, project, scientist with traits and skills, unread rewards), projects in progress (percent, iterations, rewards rolled, a reward choice waiting), completed, not started by specialisation, breakthrough points | a project id: specialisation, complexity, prototype time, parents, unlock condition, resource cost, output, and its status |
| `raids` | your raids, detected raids against you, the raid types open to your country (types tied to another country by `allowed`/`visible` are left out) with command power, preparation days and units/equipment needed | a raid type: targets, launch condition, visibility and availability, intel type that detects it |
| `nukes` | fission and thermonuclear bombs held and ready, reactors in your states, what each reactor building gives, the nuclear projects' status, the nuclear strike raids and their cost | - |

All views read your own country in full and others only as their screens show them. On the
1939 GER save the views are 0.5 to 6.2 k characters.

## What the model can now do

| order | effect | proven in |
|---|---|---|
| `raid_priority {target, value}` | `if = { limit = { country_exists = T } add_ai_strategy = { type = raid_target_country id = T value = V } }` | `add_ai_strategy`: documentation/effects_documentation.md, used in common/decisions/ENG.txt; `raid_target_country`: common/ai_strategy/_documentation.md; `country_exists`: triggers_documentation.md |
| `faction_initiative_priority {spend_on, value}` | `if = { limit = { is_in_faction = yes } add_ai_strategy = { type = spent_faction_initiative_priority id = program\|unlock_doctrine_sharing\|unlock_faction_commander value = V } }` | type and ids: common/factions/_documentation.md ("AI Faction Initiative Spending") and common/ai_strategy/default.txt; `is_in_faction`: triggers_documentation.md |

Both are weights on the game's own AI, which pays every cost (command power, preparation time,
units and equipment for a raid; faction initiative for a program or theater). Each carries the
done marker inside its guard, so a week the guard fails the rule tries again.

Refused, with the reason in the view's `orders` field:

- `set_faction_rule`: costs 1 faction initiative (`FACTION_INITIATIVE_CHANGE_RULE_COST`), and no
  trigger reads a faction's initiative, so the charge cannot be guarded.
- taking the faction lead through `set_faction_leader`: skips the change-leader rules and the 40%
  share (`BECOME_FACTION_LEADER_INFLUENCE_THRESHOLD`).
- `add_faction_goal_slot`: a slot the game never sells.
- `launch_nuke`: skips the nuclear raid's 20 command power, 30 days, 10 strategic bombers and the
  war condition (common/raids/nuclear_raids.txt).
- starting a raid: no effect creates one.
- starting a special project: no effect does; `complete_special_project` skips the prototype time.
- choosing a prototype reward: `complete_prototype_reward_option` needs a SPECIAL_PROJECT scope
  that no country effect reaches.

## Files read

Save (text, CRLF or LF): `gameplaysettings`, `game_rules` (only non-default rules are written),
`character_manager`, `raids.countries[].raid_instance`, `faction_system.countries`, top-level
`faction` blocks, `states.<id>.buildings` and `owner`, and per country `politics`, `characters`
(`appointed_advisors`), `program_status`, `nukes`.

Game files (through the playset, mods layered): `common/game_rules`, `common/country_leader`
(`leader_traits`, `@variables`), `common/factions/goals` and `templates`,
`common/special_projects/projects`, `common/raids` and `common/raids/categories`,
`common/buildings` (`nuclear_reactor = yes`), English localisation.

## Limits

- Influence sources are stored by number. The mapping (0 war score, 1 events, 2 industry,
  3 contribution, 4 leader bonus) was read off the 1939 save against the defines: source 3
  equals the member's `contribution`, 4 is the 200 leader bonus, 2 is a multiple of 5 (industry
  factor), 0 moves in steps of 0.1 (war score factor). 0 and 1 are told apart by that alone.
- The two `nukes` entries are read as fission then thermonuclear; every save at hand had 0 of
  both, so the order is not proven by a save. Reactor detection is tested only on a synthetic
  save (no real save has a reactor).
- `not_started_ids` lists every project the game holds for the country, not only those whose
  `available` holds now; the id view shows the condition.
- Raid types are filtered by the tags in `allowed`/`visible`, with a scripted trigger they call
  (`is_literally_china = yes`, common/scripted_triggers) opened one level; DLC and technology
  conditions are shown, not evaluated.
- Script text in the views (goal completion and effects, project output, raid conditions) leaves
  out `hidden_effect`, `hidden_trigger` and `hidden_modifier` blocks, as the game's tooltips do
  (`savescan.visible`).
- Order weights are rounded to whole numbers (a save stores ai_strategy values as integers, and
  Python's `1e-05` form would not parse). An `add_ai_strategy` entry stays in the save after the
  plan drops the rule or the mod is uninstalled: the game keeps it in the country's `ai` block,
  as with the other AI-weight orders (whether a second entry adds to it or replaces it is not
  proven here).
- `add_ai_strategy` with `spent_faction_initiative_priority` is documented for strategy plans
  (`ai_strategy = { }` in common/ai_strategy); the effect form is the documented generic one, not
  seen used with that type in the game's files.
- `world_full.read_politics` looks for advisors in `politics.ideas`, which in 1.20 holds spirits
  and laws only (hired advisors are in `characters.appointed_advisors`), so `view=politics` lists
  no advisors. The `leader` view reads the right place; `world_full` is unchanged.
