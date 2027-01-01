"""The team's command-line words and its hooks into a responder process (docs/team-play.md).

``play-ai --team`` and ``baked --team`` pass through here, so cli.py holds only the calls. Without
the option nothing below runs.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from .crew import TURNS_PER_MONTH, Crew
from .gate import HAND_DAYS
from .roster import Roster, parse

_OFF = ("", "none", "off", "no")


def add_args(parser, *, session: bool) -> None:
    """The options of ``play-ai`` (``session``) and ``baked``."""
    if session:
        parser.add_argument("--team", action="append", metavar="[TAG=]ROSTER",
                            help="an LLM country run by several models, each with its own areas, "
                                 "under one head: full, or a list (army,air,navy or "
                                 "war=fronts+micro+air,politics); TAG= for one country, else every "
                                 "LLM country (default: one model per country; docs/team-play.md)")
    else:
        parser.add_argument("--team", default=None, metavar="ROSTER",
                            help="this country is run by several models under one head (play-ai --team)")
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
            out[tag] = roster.text()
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


def setup(args, tag: str, say) -> tuple[Roster | None, dict]:
    """``(team, team_options)`` for ``Responder``. A roster that cannot be read is said, and the
    country is run by one model as ever: a typing error must not cost it its player."""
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


def attach(responder, desk, index=None) -> None:
    """After the decision desk is made: its orders pass the team's gate too, and every new save is
    read for what became of the orders."""
    crew: Crew | None = getattr(responder, "crew", None)
    if crew is None:
        return
    from .hands import Hands

    crew.attach_desk(desk)
    crew.save_listeners.append(Hands(crew, days=crew.gate.hand_days,
                                     laws=laws(index) if index is not None else None))


def roles_line(roster: Roster, plan_model: str, chat_model: str, overrides) -> str:
    """``team_army=sonnet team_air=haiku``: said at the start beside the other roles."""
    from .. import role_models as RM

    names = [f"team_{n}" for n in roster.names()]
    if roster.seat == "person":
        names.insert(0, "team_head")
    return " ".join(f"{n}={RM.resolve(n, plan_model, chat_model, overrides)}" for n in names)
