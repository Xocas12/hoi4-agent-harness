# Pressing surface items (`surface_ops.py`, wave 3b, #428)

The surface catalog (`docs/surface-catalog.md`, 3a) lists what a country can press. This module
presses one item the way a human's click does, from the plan or live, and never through the
console.

## The order kinds

| Kind | Arguments | Notes |
|---|---|---|
| `press` | `item` (required), `target`, `row`, `times` (1-10) | `item` is a decision id, `<window>.<button>`, `<inlay>.<button>`, a continuous focus or a diplomatic action key. |
| `take_decision` | the same; the old `decision_id` is still read | Alias of `press` for decisions only. |
| `click_gui_button` | the same; the old `gui` + `button` are still read | Alias of `press` for window and inlay buttons only. |

The three are registered as `hooks.ORDERS` plan orders, so the plan compiles them through the
same function, and they are Live on the op `surface_ops.surface` (`ROUTES = LIVE_KINDS`):
- `mb_ops.install_live` (which `baked.install_live_for`, run by each LLM country's responder,
  calls) runs `surface_ops.install_or_stub` whenever the surface op is installed, so the op file's
  leaf is never written without the `llmb_sf_press_<TAG>` effect it calls. When the catalog
  cannot be built, a stub effect with no rows is written, the failure is said in `chat.out`, and
  every press is refused at encode;
- rows with no live leaf (listed targets outside the tags table or states, AI-steered items
  without the steering patch) are listed with the reason in `llmb_surface_<TAG>.json`
  (`live: false`, `why`) and in the number tables (`surface.items.not_live`). Such an order is
  refused at encode (`mb_ops.NOT_LIVE_ITEM`) and the Delivery says it will not happen while this
  game runs, instead of acking ok=0 and being promised for a launch play-ai does not make;
- `mb_ops.normalise_order` runs `surface_ops.normalise_args`, which writes an alias's old
  arguments (`decision_id`, `gui` + `button`) as `item` before `mb_ops.order_to_op`, which
  keeps only the op's argument names.

`surface_ops` is in `hooks.PLUGINS`, so `hooks.load()` registers the three in any process and
`baked._order` (which checks `hooks.ORDERS` first) never compiles `take_decision` the old console
way. The press tool's description lists the country's pressable items (`offer_text`, up to 150 by
name).

## What one press runs

For an item with fidelity `yes`, or `steered` with a documented deviation:

1. Each guard clause of the item, in catalog order, as its own branch:
   `if = { limit = { NOT = { <clause> } } log = "LLMB|v5|act|tag=T|item=I|ok=0|fail=<label>" }`,
   then `else_if` for the next clause. Exactly the first failing clause is logged.
   - A `ROOT` clause runs in the country's scope (`AND = { ... }`), or inside `T = { ... }` when
     the press is in a list row's scope.
   - A `target` clause runs as `<target> = { ... }`.
   - In a targeted decision `FROM` is already written as the target by the catalog, so
     `target_trigger` runs in the country's scope with the target named in FROM's place (the
     decisions documentation). `execute._plan_targeted`, which ran it inside the target's scope,
     is not used by this path.
2. Clauses the harness adds:
   - `fire_only_once`: `NOT = { has_country_flag = llmb_sf_once_<T>_<id> }`, set after a take.
   - `cooldown`: a flag `llmb_sf_busy_<T>_<id>` for `days_remove + days_re_enable` days
     (`activate_decision` and `activate_targeted_decision` ignore both). A targeted decision
     keeps both flags on the target country, and its busy flag also covers `days_remove`,
     because `activate_targeted_decision` cannot activate one that is active.
   - These record only the harness's own takes, not the game AI's or a take made before the
     harness started.
   - `cost.command_power`, when the item costs command power.
3. When every clause holds:
   - the cost the game charges: `add_political_power = -X`, `add_command_power = -X`; a cost the
     item's own effect takes (`Cost.paid_by_effect`) is not charged again;
   - the item's `action`;
   - the own-take records;
   - `log = "LLMB|v5|act|tag=T|item=I|ok=1"`;
   - the click marker the plan's done-flag uses.

A list-row button (`row`) walks the row's array: `for_each_scope_loop` when the list changes
scope (the clauses with scope `row` and the action run in the row's country), else
`for_each_loop` with the list's own `value`/`index` names set. A missing row logs `fail=row`.

### Other fidelity verdicts

- **AI-steered kinds** (`continuous_focus`, `scripted_diplo`; no effect selects or sends them):
  the press sets the item's variable in the AI-steering patch (`steer_patch.py`, 2a). A
  continuous focus gets step `only`; a diplomatic action gets `much_more`. The press logs
  `ok=1|via=ai_steer|note=steered: the game's AI ...`. Without the patch the press is refused
  and says so.
- **Fidelity `no`**: refused with the catalog's reason.

## Live layout

| Piece | What |
|---|---|
| op `surface_ops.surface` | a0 = item row, a1 = target (`tags` table, carried), a2 = times, a3 = row. Nothing is branched on in the country's op file: its one leaf is `set_variable = { llmb_mb_ok = 0 } llmb_sf_press_<TAG> = yes`, so the 12 MB op-file budget is untouched. |
| `common/scripted_effects/llmb_surface_<TAG>.txt` | `llmb_sf_press_<TAG>`: a tree over a0. A targeted decision with listed targets branches on a1 with the target written in. One with any target calls `llmb_sf_target_<TAG>` (a tree over a1 that sets `llmb_sf_target`) and uses `var:llmb_sf_target` / `var:<TAG>.llmb_sf_target`. The tree sets ok=2 when the row matches and ok=1 on a press. |
| `llmb_surface_<TAG>.json` | The rows (1-based), stamped with the catalog's playset hash. |
| `llmb_mb_tables_<TAG>.json` | `extra["surface.items"]` and the op's `item` argument table, so an order's item id encodes to its row. |

`surface_ops.install(mod_dir, index, tags)` writes all three. It must run after
`mb_ops.install_live`, which writes the number tables it patches.

Measured on 1.20 (vanilla): GER 1.65 MB in about 15 s, SOV and ROM 0.95 MB each.

Rows that are not live are listed as comments at the top of the file:
- AI-steered items while the steering patch is absent;
- targeted decisions whose listed targets are states, which the `tags` table cannot carry.

## Open: a live game

The install is wired (above). To be shown in a running game:
- a press of a vanilla decision and of a ROM GUI list-row button logs its `act` line with ok=1;
- the cost is charged exactly once: `activate_decision` does not charge it again (unverified,
  as in `execute.py`);
- `activate_targeted_decision` takes `target = var:<TAG>.llmb_sf_target`;
- temp variables keep their value inside `for_each_scope_loop`.
