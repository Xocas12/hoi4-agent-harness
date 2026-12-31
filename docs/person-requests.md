# A person's requests: how the LLM's yes or no is made true (#1028, #1042)

A person plays one country and bargains with the LLM countries in the chat. When an LLM says "yes,
you can cross my land", the diplomacy screen has to agree. Left alone, the game's AI answers a
person's request for the LLM's country within a game hour, on its own reasons. The standing values
that answer AI countries (`diplomacy_steer`) are never set for a person, because the screen would
print them ("has strategic reasons to accept", #1042).

**Status:** seen live on 2026-12-30 for docking rights, with the request posted by the rig: a refusal, and an acceptance, which ends as the LLM country's own offer that the person still has to accept ([live-order-checks.md](live-order-checks.md)). The person's own clicks are
not part of it.
It posts with `diplomacy=command` (the default profile) and the command DLL. Without them
the chat is told not to promise anything about a person's request.

## What the LLM can do: `answer_request`

| Their request | Yes | No |
| --- | --- | --- |
| military access, docking rights, air bases | the LLM's country offers it now; they click accept | automatic decline |
| their offer of access, docking, air bases | the LLM's country asks for it now; they click accept | automatic decline |
| non-aggression pact | the LLM's country proposes it now | automatic decline |
| to join the LLM's faction | the LLM's country invites them now | automatic decline (1) |
| their invitation into their faction | automatic accept (1) | automatic decline (1) |
| call to arms | automatic accept | automatic decline (2) |
| lend-lease they ask for, lend-lease they send | automatic accept | automatic decline |
| production licence, state control either way | automatic accept | automatic decline |

An automatic accept is taken back after two to three months (three monthly saves). An automatic
decline stands until the LLM accepts that kind or says stop.

(1) The Auto Responses list on the screen leaves these two kinds out (vtable slot +0xd8 is false).
The engine reads an entry for them like any other, and the outcome is the popup's own accept or
decline.
(2) Except where a faction rule accepts the call by itself (the action's slot +0x118), which is
tested before the automatic response. A player gets no choice there either.

## The routes that were looked at

| Route | Evidence | Verdict |
| --- | --- | --- |
| The matching proposal, `CDiplomaticActionCommand` | The AI makes the same objects by type in 0x1388bd0; constructors in `cmd_layouts.json` | **Used** for a yes where one exists. One country only, no race, and the person sees the game's ordinary proposal |
| The automatic response, `CSetAutoDiplomaticResponseCommand` | Execute of a request (0x1190fe0): legal (0x11c8810), needs an answer (+0xd0), accepts by itself (+0x118), then 0xda60b0 on the recipient's map (+0x360) by action id. An entry is carried out in the same call. Nothing there asks who runs the recipient | **Used** for every no, and for a yes with no matching proposal. No race. By kind, not by sender |
| Answer the request once it has arrived, `CIncomingDiplomaticActionActingCommand` | The AI's look at the list is its `HourlyUpdate` (CAIForeignMinister slot +0x68, 0x13884b0 -> 0x1387a20) | Rejected: a game hour is about 0.1 s at speed 5, less than finding and posting takes |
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

- Say yes or no to one sender and not another for the automatic kinds. A no to the person is a no
  to every country that sends that kind while it stands, and comes before any `diplomacy_steer`
  answer. An open yes to calls to arms accepts any ally's call.
- Choose the contents of a lend-lease the person asks for, or limit how much.
- Take back access already given, or undo a request the game's AI answered before the LLM's no was
  set.
- Answer peace proposals, foreign manpower, expeditionary forces, volunteers and market access this
  way. Peace is left out on purpose; the rest are not laid out here.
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
