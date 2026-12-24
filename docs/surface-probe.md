# Surface probe and `you/surfaces.md` (wave 3c)

The surface catalog (`docs/surface-catalog.md`) lists what a country could have on its screens.
The probe asks the game what is on them now, and the page shows it to the model the way a person
looking at the screens would see it.

## Files written per country (at plan install, `hooks.mod_files`, and at the live install)

| File | What it is |
|---|---|
| `common/scripted_effects/llmb_<TAG>_surface_probe.txt` | The probe: one scripted effect, generated from the catalog. |
| `common/on_actions/llmb_<TAG>_surface_on_actions.txt` | `on_weekly_<TAG>` (change-only run), `on_monthly_<TAG>` (full run), `on_daily_<TAG>` (a full run when the `surface_probe` live op set its flag). |
| `llmb_<TAG>_surface_layout.txt` | The layout as JSON (which bit is which item), at the mod root where the game reads nothing. The harness also rebuilds it from the playset index. |

The live install (`baked.install_live_for`, run by every LLM country's responder) writes the same
three files, and `baked.write_live_files` puts them back after a plan install that removed them, so
the probe does not depend on the plan's compile having had the playset index.

After a save reload (`SurfaceState.rewound`: a `surfbegin` dated before the last run), the
responder posts the `surface_probe` op once per reload (`Responder.probe_after_reload`, through the
live queue as a probe; `SurfaceState.rewinds` counts reloads, so a second reload before the full run,
which loses the flag the first post set, posts again); the next day logs a full run, which clears
the flag.

## Log lines

| Line | Fields |
|---|---|
| `LLMB\|v5\|surfbegin` | `tag`, `h` (playset hash), `date`, `full` |
| `LLMB\|v5\|surf` | `c` (chunk), `g` (group drawn), `vis`, `av`, `co`, `na`: bitmasks, bit *i* is the chunk's *i*-th item; at most 20 bits (fixed-point variables top out at 2147483.647) |
| `LLMB\|v5\|surfw` | `w` (window number index), `v` (the value as the game expands it; always last, may contain `\|`) |
| `LLMB\|v5\|surfb` | `bar`, `v` (`power_balance_value`), `wk` (`power_balance_weekly`); one bar only |
| `LLMB\|v5\|surfend` | end of a run |

A weekly run logs a chunk only when one of its numbers changed, and a plain window variable only
when it changed; getters and scoped variables log on each run while their window is drawn.

## Cost

`surface_probe.probe_cost` bounds one full run with everything drawn. Vanilla 1.20 (measured
2026-12-24): SOV 15.3k trigger blocks, 113 lines, 422 KB of script; GER 15.3k, 100, 465 KB; JAP,
USA, ROM about 14.5k blocks. Most of the bound is the 64 `any_country` loops (a target-checked
item uses one or two, each over every country); a real run evaluates only items whose category or window is drawn.

## What a live test must prove

1. The generated files load without errors in `error.log` (an undocumented token would show).
2. After one week, `game.log` holds `surfbegin`, one `surf` line per chunk (the first run is
   full), and `surfend`; the next week only changed chunks log.
3. The decoded page matches the screens: a decision shown greyed out is `blocked` with the
   tooltip's clause, a taken one is `running`, a hidden one is absent; SOV's paranoia meter and
   USA's congress numbers match their windows (`[?var]` expands in a log line; the getters are
   unverified).
4. A mask up to 1048575 prints in full in a log line (`[?llmb_sv]`), not abbreviated; if the
   game shortens large numbers, lower `BITS`.
5. After loading an earlier save, the harness posts `surface_probe` (the page notes the reload
   until a full run arrives).
6. `power_balance_value` / `power_balance_weekly` expand as country-scope dynamic variables.
7. The `surface_probe` op makes the next day log a full run.

## What the page never names

Hidden items, items in an undrawn window or category, buttons whose visibility depends on a list
row (ROM's diplomacy list), targeted decisions whose targets the game computes when the target
decides whether they are drawn, and anything whose visibility reads FROM or an unscoped PREV.
They are counted at the end of the page.
