# A person's requests: how the LLM's yes or no is made true (#1028, #1042)

A person plays one country and bargains with the LLM countries in the chat. When an LLM says "yes,
you can cross my land", the diplomacy screen has to agree. Left alone, the game's AI answers a
person's request for the LLM's country within a game hour, on its own reasons. The standing values
that answer AI countries (`diplomacy_steer`) are never set for a person, because the screen would
print them ("has strategic reasons to accept", #1042).

**Status.** The fallback route's refusal and counter-offer were seen live on 12-30 (docking rights,
one refusal, one counter-offer; the request was posted by the rig). The main route below, the hold and the
popup's command (#1294), is read from hoi4.exe 1.20.2.1 and tested offline: nothing of it has been posted
into a game. Both post only with `diplomacy=command`, the command DLL and `unproven=diplomacy`. Without
them the chat is told not to promise anything about a person's request.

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

**Terms.** The DLL's line does not carry a request's contents. For the kinds whose name says it all no save
is asked for. For a call to arms, lend-lease either way, a licence, state control and kinds not named here,
the harness asks for one save when the request arrives, because the equipment, state or war is only there.
Such a request is never accepted before the LLM has seen the terms, also when it said yes ahead.

**Nobody is left without an answer.** A request lives 30 game days. After 25 the harness lets it go and
the game's AI answers it; the same when the game refuses the LLM's answer, or an answer settles nothing
within 10 seconds. If the harness stops, it releases the hold; if it dies, the DLL's lease ends within
180 seconds.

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

1. SOV on the LLM side with `diplomacy=command,unproven=diplomacy`; the seat (the person) a country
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
