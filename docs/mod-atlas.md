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
  drawn in a list row.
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
- `THIS.SWE_guilt` (variable, in `swe_guilt_text`); not read (drawn in a list row: ...)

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
