"""Track 9a's links to the interfaces the other phase-B tracks own (fog, world-tree pages, alerts,
live ops), with a fallback for each one that is not on this branch yet.

The conventions are the program's (C:/dev/hoi4-program, "SHARED CONVENTIONS"):

* ``fog.show(item, true_value, tag, intel, seed_date) -> str`` and ``fog.allowed(item, intel)``
  (Track 1). Without the module, or when it does not know an item, every foreign number shows
  ``???`` and nothing foreign is allowed: never the exact value.
* ``world_file.register_page(path, render)`` with ``render(PageContext) -> str`` (Track 1). The
  pages are kept here too (``PAGES``), so a caller and the tests can render them either way.
* ``alerts.Alert`` and ``alerts.register_detector(fn(prev_ctx, ctx) -> list[Alert])`` (Track 1).
* ``mb_ops.LiveOp(name, args_schema, effect_body)`` (Track 5): each domain module exposes
  ``LIVE_OPS``.

The item names passed to fog are the stems of the 1.20 ``NIntel`` defines they follow
(common/defines/00_defines.lua:4108-4262), e.g. ``NAVY_SHIP_COUNT`` for
``NAVY_SHIP_COUNT_INTEL_MIN/MAX/RANGE_AT_LOWEST_INTEL``; ``FOG_ITEMS`` lists every one used here
with its intel kind, for Track 1's table.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

#: Fog item -> (intel kind, the define lines it follows in 00_defines.lua).
FOG_ITEMS: dict[str, tuple[str, str]] = {
    "NAVY_FLEET_COUNT": ("navy", "00_defines.lua:4108-4110"),
    "NAVY_TASKFORCE_COUNT": ("navy", "00_defines.lua:4112-4114"),
    "NAVY_SHIP_COUNT": ("navy", "00_defines.lua:4116-4118"),
    "NAVY_SHIP_TYPE_COUNT": ("navy", "00_defines.lua:4121-4123 (category types shown from 0.1, :4120)"),
    "NAVY_DEPLOYED_MANPOWER_COUNT": ("navy", "00_defines.lua:4126-4128"),
    "AIR_AIRWING_COUNT": ("air", "00_defines.lua:4132-4134"),
    "AIR_WING_TYPE_COUNT": ("air", "00_defines.lua:4137-4139 (classes shown from 0.3, :4136)"),
    "AIR_DEPLOYED_MANPOWER_COUNT": ("air", "00_defines.lua:4141-4143"),
}

UNKNOWN = "???"


def fog_show(item: str, true_value, tag: str, intel, seed_date: str) -> str:
    """A foreign number as the game shows it at ``intel``; ``???`` when fog cannot say."""
    try:
        from . import fog  # type: ignore[attr-defined]

        out = fog.show(item, true_value, tag, intel, seed_date)
    except Exception:  # noqa: BLE001 - no fog module, or it does not know the item
        return UNKNOWN
    return str(out) if out not in (None, "") else UNKNOWN


def fog_allowed(item: str, intel) -> bool:
    """Whether the game shows ``item`` at all at this intel (False without the fog module)."""
    try:
        from . import fog  # type: ignore[attr-defined]

        return bool(fog.allowed(item, intel))
    except Exception:  # noqa: BLE001
        return False


# --- world tree pages ---------------------------------------------------------------------------


@dataclass
class PageContext:
    """What a page renders from (Track 1's PageContext has the same fields)."""
    tag: str = ""
    player: str = ""
    save_text: str = ""
    world: object = None
    public: object = None
    live: object = None
    intel: dict = field(default_factory=dict)
    fog: object = None
    #: The playset index (region names); not in Track 1's list, read with getattr.
    index: object = None


#: path -> render, every page this track registered (also handed to world_file when it can).
PAGES: dict[str, Callable] = {}


def register_page(path: str, render: Callable) -> None:
    PAGES[path] = render
    try:
        from . import world_file

        hook = getattr(world_file, "register_page", None)
        if hook is not None:
            hook(path, render)
    except Exception:  # noqa: BLE001 - the tree is optional for the page
        pass


# --- alerts -------------------------------------------------------------------------------------


@dataclass
class Alert:
    kind: str
    severity: int
    tag: str
    text: str
    game_date: str = ""
    key: str = ""


#: Detectors registered here when Track 1's alerts module is not on the branch.
DETECTORS: list[Callable] = []


def make_alert(kind: str, severity: int, tag: str, text: str, game_date: str = "", key: str = ""):
    """Track 1's Alert when its module exists, this one otherwise (same fields)."""
    try:
        from . import alerts  # type: ignore[attr-defined]

        return alerts.Alert(kind=kind, severity=severity, tag=tag, text=text, game_date=game_date,
                            key=key or f"{kind}:{tag}:{text}")
    except Exception:  # noqa: BLE001
        return Alert(kind, severity, tag, text, game_date, key or f"{kind}:{tag}:{text}")


def register_detector(fn: Callable) -> Callable:
    DETECTORS.append(fn)
    try:
        from . import alerts  # type: ignore[attr-defined]

        alerts.register_detector(fn)
    except Exception:  # noqa: BLE001
        pass
    return fn


# --- live ops -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class LiveOp:
    """One mailbox opcode a domain offers: ``effect_body(tag, args) -> str`` is country-scope
    script (Track 5's generator turns each argument combination into an if-branch)."""
    name: str
    args_schema: dict
    effect_body: Callable[[str, dict], str]


def live_op(name: str, args_schema: dict, effect_body: Callable[[str, dict], str]):
    try:
        from . import mb_ops  # type: ignore[attr-defined]

        # the order name the op carries (an_air_mission -> air_mission): mb_ops.order_to_op's
        # fallback for an installed op, and the docs (#349)
        return mb_ops.LiveOp(name, args_schema, effect_body, order=name.removeprefix("an_"))
    except Exception:  # noqa: BLE001
        return LiveOp(name, args_schema, effect_body)
