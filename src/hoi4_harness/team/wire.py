"""The team's command-line words and its hooks into a responder process (docs/team-play.md).

``play-ai --team`` and ``baked --team`` pass through here, so cli.py holds only the calls. Without
the option nothing below runs.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable

from . import seat
from .crew import TURNS_PER_MONTH, Crew
from .gate import HAND_DAYS
from .roster import PERSON, Roster, parse

_OFF = ("", "none", "off", "no")
#: The countries whose harness processes post through the game's one command DLL: play-ai names them
#: when the person's own country is among them, which no ``--llm-tags`` does.
COUNTRIES_ENV = "HOI4_DLL_COUNTRIES"


def add_args(parser, *, session: bool) -> None:
    """The options of ``play-ai`` (``session``) and ``baked``."""
    if session:
        parser.add_argument("--team", action="append", metavar="[TAG=]ROSTER",
                            help="an LLM country run by several models, each with its own areas, "
                                 "under one head: standard (war, diplomat, economy), full (six "
                                 "specialists), or a list (army,air,navy or "
                                 "war=fronts+micro+air,politics); TAG= for one country, else every "
                                 "LLM country (default: one model per country; docs/team-play.md)")
    else:
        parser.add_argument("--team", default=None, metavar="ROSTER",
                            help="this country is run by several models under one head (play-ai --team)")
    parser.add_argument("--delegate", default=None, metavar="ROSTER",
                        help="parts of your own country a model runs for you: standard (air, navy, "
                             "intelligence and economy, as far as they are available), or air, navy, "
                             "intelligence, politics, economy, army, or name=area+area; you keep the "
                             "rest and can take any of it back while you play (hoi4-harness "
                             "team --areas lists what is available)" if session else
                             "TAG is played by a person, who handed these parts of it to models "
                             "(play-ai --delegate)")
    parser.add_argument("--team-turns", dest="team_turns", type=_count, default=None, metavar="N",
                        help="ordinary turns of a country's specialists in a game month, all together; "
                             "urgent news and requests come on top "
                             f"({TURNS_PER_MONTH})")
    parser.add_argument("--hand-days", dest="hand_days", type=_count, default=None, metavar="DAYS",
                        help="in your own country: how many game days a model leaves alone what you "
                             f"changed yourself in its area ({HAND_DAYS})")


def _count(text: str) -> int:
    n = int(text)
    if n < 0:
        raise ValueError("a number of 0 or more")
    return n


def teams(values: Iterable[str] | None, ais: Iterable[str]) -> dict[str, str]:
    """``play-ai --team`` -> ``{tag: roster text}``. A tag is one of ``ais``: ``war=fronts+air``
    is a member. A country's own entry wins over the one for all. ValueError in plain words."""
    ais = [t.upper() for t in ais]
    every, own = None, {}
    for value in values or []:
        head, sep, rest = str(value).partition("=")
        tag = head.strip().upper()
        if sep and tag in ais:
            own[tag] = rest
        else:
            every = str(value)
    out = {}
    for tag in ais:
        spec = own.get(tag, every)
        roster = parse(spec) if spec is not None else None
        if roster is not None:
            out[tag] = roster.spec()
    return out


def options(args) -> dict:
    """The crew's settings from the command line."""
    turns, days = getattr(args, "team_turns", None), getattr(args, "hand_days", None)
    return {"turns_per_month": TURNS_PER_MONTH if turns is None else turns,
            "hand_days": HAND_DAYS if days is None else days}


def passed_on(args) -> list[str]:
    """What ``play-ai`` was told of :func:`options`, for each responder's command line."""
    out: list[str] = []
    for flag, value in (("--team-turns", getattr(args, "team_turns", None)),
                        ("--hand-days", getattr(args, "hand_days", None))):
        if value is not None:
            out += [flag, str(value)]
    return out


def laws(index) -> Callable[[], dict[str, list[str]]]:
    """law id -> every law of its group, from the game files (read at the first use)."""
    def read() -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for rows in (index.mod_context().ideas().get("laws") or {}).values():
            ids = [str(r["id"]) for r in rows if isinstance(r, dict) and r.get("id")]
            out.update({i: ids for i in ids})
        return out

    return read


def delegates(spec: str | None, profile, dll: bool, say=print) -> str:
    """``play-ai --delegate`` -> the roster text, "" for none. A standard member (``air``) gets what
    of its areas can run in this game, and the rest is said. ValueError: what cannot be handed over,
    in plain words, or a roster that cannot be read."""
    roster = parse(spec, PERSON)
    if roster is None:
        return ""
    named = {p.partition("=")[0].strip().lower() for p in str(spec).split(",") if "=" in p}
    left, wrong = seat.fit(roster, named, seat.profile_for(profile), dll)
    if wrong:
        raise ValueError("\n".join(["these parts cannot be handed to a model:", *wrong]))
    for line in left:
        say(f"Yours to run: {line}")
    return roster.spec()


def dll_countries(tags: Iterable[str]) -> set[str]:
    """``tags`` and the countries :data:`COUNTRIES_ENV` names."""
    more = os.environ.get(COUNTRIES_ENV, "").split(",")
    return {t.strip().upper() for t in [*tags, *more] if t and t.strip()}


def seated(args) -> bool:
    """Is this the process of a country a person plays?"""
    return str(getattr(args, "delegate", None) or "").strip().lower() not in _OFF


def take_seat(args, profile):
    """Before anything is made for such a country: its own control profile, never the clock."""
    args.clock = "player"
    args._profile = seat.profile_for(profile)
    return args._profile


def _seat_setup(args, tag: str, say, dll: bool) -> tuple[Roster, dict]:
    profile = args._profile
    roster = parse(args.delegate, PERSON)
    left, wrong = seat.fit(roster, (), profile, dll)
    for line in left + wrong:
        say(f"team: {line}")
    say(f"team: a person plays {tag}; models run: "
        + ("; ".join(f"{m.name} ({', '.join(m.areas)})" for m in roster.members.values()) or "nothing"))
    return roster, {**options(args), "areas_refused": seat.refused(profile, dll),
                    "seat_refusal": seat.kind_refusal}


def setup(args, tag: str, say, dll: bool = False) -> tuple[Roster | None, dict]:
    """``(team, team_options)`` for ``Responder``. A roster that cannot be read is said, and the
    country is run by one model as ever: a typing error must not cost it its player."""
    if seated(args):
        return _seat_setup(args, tag, say, dll)
    spec = getattr(args, "team", None)
    if str(spec or "").strip().lower() in _OFF:
        return None, {}
    try:
        roster = parse(spec)
    except ValueError as exc:
        say(f"team: {exc}; one model runs {tag}")
        return None, {}
    more = options(args)
    say(f"team: {tag} is run by {len(roster.members)} models and a head, at most "
        f"{more['turns_per_month']} ordinary turns of theirs a game month")
    for line in roster.words().splitlines():
        say(f"team: {line[2:]}")
    if not getattr(args, "live_channel", False):
        say("team: without the live channel their orders wait for the next launch")
    return roster, more


def responder_class(args, base):
    if not seated(args):
        return base
    from .person import SeatResponder

    return SeatResponder


def desk_settings(args, settings: dict) -> dict:
    """What the decision desk starts with: in a person's country nothing is asked before the crew
    has said whose each area is (:func:`attach`)."""
    from ..decisions import GAME_AI

    return dict.fromkeys(settings, GAME_AI) if seated(args) else settings


def no_steering(args, delivery) -> None:
    """In a person's country: a command route's second half, steering the game's AI the same way,
    is not posted. Before the routes are made, which keep the function."""
    if not seated(args):
        return
    from ..baked import Delivered

    send = delivery.deliver_mod

    def deliver_mod(order, rule=None):
        why = seat.kind_refusal(str((order or {}).get("name")), (order or {}).get("arguments"))
        return Delivered("refused", False, text=why) if why else send(order, rule)

    delivery.deliver_mod = deliver_mod


def plan_route(args, tag: str, delivery, link, autosave, indexes, say) -> None:
    """``army_plan`` (#1383) for a person's armies: the army card's own buttons. In a country the
    game's AI runs, that AI starts its own plans and nothing is added."""
    routes = getattr(delivery, "command_routes", None)
    if not seated(args) or not isinstance(routes, dict):
        return
    from .. import live_routes, plancmd

    named = "fronts" in getattr(args._profile, "unproven", ())
    route = plancmd.PlanRoute(tag, link.channel, autosave, indexes, unproven=named, log=say)
    if not route.usable():
        say("team: starting, stopping and pacing your battle plans has not been proven in a live game: "
            "not offered (unproven=fronts opens it for a test)")
        return
    routes[plancmd.ORDER] = plancmd.ROUTES[tag.upper()] = route
    live_routes.carry_by_command([plancmd.ORDER])
    say("team: army_plan goes through the army card's own commands (start, stop, careful, balanced, rush)")


def _seat_desk(desk) -> dict[str, str]:
    """Who makes each of the desk's choices while its area is a model's: the model where the screen's
    own command carries it, nobody (the person) where only the game's AI could be steered."""
    from ..decisions import GAME_AI, LLM

    def posts(kind: str) -> bool:
        usable = getattr(desk.routes.get(kind), "usable", None)
        return bool(callable(usable) and usable())

    return {kind: LLM if posts(kind) else GAME_AI for kind in desk.settings}


def _no_holds(tag: str) -> None:
    from .. import deskcmd, projectcmd

    if (route := projectcmd.ROUTES.get(tag.upper())) is not None:
        route.no_ai = True
    for book in (deskcmd.RAID_HOLDS, deskcmd.REQUEST_HOLDS, deskcmd.AI_FILTERS):
        book.pop(tag.upper(), None)


def attach(responder, desk, index=None) -> None:
    """After the decision desk is made: its orders pass the team's gate too, and every new save is
    read for what became of the orders."""
    crew: Crew | None = getattr(responder, "crew", None)
    if crew is None:
        return
    from .hands import Hands

    person = crew.roster.seat == PERSON
    crew.attach_desk(desk, _seat_desk(desk) if person and desk is not None else None)
    if person:
        from .staff import Staff

        _no_holds(crew.tag)
        crew.staff = Staff(crew, responder.chat.log, typing=getattr(responder, "typing", None))
    crew.save_listeners.append(Hands(crew, days=crew.gate.hand_days,
                                     laws=laws(index) if index is not None else None))


def member_models(roster: Roster | None, plan_model: str, chat_model: str, overrides) -> dict:
    """``overrides`` with the models the roster itself names (the standard setup's). What the
    person chose with --role-model, for one member or for all of them, wins."""
    from .. import role_models as RM

    out = dict(overrides or {})
    if RM.TEAM in out:
        return out
    for m in roster.members.values() if roster is not None else ():
        if m.model:
            out.setdefault(f"team_{m.name}", plan_model if m.model == "plan" else chat_model)
    return out


def roles_line(roster: Roster, plan_model: str, chat_model: str, overrides) -> str:
    """``team_army=sonnet team_air=haiku``: said at the start beside the other roles."""
    from .. import role_models as RM

    names = [f"team_{n}" for n in roster.names()]
    if roster.seat == "person":
        names.insert(0, "team_head")
    return " ".join(f"{n}={RM.resolve(n, plan_model, chat_model, overrides)}" for n in names)
