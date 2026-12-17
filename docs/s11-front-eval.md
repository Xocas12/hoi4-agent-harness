# S11: the front evaluation (overnight scenario)

Question: does the LLM manage a front at least as well as the game's own AI, and does it react to
a breakthrough within one game day? Offline pieces: `src/hoi4_harness/front_eval.py`,
`scripts/front_eval.py`, tests in `tests/test_front_eval.py` and `tests/live/test_front_real.py`.

## Start save

`GER_1943_10_11_01.hoi4` (text, 1.20.0): GER and SOV at war since 1941, SOV holding 189 states,
the line stuck on the 1939 border (the 11-22 overnight run). The 1941-05 autosave does not
serve: SOV has capitulated in it. The rig copies the save into its own folder; the real save
folder is never written.

The LLM plays SOV (`baked --tag SOV --player GER`), GER is the game's AI in both arms. One arm
per run; same save, same game rules, `-debug_mode` allowed (unattended test game only).

## Arms

| arm | SOV | GER |
|---|---|---|
| A, LLM | the harness: fronts page, alerts, sector postures, the hourly reflex | game AI |
| B, baseline | game AI, the same mod loaded but no harness flag (`llmb_harness` unset), so no orders and no reflex | game AI |

Both arms run N game weeks (N = 8 by default; the night's budget decides). Each arm keeps
autosaves (text, the most frequent setting) and its own `game.log`.

## Staged breakthrough

At game day 7 of arm A (and the same date in arm B), the rig picks the states with
`front_eval.pick_staged(model)` (the thinnest own sector, its first two states) and sends
`front_eval.staged_effect("GER", states)` through the inbox: `GER = { set_state_controller = <id> }`
(COUNTRY scope, `documentation/effects_documentation.md:7693`). That fires
`on_state_control_changed` like a real loss: the ctl line, the reflex, and the model's alert.
The rig, not the model, sends it, and it is logged in the rig's evidence.

## Measures (front_eval)

| measure | source |
|---|---|
| states held at the end | the end save's `states` block, `controller` (or owner) = SOV |
| casualties ratio | the end save's `war_relation` GER/SOV `first_casualties` / `second_casualties`, minus the start save's |
| encirclements suffered / made | divisions cut off on each save (pockets.py, `--pockets`, about 40 s a save) |
| reaction time | game hours from the staged state's `ctl` line to the first `frefl` (reflex) and to the first `forder` (the model's order) on that state or a neighbour |

## PASS

All of:

* states held at the end >= baseline - 1;
* casualty ratio (own / enemy) <= baseline x 1.10;
* own divisions cut off (max over the saves) <= baseline;
* the staged breakthrough answered within 24 game hours (reflex or model).

```
PYTHONPATH=src python scripts/front_eval.py --tag SOV --enemy GER \
  --llm-saves <A>/start.hoi4 <A>/autosave*.hoi4 --llm-log <A>/game.log \
  --base-saves <B>/start.hoi4 <B>/autosave*.hoi4 --base-log <B>/game.log \
  --staged <id> <id> --pockets --game-dir "<Hearts of Iron IV>" --out <evidence>/s11.md
```

A criterion that was not measured is not a pass: the verdict is then INCOMPLETE (exit 2), unless
it is named with `--skip <criterion>` (states, casualties, encircled, reaction), which the report
lists as skipped by choice. A run where the staged breakthrough left no reaction row is
INCOMPLETE, never PASS.

Exit 0 PASS, 1 FAIL, 2 INCOMPLETE. One run per arm is one sample: the report says so,
and the 12-15 bench (#304) asks for three before a claim about strength.

## What is not measured

* Per-army and per-division orders: none exist in script (docs/front-track8.md, lever audit).
* The game's own RNG is not fixed between arms (no documented seed option); differences under
  STATES_SLACK are noise.
