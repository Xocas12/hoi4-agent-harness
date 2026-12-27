"""The alert strip's "Diplomatic actions can't progress" (``paused_diplomatic_actions``) (A42).

A human sees it when political power has run out while relation actions are running ("Some of
your diplomatic actions can't progress because you lack Political Power ... Affected relations:"),
with the countries named. Here:

* political power, live: the daily ``state`` line's ``pp`` (llm_bridge_telemetry.txt);
* the relation actions the country runs: the newest save's ``improve_relation={ first=ME
  second=X start_date=... }`` entries (no trigger says an improve-relations action is running,
  so the list is as old as the save, and the line says which save).

Under 1 political power with at least one action running wakes the model once; political power
back, or no action left in a newer save, clears it. An unexpanded ``pp`` token is no reading.
"""

from __future__ import annotations

import re
from pathlib import Path

_STATE = re.compile(r"LLMB\|v5\|state\|.*?\btag=(?P<tag>[A-Z0-9]{3})\|pp=(?P<pp>[^|\s]*)")
_DAY = re.compile(r"\]\[(\d{3,4})\.(\d{1,2})\.(\d{1,2})")
_IMPROVE = re.compile(r'improve_relation=\{\s*first="(?P<a>[A-Z0-9]{3})"\s*second="(?P<b>[A-Z0-9]{3})"')
_SAVE_DATE = re.compile(r'(?m)^date="(\d+)\.(\d+)\.(\d+)')
LOW = 1.0
_CACHE: dict[tuple, tuple[str, list[str]]] = {}


def running(text: str, tag: str) -> list[str]:
    """The countries ``tag`` is improving relations with, in the save's order, once each."""
    out: list[str] = []
    for m in _IMPROVE.finditer(text):
        if m["a"] == tag and m["b"] not in out:
            out.append(m["b"])
    return out


def from_save(path: Path | None, tag: str) -> tuple[str, list[str]]:
    """``(save date, targets)`` of the newest save, read once per file version."""
    if path is None:
        return "", []
    try:
        st = Path(path).stat()
    except OSError:
        return "", []
    key = (str(path), st.st_mtime, st.st_size, tag)
    held = _CACHE.get(key)
    if held is None:
        from .adapters import savegame as sg

        try:
            text = sg.read_text(Path(path))
        except (OSError, ValueError):
            return "", []
        d = _SAVE_DATE.search(text)
        date = f"{int(d[1]):04d}-{int(d[2]):02d}-{int(d[3]):02d}" if d else ""
        held = (date, running(text, tag))
        _CACHE.clear()
        _CACHE[key] = held
    return held


class Watch:
    def __init__(self, tag: str):
        self.tag = (tag or "").upper()
        self.on = False

    def feed(self, lines, save_path) -> list:
        """``save_path``: the newest save, or a callable that finds it (called only when needed)."""
        from . import alerts as A

        out = []
        for line in lines:
            m = _STATE.search(line)
            if m is None or m["tag"] != self.tag:
                continue
            try:
                pp = float(m["pp"])
            except ValueError:
                continue                         # [?llmb_pp]: no reading
            day = _DAY.search(line)
            date = f"{int(day[1]):04d}-{int(day[2]):02d}-{int(day[3]):02d}" if day else ""
            if pp < LOW or self.on:
                path = save_path() if callable(save_path) else save_path
                saved, targets = from_save(path, self.tag)
            else:
                saved, targets = "", []
            now = pp < LOW and bool(targets)
            if now and not self.on:
                out.append(A.Alert(
                    "diplo_paused", A.WAKE, self.tag,
                    f"Alert strip: Diplomatic actions can't progress: political power is {pp:.0f} and "
                    f"you are improving relations with {', '.join(targets)} (as the save of {saved} "
                    "lists them). Cancel them, or they keep holding back your political power gain",
                    date, "diplo_paused|on"))
            elif self.on and not now:
                out.append(A.Alert("diplo_paused", A.WAKE, self.tag,
                                   "Alert strip cleared: Diplomatic actions can progress again "
                                   + (f"(political power {pp:.0f})" if pp >= LOW
                                      else "(no improve-relations action left in the newest save)"),
                                   date, "diplo_paused|off"))
            self.on = now
        return out


def detect(owner, lines) -> list:
    """The responder's call (``responder.line_alerts``); the watch lives on ``owner``."""
    watch = owner.__dict__.get("_diplo_paused")
    if watch is None or watch.tag != (owner.tag or "").upper():
        watch = owner.__dict__["_diplo_paused"] = Watch(owner.tag)
    def save():
        getter = getattr(owner, "_save", None)
        try:
            return getter() if callable(getter) else None
        except Exception:  # noqa: BLE001 - no save: no list, no alert
            return None

    return watch.feed(lines, save)
