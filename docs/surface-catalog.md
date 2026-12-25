# Surface catalog (`modcontext/catalog.py`)

The surface catalog lists what a country can press, read and see in custom windows. It covers
vanilla and any mods, and needs no per-mod code. It is the read side of the generic surface layer
(parity audit §4.1, wave 3 chunk 3a). PR 3b (the `surface` op and the `press` order kind) and
PR 3c (probe bitmasks and `you/surfaces.md`) build on the record and the API below.

**The record and the API are frozen.** You may add a field if it has a default. Do not rename,
retype or remove a field, and do not change what a verdict value means. If the JSON shape changes,
bump `CATALOG_VERSION`.

## Building one

```python
from hoi4_harness.modcontext.catalog import SurfaceCatalog

cat = SurfaceCatalog.from_paths(game_dir, mod_dirs=[mod_folder_or_descriptor, ...])
# or SurfaceCatalog(index.mod_context()) for an IdentifierIndex you already have
cat.items("ROM")          # list[SurfaceItem], in a stable row order
cat.to_json("ROM")        # {"version", "playset", "playset_hash", "tag", "items": [...]}
```

The catalog reads the merged playset through `Playset.layered`. Later mods win, and
`replace_path` applies, exactly as the game loads files. A mod can be given as a folder or as a
`.mod` descriptor path. The install is only ever read. The catalog does not launch the game, send
input or evaluate a trigger.

Building the `IdentifierIndex` takes about 5 s on vanilla 1.20. Each country then takes about
2-5 s the first time and is cached after that. The playset hash takes about 0.4 s.

## API (frozen)

| Name | What it returns |
|---|---|
| `SurfaceCatalog(ctx, *, allow_global=False)` | A catalog over a `ModContext`. |
| `SurfaceCatalog.from_paths(game_dir, mod_dirs=(), dlc=None, **kw)` / `build_catalog(...)` | A catalog over the install plus mod folders or descriptors, in load order. |
| `.playset_hash` | A 16-hex hash of every file the catalog reads, plus `CATALOG_VERSION`. Common script is hashed by content. `interface`, English `localisation` and `national_focus` are hashed by size and mtime. |
| `.items(tag)` | Every item for `tag`, sorted by `KINDS` order, then `group`, then `id`. 3b numbers its rows from this order, which stays the same for one playset hash. |
| `.item(tag, ident)` | An item by `id` or `key`. |
| `.pressable(tag)` | The items of a pressable kind whose fidelity is not `no`. |
| `.groups(tag)` | Items grouped by `group`: a category, window, inlay, palette or bar. |
| `.counts(tag)` | For each kind, `{total, yes, steered, no}`. |
| `.definitions()` | Counts for the whole playset. Each definition is counted once, not once per country. |
| `.to_json(tag)` / `.dumps(tag)` | The stamped JSON. |
| `.inlays()`, `.diplo_actions()`, `.continuous_focuses()` | The parsed sources. |
| `playset_hash(playset)` | The hash, without building a catalog. |
| `.labelled(items)` | Items with their English names filled in, in row order (added for the atlas, docs/mod-atlas.md; `_decisions(tag, only=...)` and `_window_vars(..., categories=...)` take a subset there). |

Constants: `KINDS`, `PRESSABLE_KINDS`, `FIDELITY = ("yes", "steered", "no")`,
`REACH = ("own", "targets_other", "global")`, `SCOPES = ("ROOT", "target", "row")`,
`TARGET = "$TARGET$"`, `CATALOG_VERSION = 1`.

## `SurfaceItem` (frozen dataclass)

| Field | Meaning |
|---|---|
| `kind` | One of `KINDS` (see the next table). |
| `id` | The string the model uses. Its form depends on the kind: a decision id, `<gui>.<button key>`, `<inlay>.<button>`, a diplomatic action key, a continuous focus id, `<bar>.<range>` or `<window>.<binding>`. |
| `key` | `kind:id`. It is unique within one country's catalog. |
| `tag` | The country the item was built for. |
| `group`, `group_label` | What the item belongs to (a category, scripted GUI, inlay window, focus palette or bar) and its English name. |
| `label`, `description` | English localisation, when it exists. |
| `source`, `file` | `vanilla` or the mod's name, and the defining file relative to its root. |
| `guard` | A tuple of `Clause(label, script, readable, scope)`, in order. Each `script` is verbatim and fits inside `limit = { }`. A press emits the clauses in order and logs the first one that fails. |
| `action` | The script a press runs once the guard holds, without the cost charge. `$TARGET$` stands for the target. The field is empty when nothing can run the item: fidelity `no`, a steered kind, or a read kind. |
| `effect` | The item's own effect, verbatim: `complete_effect` + `remove_effect`, the click effect, `select_effect`, or `on_sent_effect` + `complete_effect`. |
| `cost` | A `Cost`: `political_power`, `command_power`, `daily_political_power`, `paid_by_effect` (what the effect takes, so the press must not charge it again), `raw` (a variable cost, which the harness refuses), `text` (custom cost loc key) and `unchecked`. |
| `reach`, `reach_detail` | `own`, `targets_other` or `global`, worked out by `gui.reach` from the effect and the scripted effects it calls. |
| `fidelity`, `fidelity_reason` | See the verdicts below. |
| `needs_allow_global` | The item is refused only because of its reach. `allow_global` would allow it. |
| `stripped` | Guard clauses removed on purpose. The only one that is ever removed is the UI-only `is_ai = no`. |
| `args` | What a press needs: `target` (a tag or a state id), or `row` (a dynamic-list row). |
| `targets` | The static targets of a targeted decision. Empty means any target that `target_trigger` accepts. |
| `row_array` | The array a dynamic list iterates (for `row` items). |
| `ai_hook` | The game's own AI hook: `ai_will_do`, `ai_weights`, `ai_desire` or `None`. |
| `ai_disabled` | The window has `ai_enabled = { always = no }`. |
| `window`, `element`, `gui_file` | The `.gui` container (`window_name`), the element and the `.gui` file it is drawn in. |
| `extra` | Facts that only one kind has. See the next table. |

`Clause.scope`: `ROOT` is the acting country. `row` is a dynamic-list row's scope, under
`change_scope = yes`, and the button's `action` runs there too. `target` is the diplomatic
action's target (THIS) with ROOT as the sender. In targeted decisions, the clauses run in ROOT,
and `FROM`, which means the target there, is written as `$TARGET$`.

### Kinds

| Kind | Source | Guard clauses | Notes / `extra` |
|---|---|---|---|
| `decision` | `common/decisions` | `category.allowed`, `category.visible`, `allowed`, `visible`, `available`, `custom_cost_trigger`, `cost`, `not_active` | `action = activate_decision = X`. `extra`: `fire_only_once`, `days_remove`, `days_re_enable`, `priority`. |
| `targeted_decision` | same | the same without `not_active` (it is country-wide), plus `target_root_trigger`, `target_trigger`, `target_in_list` (static `targets`) and `target_exists` (unless `target_non_existing = yes`), the last two in scope `target`. `FROM` is written as `$TARGET$` | `action = activate_targeted_decision = { target = $TARGET$ decision = X }`. Refused for `target_array`, `targets_dynamic`, a `state_trigger` without static targets, and any `FROM` that is not a plain token (`FROM.owner`, `var:FROM.x`, `_@FROM`). |
| `gui_button` | `common/scripted_guis` | `category.*`, `window.visible`, `element.visible`, `click_enabled` | `extra`: `combo`, `ui_only`, `context` and `opaque` (scripted effects nested too deep to read). |
| `inlay_button` | `common/focus_inlay_windows` + `focus_tree.inlay_window` | `focus_tree` (`has_focus_tree`), `inlay.visible`, `available` | There is no AI hook. `extra`: `internal`, `trees`. |
| `scripted_diplo` | `common/scripted_diplomatic_actions` | `allowed`, `visible`, `selectable`, `can_be_sent`, all in scope `target` | Always `steered`. `extra`: `requires_acceptance`, `ai_acceptance`, `send_scripted_gui`, `receive_scripted_gui`. |
| `continuous_focus` | `common/continuous_focus` | `available` | Always `steered`. `extra`: `enable`, `modifier`, `palette_default`. |
| `bop_range` | `common/bop` | `range` (two `power_balance_value` tests) | A read kind. `extra`: `min`, `max`, `side`, `modifiers`, `has_effects`, `initial`, `decision_category`, `left_side`, `right_side`. |
| `window_var` | the `.gui` text of a window, its list entries and loc keys; scripted GUI `properties`; inlay `scripted_progressbars`; category name and description loc | none | A read kind. `extra`: `binding`, `binding_kind` (`var` = `[?x]`, `getter` = `[X.GetY]` / scripted loc), `via` (`gui_text`, `loc`, `property.frame`, `progressbar`, `category_loc`), `loc_key`. Getters that only name something (`GetName`, `GetFlag`, ...) are skipped. |

### Fidelity verdicts

- **`yes`**: the harness runs the item's own guard verbatim and its own effect in the country's
  scope. The outcome is what a human's click gives. For read kinds, `yes` means the value can be
  logged the way the screen shows it.
- **`steered`**: the item can be done, but not as an exact press. The reason says which of these
  applies:
  - The game's AI does it, and the harness steers the AI through a variable-gated `ai_will_do` or
    `ai_desire` (`steer_patch.py`). The AI picks the moment. This covers continuous focuses and
    scripted diplomatic actions, because no effect selects a continuous focus or sends a request.
  - The guard runs with a documented deviation:
    - the UI-only `is_ai = no` is stripped, as in `ROM_diplomacy`;
    - a list row's `v`/`i` is set by the harness when the list does not change scope;
  - a decision with `fire_only_once` or `days_re_enable`: the activate effects ignore both and no
    trigger tests them, so the harness has to track its own takes.
  - For read kinds, the value is a getter or scripted loc expanded in a log line. This is
    unverified live.
- **`no`**: refused, and the reason is given. Refused items stay listed, so the model knows the
  item exists and why it cannot use it. Reasons include:
  - a mission;
  - an inert item, or one with `available = { always = no }`;
  - a variable cost;
  - an effect that takes a resource with no `custom_cost_trigger`;
  - `FROM` outside a targeted decision, or an unscoped `PREV`;
  - dynamic targets;
  - a window context that is not the player's;
  - a list with no array;
  - an inactive DLC;
  - global or other-country reach without `allow_global` (GUI and inlay buttons only, see below);
  - an `is_ai` test inside a block (only a top-level `is_ai = no` is stripped);
  - a list-row button whose `.gui` element was not found;
  - a list-row value in a read kind.

`ai_enabled = no` is never a refusal: it only means the game's AI does not press the button,
so a direct press is the only way. It is noted in the reason.

## Vanilla 1.20 counts (this install, 2026-12-24)

`definitions()`: 3022 decisions, 823 targeted decisions, 452 missions, 20 scripted GUIs with 3
buttons (all three in `ROM_diplomacy`), 6 inlay windows with 16 buttons (JAP 8, CZE 5, AST 3),
0 scripted diplomatic actions (vanilla ships only the commented template), 14 continuous
focuses, 11 bars (DEN has two; vanilla's `_test.txt` is one) with 115 ranges.

Per country, as `{kind: total (yes/steered/no)}`:

| Tag | decision | targeted | gui_button | inlay_button | continuous | bop_range | window_var |
|---|---|---|---|---|---|---|---|
| ROM | 327 (81/204/42) | 85 (9/23/53) | 3 (0/3/0) | - | 9 (0/9/0) | - | 11 (2/6/3) |
| JAP | 345 (96/193/56) | 96 (8/34/54) | - | 8 (8/0/0) | 9 (0/9/0) | - | 5 (0/5/0) |
| CZE | 284 (82/171/31) | 64 (15/21/28) | - | 5 (5/0/0) | 9 (0/9/0) | 5 (5/0/0) | 6 (0/6/0) |
| AST | 292 (76/173/43) | 55 (7/17/31) | - | 3 (3/0/0) | 9 (0/9/0) | - | 21 (5/16/0) |
| USA | 298 (71/180/47) | 65 (12/23/30) | - | - | 9 (0/9/0) | - | 13 (6/7/0) |
| SOV | 416 (99/181/136) | 104 (31/30/43) | - | - | 9 (0/9/0) | - | 46 (22/24/0) |
| GER | 389 (98/260/31) | 101 (8/43/50) | - | - | 9 (0/9/0) | - | 23 (3/20/0) |

Most `steered` decisions are `fire_only_once` or have a cooldown.

`tests/test_surface_catalog.py` pins the definition counts and the ROM, JAP, CZE and AST items
against the install. Those tests are skipped when the install is absent; the fake-mod tests
always run.

## Known limits

- The reach gate applies to GUI and inlay buttons. Decisions are exempt: a decision that changes
  other countries is an ordinary player action, so its `reach` is reported, not refused. A button
  in a list row that changes scope runs in that row's country. That is what the window is for, so
  its reach is `targets_other` with the detail "runs in the list row's scope", and it is not refused.
- Reach is read by `gui.reach`, plus iterators over other countries or states, `target = X`
  arguments and dynamic scopes (`var:`, `event_target:`, FROM, PREV, owner, controller, a state
  id). A scripted effect nested more than 8 deep is listed in `extra["opaque"]`.
- A button's guard does not include the `<container>_visible` triggers of the `.gui` containers
  around it, or a parent GUI's `visible` (`parent_scripted_gui`). Neither occurs in vanilla 1.20.
- Continuous focuses are listed from every palette whose `available` does not rule the tag out.
  The palette's `country` weighting and a focus tree's `continuous_focus_palette` are not read.
  The capitulation rule implied when `available_if_capitulated` is absent is not in the guard.
  These items are `steered`, so the game decides in the end.

- An item's tag set is a superset of what the country can have. As in `ModContext.decision_for`,
  only tag tests rule a country out.
- A `decision_category` GUI that no category names is never drawn. It is left out. Vanilla's
  `swe_rearnament_system_ui` is one: its link is commented out.
- `execute.py` runs a targeted decision's `target_trigger` inside the target's scope. The
  decisions documentation says that trigger runs in the country's scope, with `FROM` as the
  target. The catalog follows the documentation; `execute.py` was left alone, because it is
  outside this chunk.
