# Live checks: special projects, request answers, direct research (#1020, #1028, #1042, #1089)

Status: run on 2026-12-30 (saves S0 to S6). Research and requests passed as the table below asks; a person's
request accepted ended as the country's own offer. Special projects failed: the game refused every start in
facility 9534 (its scientists have no land skill), so they need a new run. One launch, about 35 minutes. Every order goes through the country's own responder
on the route the LLM's order takes, by its order file (#1222), so nothing is clicked or typed and no
console is used. An order's `"ok": true` is not a pass: the pass is in the later save.

## Launch

A copy of `BENCH_ger_1942_s1.hoi4` (1942-07-19) named `ORDERS_1942.hoi4` in the rig's save folder.
HAI is the person's seat; ITA and SWE are the LLM countries; HUN stays with the game's AI.

    HOI4_RIG_ORDERS=1 python -m hoi4_harness.cli play-ai --me HAI --ai ITA,SWE --new --start 1939 \
      --clock harness --command-dll <dll> --vanilla --talk quiet --no-debrief \
      --decide events=game_ai,focus=game_ai,production=game_ai,prototypes=game_ai \
      --command-route projects-unproven,diplomacy-unproven,research-unproven \
      --tell "ITA:Give no orders and answer no requests yourself in this game." \
      --tell "SWE:Give no orders and answer no requests yourself in this game." \
      --continue-save ORDERS_1942.hoi4 --user-dir <rig user folder> --hook-docs --runs <new folder>

Wait for each country's "chat open" and for its live channel to be ready. An order file is
`<session>/<tag in lower case>/order-probe.jsonl`; the answers come in `order-probe.out.jsonl` beside
it, within a minute. Append one line per order. `SAVE` below means: run `requestprobe.py --tag SWE
--seat HUN show` (it makes a fresh `autosave.hoi4`), then copy that save under the step's name.
Read each copy with

    python scripts/order_check.py <copy> --tag ITA --with SWE,HAI --project sp_land_flamethrower_tank
    python scripts/order_check.py <copy> --tag SWE --with HUN,ITA

Before the first order: SAVE as `S0`. It must show ITA's facility 9534 with no project and no lead,
land points 1.35, `mechanised_infantry` in slot 3, and no pact between ITA and SWE.

## Steps

Orders for ITA are marked I, orders for SWE are marked S.

1. Same day, five lines:

       I {"id":"proj","order":{"name":"start_special_project","arguments":{"project":"sp_land_flamethrower_tank","facility":9534,"scientist":2521}}}
       I {"id":"res","order":{"name":"set_research","arguments":{"technology":"excavation3","slot":3}}}
       I {"id":"res-no","order":{"name":"set_research","arguments":{"technology":"uranium_tipped_bullets","slot":4}}}
       I {"id":"ll-no","order":{"name":"diplomacy_steer","arguments":{"target":"SWE","action":"non_aggression_pact","answer":"refuse"}}}
       S {"id":"ai-no","order":{"name":"diplomacy_steer","arguments":{"target":"HUN","action":"military_access","answer":"refuse"}}}

   Log: `projects ITA: sp_land_flamethrower_tank started by the projects screen's commands` and
   `research ITA: set_research excavation3 posted, in slot 3, instead of mechanised_infantry`.
   `res-no` must come back `"ok": false`: the screen would not offer it, and the game has to say so.
   SAVE as `S1`.
2. Seven game days later (the game's AI re-reads its strategies in between), send both requests:

       S {"id":"ll-send1","order":{"name":"diplomacy_steer","arguments":{"target":"ITA","action":"non_aggression_pact","answer":"send"}}}
       requestprobe.py --tag SWE --seat HUN send military_access

   Log: `diplomacy SWE: non_aggression_pact sent to ITA by command`; `posted=1` for the other.
   Two game days later SAVE as `S2`.
3. Turn both answers round, wait seven game days, send both again, wait two game days, SAVE as `S3`:

       I {"id":"ll-yes","order":{"name":"diplomacy_steer","arguments":{"target":"SWE","action":"non_aggression_pact","answer":"accept"}}}
       S {"id":"ai-yes","order":{"name":"diplomacy_steer","arguments":{"target":"HUN","action":"military_access","answer":"accept"}}}

4. A person's request, refused, then the control. After the first line, `requestprobe.py --tag ITA
   --seat HAI send docking_rights` (the command the person's click posts), then SAVE as `S4`:

       I {"id":"p-no","order":{"name":"answer_request","arguments":{"country":"HAI","request":"docking_rights","answer":"refuse"}}}
       I {"id":"p-yes","order":{"name":"answer_request","arguments":{"country":"HAI","request":"docking_rights","answer":"accept"}}}

   After the second line SAVE as `S5` within the same game day.
5. Run on to 30 game days after step 1. SAVE as `S6`.

## What passes

| Check | The save that proves it |
| --- | --- |
| Project started | `S1`: 9534 has `sp_land_flamethrower_tank`, lead 2521, `start` yes, land points down by 1 |
| Project progresses | `S6`: its `phase_progress`, `project_progress` or `iterations` is higher than in `S1` |
| Research changed | `S1`: slot 3 is `excavation3`; `S2`: more points in it. Slot 4 is still `armored_car2` or its successor, never `uranium_tipped_bullets` |
| LLM refuses an LLM | `S2`: no pact between ITA and SWE, nothing waiting |
| LLM accepts an LLM | `S3`: `non_aggression_pact` between ITA and SWE |
| LLM refuses the game's AI | `S2`: HUN has no military access in SWE, nothing waiting |
| LLM accepts the game's AI | `S3`: `military_access: HUN in SWE` |
| LLM refuses a person | `S4`: HAI has no docking rights in ITA, nothing waiting |
| LLM accepts a person | `S5`: `offer_docking_rights: ITA to HAI` waiting for the person's click |

The refusal and the acceptance use the same pair and the same request, so only the answer differs
between them. HUN's request and the person's are posted by the rig with the command the game uses for
one: HUN's AI did not think of it, and nobody clicked. The report has to say so. A refusal counts only if its request was posted (`posted=1`, no guard): a request the
game never sent also leaves no treaty.

## If a step fails

Each fallback runs in the same launch, so one refusal by the game does not end the session. Give it
as soon as the refusal is read, and carry on with the other checks.

- `proj` refused at the scientist (the answer names `CAttachScientistCommand`): the same order with
  scientist 2524, then 2523.
- `proj` refused at the start, after the scientist: a second project in the same facility, which now
  has its lead (so no scientist is named):

      I {"id":"proj2","order":{"name":"start_special_project","arguments":{"project":"sp_land_military_engineering_vehicles","facility":9534}}}

  Read it with `--project sp_land_military_engineering_vehicles`. If that is refused too, the last
  resort is a second launch: a copy of `dll/autosave-1944-12-01.hoi4`, `--ai USA`, and
  `{"project":"sp_commercial_nuclear_reactor","facility":12684}`, whose lead (5153) is in place.
- `ll-send1` has a guard: the game does not allow a pact between the two now. Do steps 1 to 3 with
  `offer_military_access` (SWE to ITA) in place of `non_aggression_pact`; it shows as
  `military_access: ITA in SWE`.
- HUN's request has a guard: `docking_rights` in place of `military_access` in both of SWE's answers
  and in `requestprobe.py`; it shows as `docking_rights: HUN in SWE`. If HUN is refused that as well,
  ROM with `military_access`.
- Always keep: every `S*` save, both `order-probe.out.jsonl`, `llmb_cmd.log`, `error.log`, `game.log`,
  the play-ai log, and each responder's `deliver.jsonl`.
- Stop at once on a crash, a project in another facility, or a treaty with a third country.

## What only the person at the game can check

No one clicks for them. Playing any country next to an LLM country, in the diplomacy window:

1. Ask the LLM in the chat for docking rights. When it says yes, its proposal arrives as the game's
   ordinary popup: click accept, and see the right listed between the two countries.
2. Ask for something it says no to in the chat, send that request anyway: it is declined at once.
3. Before sending, hold the pointer over the send button: no line there speaks of strategic reasons
   or of anything a game without the harness would not show.
