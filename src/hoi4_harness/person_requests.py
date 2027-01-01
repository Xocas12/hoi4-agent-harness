"""What the LLM's country does about a request a person makes of it (#1028, #1042, #1294).

A person plays one country and bargains in the chat; the diplomacy screen is where a promise is
kept. Left alone, the game's AI answers a person's request for the LLM's country within a game
hour, on its own reasons, and a standing acceptance value (diplo_live) would show on the person's
screen, so none is ever set for them. ``answer_request`` is the LLM's own answer:

* **the popup's command** (requestcmd.HeldRequestRoute): the DLL holds back the AI's answer to the
  person's requests, the LLM is told what they ask, and its answer to that one request is posted
  as the popup's accept or decline button posts it. Exact, for that request alone.
* **the fallback**, where that hold is not on (deskcmd.RequestRoute): a yes is the matching
  proposal sent from the LLM's side (:data:`COUNTER`), which the person still has to accept; a no,
  and a yes with no matching proposal, is the country's automatic response to that kind
  (:data:`RESPONSES`, ``CSetAutoDiplomaticResponseCommand``), which covers everybody who sends it.

Evidence: docs/person-requests.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import hooks

ORDER = "answer_request"
ANSWERS = ("accept", "refuse", "stop")
#: Monthly saves an automatic acceptance stands (the first may come within days): it takes every
#: request of its kind, whoever sends it, so it does not outlive the deal it was set for.
ACCEPT_MONTHS = 3

#: ``their request -> what it is``, in the engine's names (the save's incoming_diplomatic_action
#: keys), as the model is told.
REQUESTS: dict[str, str] = {
    "military_access": "they want to cross your land",
    "docking_rights": "they want to use your ports",
    "air_base_access": "they want to base planes in your air bases",
    "offer_military_access": "they offer to let you cross their land",
    "offer_docking_rights": "they offer you their ports",
    "offer_air_base_access": "they offer you their air bases",
    "non_aggression_pact": "they want a non-aggression pact",
    "join_faction": "they want to join your faction",
    "offer_join_faction": "they invite you into their faction",
    "call_allies": "they call you into their war",
    "incoming_lend_lease": "they ask you for lend-lease",
    "lend_lease": "they send you lend-lease",
    "request_licensed_production": "they want a production licence from you",
    "ask_for_state_control": "they want control of a state you occupy",
    "give_state_control": "they hand you control of a state they occupy",
}

#: A yes by offer: ``their request -> the action our side sends`` (CDiplomaticActionCommand).
COUNTER: dict[str, str] = {
    "military_access": "offer_military_access",
    "docking_rights": "offer_docking_rights",
    "air_base_access": "offer_air_base_access",
    "offer_military_access": "military_access",
    "offer_docking_rights": "docking_rights",
    "offer_air_base_access": "air_base_access",
    "non_aggression_pact": "non_aggression_pact",
    "join_faction": "offer_join_faction",
}

#: The engine's id of each request kind (``action+8``, set by each action's constructor in
#: 1.20.2.1; docs/person-requests.md lists where), the key of the automatic response.
RESPONSES: dict[str, int] = {
    "military_access": 0x2934, "docking_rights": 0x3AFA, "air_base_access": 0x283A,
    "offer_military_access": 0x2FC8, "offer_docking_rights": 0x3AFB, "offer_air_base_access": 0x2855,
    "non_aggression_pact": 0x2FBC, "join_faction": 0x2FD3, "offer_join_faction": 0x2FD4,
    "call_allies": 0x2FC9, "incoming_lend_lease": 0x36CB, "lend_lease": 0x314A,
    "request_licensed_production": 0x37BF, "ask_for_state_control": 0x35D5,
    "give_state_control": 0x35D6,
}
#: The setting's own word for every kind at once (its token ``all``): it reaches the kinds the
#: screen lists (an action's vtable slot +0xd8).
ALL = 0x2B97
#: Kinds the Auto Responses list leaves out. The engine reads their entry like any other's, and
#: the outcome is the popup's own accept or decline; ``all`` skips them, so they are cleared by name.
NOT_LISTED = ("join_faction", "offer_join_faction")

#: Requests with no order for the answer, and no name on the Auto Responses list's side of this
#: harness (#1329): ``name -> (id, what it is)``. The ids are read as :data:`RESPONSES`' are, and
#: each of these actions asks for an answer (vtable slot +0xd0).
OTHERS: dict[str, tuple[int, str]] = {
    "send_volunteers": (0x3415, "they offer you volunteer divisions for your war"),
    "send_expeditionary_force": (0x33FE, "they offer you divisions to command"),
    "request_foreign_manpower": (0x4ABF, "they ask for manpower for their garrisons"),
    "market_access_rights": (0x3580, "they want access to your market"),
    "peace_proposal": (0x30BA, "they propose a peace"),
    "access_to_licence_production": (0x4B99, "they want access to your licences"),
    "transfer_spy_master": (0x4AC5, "they want to be the faction's spy master in your place"),
    "transfer_head_of_counter_intelligence": (
        0x292C, "they want to be the faction's head of counter intelligence in your place"),
    "transfer_head_of_cryptology": (
        0x292D, "they want to be the faction's head of cryptology in your place"),
    "transfer_head_of_operations": (
        0x2930, "they want to be the faction's head of operations in your place"),
}
#: What each request is, by name.
MEANS = {**REQUESTS, **{k: v[1] for k, v in OTHERS.items()}}

#: The kind of a request by the engine's id, as the DLL reports it.
KINDS = {**{v: k for k, v in RESPONSES.items()}, **{v[0]: k for k, v in OTHERS.items()}}
#: The kinds ``diplomacy_steer`` answers beforehand that are held all the same (#1477): who is in a
#: faction, in a war or in the country, and what it gives away or takes on, is the LLM's to decide as
#: it is a person's (#1487). A standing answer is given at once (requestcmd.HeldRequestRoute.ahead).
#: Left out: ``request_expeditionary_forces``, which the engine accepts by itself (the action's slots
#: +0xd0 false, +0x118 true), so a person is not asked either.
ASKED = ("join_faction", "offer_join_faction", "non_aggression_pact", "call_allies",
         "military_access", "docking_rights", "air_base_access", "offer_military_access",
         "lend_lease", "request_licensed_production", "ask_for_state_control", "give_state_control",
         "request_foreign_manpower", "market_access_rights")
#: ``diplomacy_steer``'s word for a request kind, where it is another.
STEER_NAMES = {"join_faction": "alliance"}
#: :data:`ASKED` in ``diplomacy_steer``'s words.
ASKED_STEER = frozenset(STEER_NAMES.get(kind, kind) for kind in ASKED)
#: The kinds held whoever sends them: those, and the ones the LLM has no order for (#1329).
#: docs/person-requests.md has the whole table.
HELD_KINDS: tuple[int, ...] = (
    *(RESPONSES[k] for k in ASKED if k in RESPONSES),
    *(RESPONSES[k] for k in ("offer_docking_rights", "offer_air_base_access", "incoming_lend_lease")),
    *(v[0] for v in OTHERS.values()))
#: Kinds whose name does not say what is agreed to (which equipment, which state, which war): the
#: LLM sees the contents before any yes, and only these need a save read for it.
TERMS = frozenset({"call_allies", "incoming_lend_lease", "lend_lease", "request_licensed_production",
                   "ask_for_state_control", "give_state_control", "peace_proposal",
                   "access_to_licence_production", "request_foreign_manpower"})

#: What stays out of the LLM's hands with a person's request, said where a promise is made.
LIMITS = (
    "The person's diplomacy screen may still say your country will or will not accept: that line is "
    "the game AI's guess, not your answer, and they can send the request anyway. A call to arms the "
    "faction's own rules accept is accepted whatever you say. You cannot pick the amounts of a "
    "lend-lease they ask for, or take back access you already gave.")

#: Countries whose request route is in this process (cli._command_routes): the order compiles
#: only for them.
ROUTED: set[str] = set()
#: ``{our tag: the person's tag}`` where it is known.
PERSON: dict[str, str] = {}

NOT_ROUTED = (
    "answer_request is carried only by the command DLL (the diplomacy screen's own commands), and "
    "this game has no such route (diplomacy=command with --command-dll). "
    "A person's request is then answered by the game's AI "
    "on its own reasons: promise nothing about it")


def problem(args: dict, tag: str) -> str | None:
    """Why ``args`` is not an answer ``tag`` can give, or None."""
    country = str(args.get("country") or "").strip().upper()
    request, answer = str(args.get("request") or ""), str(args.get("answer") or "")
    if args.get("id") is not None:
        if not str(args["id"]).isdigit():
            return f"id is the number of a request you were told about, got {args['id']!r}"
        if request and request not in MEANS:
            return f"with an id, leave request out or give one of {', '.join(MEANS)}"
    elif request not in REQUESTS:
        return f"request is one of {', '.join(REQUESTS)}, got {request!r}"
    if answer not in ANSWERS:
        return f"answer is one of {', '.join(ANSWERS)}, got {answer!r}"
    if not (len(country) == 3 and country.isalnum() and country[0].isalpha()):
        return f"country {args.get('country')!r} is not a country tag"
    if country == tag.upper():
        return "the country is your own"
    person = PERSON.get(tag.upper())
    if person and country != person and args.get("id") is None:
        return (f"{country} is not the person ({person}): diplomacy_steer answers its requests ahead, "
                "for that country alone; a request of its you were told about is answered by its id")
    return None


@hooks.order(
    ORDER,
    "Your answer to the person on the diplomacy screen, through the game's own commands (DLL). When "
    "they send you a request you are told what they ask, its id and its terms, and it waits for you: "
    "answer with that id, and that one request is accepted or refused as the popup's button does. "
    "The same for what other countries ask when you gave no standing answer with diplomacy_steer (a "
    "faction, a pact, a call to arms, access, lend-lease they send, a licence, state control, garrison "
    "manpower, your market) or cannot give one (they offer ports, "
    "air bases or troops, they ask for lend-lease, access to licences or a faction intelligence post, "
    "they propose a peace): you are told, and answer by the id. "
    "Without an id you answer a kind ahead: refuse is given each time the person sends it, until "
    "you accept or say stop; accept is given to the next one, within about "
    f"{ACCEPT_MONTHS} months, and tell them to send it. A request with contents (a call to arms, "
    "lend-lease, a licence, state control) is always shown to you before a yes. One you leave for "
    "about 25 game days is answered by the game's AI. stop: with an id, the game's AI answers that "
    "request; without, nothing is answered ahead. If your country's requests cannot be held in this "
    "game, the reply says what was done instead (a proposal they still have to accept, or an "
    "automatic answer to everyone). " + LIMITS + " Requests: "
    + "; ".join(f"{k} ({v})" for k, v in REQUESTS.items()) + ".",
    {"type": "object", "properties": {
        "country": {"type": "string", "description": "The country that asks (the person's, without an id)."},
        "id": {"type": "integer", "description": "The waiting request you were told about."},
        "request": {"type": "string", "enum": list(REQUESTS),
                    "description": "The kind of request; needed without an id."},
        "answer": {"type": "string", "enum": list(ANSWERS)}},
     "required": ["country", "answer"]})
def answer_request(args: dict, tag: str, index) -> list[str]:
    if tag.upper() not in ROUTED:
        raise hooks.OrderError(NOT_ROUTED)
    why = problem(args, tag)
    if why:
        raise hooks.OrderError(why)
    # the order goes by command (deskcmd.RequestRoute); in a plan the game reads it only logs
    from .diplo_live import marker

    return [marker(ORDER, {k: args[k] for k in ("country", "id", "request", "answer")
                           if args.get(k) is not None})]


# --- a request that arrived (#1294) ---------------------------------------------------------------


def terms(text: str, tag: str, ident: int) -> tuple[str, str]:
    """``(kind, contents)`` of ``tag``'s incoming request ``ident`` in a text save; '' for what the
    save does not show."""
    from . import dlc_page

    for entry in (dlc_page.own_block(text, tag).get("incoming_diplomatic_action") or {}).values():
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), dict) \
                or str(entry["id"].get("id")) != str(ident):
            continue
        for kind, body in entry.items():
            if kind == "id" or not isinstance(body, dict):
                continue
            goods = dlc_page._eq_list(body.get("equipment"), dlc_page._equipment_names(text))
            rest = _flat({k: v for k, v in body.items() if k not in _PLUMBING
                          and not (goods and k == "equipment")})
            return str(kind), "; ".join([*goods, *rest])[:800]
    return "", ""


@dataclass(frozen=True)
class Incoming:
    """A request that waits for a country's answer, as a save holds it."""
    id: int
    type: int
    kind: str
    sender: str
    date: str


def incoming(text: str, tag: str) -> list[Incoming]:
    """``tag``'s incoming requests in a text save (#1395)."""
    from . import dlc_page

    out = []
    for entry in (dlc_page.own_block(text, tag).get("incoming_diplomatic_action") or {}).values():
        ident = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(ident, dict):
            continue
        for kind, body in entry.items():
            if kind == "id" or not isinstance(body, dict):
                continue
            try:
                out.append(Incoming(int(ident["id"]), int(ident["type"]), str(kind),
                                    str(body.get("actor") or ""), _day(str(body.get("date") or ""))))
            except (KeyError, TypeError, ValueError):
                continue
    return out


def save_date(text: str) -> str:
    """The date in a text save's header, ``YYYY-MM-DD``; '' when it has none."""
    m = re.search(r'(?m)^date="?([\d.]+)', text[:4096])
    return _day(m[1]) if m else ""


def _day(date: str) -> str:
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", date)
    return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else ""


#: Fields of a request in the save that every kind has and that say nothing about its terms.
_PLUMBING = frozenset({
    "show_show_result_message_to_actor", "type", "actor", "original_actor", "recipient",
    "original_recipient", "date", "value", "last_command_date", "envoy", "initiator_matters"})


def _flat(body: dict, under: str = "") -> list[str]:
    out = []
    for key, value in body.items():
        name = f"{under}{key}".replace("_", " ")
        if isinstance(value, dict):
            out += _flat(value, f"{under}{key} ")
        else:
            out.append(f"{name} {value}")
    return out


def asked_text(country: str, ident: int, kind: str, contents: str, until: str, promised: bool, *,
               person: bool = True, checking: bool = False, reading: bool = False) -> str:
    """What the LLM is told when a request waits for its answer. ``checking``: it may have waited
    for days already, and the day it was sent is still being read (#1413).
    ``reading``: so are its terms (#1421)."""
    what = f"{kind} ({MEANS[kind]})" if kind in MEANS else kind or "a request"
    return (country + (" (the person)" if person else "")
            + f" sent you a request on the diplomacy screen: {what}."
            + (f" Terms: {contents}." if contents else
               " Its terms are being read and you are told them next: you can refuse now, and accept "
               "once you have them." if reading else "")
            + (" You said yes to this ahead; look at the terms and answer." if promised else "")
            + f" It waits for you: answer_request country {country} id {ident}, accept or refuse"
            + (", soon: it may have waited for days already, and the day it was sent is being checked"
               if checking else f", before {until}" if until else ", soon")
            + ". After that the game's AI answers it.")


# --- what the chat is told ----------------------------------------------------------------------


def deals_text(routed: bool) -> str:
    """The chat's paragraph on requests the person makes: which promises hold in this game."""
    if routed:
        return (
            "What the person asks of you on the diplomacy screen: talk alone changes nothing there; "
            "the order answer_request does. When they send a request you are told, and your answer to "
            "it is the game's answer. A yes or a no you can keep ahead of time, for the person alone: "
            "military access, docking rights, air bases, a pact, a faction place (say yes with "
            "answer_request and tell them to send the request). For a call to arms, lend-lease, a "
            "licence or state control you see the terms first, so promise to look, or promise a no. "
            + LIMITS + " In a turn that takes rules, put "
            "answer_request in this same answer (when always); otherwise set wants_plan_change "
            "and promise it as something coming, not done. Until you are told the order went "
            "through, don't say it is done.")
    return (
        "What the person asks of you on the diplomacy screen (access, docking, air bases, a call to "
        "arms, lend-lease, a pact, a faction): in this game the game's AI answers for your country "
        "on its own reasons, and you cannot make it say yes or no. Say what you want and that you "
        "can't guarantee it; never promise that a request of theirs will be accepted or refused.")
