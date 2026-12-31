"""What a command route can post in this game, read from cmd_layouts.json (#1248).

A layout posts when its status is ``confirmed``, or when it is ``static`` and its domain is
opted in with ``unproven=<domain>``. The role table's "not confirmed yet" comes from here, and
the tools offered come from each route's own gate (deskcmd._Route.offers), which reads the same
status: a layout flipped to confirmed brings its kind, its actions and its promise text back
with no other edit.
"""
from __future__ import annotations

from pathlib import Path

from . import cmdchannel

GAP = "its command layout is not confirmed yet, so nothing is posted through the DLL"

_CACHE: dict[str, tuple[float, dict]] = {}


def layouts(path: Path | None = None) -> dict:
    """cmd_layouts.json, read again only when the file changes."""
    path = Path(path or cmdchannel.LAYOUTS)
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return cmdchannel.load_layouts(path)
    hit = _CACHE.get(str(path))
    if hit is None or hit[0] != stamp:
        hit = (stamp, cmdchannel.load_layouts(path))
        _CACHE[str(path)] = hit
    return hit[1]


def layout_ok(name: str, unproven: bool, lay: dict | None = None,
              section: str = "commands") -> bool:
    """``name``'s layout may be posted: confirmed, or static with its domain opted in."""
    lay = lay if lay is not None else layouts()
    found = ((lay.get(section) or {}).get(name) or {}).get("status")
    return found == "confirmed" or (bool(unproven) and found == "static")


class _Probe:
    """A stand-in route with only what a route's ``usable`` reads (layouts, unproven, needed,
    _usable), so the gate is the route's own and follows it when it changes."""

    def __init__(self, cls, unproven: bool, lay: dict):
        from .deskcmd import _Route

        self.needed, self.unproven, self.layouts = cls.needed, bool(unproven), lay
        self._usable = _Route._usable.__get__(self)


def _air_navy(domain: str, unproven: bool, lay: dict) -> bool:
    """Air and navy go per action: the domain posts when one action's command may, by
    AirNavyRoute._allowed's rule (a confirmed layout waits while its domain is in
    control_profile.UNPROVEN, unless unproven= opts it in)."""
    from .airnavy_cmd import ACTION_COMMANDS
    from .control_profile import UNPROVEN

    if not unproven and domain in UNPROVEN:
        return False
    commands = lay.get("commands") or {}
    return any(layout_ok(c, unproven, lay) for c in set(ACTION_COMMANDS.values())
               if c and (commands.get(c) or {}).get("domain") == domain)


def _route_class(domain: str):
    from . import deskcmd

    classes = {"events": deskcmd.EventRoute, "diplomacy": deskcmd.DiplomacyRoute,
               "focus": deskcmd.FocusRoute, "doctrines": deskcmd.DoctrineRoute,
               "raids": deskcmd.RaidRoute}
    if domain in classes:
        return classes[domain]
    if domain == "projects":
        from .projectcmd import ProjectRoute
        return ProjectRoute
    if domain == "research":
        from .researchcmd import ResearchRoute
        return ResearchRoute
    if domain == "intelligence":
        from .spycmd import SpyRoute
        return SpyRoute
    if domain == "templates":
        from .templatecmd import TemplateRoute
        return TemplateRoute
    if domain == "trade":
        from .tradecmd import TradeRoute
        return TradeRoute
    return None


def domain_posts(domain: str, unproven: bool, lay: dict | None = None) -> bool | None:
    """Whether the command route of ``domain`` can post in this game, by the route's own
    ``usable`` (air and navy: any action); None when the domain has no command route here."""
    lay = lay if lay is not None else layouts()
    if domain in ("air", "navy"):
        return _air_navy(domain, unproven, lay)
    cls = _route_class(domain)
    if cls is None:
        return None
    return bool(cls.usable(_Probe(cls, unproven, lay)))
