# Requests: how the LLM's yes or no is made true (#1028, #1042, #1294, #1329)

A person plays one country and bargains with the LLM countries in the chat. When an LLM says "yes,
you can cross my land", the diplomacy screen has to agree. Left alone, the game's AI answers a
person's request for the LLM's country within a game hour, on its own reasons. The standing values
that answer AI countries (`diplomacy_steer`) are never set for a person, because the screen would
print them ("has strategic reasons to accept", #1042).

**Status.** The fallback route's refusal and counter-offer were seen live on 12-30 (docking rights,
one refusal, one counter-offer; the request was posted by the rig). The main route below, the hold and the
popup's command (#1294), was seen live on 2027-01-01: GER refused ITA's request for the spy master seat by
its id, SWE's LLM accepted a person's request for docking rights by its id, and ITA accepted an offer of
air bases, each read back from a save (the person's and POR's requests were posted by the rig). Both need
`diplomacy=command` and the command DLL. Without
them the chat is told not to promise anything about a person's request.

## Requests the LLM's country sends

`set_ai_directive ask_military_access` and its like lean the game's AI towards asking; in a live
game five countries had it for 18 game days and none asked (#1401). `send_request`
(`send_request.py`) sends military access, docking rights, air base access, and offers of ports or
air bases, by the command the diplomacy screen posts. It is refused while the same request waits
for an answer, within a day of the last request to that country, and by the game's own check. Each
kind is offered without `unproven=diplomacy` only once its own layout is confirmed
with the rig run that saw it; all of them are, and so are the invitation into a faction and the request
to join one (rig run G3REQ, 2027-01-01).

## What the LLM can do: `answer_request`

1. The person sends a request. The game's AI walks the country's requests once a game hour; the DLL
   refuses its answer to this person's requests, for this country alone, and logs the request (kind,
   sender, id). Every other sender's request is answered as before.
2. The LLM is woken with who asks, what, the request's id and the last day to answer.
3. `answer_request` with that id posts the command the popup's own Accept or Decline posts, so the person
   gets the game's ordinary answer to that request. It works for every kind of request, also those
   without a name in `person_requests.REQUESTS`.

Given ahead, without an id: a refusal is posted each time the person sends that kind; an acceptance is used
once, within about three months. Neither touches anybody else's requests.

What became of each request sent, also one of `diplomacy_steer` `send`, is told once (#1475,
`sent_requests.py`): accepted when the right, pact or faction place is in force in a save; void when the two
are at war, in one faction now, or the other country fell; else refused, or after 30 days refused or lapsed,
because the save does not say which. The save keeps no reason for a refusal. The game's own saves are read;
one is asked for when none came for 7 game days.

Before sending, `look view=likely_answers id=TAG` shows what the diplomacy screen shows a person over the
send button: would they agree, the total and each reason with its number (#1475, `likely_answer.py`). The
command DLL builds the request, never posts it, and asks the engine for the sum the tooltip prints
(`queries.likely_answer`); the same reasons are added to the line that tells of a refusal. Another LLM country's
standing answer is taken out of the sum, because a person's screen never shows it either. It is
what the game's AI would answer: a country an LLM plays decides for itself (in the rig run G3REQ it said -229
for docking in ENG, and ENG's LLM accepted). It answered live there; no yes
it gave has been seen to come true yet.

### What other countries ask (#1329)

The game's AI answers another country's request, and `diplomacy_steer` can say its answer beforehand. For
some kinds there is no such order, and for others the LLM often gave no answer, so the AI would decide
alone. Those that matter are held whoever sends them, for the LLM's own country only. Where
`diplomacy_steer` gave a standing answer for that country and kind, the harness gives it at once (#1477).
A list entry is a receiver and a kind, so a request to a country the harness does not
run is never touched. The LLM is told who asks, the terms and the id, and answers with `answer_request` and
that id. A person's request of such a kind is one request with one answer. With nobody in the game these
entries stand alone.

| Request | Id | Who answers for an LLM country |
| --- | --- | --- |
| `offer_docking_rights`, `offer_air_base_access` | 0x3AFB, 0x2855 | the LLM, by id (held) |
| `incoming_lend_lease` (they ask for it) | 0x36CB | the LLM, by id, with the terms (held) |
| `send_volunteers`, `send_expeditionary_force` (they offer troops) | 0x3415, 0x33FE | the LLM, by id (held) |
| `peace_proposal` | 0x30BA | the LLM, by id, with the terms (held); `accept_surrender` weighs only what the AI answers |
| `access_to_licence_production` | 0x4B99 | the LLM, by id, with the terms (held) |
| the faction's intelligence posts: spy master, head of counter intelligence, cryptology, operations | 0x4AC5, 0x292C, 0x292D, 0x2930 | the LLM, by id (held) |
| joining or inviting to a faction, pact, call to arms, access, docking, air bases, offered military access | as in `person_requests.py` | the LLM's standing answer where it gave one, else the LLM, by id (held, #1477) |
| lend-lease they send, a licence, control of a state asked or given, garrison manpower, market access | 0x314A, 0x37BF, 0x35D5, 0x35D6, 0x4ABF, 0x3580 | the same (held, #1487); the terms are told for all but market access |
| `request_expeditionary_forces` (an overlord asks) | 0x3421 | nobody: the engine accepts it by itself (slot +0xd0 false, +0x118 true), and asks no person either |
| `join_ally` (they offer to join your war) | 0x355F | the game's AI, alone: a faction rule can accept it by itself (slot +0x118), and an ally should not wait at the border |
| buying equipment on the market | 0x33E9 | the game's AI, alone |
| a mod's or the game's scripted diplomatic actions | set by each script, not one id | the game's AI, alone |

The ids are the ones each action's constructor writes at action+8 (1.20.2.1), and every held one says it
needs an answer (vtable slot +0xd0; for market access, a licence and lend-lease only when it is a request and
not the end of one). Seen live in the rig run G3REQ (2027-01-01), each held, told
and answered by the LLM itself: docking rights asked for, air bases asked for, lend-lease they send, and an
invitation into a faction. Of the other kinds none has been seen answered by an LLM in a running game yet.

**Terms.** The DLL's line does not carry a request's contents. For the kinds whose name says it all no save
is asked for. For a call to arms, lend-lease either way, a licence, state control and kinds not named here,
the harness asks for one save when the request arrives, because the equipment, state or war is only there.
Such a request is never accepted before the LLM has seen the terms, also when it said yes ahead.

**Nobody is left without an answer.** A request lives 30 game days. After 18 the LLM is told once more, as
urgent: with nobody playing, `pause=auto` holds the clock for that answer; with a person playing it never
does. After 25 (three days after a last call that came late, 28 at most) the harness lets it go, the game's
AI answers it, and the LLM is told that it did; the same when the game refuses the LLM's answer, or an answer settles nothing
within 10 seconds. If the harness stops, it releases the hold; if it dies, the DLL's lease ends within
180 seconds.

The hold also ends while the harness runs, where it would keep a request from the AI that no LLM was told of
(#1395). It is given up when the watch for requests has not come round for 180 seconds. Every 5 game days the
newest save's own list is compared with what the DLL's lines said: a request that has waited two days
and that no line told of is told from the save. Where the game wrote no save for 18 days one is asked for, and
after 23 without one the game's AI answers requests again, until a save can be compared.

A save that is still loading refuses the hold ("no game yet"); it is asked for again after 5 seconds
(#1391, #1477). Until the hold is on, the game's AI answers requests as it does without this.

What it answered while nothing was held (a save loading, a stop, a hold that ran out) is told to the LLM once
(#1495, `unasked.py`): who asked, on which day, and the right or pact in force since, where the save shows one.
It is read from `active_relations/<TAG>/last_send_diplomat` of every sender, every 5 game days, and is kept in
the run folder, so a responder that was stopped tells what came meanwhile. The save keeps only a country's last
request and not its kind, so of two sent between two looks the earlier is not seen.

### The fallback

Where the hold is not on (a DLL without it, the person's country not known), the older route carries the
same order, and the reply says so:

| Their request | Yes | No |
| --- | --- | --- |
| access, docking, air bases (asked or offered), a pact, a place in the LLM's faction | the matching proposal is sent; they click accept | automatic decline |
| their invitation into their faction (1), a call to arms, lend-lease, a licence, state control | automatic accept, two to three months | automatic decline (2) |

An automatic response covers everybody who sends that kind. When the hold comes on, those set before are
taken back and become answers given ahead.

(1) The Auto Responses list on the screen leaves faction requests out (vtable slot +0xd8 is false).
The engine reads an entry for them like any other, and the outcome is the popup's own accept or
decline.
(2) Except where a faction rule accepts the call by itself (the action's slot +0x118), which is
tested before the automatic response, and before anything the hold could reach. A player gets no choice
there either.

## The routes that were looked at

| Route | Evidence | Verdict |
| --- | --- | --- |
| The matching proposal, `CDiplomaticActionCommand` | The AI makes the same objects by type in 0x1388bd0; constructors in `cmd_layouts.json` | Fallback for a yes. One country only, no race, but the person has to accept it as well |
| The automatic response, `CSetAutoDiplomaticResponseCommand` | Execute of a request (0x1190fe0): legal (0x11c8810), needs an answer (+0xd0), accepts by itself (+0x118), then 0xda60b0 on the recipient's map (+0x360) by action id. An entry is carried out in the same call. Nothing there asks who runs the recipient | Fallback for every no, and for a yes with no matching proposal. No race. By kind, not by sender |
| Answer the request once it has arrived, `CIncomingDiplomaticActionActingCommand` | The AI's look at the list is its `HourlyUpdate` (CAIForeignMinister slot +0x68, 0x13884b0 -> 0x1387a20) | **Used**, with the AI's answer held back (#1294): the AI posts through 0x2b6be0 and does not use the result, so a refused answer is tried again the next hour. Without the hold it would be a race: a game hour is about 0.1 s at speed 5 |
| A standing acceptance value, large or small | The acceptance sum prints its strategy line whenever the value is not zero | Rejected for a person (#1042) |
| Script effects (`give_military_access`, `diplomatic_relation`) | They skip the other side's window, and no effect covers most kinds | Not used |

## What the person sees

- The LLM's automatic responses are on nobody's screen but its own: the readers of 0xda60b0 in the
  interface (0x1d17580, 0x1d17f00, 0x1d1c290, 0x1692880) pass the viewer's own country.
- The send window's tick or cross and its "They will accept" / "will NOT accept" are the game AI's
  guess, and that can differ from the answer. play-ai puts a question mark and a neutral line there
  for every AI country (#1232, `answer_ticks.py`; `--answer-ticks game` turns it off). The reasons
  and their numbers under it still add up the AI's guess: no mod can change them. The send button depends only on the request being legal
  (0x1d315a0 -> 0x11c8810), so they can send it either way. The chat says so when it promises.

## What still cannot be done

- Choose the contents of a lend-lease the person asks for, or limit how much.
- Take back access already given.
- Answer a call to arms or a join that a faction rule accepts by itself: nothing waits.
- Change the reasons and numbers of the guess on the person's send window, or mark one country and
  not another there: a picture does not know whose window it is in.

## Bookkeeping

The setting lives in the country's record and in its saves (`diplo_action_acceptance` in the
country's `diplomacy` block, written only when not empty). `<run>/request_answers.json` keeps what
stands. A new run clears the country's settings before it sets any, and so does loading another
timeline. If the person later plays that save without the harness, a no that stood is still in it.

## The rig run that would prove it

`scripts/requestprobe.py` posts each step and prints what the save shows; no click is needed.

1. SOV on the LLM side with `diplomacy=command`; the seat (the person) a country
   with a border to it. Post `answer_request` accept `docking_rights`: the seat's incoming list holds
   `offer_docking_rights` from SOV. The same for `air_base_access` and `military_access`.
2. Post refuse `military_access`, then have the seat send that request. Pass: refused at once, and
   no `incoming_diplomatic_action` is left in SOV's block in a save taken while paused.
3. Stop, then the same request where the AI's own sum refuses, with accept `call_allies` for the
   seat's war. Pass: SOV is in the war in the next save.
4. A save after step 2 shows `diplo_action_acceptance` in SOV's diplomacy block, and after stop it
   does not.
5. The seat's send window shows no line that a game without the harness would not show.

The engine ids of the request kinds (`action+8`, set through 0x11d01e0 by each constructor) are in
`person_requests.RESPONSES`.

## In a game nobody plays

With `--no-person` and `pause=auto` the last call for a request (18 days unanswered) holds the clock. A
request the LLM answers earlier never gets one, so a game without a last call shows nothing either way. To
check a finished run, for each LLM country's log and `timeline.jsonl`:

    grep -E "Last call: answer_request|clock hold .*(paused the game|the game runs again|letting the clock go)" <log>
    grep '"clock_hold"' timeline.jsonl

| Look for | Means |
| --- | --- |
| `responder GER: HUN's offer_docking_rights (request 123) still waits for your answer after 18 days. Last call: ...` | the last call |
| `clock hold ger-plan: paused the game (something happened in the game: HUN's offer_docking_rights (request 123) still waits ...` (or `ger-urgent`), and the row `"step":"begin","ours":true` with the same `why` | it held for that request |
| `clock hold ger-plan: the game runs again at speed 5`, and the row `"step":"end"` for the same country | it let go |
| the answer: `answer_request` for that id, or `waited N days for you: the game's AI answers it now` | what the hold bought |
| `clock hold ger-plan: held for N s; letting the clock go` | the cap ended it: still let go, but the LLM was slow |
| `"step":"skip","reason":"budget"` with the same `why` | not held: the hour's pause budget was spent |

Pass: a last call followed by a begin that names it, then an end, and the game's date moving again. Fail: a
begin without an end, or a last call with neither a begin nor a skip while the clock was free. When another
country still holds the clock, `the game runs again` comes from the last one to let go.
