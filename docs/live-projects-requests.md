# Live check: the projects screen and a person's requests (#1292, #1293, #1294, #1295)

Status: not run. One launch, about 45 minutes, on a build with the project orders, the project holds and
the held requests, and a command DLL built from that same source. It replaces the project and the
person's steps of [live-order-checks.md](live-order-checks.md). An order's `"ok": true` is not a pass:
the pass is in a later save.

## Launch

As in live-order-checks.md, from `ORDERS_1942.hoi4` (1942-07-19), with `--me HAI --ai USA,ITA,SWE`,
`--command-route projects-unproven,diplomacy-unproven` and, for USA and ITA, the `--tell` line that has
them give no orders. SWE gets this one instead:
`--tell "SWE:When HAI sends you a request, decide it yourself with answer_request. Give no other orders."`

Before the first order the logs must have, for each of the three countries, `answer_request goes through the
command route (... held for the LLM ...)` and `the game's AI does not answer HAI's requests`; `llmb_cmd.log`
has `llmb_cmd call holds 3` and `llmb_cmd ai filter requests`. If one is missing, stop: it is the wrong DLL.

SAVE as in live-order-checks.md, read with `scripts/order_check.py` (`--tag USA`; `--tag ITA --with HAI`).

What `S0` must show for USA, so that each order is known to be allowed beforehand:

| Order | Condition | Value in the save |
| --- | --- | --- |
| recruit 12541 | price at most 100 political power | 191.3 |
| start `sp_naval_fleet_submarine` in 3957 | 1 naval point; no parents, technology or other condition left; a naval lead | 1.06 naval points; lead 5157 has naval 3; not started, not completed |
| cancel `sp_naval_super_heavy_battleship` | under way | under way in 3957, 4 iterations, so its point does not come back |
| remove and assign in 7315 | no project; a free scientist with air skill | idle, lead 5160; 5155 has air 2 and is free |

## Projects (USA, order file)

1. Same day:

       {"id":"recruit","order":{"name":"recruit_scientist","arguments":{"scientist":12541}}}
       {"id":"poor","order":{"name":"recruit_scientist","arguments":{"scientist":12539}}}
       {"id":"remove","order":{"name":"remove_scientist","arguments":{"facility":7315}}}
       {"id":"cancel","order":{"name":"cancel_special_project","arguments":{"project":"sp_naval_super_heavy_battleship"}}}
       {"id":"start","order":{"name":"start_special_project","arguments":{"project":"sp_naval_fleet_submarine","facility":3957}}}

   `poor` must be refused with the political power named, if less than its price is left. `start` must
   answer that it waits for the facility. SAVE `S1` a day later.
2. Three days later SAVE `S2`, then

       {"id":"assign","order":{"name":"assign_scientist","arguments":{"facility":7315,"scientist":5155}}}

   and SAVE `S3` a day later.
3. About ten days after step 1 the log says `sp_naval_fleet_submarine started by the projects screen's
   commands`. SAVE `S4` a day later, `S5` ten game days after `S4`, `S6` ten after `S5`.
4. Last: `{"id":"dis","order":{"name":"dismantle_facility","arguments":{"facility":7315}}}`, SAVE `S7`; the
   same with `"abort": true`, SAVE `S8`.

| Check | Pass |
| --- | --- |
| Recruit | `S1`: 12541 among USA's scientists, political power down by the price |
| Remove, and the hold | `S1` and `S2`: 7315 has no lead, though the game's AI had three days to fill it |
| Assign | `S3`: 5155 leads 7315 |
| Cancel | `S1`: the battleship is being cancelled; `S4`: it is not in 3957 |
| Start | `S4`: `sp_naval_fleet_submarine` in 3957 with a lead, naval points down by 1 |
| It stands | `S5` and `S6`: same project, same lead, progress higher each time |
| Hold ends | the log says the game's AI has the facilities back, after the start shows |
| Dismantle, abort | `S7`: being dismantled; `S8`: not |

If the lead of 3957 goes in `S5` or `S6`: that is a failure, whatever else passed.

## Requests

`SEND x TO y` is `requestprobe.py --tag y --seat HAI send x`, the command a person's click posts. The log's
`(the person) sent you a request` line has the id for `<id>`. Orders go to ITA's order file, each

    {"id":"...","order":{"name":"answer_request","arguments":{"country":"HAI", ...}}}

| # | Do | Pass, in a save within two days |
| --- | --- | --- |
| 1 | order `"request":"docking_rights","answer":"refuse"`; SEND docking_rights TO ITA | no right, nothing waiting; log `was refused, as you said ahead` |
| 2 | order `"request":"air_base_access","answer":"accept"`; SEND air_base_access TO ITA | HAI has air bases in ITA; no `offer_` waiting for HAI |
| 3 | SEND military_access TO ITA; wait two game days | still waiting: the AI did not answer it |
| 4 | order `"id":<id>,"answer":"accept"` | `military_access: HAI in ITA`; nothing waiting |
| 5 | SEND offer_docking_rights TO ITA; order `"id":<id>,"answer":"refuse"` | no right, nothing waiting |
| 6 | SEND non_aggression_pact TO ITA; order `"id":<id>,"answer":"accept"` | the pact |
| 7 | control: `requestprobe.py --tag ITA --seat HUN send docking_rights` | not waiting within a day: the AI still answers everyone else; no `request` line for it in `llmb_cmd.log` |
| 8 | SEND offer_military_access TO ITA; no order | log after 25 game days: `the game's AI answers it now`; then not waiting |
| 9 | SEND docking_rights TO SWE | SWE's own LLM answers it with its id. Note the seconds and the game days between the `sent you a request` line and the answer |

A request counts only if it was sent (`posted=1`, no guard). If the game does not allow one, the next kind of
the same shape takes its place, and the report says so. The requests are posted by the rig: nobody clicked.

Kinds the rig cannot send (a call to arms, lend-lease, licences, state control, market access, manpower,
an attache, volunteers, intelligence posts, a peace proposal) take the same command and the same hold. They
stay "not seen live" until a person sends one: lend-lease and a licence are the two easiest to click.

Keep every save, the order files and their answers, `llmb_cmd.log`, `error.log`, `game.log` and the play-ai
log. Stop at once on a crash or a treaty with a third country.
