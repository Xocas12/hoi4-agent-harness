"""Proactive alerts: what should wake the model, from one build of the world tree to the next.

A detector is ``fn(prev_ctx, ctx) -> list[Alert]``: it compares two contexts (world_file
.PageContext: tag, player, save text, own world, public world, live front, intel ledger, fog) and
says what changed that a player would want to hear about now. Tracks register their own
(breakthrough, pocket forming, convoy losses, air superiority lost, operative captured, MIO /
balance-of-power thresholds ...) with :func:`register_detector`; this module holds the shared
ones about the tree itself (a source gone quiet, a stale ledger, a save fact the log
contradicts, an intel bucket line the ledger disagrees with, the fog table unreadable).

Track 3 calls :func:`run` after each build and wakes the model on ``severity >= 2``, debounced by
``key`` (:class:`Debounce`).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

#: Severity: 1 note (in INDEX only), 2 wake the model, 3 wake it now (an emergency).
NOTE, WAKE, URGENT = 1, 2, 3


@dataclass(frozen=True)
class Alert:
    kind: str            # "stale_log", "breakthrough", ...
    severity: int        # 1-3
    tag: str             # the country it is about ("" for the tree itself)
    text: str            # one line a person would read
    game_date: str       # ISO date it is true as of
    key: str = ""        # what makes two alerts "the same" for debouncing; default kind|tag
    #: The alert is about the country itself (its war, its state, its capitulation), not about an
    #: ally or a third country: what ``pause=own`` holds the clock for (pausing.py, #854).
    own: bool = True

    @property
    def ident(self) -> str:
        return self.key or f"{self.kind}|{self.tag}"

    def line(self) -> str:
        mark = {URGENT: "!! ", WAKE: "! "}.get(self.severity, "")
        return f"{mark}{self.text} ({self.game_date})" if self.game_date else f"{mark}{self.text}"


Detector = Callable[[object, object], list[Alert]]

_lock = threading.RLock()
_detectors: list[tuple[str, Detector]] = []


def register_detector(fn: Detector, name: str | None = None) -> Detector:
    """Add a detector (idempotent by name). Usable as a decorator."""
    label = name or f"{getattr(fn, '__module__', '?')}.{getattr(fn, '__qualname__', repr(fn))}"
    with _lock:
        _detectors[:] = [(n, f) for n, f in _detectors if n != label]
        _detectors.append((label, fn))
    return fn


def unregister(name: str) -> None:
    with _lock:
        _detectors[:] = [(n, f) for n, f in _detectors if n != name]


def detectors() -> list[str]:
    with _lock:
        return [n for n, _ in _detectors]


def run(prev_ctx, ctx, between: Callable[[], object] | None = None,
        took: Callable[[str, float, float], object] | None = None) -> list[Alert]:
    """Every detector over (prev, now), most severe first. A detector that raises costs only
    itself: it becomes a severity-1 alert naming it. ``between`` is called after each detector
    (the tree's build hands its heavy turn on there, #1553). ``took(name, seconds, CPU seconds)``
    is told what each detector used (#1642)."""
    with _lock:
        found = list(_detectors)
    out: list[Alert] = []
    for name, fn in found:
        at, used = time.perf_counter(), time.thread_time()
        try:
            got = fn(prev_ctx, ctx) or []
        except Exception as exc:  # noqa: BLE001 - one detector must never cost the others
            got = [Alert("detector_failed", NOTE, "", f"alert detector {name} failed: "
                         f"{type(exc).__name__}: {exc}", getattr(ctx, "date", "") or "", f"fail|{name}")]
        out += [a for a in got if isinstance(a, Alert)]
        if took is not None:
            took(name, time.perf_counter() - at, time.thread_time() - used)
        if between is not None:
            between()
    return sorted(out, key=lambda a: (-a.severity, a.kind, a.tag))


@dataclass
class Debounce:
    """Pass an alert on once per ``key`` per ``seconds`` (wall clock), and again when its
    severity rises: what Track 3 wakes the model with."""

    seconds: float = 600.0
    clock: Callable[[], float] = time.monotonic
    _seen: dict[str, tuple[float, int]] = field(default_factory=dict)

    def wake(self, found: list[Alert], minimum: int = WAKE) -> list[Alert]:
        now = self.clock()
        out = []
        for alert in found:
            if alert.severity < minimum:
                continue
            last = self._seen.get(alert.ident)
            if last is None or now - last[0] >= self.seconds or alert.severity > last[1]:
                self._seen[alert.ident] = (now, alert.severity)
                out.append(alert)
        return out


# --- the tree's own detectors ------------------------------------------------------------------------

#: The own tag silent this many game days (or more) while the log moves on (the real 05-02 vs
#: 05-14 case); the overnight check reads 'within 2 game days', so 2 behind already fires.
SILENT_DAYS = 2
#: A ledger (the save's) older than this many game days.
LEDGER_DAYS = 31


def _days(a: str, b: str) -> int | None:
    from .game_calendar import days_between

    try:
        return days_between(a[:10], b[:10])
    except (TypeError, ValueError):
        return None


def freshness(prev_ctx, ctx) -> list[Alert]:
    """The tree's sources: own lines silent while the log runs, the ledger too old, fog off."""
    out: list[Alert] = []
    if ctx is None:
        return out
    tag = getattr(ctx, "tag", "")
    own = getattr(ctx, "own_log_date", "") or ""
    newest = getattr(ctx, "log_date_any", "") or ""
    today = getattr(ctx, "date", "") or newest
    gap = _days(own, newest) if own and newest else None
    if not own and newest:
        # The log runs (other countries' lines) but this country has never logged: the worst
        # silence, not the absence of one (review of prog/t1-fog-tree).
        out.append(Alert("stale_log", WAKE, tag, f"no log line from your country at all while the "
                         f"game log runs to {newest}: the mod is not writing for you, live "
                         "sections are empty", newest, f"stale_log|{tag}|none"))
    if gap is not None and gap >= SILENT_DAYS:
        out.append(Alert("stale_log", WAKE, tag, f"your country's own log lines stop at {own} while "
                         f"the game log runs to {newest} ({gap} days): live sections are that old",
                         newest, f"stale_log|{tag}|{own}"))
    save = getattr(ctx, "save_date", "") or ""
    age = _days(save, today) if save and today else None
    if age is not None and age > LEDGER_DAYS:
        out.append(Alert("stale_ledger", NOTE, tag, f"the intel ledger is from the save of {save}, "
                         f"{age} days old", today, f"stale_ledger|{tag}|{save}"))
    fog = getattr(ctx, "fog", None)
    status = fog.status() if fog is not None and hasattr(fog, "status") else ""
    if status:
        out.append(Alert("fog_unreadable", WAKE, tag, f"the game's intel table could not be read "
                         f"({status}): every foreign number shows ???", today, "fog_unreadable"))
    for kind, text in getattr(ctx, "problems", []) or []:
        out.append(Alert(f"{kind}_problem", NOTE, tag, text, today, f"{kind}|{text[:60]}"))
    return out


def contradictions(prev_ctx, ctx) -> list[Alert]:
    """A save fact the newer log contradicts (a war the log has ended or begun since)."""
    out: list[Alert] = []
    for text in getattr(ctx, "contradictions", []) or []:
        out.append(Alert("save_contradicted", NOTE, getattr(ctx, "tag", ""), text,
                         getattr(ctx, "date", "") or "", f"contra|{text[:80]}"))
    return out


register_detector(freshness, "alerts.freshness")
register_detector(contradictions, "alerts.contradictions")
