"""The other tracks' interfaces as Track 8 (fronts) codes against them, with local stand-ins.

Track 8 is built in parallel with the tracks that own these interfaces, so each is imported by
name and, when it is not on this branch yet, replaced by a stand-in with the same shape:

* ``fog`` (Track 1, src/hoi4_harness/fog.py): ``show(item, true_value, tag, intel, seed_date) ->
  str`` and ``allowed(item, intel) -> bool``. The stand-in shows "???" for every foreign number,
  never the exact value, as the phase B conventions require.
* ``alerts`` (Track 1, src/hoi4_harness/alerts.py): ``Alert(kind, severity, tag, text,
  game_date, key)`` and ``register_detector(fn)``. The stand-in keeps the detectors in a local
  list so they can still be run (``run_detectors``) and tested.
* ``world_file.register_page(path, render)`` (Track 1). The stand-in keeps the pages in a local
  list (``PAGES``); ``front_page.render_all`` renders them without it.
* ``mb_ops.LiveOp(name, args_schema, effect_body)`` (Track 5). The stand-in is a dataclass with
  the same three fields.

Nothing here decides anything about fronts; it only makes the front modules import cleanly on any
base and keeps the fog rule (never an exact foreign number) when Track 1 is absent.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass, field

#: The fog item names Track 8 passes to fog.show / fog.allowed: Track 1's names (fog.py ITEMS),
#: not the defines'. "divisions" is ARMY_ARMY_COUNT (common/defines/00_defines.lua:4071-4073);
#: an unknown name makes fog.show print "???" even at full intel, so tests/test_front_model.py
#: checks both against fog.rule whenever fog.py is on the branch.
FOG_DIVISIONS = "divisions"
#: Basic template information (ARMY_MIN_INTEL_TO_SHOW_BASIC_TEMPLATE_INFO): whether a division is
#: armoured.
FOG_TEMPLATE = "template_basic"

UNKNOWN = "???"


# --- fog ------------------------------------------------------------------------------------------


class _FallbackFog:
    """Track 1's fog.py is absent: every foreign number is unknown."""

    available = False

    @staticmethod
    def show(item: str, true_value, tag: str, intel, seed_date: str | None) -> str:
        return UNKNOWN

    @staticmethod
    def allowed(item: str, intel) -> bool:
        return False

    @staticmethod
    def ledger(save_text_or_world, me: str) -> dict:
        return {}


def fog_module():
    """Track 1's fog module, or the stand-in that hides every foreign number."""
    try:
        mod = importlib.import_module("hoi4_harness.fog")
    except ImportError:
        return _FallbackFog
    if not callable(getattr(mod, "show", None)):
        return _FallbackFog
    return mod


def fog_show(fog, item: str, true_value, tag: str, intel, seed_date: str | None) -> str:
    """``fog.show`` that never raises: an item the fog does not know reads "???"."""
    fog = fog or fog_module()
    try:
        return str(fog.show(item, true_value, tag, intel, seed_date))
    except Exception:  # noqa: BLE001 - an unknown item or a fog error hides the number
        return UNKNOWN


def fog_allowed(fog, item: str, intel) -> bool:
    fog = fog or fog_module()
    try:
        return bool(fog.allowed(item, intel))
    except Exception:  # noqa: BLE001
        return False


# --- alerts ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _FallbackAlert:
    kind: str
    severity: int
    tag: str
    text: str
    game_date: str | None
    key: str


_LOCAL_DETECTORS: list[Callable] = []


def alert_class():
    try:
        mod = importlib.import_module("hoi4_harness.alerts")
        cls = getattr(mod, "Alert", None)
        if cls is not None:
            return cls
    except ImportError:
        pass
    return _FallbackAlert


def make_alert(kind: str, severity: int, tag: str, text: str, game_date: str | None, key: str):
    cls = alert_class()
    try:
        return cls(kind=kind, severity=severity, tag=tag, text=text, game_date=game_date, key=key)
    except TypeError:
        return _FallbackAlert(kind, severity, tag, text, game_date, key)


def register_detector(fn: Callable) -> Callable:
    """Track 1's ``alerts.register_detector`` when present; always kept locally too, so
    ``run_detectors`` works on any base."""
    if fn not in _LOCAL_DETECTORS:
        _LOCAL_DETECTORS.append(fn)
    try:
        mod = importlib.import_module("hoi4_harness.alerts")
        reg = getattr(mod, "register_detector", None)
        if callable(reg):
            reg(fn)
    except ImportError:
        pass
    return fn


def run_detectors(prev_ctx, ctx) -> list:
    out = []
    for fn in list(_LOCAL_DETECTORS):
        try:
            out.extend(fn(prev_ctx, ctx) or [])
        except Exception:  # noqa: BLE001 - one detector failing must not hide the others
            continue
    return out


# --- world tree pages -----------------------------------------------------------------------------


PAGES: list[tuple[str, Callable]] = []


def register_page(path: str, render: Callable) -> None:
    """Track 1's ``world_file.register_page`` when present; kept locally as well."""
    if not any(p == path for p, _ in PAGES):
        PAGES.append((path, render))
    try:
        mod = importlib.import_module("hoi4_harness.world_file")
        reg = getattr(mod, "register_page", None)
        if callable(reg):
            reg(path, render)
    except ImportError:
        pass


# --- live ops -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _FallbackLiveOp:
    name: str
    args_schema: dict
    effect_body: Callable[[str, dict], str]
    #: Not part of Track 5's interface: a sentence for the tool list and cannot_do.md.
    doc: str = ""
    extra: dict = field(default_factory=dict)


def live_op(name: str, args_schema: dict, effect_body: Callable[[str, dict], str], doc: str = ""):
    try:
        mod = importlib.import_module("hoi4_harness.mb_ops")
        cls = getattr(mod, "LiveOp", None)
        if cls is not None:
            try:
                return cls(name=name, args_schema=args_schema, effect_body=effect_body)
            except TypeError:
                pass
    except ImportError:
        pass
    return _FallbackLiveOp(name, args_schema, effect_body, doc)
