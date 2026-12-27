"""The alert strip's idle research slot (``no_research``), live (#946).

A player sees the research icon light up the day a slot empties. The mod's daily tick logs the
``state`` line (``rslots``: ``amount_research_slots``) and then one ``research`` line per technology
being researched (the generated probe, ``llm_bridge_probe.txt``); the next day's state line closes
the day. When fewer technologies run than there are slots, the model is woken with how many slots
are idle and what is running; when every slot is busy again, the alert clears.

Before this the alert came from the save only (INDEX "N research slot(s) idle", up to a month
late). Own country only.
"""

from __future__ import annotations

import re

_STATE = re.compile(r"LLMB\|v5\|state\|.*?\btag=(?P<tag>[A-Z0-9]{3})\b.*?\|rslots=(?P<n>[^|\s]*)")
_RESEARCH = re.compile(r"LLMB\|v5\|research\|tag=(?P<tag>[A-Z0-9]{3})\|id=(?P<id>[A-Za-z0-9_.\-]+)")
_DAY = re.compile(r"\]\[(\d{3,4})\.(\d{1,2})\.(\d{1,2})")


def _day(line: str) -> str:
    m = _DAY.search(line)
    return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else ""


class Watch:
    """One country's research slots, a day at a time."""

    def __init__(self, tag: str):
        self.tag = (tag or "").upper()
        self.slots: int | None = None       # the open day's slot count
        self.running: list[str] = []         # the open day's research lines
        self.date = ""
        self.idle: bool | None = None        # the last closed day's reading

    def _close(self, A) -> list:
        if self.slots is None:
            return []
        idle = max(self.slots - len(self.running), 0)
        on = idle > 0
        was, self.idle = self.idle, on
        if was == on or (was is None and not on):
            return []
        if on:
            what = ", ".join(self.running) if self.running else "nothing"
            text = (f"Alert strip: Idle research slot: {idle} of {self.slots} research slots have "
                    f"nothing to research (running: {what})")
            return [A.Alert("research_idle", A.WAKE, self.tag, text, self.date, "research_idle|on")]
        return [A.Alert("research_idle", A.WAKE, self.tag,
                        f"Alert strip cleared: Idle research slot (all {self.slots} slots busy)",
                        self.date, "research_idle|off")]

    def feed(self, lines) -> list:
        from . import alerts as A

        out = []
        for line in lines:
            if (m := _STATE.search(line)) is not None and m["tag"] == self.tag:
                out += self._close(A)
                try:
                    self.slots = int(float(m["n"]))
                except ValueError:
                    self.slots = None             # an unexpanded or missing token: no reading
                self.running, self.date = [], _day(line)
            elif (m := _RESEARCH.search(line)) is not None and m["tag"] == self.tag:
                if self.slots is not None and m["id"] not in self.running:
                    self.running.append(m["id"])
        return out


def detect(owner, lines) -> list:
    """The responder's call (``responder.line_alerts``); the watch lives on ``owner``."""
    watch = owner.__dict__.get("_idle_research")
    if watch is None or watch.tag != (owner.tag or "").upper():
        watch = owner.__dict__["_idle_research"] = Watch(owner.tag)
    return watch.feed(lines)
