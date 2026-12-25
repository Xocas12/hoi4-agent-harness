# Measuring the memory leak, and the automatic restart (#157)

> **Since #568 nothing here can act on a real game.** An agent does not click
> ([no-input.md](no-input.md)): the code that sent keys and clicks was deleted, and the hotkey
> and click adapters this page describes run against the fake game and in a dry run only. What
> follows is kept as the record of how they worked and of what was measured live before.

HOI4 1.20 grew by about 30 GB an hour in the 2026-11-22 campaigns (results/overnight-2026-11-22.md).
Two tools, both off unless you ask for them.

## Finding the cause: `hoi4-harness memory-probe`

```
hoi4-harness memory-probe --save GER_1940_11_01.hoi4 --minutes 30 --variant nomod
hoi4-harness memory-probe --save X --variant nomod --steps-only     # just print the setup
hoi4-harness memory-probe --compare memory-probe-results            # every run, side by side
```

It reads hoi4.exe's private bytes every minute (`--interval` seconds), writes
`memory-probe-results/probe-<variant>[-<label>]-<time>.csv` (elapsed, time, bytes, GB, in-game date from
game.log when `--log` / `HOI4_LOG_PATH` is set) and a `.summary.json` with the growth in GB per
hour, a least-squares slope over all samples, and its R squared. It never launches, focuses or
clicks in the game, and no harness may run beside it.

`--variant` says what you set up before starting; each variant prints its exact steps:

| variant | setup |
|---|---|
| `mod` | llm_bridge enabled (`python scripts/live_setup.py prepare --apply`), `-debug_mode` |
| `nomod` | `python scripts/live_setup.py prepare --no-mod --apply` (llm_bridge left out of dlc_load.json), `-debug_mode` |
| `debug` / `nodebug` | the mod's setup, launched with / without `-debug_mode` (Steam launch options, or `hoi4.exe -gdpr-compliant [-debug_mode]`) |
| `log-daily` / `log-weekly` | console `effect <TAG> llm_bridge_mark_harness`, then `effect <TAG> llm_bridge_telemetry_every_24h` / `..._168h` |

`live_setup.py restore --apply` puts the mod list back afterwards. Only the mod and no-mod switch is
automated; launch flags and console lines are not, because the game must be started by a person.

### The four comparisons (the issue's acceptance)

Use ONE save for all of them, load it by the menu (Single Player > Load > Load > START), set the
speed to 5, unpause, touch nothing, and start the probe at once: 30 minutes each. A 30 GB/hour leak
is 15 GB in that time, far above the noise. Close the game between runs.

1. **Mod or game:** `nomod` against `mod`.
2. **`-debug_mode`:** `debug` against `nodebug`.
3. **Logging cadence:** `log-daily` against `log-weekly`.
4. **The game alone:** `nomod` launched without `-debug_mode`: run `nomod` setup with the plain
   launch and `--label nomod-nodebug`. If this still leaks, it is the game; the harness restarts it
   (below). If it is flat, add the mod, then `-debug_mode`, back one at a time.

Read the table from `--compare`. A variant that cuts the slope by more than half against its pair is
the cause (or most of it). The console path (a `run` file per wake) and text saves are not variants:
they only exist in a campaign, so if 1-4 find nothing, run a campaign segment with
`campaign_save_months = 0` and compare.

## Letting the harness restart the game: `campaign_on_memory = "restart"`

**Removed in #568, deleted in #586.** The restart relaunched the game and clicked through the
menus (Single Player, Load, the newest save, Load, START) after pulling the window to the front,
and the harness sends no input any more ([no-input.md](no-input.md)). `campaign_on_memory =
"restart"` fails `campaign-check`, and a run that has it stops as `stop` does. `GameRestarter`
and its settings (`campaign_restart_max`, `campaign_restart_*_seconds`) are gone; a profile that
names one is refused with a sentence pointing to [no-input.md](no-input.md). Bring the game back
on the recovery save yourself (or start it with `-continuelastsave`, as `play-ai --continue-save`
does), then run the same command with `--resume`. The WMI launch and the one-pid kill it used are in
`campaign/launch.py`.

