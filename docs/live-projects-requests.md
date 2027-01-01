# Live check: the projects screen and requests (#1292, #1293, #1294, #1295, #1328, #1329)

Status: run on 2027-01-01 in two launches (the second for what the first could not show). Each command that
passed says so, with its saves, in `cmd_layouts.json`; the ones that did not stay `static` and are not offered
without `unproven=`. A recalled scientist stayed with the ally after the 10 days (#1403): only the last one that
joined a facility goes home. That was seen in a third launch the same day, so recall is on, for that one.
One launch is about 45 minutes, on a build with the project orders, the project holds and
the held requests, and a command DLL built from that same source. It replaces the project and the
person's steps of [live-order-checks.md](live-order-checks.md). An order's `"ok": true` is not a pass:
the pass is in a later save, which every row below names. A refusal passes only when the save shows nothing
changed as well.

## Launch

As in live-order-checks.md, from `ORDERS_1942.hoi4` (1942-07-19), with `--me HAI --ai USA,ITA,SWE,SLO,GER`,
`--command-route projects-unproven,diplomacy-unproven` and, for USA, ITA, SLO and GER, the `--tell` line that has
them give no orders. SWE gets this one instead:
`--tell "SWE:When a country sends you a request, decide it yourself with answer_request. Give no other orders."`

Before the first order the logs must have, for each of the five countries, `answer_request goes through the
command route (... held for the LLM ...)` and `the game's AI does not answer HAI's requests, nor anybody's offer_docking_rights, ...`; `llmb_cmd.log`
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

## Joint research (#1328)

`S0` shows the Axis sharing 3499 (GER) and 6788 (ITA), three supporting scientists in each; ITA has 1.04
faction initiative; SLO has 58.4 political power and two free scientists, 12574 and 12575. Give J1 and J2 on the
same day, before the game's AI fills the places.

| # | Do | Pass, in a later save |
| --- | --- | --- |
| J1 | ITA: `share_facility` `{"facility":911}` | the facility at 911 in the Axis `faction_programs`; ITA's initiative down by 1 |
| J2 | SLO: `lend_scientist` `{"facility":911,"scientist":12575}` | 12575 in 911's `supportive_scientist`; SLO's political power down by 25 against what it gained that day |
| J3 | ITA: `share_facility` `{"facility":11751}` | refused before posting: costs 1 faction initiative; nothing changed |
| J4 | SLO: `lend_scientist` `{"facility":6788,"scientist":12574}` | refused before posting: three supporting scientists there |
| J5 | ten days later | 12575 still there |
| J6 | SLO: `recall_scientist` `{"scientist":12575}` | the next save has `timed=yes` for 12575; 11 days later 12575 is not at 911 |
| J7 | last: ITA: `share_facility` `{"facility":911,"stop":true}` | 911 not in `faction_programs`, no supporting scientist left in it |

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

Requests of other countries (#1329). `SEND x FROM y TO z` is `requestprobe.py --tag z --seat y send x`. The
log line reads `HUN sent you a request`, without `(the person)`.

| # | Do | Pass, in a save within two days |
| --- | --- | --- |
| 10 | SEND offer_air_base_access FROM HUN TO ITA; wait two game days | still waiting in ITA's list: the AI did not answer it |
| 11 | order `"country":"HUN","id":<id>,"answer":"accept"` | ITA has air base access in HUN; nothing waiting |
| 12 | SEND offer_docking_rights FROM ROM TO ITA; order `"country":"ROM","id":<id>,"answer":"refuse"` | no right, nothing waiting |
| 13 | SEND offer_docking_rights FROM HAI TO HUN | not waiting within a day: the harness does not run HUN, its AI answers |
| 14 | SEND offer_air_base_access FROM USA TO SWE | SWE's own LLM answers it by its id: one LLM country's request to another |
| 15 | with 5 and HAI's offer: count the acting commands for that id in `llmb_cmd.log` | one answer, though both the person's and the kind's entry match |
| 16 | before J1: SEND transfert_spymaster FROM ITA TO GER; SAVE; GER's order file: `"country":"ITA","id":<id>,"answer":"refuse"`; SAVE | the first save has it waiting in GER's list; the second has nothing waiting, GER still owns the first of the Axis `upgrades.slots`, and ITA still has its 1.04 initiative for J1 |

ITA is the only country in this save that can ask for a post an ally holds: the asker needs three agency
upgrades and 1 faction initiative (`BECOME_SPYMASTER_MIN_UPGRADES`, `BECOME_SPYMASTER_FI_COST`). 16 is refused
because accepting would spend the initiative J1 needs, so an accepted handover is not seen here.

The last call that holds the clock needs a game without a person, so this launch cannot show it. The full
game does: [person-requests.md](person-requests.md), "In a game nobody plays".

A request counts only if it was sent (`posted=1`, no guard). If the game does not allow one, the next kind of
the same shape takes its place, and the report says so. The requests are posted by the rig: nobody clicked.

Kinds this launch cannot send, not as another country either. They take the same command and the same hold,
and stay "built, not seen live" until a country sends one in a long game or a person does:

| Kind | Why |
| --- | --- |
| volunteers, an expeditionary force | the constructors (0x1188f50, 0x1188dc0) make an offer with no divisions in it; the screen and the AI fill the list afterwards, which the DLL cannot |
| lend-lease asked for (0x159e070), access to licences (0x1188680), a peace proposal (0x1188410) | only a constructor without arguments was found: the countries, and the equipment or the terms, are filled in afterwards |
| head of cryptology | only ENG holds one here, and no ally of its has the upgrades and the initiative |
| head of counter intelligence, head of operations | nobody holds one here, so there is nobody to ask |
| a call to arms, lend-lease they send, a licence, state control, market access, manpower, an attache | no recipe to send them |

Keep every save, the order files and their answers, `llmb_cmd.log`, `error.log`, `game.log` and the play-ai
log. Stop at once on a crash or a treaty with a third country.
