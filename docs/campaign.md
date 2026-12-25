# Campaign mode: an unattended run, the game's AI executes, the model steers

> **Since #568 nothing here can act on a real game.** An agent does not click
> ([no-input.md](no-input.md)): the code that sent keys and clicks was deleted, and the hotkey
> and click adapters this page describes run against the fake game and in a dry run only. What
> follows is kept as the record of how they worked and of what was measured live before.

A fresh 1936 game, one country (Germany), 1936-01-01 to 1948-12-31, objective
"conquer the world", a real model under a hard dollar cap, and a report at the end.

## The division of labour, and why

Research and army delegation have no faithful headless path, and unit orders need a
camera that is not validated. The console has `human_ai` ("Toggles AI for Human
countries", console_commands_documentation.md:1048): the game's own AI then runs the
player's country, fronts, battle plans, research, production, focuses and diplomacy
included. Campaign mode (`play --campaign`, `operational_control = "game_ai"`) uses that.
**The game AI executes; the model is the grand strategist.**

What the model is offered (`agent/hybrid.py`, `GAME_AI_OWNED`):

| Offered | Why |
|---|---|
| `set_ai_directive`, `clear_ai_directives` | Who the AI should invade, protect, contain. The mod turns it into `ai_strategy` blocks, one per (directive, target), for every country that owns a state in 1936 (92 tags). |
| `set_ai_posture` (global or per theater) | How hard it presses, by front. |
| `take_decision`, `hire_advisor` | The AI takes few decisions and may leave advisor slots empty. Both are cheap (no save). |
| `advance_time days` | In a campaign this is the model's own next review, 7-90 days. |
| `note` | Plans across wakes. |

Not offered: `set_national_focus`, `start_research`, `queue_construction`,
`set_production`, `design_division_template`, `deploy_divisions`, `delegate_army_to_ai`,
`set_trade`, `set_game_speed`, `diplomacy`, unit orders. The AI picks focus and research
itself and would undo or double the rest (`set_production` opens a second line beside the
one the AI keeps), a construction or production order costs two 66 MB saves to verify, and
the clock is the harness's. `--actions` / `--without` still narrow the list.

## Independent mode: the model plays the country (`--control llm`)

**Not yet verified against the live game, except research through the mouse** (below). Everything
else here is built and tested on the fake game only (`tests/test_106_independent_campaign.py`,
`tests/test_independent_hands.py`).

```bash
hoi4-harness play --campaign --control llm --live --profile profiles/campaign-ger-world.json \
    --max-usd 40 --run-dir runs/campaign-ger-llm      # or "campaign_control": "llm" in the profile
hoi4-harness play --campaign --control llm --campaign-input none ...   # keyboard and console only
```

`campaign_control` is `"game_ai"` (default, everything above) or `"llm"`. In `llm` mode:

- `human_ai` is **not** sent (`campaign_human_ai` is off) and the log is read as for any
  human country. If the state line already reads `ai=1` (an earlier game_ai run, or a save
  taken under `human_ai`) the run refuses to start: `human_ai` is a toggle and the harness will
  not guess which way it would flip. Turn it off in the console yourself, then run again.
- `operational_control` is `llm`, so the directive vocabulary (`set_ai_directive`,
  `set_ai_posture`, `clear_ai_directives`) is not offered and the hands-on actions are. Which of
  those exist is the headless adapter's decision, not this mode's: with the campaign profile's
  `logtail` reader the keyboard-and-console set is `set_national_focus`, `queue_construction`,
  `take_decision`, `hire_advisor` and `note` / `advance_time`. `set_production` needs a reader that
  sees production (`headless_reader` `log+save`, at the price of the verification saves) and
  stays out of this mode's mouse work (below); `set_game_speed` is removed because the clock is
  the harness's.
- What campaign mode turned off for the game's AI comes back: the **reflex layer** (an empty
  construction queue, idle military factories) is on, and the wake rules for a focus that ended
  (`no national focus is running`), an idle research slot and an empty production line are on.
  A wake is only issued when the model has the action that fills the slot, and at most once per
  `campaign_wake_gap_days`. The two wartime rules (a front turning against you, a front going
  quiet) are on only when an army tool is offered (below).
- The system prompt (`hybrid.describe`, `prompts.campaign_llm`) and the guidance pack are chosen
  from what is actually offered: with no mouse tool live they are exactly the keyboard-only text
  (`CAMPAIGN_LLM`, `world-conquest-llm`), otherwise the mouse text and `world-conquest-llm-hands`.

### The mouse (`campaign_input = "mouse"`, the default in `llm` mode)

Independent campaigns are meant to run unattended, so the **harness owns the PC**: with
`campaign_input = "mouse"` the headless adapter gets the input driver's mouse (reusing
`InputDriverAdapter`, the ui scripts, the unit-order executor and the console channel; no new
click layer), alongside the log reader and the console writes. `campaign_input = "none"` is
today's keyboard-and-console run. `game_ai` mode never has the mouse. Every click and key stays
behind the guards the keys always had: the game window must be in front (the harness waits,
retrying every minute up to `campaign_focus_wait_minutes`, and types and clicks nowhere else; the
window is pulled forward only with `campaign_take_focus`, default false), a point off the
calibrated screen is refused, a dry run only logs (and a campaign refuses to run dry). Do not
touch the mouse or keyboard while it runs, and do not zoom or scroll the map.

At the start the adapter checks the prerequisites of each mouse tool and **offers only the ones
that hold**; `campaign.log` says which are live and which were refused, and why:

```
mouse tools live: attack_province, delegate_army_to_ai, move_division, start_research
mouse tool refused: move_division: no camera fit at runs/camera.json: unit orders need one recorded ...
```

`hoi4-harness campaign-check` prints the same prerequisites beforehand (WARN lines).

| Tool | Needs | Verified how | Status |
|---|---|---|---|
| `start_research` | `game_dir` (technologies, `interface/countrytechtreeview.gui`, `countrytechnologyview.gui`), a readable display | After the click path, the harness asks the mod for fresh telemetry and the technology must appear in a research slot (the probe lines; the `techs` counter reports completion). A refusal (`nothing was sent`), an unseen change (`rejected`) or an unreadable one (`unverified`) is reported as such, never as success | **Research through the input driver was verified live on 2026-11-19** (`y` then `w` because the hotkeys toggle, a second Return for the military-industrial-organisation chooser, rotated tabs need +40 GUI y). The idle-slot count (`rslots`, below) and the post-click refresh were not run live |
| `move_division`, `attack_province` | `game_dir` (the map), a camera record (below), `unit_orders` not false | Always `unverified` when given; the brief's `Order:` lines follow the front picture | Fake game only |
| `delegate_army_to_ai` | recorded points in `calibration.json`: `army.ai_control_toggle`, and `army.<name>` for each army (`army.all` for all) | Never: the mod cannot see the toggle, so the result is `unverified` | **A draft click path, fake game only** (below) |

**Research and the idle-slot wake.** The log's probe lines name only the *busy* research slots, so
an idle slot could not be seen and the wake could never fire. The mod's state line now carries
`rslots=<amount_research_slots>` (additive, schema stays 5; `amount_research_slots` is a documented
dynamic variable, its use here is **not verified live**) and the reader pads the slot list with
empty slots up to it. An older mod without `rslots` behaves as before (no idle slot is ever seen),
and the installed mod must match `mod/llm_bridge` byte for byte (`campaign-check`), so **copy the
mod again** after pulling this change.

**Armies, two tools.**

- *By order* (`move_division` / `attack_province`, [unit-orders.md](unit-orders.md)): hands-on,
  one state to another, with `plan_order`'s refusals and the `OrderLedger` lines in the next brief.
  It aims with a **camera record** (`camera.json`, `scripts/record_camera.py`). The record used to
  be refused when older than 24 h, which an overnight campaign outlives. What the harness can
  check itself replaces the age limit: the record now carries a **display fingerprint** (UI scale,
  window mode, resolution, from `settings.txt` and the live window), and an unattended run accepts
  a fingerprinted record at any age while the fingerprint still matches, and refuses it at once
  when the display changed. What it cannot see is the map's **zoom** (nothing reads it), so that is
  assumed unchanged: the harness never scrolls or zooms the map, and a person who does breaks the
  aim; the ledger's `no change after 4 days` line is the symptom. **Recording is not
  automatable**: it needs the on-screen position of victory-point markers, which only a person
  (or a vision model the harness does not have) can read. So a person must record it once, in the
  live game, with the current `record_camera.py`; **the campaign checks for it at the start**
  (`campaign-check` WARN, then the start log) and, if it is missing, stale without a fingerprint,
  from another display or not for this map, does not offer the order tools and says why. A record
  written by an older script has no fingerprint and keeps the 24 h limit. Attended use
  (outside a campaign) keeps the 24 h limit unchanged.
- *By delegation* (`delegate_army_to_ai`, issue #8): hand a whole army to the game's own AI on
  its front, or take it back, while the model plays the rest itself. The game's interface files do
  not say where the army list or the AI toggle is, so its click points are **recorded, not
  computed**: `hoi4-harness calibrate army.ai_control_toggle army.all "army.1st Army"`, one point
  per army the model may name. The path is: click `army.<name>`, then `army.ai_control_toggle`
  (`adapters/hands.py`, `DELEGATE_SCRIPT`; a `ui_scripts.json` entry overrides it). Nothing reads
  the toggle back, so every result is `unverified` and the prompt tells the model to keep a record
  of what it handed over. Without the recorded points the tool is not offered. It is the only
  standing-order verb this mode keeps: the directives and the posture stay out.

**Wartime wake rules.** `wake_on_losing_ground` and `wake_on_front_quiet` come back in this mode
only when at least one army tool is offered (the policy switches them off again otherwise). They
fire on onset, past the wake gap: a front that turned to losing ground or went quiet (readers that
report `fronts`), and, from the log reader's front picture, a state you held that the enemy now
controls, or a contact that ended while the war goes on. The fake game proves the rules on those
inputs; how often they fire in a real 1941 is unmeasured.

**Production by click (#112).** `set_production` edits the line that exists instead of opening a
second beside it, and `change_production_equipment` switches an existing line's equipment, by clicks
on the production screen at points a person records (`production.line.N`,
`production.factories.plus` / `.minus`, `production.line.remove`, `production.equipment.change`,
`production.equipment.<id>`; `docs/live-session.md` section 14b). The rows are read from the text
save, so it needs `headless_reader = log+save`; the result is checked against a fresh save. A new
line is still opened by the console effect, and only when none exists for that equipment. Without
the points `set_production` keeps its old behaviour (it opens a new line, and refuses an existing
one naming the points to record) and `change_production_equipment` is not offered; the start log
and `campaign-check` say which. Under `human_ai` (the game-AI campaign) none of this applies.

**Not live-verified, in one list:** production by click (all of it); the `rslots` telemetry and so the idle-slot wake; the
post-click telemetry refresh while paused; research through the *campaign's* wiring (the click
path itself was run live 2026-11-19); division orders; the camera fingerprint and its unattended
age rule; delegation (the whole click path); the wartime wake rules; the guidance and prompt
text; the mod-side `rslots`; any of it over a full overnight run.

## Any control map (`control`)

`campaign_control` is one of the presets of a per-domain control map
([modular-control.md](modular-control.md)): `game_ai` is every domain on the game's AI with the model
taking politics and steering, `llm` is every domain on the model. A campaign accepts any map
(`"control": {...}` in the profile, or `--control focus=llm,research=script,...`):

- `human_ai` is sent **iff** some domain other than `army` is `game`; the map decides
  `campaign_human_ai` and `campaign_control` follows (`game_ai` with `human_ai`, the independent
  kind without). `army: game` alone is per-army delegation and never sends it.
- A map that gives the model or a script a domain the AI overwrites under `human_ai` (the focus,
  research, construction, production, diplomacy, the army) is refused before anything starts; see
  the contested rule there.
- The safety check of the independent kind stays: a state line that already reads `ai=1` refuses
  the start, naming the domains the map gives to the model or a script.
- Domains set to `script` run every turn from `auto/` and the model is not woken for them; with no
  `llm` domain and no steering the campaign runs with **no model and no budget**
  (`hoi4-harness play --campaign --profile profiles/campaign-fake.json
  --control default=script,diplomacy=off,navy=off,air=off,army=off`).
- With a map, the system prompt paragraph is generated from it and the guidance pack is left as the
  operator set it (`doctrine` is not swapped for a world-conquest one).

Tested on the fake game only, like the independent mode.

## Telemetry under `human_ai`

The mod used to emit only for `is_ai = no`, so `human_ai` would have silenced the log.
Schema v5 (both sides): every on_action limits on the scripted trigger
`llm_bridge_is_harness` = `is_ai = no OR has_country_flag = llmb_harness`
(`common/scripted_triggers/llm_bridge_triggers.txt`). The flag marks **any number of
countries**; each line carries its own tag, so a log can hold several countries and the
reader keeps the one it is given (`--country`). `effect TAG llm_bridge_mark_harness` /
`llm_bridge_unmark_harness` set and clear it. The campaign marks the player before it
toggles `human_ai`. Also new in v5: `ai=` on the state line (`is_ai`, the read-back that
proves `human_ai` took) and a weekly `camp` line (`on_weekly`): states owned/controlled,
divisions, enemies and capitulated enemies, faction membership, countries existing /
independent, states in the world. Tokens are cited in
`scripted_effects/llm_bridge_telemetry.txt`:

| Token | documentation/ |
|---|---|
| `human_ai` | console_commands_documentation.md:1048 |
| `is_ai` | triggers_documentation.md:5293 |
| `has_country_flag` | triggers_documentation.md:3660 |
| `num_owned_states` / `num_controlled_states` / `num_divisions` / `num_faction_members` | dynamic_variables_documentation.md:677 / 548 / 560 / 573 |
| `is_in_faction` / `is_faction_leader` | triggers_documentation.md:5764 / 5589 |
| `every_enemy_country` / `every_country` / `every_state` | effects_documentation.md:3898 / 3841 / 4156 |
| `has_capitulated` / `exists` / `is_subject` | triggers_documentation.md:3388 / 2743 / 6354 |
| `on_weekly` | common/on_actions/05_lar_on_actions.txt:1445, _documentation.md:11 |

Factories and manpower are already on the state line; wars are the daily `war` lines.
The harness keeps them in `GameState` (`ai_controlled`, `campaign`), in the brief (a
`CAMPAIGN:` block: states held, share, change since the start and since the last review,
independent countries left, wars since the last review, spend) and in
`campaign_progress.jsonl` (one row a turn).

## Guiding a run (`hoi4-harness guide`)

A person can leave a running campaign guidance without stopping it, in either control mode:

```bash
hoi4-harness guide --run-dir runs/campaign-ger-1936 "Take Poland before France; do not attack the USSR"
hoi4-harness guide --run-dir runs/campaign-ger-1936 --list
hoi4-harness guide --run-dir runs/campaign-ger-1936 --remove 2        # one item
hoi4-harness guide --run-dir runs/campaign-ger-1936 --expire 7        # items older than 7 days
hoi4-harness guide --run-dir runs/campaign-ger-1936 --clear           # all of it
```

It appends a JSON line to `<run-dir>/guidance_inbox.jsonl` (`{id, ts, text}`; a removal is a
`{"clear": [ids]}` line, so a writer in another process never races the reader). The campaign
reads the file at the top of every turn, and while the clock is running it checks on every poll,
so guidance is heard within seconds of real time rather than at the next scheduled review.

- **A wake reason.** New guidance wakes the model (`wake: guidance from the player`), past the
  wake gap, once per item.
- **A standing block in every brief** under `PLAYER GUIDANCE`, until cleared, with items the model
  has not yet been shown marked `NEW`. It tells the model it is advice to weigh, not an order, and
  to say in its note when it declines part of it. The mailbox player reads the same brief text.
- **Advice, not an instruction.** The harness never executes it; the model's actions are
  whatever the model chose.
- **Logged**: each item is a `guidance #N from the player: ...` line in `campaign.log` and a
  `guidance` record in `transcript.jsonl`; what the model has been shown is kept in
  `campaign_state.json` (`guidance_seen`) so a resume does not wake it again for old items.
- An item is cut to 1200 characters. If the budget is spent and the wake is refused, the item stays
  NEW and is shown on the next wake.

## Wake rules

(Game-AI campaign; independent mode's are in its section above.) No reflexes (the AI does that), no wakes for focus, research or quiet fronts. The model
wakes on a scheduled review (`campaign_review_peace_days` 30, `campaign_review_war_days`
14, or its own `advance_time`), and on a critical event (a war, a capitulation) at most
once per `campaign_wake_gap_days` (7); the player's own capitulation is the exception and
wakes it at once. Between wakes the harness runs the clock for the
days left to the next review; an event cuts the wait short.

## Commands

```bash
export HOI4_GAME_DIR="C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV"
export HOI4_LOG_PATH="$HOME/OneDrive/Documents/Paradox Interactive/Hearts of Iron IV/logs/game.log"
export HOI4_SAVE_DIR="$HOME/OneDrive/Documents/Paradox Interactive/Hearts of Iron IV/save games"
export ANTHROPIC_API_KEY=...

# offline, any time: the whole stack on the fake game, then its report
hoi4-harness play --campaign --profile profiles/campaign-fake.json --run-dir runs/campaign-fake
hoi4-harness campaign-report --run-dir runs/campaign-fake --print
hoi4-harness prompt --profile profiles/campaign-ger-world.json | head -60

# pre-flight (see the checklist): a short real run, ~3 dollars, then keep going from it
hoi4-harness play --campaign --live --profile profiles/campaign-ger-world.json \
    --max-usd 3 --until 1936-02-15 --run-dir runs/campaign-ger-1936

# the run (continues the pre-flight run: spend and memory carry over)
hoi4-harness play --campaign --live --resume --profile profiles/campaign-ger-world.json \
    --max-usd 40 --until 1948-12-31 --run-dir runs/campaign-ger-1936 \
    2> runs/campaign-ger-1936.stderr

# after any stop (crash, reboot, budget, a window that never came back): the same line again
# (--resume reads the transcript; add --max-usd N more if the budget was the reason)

hoi4-harness campaign-report --run-dir runs/campaign-ger-1936
tail -f runs/campaign-ger-1936/campaign.log
```

`--max-usd` is mandatory for a priced model (the run refuses without it); the profile
prices claude-opus-5-5 at $4 / $20 / $0.20 / $5 per MTok and keeps a $0.75 reserve so the
last call cannot overshoot the cap. Exit codes: 0 the end date was reached, 1 stopped with
a reason, 2 could not start, 3 crashed.

## Choosing the country's path (#160)

`hoi4-harness paths --country GER [--game-dir PATH] [--json]` prints what the playset offers: the
country's AI behaviour game rule (`common/game_rules/*.txt`, e.g. `GER_ai_behavior` with its
options and their localised names and descriptions) and a summary of its focus tree: the
branches (everything reached from one root focus), what each gets, and the focuses that commit
the country (ideology change, war goal, puppet, faction) with what they exclude.

With `campaign_choose_path = true` (`play --campaign --choose-path`) the model reads that menu
once before the start and answers `{"choice": "<option>", "reason": "..."}`. The choice and
reason go into `campaign_state.json` (`path_choice`), into `campaign.log`, and into the
objective, so the guidance for the rest of the run is built around it. A resumed run keeps the
recorded choice and does not ask again. An unreadable reply falls back to the rule's default
option and says so. Where the playset has no rule for the country, the log says so and the
choice steers the guidance only.

**Since #568 the lobby is yours.** `--lobby-rule`, `--lobby-scan` and `--new-game` stop with "the
lobby is not clicked for you any more": set the rule and Historical AI Focuses yourself and press
START, then start the campaign without those flags. The rest of this section is the record of the
click paths, which now run against test doubles only.

With `campaign_lobby_rule = true` (`--lobby-rule`) the harness also clicked the rule into the
new-game lobby (Custom Game Rules, the option, Historical AI Focuses off, START), with a
check that the game window is in front before every click; if it is not, the path stops there.
**This needs live calibration:** only the Custom Game Rules button (1640, 764), the Historical
AI Focuses box (1862, 929) and START (1742, 1028) at 1920x1080 are recorded. Give the rest in
`campaign_lobby_points`, e.g. `{"rule_row": [x, y], "option:FASCIST": [x, y], "rules_close":
[x, y]}`; a path with a missing point is refused before the first click. The Historical box is
a toggle the harness cannot read: the path assumes the lobby opened with it on.

### From the main menu to the lobby: `--new-game`

The lobby step starts at the lobby: the screen with Custom Game Rules, Historical AI Focuses and
START, with the country chosen. `campaign_new_game = true` (`--new-game`) walks there first
(`campaign/new_game.py`): it reads the window with OCR and clicks Single Player, New Game, Select
Scenario (1936 is preselected), the country's name under its portrait, and Select Country. It
clicks by text rather than by points, because the menu rows move (a Continue row appears once
there are saves). It waits for screens that are still drawing. A click that changes nothing, or
a screen it doesn't know, stops it with what it read. Already at the lobby, it clicks nothing.
At the lobby it checks that the country's name is shown.

Only the majors are named on the Select Country screen (France, United States, United Kingdom,
Italy, Japanese Empire, German Reich, Soviet Union); for another country it stops there and says
to pick it by hand, or `campaign_new_game_label` gives the name to look for. Built from the
screens seen live on 2026-11-29 (1920x1080, 1.20). The walk itself has not run live yet.

### Reading the window instead of points: `--lobby-scan`

The Custom Game Rules window is a long list of collapsible sections; the country's AI behaviour
row is far down it and no fixed point reaches it. `campaign_lobby_scan = true` (`--lobby-scan`,
implies `--lobby-rule`) does it by reading the window (`campaign/lobby_scan.py`, Windows OCR of
the game window's rectangle only): collapse every section by clicking the arrow at the right end
of each header, expand only the AI behaviour one, scroll (the wheel, else dragging the
scrollbar) until the country's row shows, open its dropdown, click the option in the list that
opens, check the row now shows it, press Apply. Every click is behind the window-in-front check.
A click that changes nothing on screen stops the scan (a collapse arrow is a toggle, so it is
never clicked twice blind). Only Custom Game Rules, the Historical box and START still use points.

Live check (needs the game open at the lobby, Windows OCR installed):

1. Open Custom Game Rules by hand, then run `hoi4 play ... --campaign --choose-path
   --lobby-calibrate` (optionally `campaign_lobby_dump` = a JSON path). It reads once, logs every
   line with its box, the footer-derived panel edge, the arrow and dropdown x it would click and
   the headers it recognised, clicks nothing, and ends the start. Check the section names the
   window really shows are all in the "recognised" line; if one is missing add it to
   `campaign_lobby_points` as `scan_section_names` (a list), and likewise `scan_arrow_dx`,
   `scan_dropdown_dx`, `scan_panel_pad`, `scan_scrollbar_dx`, `scan_wheel_clicks`.
2. Close the window and run with `--lobby-scan`. The log has one line per click ("lobby scan:
   click collapse 'Foreign Policy' ...") and whether the wheel scrolled or the scrollbar was
   dragged. The end of it says `<row> now shows '<option>'`, then the first save is read back as
   above.
3. Still unmeasured: where the arrow and the dropdown sit, whether the wheel scrolls this list,
   whether section headers read as plain text, the row label the game shows for the country.

The first recovery save is then read back: `path rule GER_ai_behavior = FASCIST in the first
save: matches the choice`, or a `WARNING` when it differs, or a note that the save does not
record it. Where a real save writes its rules has not been seen yet; the reader looks for
`<token> = "<OPTION>"` in the header and the live check confirms it.

## A briefing before the start (#165)

`campaign_briefing` (`--briefing`) has a scout model write an orientation (the situation and the
open paths, no plan) that the player reads under its own objective; `--rebrief` repeats it. See
[briefing.md](briefing.md).

## Stops and what the run keeps

| Situation | What happens |
|---|---|
| End date (`--until`, default 1948-12-31) | the last turn is cut to the days left; the pause lands at most a day late |
| Memory | past `campaign_memory_limit_gb` a recovery save and a resumable stop (`campaign_on_memory = "stop"`), a log line (`warn`), or the harness restarts the game and carries on (`restart`, docs/memory-probe.md) |
| Budget | stops with the game paused and `budget: ...` as the reason; `campaign_on_budget = "coast"` lets the AI play on with no calls |
| Game process gone (`tasklist`, `campaign_game_process`) or `game.log` silent for `campaign_silence_minutes` (20) while the clock runs | `GameLost`: a clean stop with the reason; also the case of the mod not reporting for the player |
| Historical AI Focuses off (`historical=0` in the first recovery save's header) | logged as `historical AI focuses: off`, kept in `campaign_state.json` and shown in the report summary; with `campaign_historical_ai = "on"` (`on`, `off` or `any`, default `any`) it is also a `WARNING` line. The run is never stopped for it: the AI picks the focuses, so on and off runs are not comparable |
| Expert AI is the base AI (`base_ai`: `auto` reads `dlc_load.json`, or `vanilla` / `expert_ai`) | logged as `base AI: expert_ai (...)` and kept in `campaign_state.json`; in the game-AI campaign the start sends `effect <TAG> llm_bridge_strong_directives` so the directives outweigh Expert AI's own plans. Never stops the run. See [expert-ai.md](expert-ai.md) |
| The player's own country capitulates | the run **goes on** (HOI4 keeps a capitulated country alive: government in exile, whatever states it still holds). The model is woken the turn it is seen, bypassing the wake gap (`wake: your own country capitulated on <date> to <tag>`); every brief after that opens its CAMPAIGN block with `GER CAPITULATED on <date> to <tag>; you are a government in exile holding N states`; `campaign_state.json` keeps `player_capitulation` and the report summary has an "Own capitulation" row. `campaign_stop_on_capitulation = true` restores the old stop (`GER capitulated (<date>)`) |
| The player's country holds no states | stops: `GER holds no states (0 on the weekly reports of <d1> and <d2>): it no longer exists, nothing is left to play`. The game logs no "country gone" line, so the signal is the weekly `camp` line's `ostates` at 0 on two different weekly lines (one 0 is not enough, and the same line read on two turns counts once). A country that stops reporting at all is the watchdog's `GameLost` instead |
| `ai=0` after the run started | stops: `human_ai` was toggled off or the game restarted; resume sets it up again |
| Game window not in front | every key is gated on it; the harness waits, retrying every minute (logged), up to `campaign_focus_wait_minutes` (360) in all, then stops. The game keeps running meanwhile. Nothing is typed elsewhere, and the window is not pulled forward unless `campaign_take_focus` is true (default false: it would steal the keyboard from whatever you are doing) |
| Harness crash | traceback summary in `campaign.log` and a `crash` record; resume with `--resume` |

A recovery `savegame` goes out every `campaign_save_months` (6) in-game months, about 66 MB
each (more late). The save folder is OneDrive-synced, so they are pruned: the harness keeps the
first save of the run and the newest `campaign_keep_saves` (6) and deletes the older ones. It
only ever deletes a file that appeared in the folder after it asked for a save (the names it
saw are in `harness_saves.json` in the run directory, with each file's size and modification
time), and only while the file is unchanged; your own saves, including ones named like the
game's (`GER_1938_...`), are never touched. It never presses Escape (a test checks
the key log). `human_ai` is a toggle: it is sent only when the log says `ai=0`, once, and
never on a resumed run that finds `ai=1`.

Files in the run directory: `transcript.jsonl` (everything), `campaign.log` (a line a turn),
`campaign_progress.jsonl`, `campaign_events.jsonl`, `campaign_state.json`, `memory.json`,
`campaign-report.md`, and `guidance_inbox.jsonl` once someone has used `guide`.

## Before you leave it overnight

1. `hoi4-harness campaign-check --profile profiles/campaign-ger-world.json --max-usd 40`
   (reads files and `powercfg` only; touches nothing, prints no key). It checks that the
   installed mod (`<Documents>/Paradox Interactive/Hearts of Iron IV/mod/llm_bridge` and
   `llm_bridge.mod`, Documents possibly under OneDrive) matches `mod/llm_bridge` byte for byte
   and is schema v5, that `dlc_load.json` enables it, `save_as_binary=no`, that
   `HOI4_LOG_PATH`, `HOI4_SAVE_DIR` and `HOI4_GAME_DIR` exist, free disk for the saves (after
   pruning), that the provider's API key variable is present, that `--max-usd` clears the
   reserve and the profile's prices, and the power plan's sleep / display / lock timeouts on
   AC. One PASS / WARN / FAIL line each; exit 1 on any FAIL. Fix every FAIL; read every WARN.
2. The PC is kept awake for you: a live run holds `SetThreadExecutionState` (system and display
   required) and logs `keep-awake: held` at the start and `released` at the end, on any exit.
   A locked or sleeping screen would swallow every key, so do not lock it (Win+L) or sign out,
   and do not close the laptop lid unless the power plan ignores it. The hold is a no-op off
   Windows and on the fake game; plan timeouts the check lists as covered rely on it.
3. Game loaded on the new 1936 game as Germany, paused, window in front, and nothing else
   that grabs focus is going to open (updates, chat, a notification that steals the window). If
   one does, the harness waits and logs it; it never types into another window.
4. The pre-flight run of the checklist below passed, then start the real run with `--resume`.
5. Look at `tail -f runs/<run>/campaign.log` once after the first review, then leave it.

### When it stops, and how to carry on

Every stop (game process gone, `game.log` silent for `campaign_silence_minutes`, the window
never came back, the budget, `ai=0`, a crash) writes `STOP: <reason>` to `campaign.log` and a
`game_lost` / `run_end` / `crash` record to the transcript, releases the keep-awake and leaves
the game as it is. A stop that is not the end date also logs a `RESUME:` line, and
`hoi4-harness campaign-report --run-dir runs/<run>` has a "Where to resume" section: where it
stopped, why, the newest recovery save the harness took, and the exact command. To continue:
load that save in the game (or leave the game as it is if it is still running), pause it, bring
the window to the front, and run the printed line (the one under "the run", with `--resume`;
add `--max-usd N` more if the budget was the reason).

## Live pre-flight checklist

1. Mod installed last in the playset, **schema v5** (`hoi4-harness verify-bridge --game-dir
   "$HOI4_GAME_DIR"`), a new 1936 game as Germany, paused, game window in front.
2. `grep "LLMB|v5|state" "$HOI4_LOG_PATH" | tail -1` shows `ai=0` (take *Emit telemetry
   now* if there is no line; the harness also asks the mod for one).
3. Run the pre-flight command. In `campaign.log`: `handing GER to the game's AI` then
   **`human_ai took: the state line reads ai=1`**. If it says `did not take`, look at the
   game: if the AI is visibly running Germany (research fills, factories build) but `ai=`
   stays 0, `is_ai` does not follow the toggle in this build: do not send it again by hand;
   rerun with `--no-verify-ai` (a resumed run will not re-toggle) and rely on watching the
   game. If nothing is running, the toggle itself failed.
4. **Telemetry still flows with the flag**: more state lines each in-game day (`grep -c
   "LLMB|v5|state" ...`), `campaign_progress.jsonl` growing, a `camp` line within a week with
   plausible numbers (Germany owns ~30 states of ~1000). No lines after `human_ai` means the
   flag did not reach the mod's on_actions.
5. **First turn verified**: the transcript's first `actions` record has `set_ai_directive`
   ok with a `directive_raised` event, and later briefs show `Directive effect (observed, not
   intended)`. Within a month or two of a standing `invade` the AI should declare the war
   (`war declared: GER on X` in the brief); if no war comes, the AI does not act on the
   directive and the experiment has nothing to steer.
6. Disk: recovery saves are pruned to the first and the newest `campaign_keep_saves`, so
   about 0.6-1 GB at a time instead of ~3 GB over the run (`campaign-check` computes it).

## Cost estimate

Method: wakes x cost per wake, from the measured numbers in
[cost-and-timing.md](cost-and-timing.md) (claude-opus-5-5 against the mock, 2026-11-16:
~5-7k input tokens and ~270-520 output tokens per wake, 1.4-1.7 calls per wake, $0.022 a
wake; ~4.3 wakes a game-month under the old weekly rule).

Wakes for 13 game-years (4,748 days). Assume the AI is at war about 70% of the time
(3,300 days) and at peace 30% (1,450):

- default rule: 3,300/14 + 1,450/30 = 236 + 48 = 284 scheduled; critical events that do not
  coincide with a review add ~25%: **about 355 wakes**;
- if the model sleeps longer (21 days at war, 45 in peace): 157 + 32, +25% = **about 235**;
- ceiling: one a week for the whole run = **680**.

Per wake. The campaign prefix is larger than the mock's (system + 450 tokens of campaign
text + ~700 of guidance + up to 900 of playset context + 7 tools: ~3.5k), the per-turn
message ~1.2k. A game-month takes minutes of real time, so assume the 5-minute prompt
cache has expired each wake: call 1 writes the prefix (3.5k x $5 = $0.018) and bills 1.2k
uncached ($0.005), call 2 reads it ($0.001) with ~1.6k uncached ($0.006); output ~1,000
tokens a wake at medium effort ($0.02). **About $0.05 a wake, $0.025 to $0.08 either side.**

| | wakes | $/wake | total |
|---|---|---|---|
| light | 235 | 0.025 | ~$6 |
| expected | 355 | 0.05 | **~$18** |
| heavy | 355 | 0.08 | ~$28 |
| ceiling | 680 | 0.08 | ~$54 |

A cap of **$40** covers the heavy case with room; the fake proves the cap stops the run.
These are mock-world per-wake figures extended to a longer prompt; real brief size and wake
rate in a 1944 world war are unmeasured. Compare against `campaign-report`'s "Spend and
tokens" afterwards, and `hoi4-harness measure transcript.jsonl` for per-phase rates.

Wall clock is unmeasured: ~190-360 turns, each with a pause/resume (`clock_probe_seconds`
10 s by default, so ~25 s of overhead a turn, 1.5-2.5 h; lower it to 5 if the game runs
fast) plus the game's own time for 4,748 days at speed 4.

## What the fake proved, and what only the live run can

Proved on the fake game (tests/test_campaign_*.py, test_fakegame_campaign.py): the start
sequence and its read-back, the toggle sent once, the flag keeping telemetry alive and its
absence silencing it, directives raising and a war declared, fought and won, a capitulation
and the territory change, the budget stop and the reserve, the end date, resume after a
crash (with both readers, and across a game restart), the watchdog on a dead and a silent
game, the focus guard waiting and giving up, recovery saves, no Escape, the report.

Only the real game can show: that `human_ai` flips `is_ai` and the console accepts it from a
run file; that the AI acts on a mod directive (`conquer`/`invade` ai_strategy blocks for the
player's country) and declares the war; that `on_weekly` and the `camp` counters expand
(ROOT inside `every_enemy_country` / `every_country`, `exists`); that the game stays
controllable and pausable under `human_ai` (no event popups taking focus); `gamespeed`
and the pause key at campaign speed; how long a day takes late in the game; real brief size
and wake rate.


## Reviewing a finished run: `review-run` (#219)

`hoi4-harness review-run --run-dir DIR` asks a model (Sonnet over claude-cli by default:
`--provider`, `--model`) to read a digest of the run and write `review.md` there, with these
sections: what happened, the mistakes (each dated, with evidence), harness gaps, fixes for the
guidance and fixes for the harness. The digest (`review-digest.md`, written too) has every refused
or failed call, the turn timeline from campaign.log, the PP / stability / war support / manpower
line per turn, the messages the brief marked new, and each turn's reasoning and calls. A long run
is sampled evenly to the budget (`--budget`, 60000 characters), always keeping the first and last
turns and every turn with a failure or a message. `--digest-only` writes the digest without
asking a model.

The reviewer sees only the digest, so it can't tell a harness bug from a model mistake when the
failure message doesn't say which (11-29: four turns of `note({})` it blamed on the model came from
a parser bug, #215). Read the review as leads to check, not a verdict.

## Country switching

A campaign follows the player to another country: a civil war side, a mod's tag switch, or `tag`
typed by hand. HOI4 has no on_action for this, so each turn the runner (`campaign/switch.py`):

1. Takes a state line under another tag that reads `ai=0` as a **hint** and asks for a save
   straight away, once per tag. In co-op every human friend reads ai=0 too, so a hint alone
   never switches anything.
2. Reads the newest harness save's header. `player="TAG"` is the **proof**.

On a switch the runner:

- moves the mod's mark (`llm_bridge_mark_harness` on the new tag, unmark on the old one);
- points the log reader and chat at the new tag;
- runs the campaign start again for it (cadence, and `human_ai` in game_ai mode);
- replaces that turn's state with the new country's;
- puts a critical "YOU NOW PLAY X (was Y)" event in the brief;
- briefs again when a briefing agent is on.

`campaign_state.json` records `country` and `country_switches`, so `--resume` plays the new tag
whatever `--country` says.

When `human_ai` carries over to the new country, that country reads ai=1 and gives no hint, so
the switch is only seen at the next recovery save (`campaign_save_months`).
