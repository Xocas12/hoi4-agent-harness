"""``send_request``: the LLM's country sends a request on the diplomacy screen itself (#1401).

``set_ai_directive ask_military_access`` and its like only lean the game's AI towards asking; in a
live game five countries had it for 18 days and none asked. This order posts the command the
screen's button posts (``CDiplomaticActionCommand``), so the request goes out now and the other
country answers it. The engine's own validity check decides whether it may be sent. Before it, a
save asked for now is read for two things that check was not seen to cover: a request of that kind
still waiting for their answer, and the day between two requests to one country
(``NDiplomacy.DIPLOMACY_HOURS_BETWEEN_REQUESTS``; the sender's ``last_send_diplomat`` toward a
country is the hour the next one may go, 0x719a20).

A kind is offered only while its action's layout may be posted: its own ``status`` in
cmd_layouts.json, confirmed or static with ``unproven=diplomacy``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from . import cmdchannel, deskcmd, hooks, person_requests

ORDER = "send_request"
#: request -> what it is, from the sender's side.
KINDS: dict[str, str] = {
    "military_access": "you ask to cross their land",
    "docking_rights": "you ask to use their ports",
    "air_base_access": "you ask to base planes in their air bases",
    "offer_docking_rights": "you offer them your ports",
    "offer_air_base_access": "you offer them your air bases",
    "join_faction": "you ask to join their faction, and its wars with it",
}
#: Countries whose route is in this process (cli._command_routes).
ROUTED: set[str] = set()
NOT_ROUTED = ("send_request is carried only by the command DLL (the diplomacy screen's own command), "
              "and this game has no such route (diplomacy=command with --command-dll)")


def problem(args: dict, tag: str) -> str | None:
    """Why ``args`` is not a request ``tag`` can send, or None."""
    country = str(args.get("country") or "").strip().upper()
    if args.get("request") not in KINDS:
        return f"request is one of {', '.join(KINDS)}, got {args.get('request')!r}"
    if not (len(country) == 3 and country.isalnum() and country[0].isalpha()):
        return f"country {args.get('country')!r} is not a country tag"
    if country == tag.upper():
        return "the country is your own"
    return None


@hooks.order(
    ORDER,
    "Send another country a request now, as the diplomacy screen's button does, through the game's "
    "own command (DLL). They decide, and may refuse or let it lapse; the screen's conditions apply, "
    "and one request a day may go to the same country. The reply says whether it was sent or why "
    "not; you are told later what became of it. look view=likely_answers id=TAG shows beforehand "
    "what the game's AI would answer for them and why. Requests: "
    + "; ".join(f"{k} ({v})" for k, v in KINDS.items()) + ".",
    {"type": "object", "properties": {
        "country": {"type": "string", "description": "The tag of the country to ask."},
        "request": {"type": "string", "enum": list(KINDS)}},
     "required": ["country", "request"]})
def send_request(args: dict, tag: str, index) -> list[str]:
    if tag.upper() not in ROUTED:
        raise hooks.OrderError(NOT_ROUTED)
    why = problem(args, tag)
    if why:
        raise hooks.OrderError(why)
    # the order goes by command (SendRoute); in a plan the game reads it only logs
    from .diplo_live import marker

    return [marker(ORDER, {k: args[k] for k in ("country", "request")})]


def _hour(date) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", str(date or ""))[:4])


def blocked(text: str, tag: str, country: str, request: str) -> str | None:
    """Why ``tag`` cannot send ``request`` to ``country`` yet, as this save shows it."""
    from . import dlc_page

    if any(r.kind == request and r.sender.strip('"') == tag
           for r in person_requests.incoming(text, country)):
        return f"your {request} request still waits for {country}'s answer"
    relation = (((dlc_page.own_block(text, tag).get("diplomacy") or {}).get("active_relations") or {})
                .get(country) or {})
    free = _hour(relation.get("last_send_diplomat")) if isinstance(relation, dict) else ()
    head = re.search(r'(?m)^date="?([\d.]+)', text[:4096])
    now = _hour(head[1]) if head else ()
    if free and now and now < free:
        return (f"you sent {country} a request within the last day; the next one may go from "
                + ".".join(map(str, free)))
    return None


class SendRoute(deskcmd._Route):
    """``route(order, rule) -> Delivered`` for ``send_request`` (baked.Delivery.command_routes)."""

    kind = "diplomacy"
    needed = (deskcmd.SAVE,)
    #: the :class:`sent_requests.SentRequests` that follows what this route sends (#1475)
    ledger = None

    _stamp, _save = deskcmd.EventRoute._stamp, deskcmd.EventRoute._save

    def __init__(self, tag: str, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], *,
                 save_wait_s: float = deskcmd.SAVE_WAIT_S, **kw):
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.autosave, self.save_wait_s = Path(autosave), save_wait_s

    def waits(self, country: str, request: str) -> str | None:
        """Why ``request`` cannot go to ``country`` yet, from a save asked for now; NotNow without
        one. For deskcmd.DiplomacyRoute's sends as well (#1474)."""
        return blocked(self.save_now(), self.tag, country, request)

    def save_now(self) -> str:
        """The text of a save asked for now; NotNow without one."""
        return self._save(self._ready())

    def _action_ok(self, request: str) -> bool:
        status = cmdchannel.action_status(request, deskcmd.ACTION, layouts=self.layouts)
        return status == "confirmed" or (self.unproven and status == "static")

    def offers(self, kind: str) -> bool:
        return self.usable() and any(self._action_ok(k) for k in KINDS)

    def withheld(self, kind: str) -> dict[str, dict[str, str]]:
        out = {k: cmdchannel.action_off(k, deskcmd.ACTION, layouts=self.layouts)
               for k in KINDS if not self._action_ok(k)}
        return {"request": out} if out else {}

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        args = dict(order.get("arguments") or {})
        why = problem(args, self.tag)
        if order.get("name") != ORDER or why:
            return Delivered("live", False, text=f"{order.get('name')} refused: {why or 'not its route'}")
        country, request = str(args["country"]).strip().upper(), args["request"]
        what = f"{ORDER} {request} to {country}"

        def done(ok: bool, text: str, guard: bool = False):
            self._log(f"requests {self.tag}: {what}: {text}")
            return Delivered("live", ok, guard=guard, text=f"{what}: {text}")
        if not self._action_ok(request):
            return done(False, "not sent: " + self.withheld(ORDER)["request"][request])
        try:
            channel = self._ready()
            me, them = self._index(self.tag), self._index(country)
            why = self.waits(country, request)
            if why:
                return done(False, f"not sent: {why}", guard=True)
            ack = self._post(channel, deskcmd.ACTION, action=request, actor=me, target=them)
        except deskcmd.NotNow as exc:
            return done(False, f"not sent: {exc}", guard=exc.later)
        except Exception as exc:  # noqa: BLE001 - said, and nothing else carries it
            return done(False, f"not sent: {type(exc).__name__}: {exc}")
        if ack.refused:
            return done(False, f"not sent ({ack.refused})")
        if not ack.posted:
            return done(False, "not sent: refused by the game's own check" + cmdchannel.said(ack),
                        guard=True)
        if self.ledger is not None:
            self.ledger.note(country, request)
        return done(True, f"sent; {country} decides" + (", and you are told what became of it"
                                                        if self.ledger is not None else ""))
