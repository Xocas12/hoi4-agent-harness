# Mod atlas (`modcontext/atlas.py`, #590)

The surface catalog (docs/surface-catalog.md) lists what one country can press and read. A
total-conversion mod has hundreds of countries and dozens of custom windows: investigations,
elections, councils, economy screens, map minigames. The atlas lists every one of them once, for
the playset as a whole, as pages the LLM reads, with what it can read and press and why not.

```bash
hoi4-harness mod-atlas --game-dir "$HOI4_GAME_DIR" --mod ".../workshop/content/394360/2076426030" \
    --out runs/atlas-kx --probe GER --probe ENG
```

writes `atlas.md` (coverage, then one page per screen), `atlas.json` (the same as data) and
`checks.md` (the static checks). `--include-vanilla` lists the base game's windows too; by
default only what the mods define is listed. `scripts/mod_coverage.py` runs it over every
installed Workshop mod (docs/mod-coverage.md).

```python
from hoi4_harness.modcontext.atlas import Atlas, static_checks
from hoi4_harness.modcontext.catalog import SurfaceCatalog

atlas = Atlas(SurfaceCatalog.from_paths(game_dir, [mod_dir]))   # sources={...} for a submod
atlas.windows()          # every screen, with its entries
atlas.page(atlas.window("GER_KAISERWAFFE_DECISION_UI"))
atlas.coverage()         # counts per kind and the reasons
static_checks(atlas, ["GER"])
```

## What is listed

| Screen | From | Entries |
|---|---|---|
| `scripted_gui` | `common/scripted_guis` | its buttons (`gui_button`) and the counters, variables and getters its window, list rows and `properties` draw (`window_var`) |
| `decision_category` | `common/decisions` | its decisions, targeted decisions and missions, and the numbers its name and description show |
| `inlay` | `common/focus_inlay_windows` | its buttons and progress bars |
| `bop` | `common/bop` | its ranges |
| `palette` | `common/continuous_focus` | its continuous focuses |
| `diplomacy` | `common/scripted_diplomatic_actions` | its actions |

Each definition is built once through the catalog's own builders (`_gui_buttons`,
`_window_vars`, `_decisions(tag, only=...)`, `_inlay_buttons`), for a country that owns it:

- `owners(blocks, id)`: the countries a tag test in its conditions names and does not rule out;
  with none, an id prefixed with a tag (`GER_...`) belongs to that tag; `any_country` says a
  country the tests do not name can see it too.
- The verdicts and reasons are the catalog's. The item a page shows is the one built for the
  first owner (`built_for` in the JSON).

## Verdicts

- **readable**: the surface probe can log the item's state (shown, pressable, cost, running) or
  its value as the screen shows it. Not readable: a window whose own `visible` reads FROM or PREV
  (nothing in it is), an item whose visibility depends on a list row or its targets, a number
  drawn in a list row whose list has no array (one whose list has an array is read row by row,
  #662).
- **pressable**: a direct press runs the guard and effect (catalog fidelity `yes`, or `steered`
  with a documented deviation: a list row, a stripped `is_ai = no`, fire_only_once tracked by the
  harness).
- **steered**: continuous focuses and scripted diplomatic actions, which only the game's AI can
  do; the AI-steering patch steers it.
- **read_only**: numbers and balance-of-power ranges.
- **refused**: with the catalog's reason; `reason_class` folds the reasons for the coverage table
  (a mission, a selected-state window, a global effect, FROM outside its screen, a variable cost,
  and so on).

`coverage()["defined"]` counts the definitions directly, so a test can check that every
definition is catalogued exactly once.

## A page

```
## The Investigation (`SWE_investigation_gui`)

custom window, from Minigame Test Mod; for SWE; .gui window `SWE_investigation_window`.

What the screen shows:
- `SWE_evidence` (variable, in `swe_evidence_text`); read by the probe
- `THIS.SWE_guilt` (variable, in `swe_guilt_text`); read by the probe, row by row from `SWE_suspects`

Buttons:
- **Question a witness (`SWE_investigation_gui.swe_question_click`)**
  - does: add_political_power -15, SWE_add_evidence
  - costs: its effect takes political power
  - can be pressed when: window.visible: original_tag SWE, has_country_flag ...; click_enabled: ...
  - the LLM can press it
```

A button with no name of its own takes its `.gui` `buttonText`, `text` or tooltip, as the screen
shows it. The LLM presses through the existing route: order kind `press` with the item id
(docs/surface-ops.md), and reads the live state on `you/surfaces.md` (docs/surface-probe.md).

## Static checks

`static_checks(atlas, probe_tags)` generates, for every pressable entry, the press script the
plan path runs (`surface_ops.press_script`, with a target from the item's static targets or a
placeholder and row 1 for a list row), and the surface probe of each probe tag, and checks:

- braces balanced and no `$TARGET$` left;
- `scope_check.check(..., scripted=playset_scripted(playset))`: the playset's scripted triggers
  and effects are followed into their bodies in the scope of the call (ROOT and PREV kept). A
  keyword inside one that cannot run there is reported once, at the call, with `via` naming it
  and `supported` the scopes the body runs clean in.

Findings are sorted into:

- **harness**: a scope error the generated script adds. This is what must be zero.
- **the mod's own**: a scripted trigger or effect wrong in every scope (`mod_own`), or a finding
  the item's own clause or effect gives on its own in the scope the mod wrote it for (copied
  verbatim; the game logs it for the mod too).

The route refusing to build a press (`PressError`) is listed as `refused by the route`.

## Found by the checks

- A targeted decision with a mixed target list (`targets = { 1 FIN }`) got `1 = { exists = yes }`
  in the probe and the press (exists is a country trigger). The target_exists clause is now
  skipped for a state target.

## On the installed Workshop mods (#591)

`scripts/mod_coverage.py` ran the atlas and its checks over the 67 installed Workshop mods that
have scripted GUIs or decisions (read only; submods layered on their installed parents). Full
table: docs/mod-coverage.md. In total:

- 2,267 custom windows (1,959 readable), 7,875 decision categories, 237 balance-of-power bars,
  11 inlays, 12 continuous-focus palettes and 7 scripted diplomacy screens.
- Buttons: 13,352 catalogued, 7,919 readable, 5,263 pressable, 8,089 refused. Most refusals are
  windows drawn for a selected state or country or a map icon (5,274: the harness has no
  selection to give them), then buttons whose effect changes other countries (2,168, allowed
  only with `allow_global`), buttons not found in their window or list (325) and `is_ai` tests
  (298).
- Decisions: 72,693 catalogued, 63,472 pressable; refused for `is_ai` tests (2,699), a variable
  cost (2,353), an effect that takes a resource with no cost trigger (1,568) and FROM or PREV
  outside the screen (1,275). Targeted decisions: 3,627 of 6,552 pressable; most refusals are
  targets the game computes (1,586) and state-targeted decisions with no static list (599).
  Missions (8,483) are the game's to activate.
- Numbers on screen: 30,034 catalogued, 23,296 readable.
- Static checks: 72,377 press scripts generated, all with balanced braces, none refused by the
  route, 0 harness scope findings; 82 probes generated and checked, 0 harness findings. 59 findings
  are the mods' own (a scripted trigger wrong in every scope, or a clause wrong where the mod
  itself runs it).

The rig playset: KaiserreduX (61 windows, 126 buttons of which 76 pressable, 6,427 decisions of
which 5,210 pressable, 0 harness findings) and the Toolpack (21 windows, 541 buttons, none
pressable: 518 are on windows drawn for a selected state or country, 18 test `is_ai`, 5 change
other countries).

Fixed on the way (each with a test on the fixture and a negative control):

- KaiserreduX's state-targeted fire_only_once decisions (84 presses) kept the harness's own take
  records as country flags on a state; they are state flags now.
- KaiserreduX's `ganus_warlord_window` (selected_state_context) had its state triggers probed from
  the country (20 lines); windows drawn for a selection are no longer probed.
- A mixed target list (`targets = { 1 FIN }`) put `exists` and `tag` on the state and the take
  records as country flags.
- The atlas read the localisation once per window and the catalog walked scripted effects again
  for every decision: KaiserreduX took over 15 minutes, The New Order over 20; both now take about
  three minutes.

Not covered: what a button does is shown as its script, read; a scripted effect it calls is named,
not expanded. A window drawn for a selected state or country is not read (the probe has no
selection), but its buttons are pressed with the selection as the target (#643, below). Total-conversion maps and their state-targeted map minigames need a target the
game computes, and are refused with that reason.

## Windows drawn for a selection (#643)

`selected_state_context`, `selected_country_context`, `state_mapicon`, `country_mapicon` and
`diplomacy_target_context` windows are drawn for what the player selects: THIS is the selected
state or country and ROOT stays the player. Their buttons are targeted items (`args = ("target",)`,
`extra["target_kind"]` state or country). The press opens the target's scope from the country's,
which gives the same THIS and ROOT, and runs the window's `visible`, the button's `_visible` and
`_click_enabled` there before the click effect:

```
if = { limit = { NOT = { 2 = { <window visible> } } } log = "...fail=window.visible" }
else_if = { limit = { NOT = { 2 = { <click_enabled> } } } log = "...fail=click_enabled" }
else = { 2 = { <click effect> } log = "...ok=1" }
```

A state is named by its id or its name (`IdentifierIndex.resolve_state`); a country by its tag.
Country targets run live through the tags table; state targets go through the plan path. Still
refused: buttons that read FROM or PREV outside a scope change, list rows inside such a window,
map icons with `mapicon_targets` (the game computes which icons are drawn), and the
`national_focus_context` and `diplomatic_action` contexts. `you/surfaces.md` lists these buttons
under "Windows drawn for a selected state or country" with how to name the target.

## Targets the game computes (#648)

A targeted decision's offer is its own data, so the press checks it as a guard clause:

- `target_array = <array>` (`controlled_states`, `subjects`, `ROOT.allies`, a global array): clause
  `target_in_array`, `any_of_scopes = { array = <array> tag = <target> }` in the deciding country's
  scope; the press writes `state = <id>` for a state target. An array the harness cannot write
  plainly (with `^` or maths) stays refused.
- `targets_dynamic = yes` with a list: the listed tags and the dynamic countries made from them,
  so `target_in_list` tests `original_tag`; the press accepts any tag and the guard decides.
- `state_target = yes` (or `any`) with no list: any state the `target_trigger` accepts; the target
  is named by id or name. `any_owned_state` and `any_controlled_state` add `is_owned_by = ROOT` /
  `is_controlled_by = ROOT` on the state, a continent key `is_on_continent`.
- Still refused: `targets_dynamic` with no list and no array, and FROM.<something> in a trigger.
  A target array of states is told apart from one of countries by its name (`*states*`), or by
  `state_target`.

## Variable costs (#649)

`cost = <variable>` (bare, `var:`, `name?default`, `ROOT.name`, `constant:name`) becomes the cost
clause `check_variable = { var = political_power value = <variable> compare =
greater_than_or_equals }`: `political_power` is a country dynamic variable
(dynamic_variables_documentation.md), so the probe and the press test what the screen tests.
`activate_decision` charges the cost itself, as with a fixed cost (#428). `cost = @NAME` is read
from the decision file's own `@NAME = <number>`. Inline maths and unknown forms stay refused.

## Cheat and debug tools (#650)

`modcontext/cheats.py` refuses, by one generic rule and no per-mod list, every item of a mod
tagged `Cheats` or named as a cheat, toolpack, easybuff, debug or god-mode tool, and in any mod an
item whose id, window, category or English name says debug (or cheat next to menu, tool, mode,
panel or button; not the base game's `MTG_cheat_on_treaty`), or whose guard cannot be true
without `is_debug = yes` or a game rule named for cheats, debug or tools: required, or every
branch of an OR. Debug mode as one way in among others (`OR = { has_completed_focus = X
is_debug = yes }`, common in Enclave Reborn Redux and TNO submods) is an ordinary item, and NOT,
NOR, NAND, counted blocks and a trigger `if` never require it (#726). The reason class is
"a cheat or debug tool (refused by default)". `SurfaceCatalog(allow_cheats=True)` or
`HOI4_ALLOW_CHEATS=1` lifts it.

## Numbers drawn in list rows (#662)

A number a window draws in a list row (a `dynamic_lists` entry container) exists only in that
row's scope. When the list names an `array`, the surface probe walks it the way the window does:
`for_each_scope_loop` when the list has `change_scope = yes` (the number is read in each row's
scope), otherwise `for_each_loop` with the list's own `value` and `index` names (default `v` and
`i`), so a binding such as `[?v]` or `[?debt]` reads the same temp variable the window reads. Each
row logs `LLMB|v5|surfw|tag=<TAG>|h=..|w=<n>|r=<row>|v=<value>` up to `ROW_CAP` (20) rows per
number, with the tag written out because THIS is the row inside the loop. Every run logs every
row; you/surfaces.md shows the values as `row 1: .., row 2: ..` and forgets rows a newer run did
not log. A list with no array stays refused ("drawn in a list row; the list has no walkable
array"). The temp-variable counter across a scope loop is unverified live (docs/rehearsal10.md).
