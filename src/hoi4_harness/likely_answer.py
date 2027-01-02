"""Whether another country would agree to a request, and why, before it is sent (#1475).

The diplomacy screen shows a person "they will accept" or "they will not accept" over the send
button, with each reason and its number. ``look view=likely_answers`` gives an LLM country the same:
the command DLL builds the request, never posts it, and asks the engine for the sum and the list the
tooltip prints (cmdchannel.likely_answer).

Like the tooltip it is the game AI's guess. A country a person plays shows none, and a request the
game would not let go shows why instead. One entry is left out: the standing answer another LLM
country gave with ``diplomacy_steer`` works through the sum (diplo_live.DECISIVE), is hidden from a
person's screen on purpose, and is hidden here.
"""

from __future__ import annotations

from collections.abc import Callable

from . import cmdchannel, deskcmd, hooks, send_request
from .diplo_live import DECISIVE

VIEW = "likely_answers"
#: The requests whose answer can be asked for: each has an action layout.
KINDS = (*send_request.KINDS, "offer_military_access", "non_aggression_pact", "offer_join_faction")
#: ``{tag: ask(country, request) -> dict | str}`` (:meth:`AnswerRoute.ask`), filled by
#: cli._command_routes.
ASK: dict[str, Callable] = {}
NONE = ("not available: the command DLL is not in this game, and the answer is read from the game, "
        "never guessed here")
GUESS = ("what the game's AI would answer for them, as the diplomacy screen shows it before "
         "sending; a country that a person or an LLM plays decides for itself and may answer otherwise")


class AnswerRoute(deskcmd._Route):
    kind = "diplomacy"

    def ask(self, country: str, request: str) -> dict | str:
        """cmdchannel.likely_answer_ack without the hidden entry, or why there is none."""
        try:
            recipe = cmdchannel.likely_answer(request, self._index(self.tag), self._index(country.upper()),
                                              layouts=self.layouts, allow_static=self.unproven)
            channel = self.channel()
            if channel is None:
                return "not available: the command DLL is not in the game"
            ack = channel.post_wait(recipe, self.ack_s)
        except (ValueError, KeyError, OSError, cmdchannel.NotReady, deskcmd.NotNow) as exc:
            return f"not available: {exc}"
        if not ack:
            return "not available: no answer from the command DLL yet"
        if ack.refused:
            return f"not available: {ack.refused}"
        got = cmdchannel.likely_answer_ack(ack.line)
        return shown(got) if got else f"not available: the DLL's answer could not be read ({ack.line})"


def shown(got: dict) -> dict:
    """``got`` as a person's screen would have it: without a standing answer's entry."""
    hidden = sum(v for v, factor, _t in got["reasons"] if not factor and abs(v) >= DECISIVE // 2)
    if not hidden:
        return got
    total = got["total"] - hidden
    return {**got, "total": total, "yes": total >= got["need"],
            "reasons": [r for r in got["reasons"] if r[1] or abs(r[0]) < DECISIVE // 2]}


def reasons(got: dict) -> list[str]:
    """Each entry as the tooltip prints it: the number, then the reason; those of 0 left out."""
    return [f"{v:+d}{'%' if factor else ''} {text}".strip() for v, factor, text in got["reasons"] if v]


def text(got: dict | str) -> dict | str:
    """One request's answer for the view."""
    if isinstance(got, str):
        return got
    if not got["can"]:
        return "cannot be sent now" + (f": {got['why']}" if got["why"] else "")
    if got["human"]:
        return "a person plays them and decides"
    return {"likely": "yes" if got["yes"] else "no", "total": got["total"], "needs": got["need"],
            "reasons": reasons(got)}


def why_not(tag: str, country: str, request: str) -> str:
    """The reasons against ``request``, for the line that says it was refused; '' when there are none."""
    ask = ASK.get(tag.upper())
    got = ask(country, request) if ask is not None and request in KINDS else ""
    if not isinstance(got, dict) or not got["can"] or got["human"] or got["yes"]:
        return ""
    return (f"what the game's AI would weigh now ({got['total']}, {got['need']} needed): "
            + "; ".join(reasons(got)))


@hooks.view(VIEW, "before you send a request: whether the game's AI would agree for a country, with each "
                  "reason and its number, as the diplomacy screen shows it; id=TAG for every kind of "
                  "request, id=TAG:request for one")
def likely_answers(ctx: hooks.ViewContext, ident: str | None) -> dict:
    country, _, request = str(ident or "").strip().partition(":")
    country, request = country.strip().upper(), request.strip().lower()
    me = str(ctx.tag or "").upper()
    if not (len(country) == 3 and country.isalnum()) or country == me:
        return {"error": "id is another country's tag, or TAG:request", "requests": list(KINDS)}
    if request and request not in KINDS:
        return {"error": f"request is one of {', '.join(KINDS)}"}
    ask = ASK.get(me)
    if ask is None:
        return {"country": country, "answer": NONE}
    return {"country": country, "note": GUESS,
            "requests": {k: text(ask(country, k)) for k in ([request] if request else KINDS)}}
