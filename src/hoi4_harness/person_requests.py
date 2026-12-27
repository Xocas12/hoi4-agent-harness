"""What the LLM's country does about a request a person makes of it (#1028, #1042).

A person plays one country and bargains in the chat; the diplomacy screen is where a promise is
kept. The game's AI answers a person's request for the LLM's country within a game hour, on its
own reasons, and a standing acceptance value (diplo_live) would show on the person's screen, so
none is ever set for them. ``answer_request`` is the LLM's own answer, carried by the diplomacy
screen's own commands (deskcmd.RequestRoute, the command DLL), by one of two routes:

* **the offer** (:data:`COUNTER`): for access, docking, air bases, a pact and a faction, a yes is
  the matching proposal sent from the LLM's side (they want access: we offer it). The person gets
  the game's ordinary proposal and clicks accept. Exact for that one country.
* **the automatic response** (:data:`RESPONSES`): the diplomacy screen's own Auto Responses
  setting of the LLM's country (``CSetAutoDiplomaticResponseCommand``). The engine reads it in the
  moment a request is executed (0x1190fe0 -> 0xda60b0), before the AI's hourly look, whoever runs
  the country, so nothing races. It is kept per kind of request, not per sender: it covers
  everybody who sends that kind while it stands. A no is always this; a yes is, for the kinds with
  no matching offer, for :data:`ACCEPT_MONTHS` monthly saves.

What each costs the truth of a promise is in :data:`LIMITS`, and the chat is told
(:func:`deals_text`). Evidence: docs/person-requests.md.
"""

from __future__ import annotations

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

#: What stays out of the LLM's hands with a person's request, said where a promise is made.
LIMITS = (
    "A no covers every country that sends that kind, not only the person. The person's diplomacy "
    "screen may still say your country will or will not accept: that line is the game AI's guess, "
    "not your answer, and they can send the request anyway. A call to arms the faction's own "
    "rules accept is accepted whatever you say. You cannot pick the amounts of a lend-lease they "
    "ask for, or take back access you already gave.")

#: Countries whose request route is in this process (cli._command_routes): the order compiles
#: only for them.
ROUTED: set[str] = set()
#: ``{our tag: the person's tag}`` where it is known.
PERSON: dict[str, str] = {}

NOT_ROUTED = (
    "answer_request is carried only by the command DLL (the diplomacy screen's own commands), and "
    "this game has no such route (diplomacy=command with --command-dll; its layouts are not "
    "confirmed, so also unproven=diplomacy). A person's request is then answered by the game's AI "
    "on its own reasons: promise nothing about it")


def problem(args: dict, tag: str) -> str | None:
    """Why ``args`` is not an answer ``tag`` can give, or None."""
    country = str(args.get("country") or "").strip().upper()
    request, answer = str(args.get("request") or ""), str(args.get("answer") or "")
    if request not in REQUESTS:
        return f"request is one of {', '.join(REQUESTS)}, got {request!r}"
    if answer not in ANSWERS:
        return f"answer is one of {', '.join(ANSWERS)}, got {answer!r}"
    if not (len(country) == 3 and country.isalnum() and country[0].isalpha()):
        return f"country {args.get('country')!r} is not a country tag"
    if country == tag.upper():
        return "the country is your own"
    person = PERSON.get(tag.upper())
    if person and country != person:
        return (f"{country} is run by the game's AI, not the person ({person}): diplomacy_steer "
                "answers its requests exactly, for that country alone")
    return None


@hooks.order(
    ORDER,
    "Keep your word to the person on the diplomacy screen: your answer to a kind of request they "
    "make of you, through the game's own commands (DLL). accept: for access, docking, air bases, "
    "a pact or a place in your faction your country sends them the matching proposal now, and they "
    "accept it in the game's usual window (they need not ask); for their invitation into their "
    "faction, a call to arms, lend-lease, a licence or state control your country says yes the "
    "moment they ask, and to anyone else who asks the same, "
    f"for about {ACCEPT_MONTHS - 1} to {ACCEPT_MONTHS} months or until you say stop. refuse: "
    "your country says no the moment "
    "such a request arrives, from anyone, until you accept or say stop; set it before they ask, "
    "because a request already sent is answered by the game's AI within the hour. stop: back to "
    "the game's AI. " + LIMITS + " Requests: "
    + "; ".join(f"{k} ({v})" for k, v in REQUESTS.items()) + ".",
    {"type": "object", "properties": {
        "country": {"type": "string", "description": "The person's country tag."},
        "request": {"type": "string", "enum": list(REQUESTS)},
        "answer": {"type": "string", "enum": list(ANSWERS)}},
     "required": ["country", "request", "answer"]})
def answer_request(args: dict, tag: str, index) -> list[str]:
    if tag.upper() not in ROUTED:
        raise hooks.OrderError(NOT_ROUTED)
    why = problem(args, tag)
    if why:
        raise hooks.OrderError(why)
    # the order goes by command (deskcmd.RequestRoute); in a plan the game reads it only logs
    from .diplo_live import marker

    return [marker(ORDER, {k: args.get(k) for k in ("country", "request", "answer")})]


# --- what the chat is told ----------------------------------------------------------------------

_BY_OFFER = ("military access, docking rights, air bases, a non-aggression pact, a place in your "
             "faction")
_BY_ASKING = ("their invitation into their faction, a call to arms, lend-lease, a production licence, "
              "state control")


def deals_text(routed: bool) -> str:
    """The chat's paragraph on requests the person makes: which promises hold in this game."""
    if routed:
        return (
            "What the person asks of you on the diplomacy screen: talk alone changes nothing there; "
            "the order answer_request does. A yes you can keep: " + _BY_OFFER + " (your country "
            "sends them the proposal and they accept it: tell them to look for it); " + _BY_ASKING
            + " (tell them to send the request, your country will say yes). A no you can keep: "
            "refuse any of these, before they ask. " + LIMITS + " In a turn that takes rules, put "
            "answer_request in this same answer (when always); otherwise set wants_plan_change "
            "and promise it as something coming, not done. Until you are told the order went "
            "through, don't say it is done.")
    return (
        "What the person asks of you on the diplomacy screen (access, docking, air bases, a call to "
        "arms, lend-lease, a pact, a faction): in this game the game's AI answers for your country "
        "on its own reasons, and you cannot make it say yes or no. Say what you want and that you "
        "can't guarantee it; never promise that a request of theirs will be accepted or refused.")
