# Overnight 2026-12-15: generals, air, encirclement, air/navy support; Spain vs the vanilla AI

Goal for the night: count generals, air support and enemy supply in the attack odds, add air and
navy micro, then play a country against the vanilla AI on normal difficulty and win.

**The harness did not beat the game AI.** Republican Spain from 1936-09-03, 15 months, vanilla
1.20.2, normal difficulty (read from the save's game rules). Each row is one run:

| run | controlled states at end (start 14) | owned | divisions (start 45) | wars left at the end |
|---|---|---|---|---|
| game AI alone | **19** | 13 | **57** | D02, D03 |
| Sonnet + micro rule + micro_support | 17 | 12 | 48 | D02, D03 |
| same + #300's mission focus warning | 13 | 9 | 47 | D01, D02, D03 |
| micro rule + micro_support, no model | 10 | 9 | 47 | D01, D02, D03 |

The Nationalists (D01) collapsed in the first two runs. The game AI's run got there two months
earlier than the model's, so the collapse looks driven by the scripted splits (D02 declares war
in the summer of 1937), not by the model. No run ended every war: two later uprisings (D02 and
the anarchists, D03) were still fighting on 1937-12-03.

## What was built (all merged on green CI)

| PR | What |
|---|---|
| #294 | Odds count generals: an army's `leader` id is the character's `corps_commander` block id, not the character id. They also count air superiority (up to -35%, scaled by fighter share) and encirclement (-30% for a defender in an enemy pocket, and for own divisions out of supply in a pocket). On the 1939 CHI save, 56/57 Chinese and 129/129 Japanese divisions carry their general. |
| #295 | `micro_support`: `air_superiority` over the two land regions where the front fights hardest, `dominate` on the two seas between own ports and enemy coast, submarines raiding the biggest enemy. Live it gave all five orders without a refusal. |
| #296 | The bench AI arm runs with no micro; the report counts wars won and enemy states. |
| #297 | Odds brief wording (air is counted now). |
| #298, #299 | Micro: lopsided sectors (2:1 or better) attack beside the main effort, and undefended enemy states are walked into. Live, it held 7-against-1 sectors before this. |
| #300 | Missions: the playset's decision files name the focus that ends a mission (40 of 232 vanilla missions). The brief shows it, and the warning comes 100 days ahead. |
| #301 | The load walk read the lobby header as `1936-WIN-HISSIONS`, never clicked START, and failed twice. The header now matches fuzzily. |
| #303 | A short scripted mission that nothing ends (Spain's 14-day offensives) no longer wakes the model. |

## What the runs showed

* **The anarchist uprising decides the war for both arms.** `SPR_anarchist_uprising_mission`
  (246 days) can only be ended by the focus `SPR_crush_the_revolution`. With #300 the model saw
  this 95 days ahead and checked the focus. It then concluded, correctly, that under
  `operational_control: game_ai` it cannot pick a focus. Both arms lost about 3 states and 10-13
  divisions to it in May 1937. **#302**: a priority focus under game_ai.
* **The micro rule controller hurts under game_ai** (**#304**). The more control it has, the worse
  the result: micro-only did worst. Likely causes: "hold elsewhere" overriding the AI's own front
  plans; a month-old picture between saves (the controller and support read the newest save, and
  the bench saves monthly); and reserve orders pulling divisions off the line.
* **Mechanics worked live**: front orders and region/steer orders all applied, generals and air
  were in the brief, the 100-day focus warning fired, and the load walk with the OCR fix loaded on
  the first try.
* The model's own mistakes were few, and the refusals' nearest-id hints corrected them
  (`low_mobilisation` → `low_economic_mobilisation`, `fighter_1` → `fighter_equipment_1`).

## Not done

* A win against the game AI: not reached, and the numbers point the other way.
* Repeats: one run per arm; the bench supports `--repeats`, and #304 asks for at least 3.
* Focus control under game_ai (#302), and a fresher picture than monthly saves.

## Housekeeping

The user's playset (KaiserreduX + Toolpack) was swapped for vanilla + llm_bridge for the night
and restored at 06:03 from backup `20261215-003015`; HOI4 is closed. The scenario's start save
`SPR_1936_09_03_16.hoi4` was overwritten by each run's opening recovery save (same date, taken a
moment after load), which the harness logs as "written over an older file of that name".
