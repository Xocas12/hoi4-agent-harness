"""Our generals wounded, ill, captured or released, and the enemy generals we capture (B31).

A player gets a notification for each (``NOTIFICATION_OUR_GENERAL_WOUNDED`` / ``_SICK`` /
``_CAPTURED`` / ``_RELEASED``, ``NOTIFICATION_WE_CAPTURED_GENERAL``, army_l_english.yml:252-262) and
reads the captured generals window (``unitleaderwindow.gui capturedarmyleaderwindow``).

The mod (``mod/llm_bridge/common/scripted_effects/llm_bridge_generals.txt``) logs once a game day for
a harness country a ``gn`` line per army leader of ours who is wounded, ill or captured, a ``gnby``
line per country holding one of them, ``gncap`` lines for the enemy generals we hold, and ``gnend``.

What reaches the model:

* the notifications as wakes (:class:`Watch`, from ``responder.line_alerts``): a general newly
  wounded, fallen ill or captured, released from captivity, an enemy general newly captured; a
  recovery as a note;
* the captured generals window as view ``captured_generals``.

Own country only: a line of another country is never read. A name the game did not expand
(``[THIS.GetName]`` left literal) is dropped.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from . import hooks

KINDS = ("gn", "gnby", "gncap", "gnend")
#: The conditions a gn line carries, in the order the notifications name them.
CONDITIONS = ("wounded", "sick", "captured")


def _name(raw: str | None) -> str:
    raw = (raw or "").strip()
    return "" if not raw or raw.startswith("[") else raw


@dataclass
class Reading:
    """One day's run of lines, from the first ``gn``/``gnby``/``gncap`` to ``gnend``."""

    date: str = ""
    #: our general's name -> the conditions he is under (wounded, sick, captured)
    ours: dict[str, frozenset[str]] = field(default_factory=dict)
    #: the countries that hold at least one of our generals
    captors: set[str] = field(default_factory=set)
    #: country -> its generals we hold, by name; None when another country holds some of its
    #: generals too, so the mod cannot tell which are ours
    held: dict[str, list[str] | None] = field(default_factory=dict)
    expected: int | None = None
    #: gn lines read (two generals may share a name)
    lines: int = 0


@dataclass
class Runs:
    """Gathers one country's lines into whole readings; ``done`` is the newest complete one."""

    tag: str
    open: Reading | None = None
    done: Reading | None = None

    def feed(self, kind: str, fields: dict[str, str], date: str = "") -> Reading | None:
        if (fields.get("tag") or "").strip().upper() != self.tag:
            return None
        if self.open is None:
            self.open = Reading(date=date)
        run = self.open
        if kind == "gn":
            run.lines += 1
            name = _name(fields.get("name"))
            if name:
                run.ours[name] = frozenset(c for c in CONDITIONS if (fields.get(c) or "").strip() == "1")
        elif kind == "gnby":
            if by := (fields.get("by") or "").strip().upper():
                run.captors.add(by)
        elif kind == "gncap":
            of = (fields.get("of") or "").strip().upper()
            if not of:
                return None
            if (fields.get("shared") or "").strip() == "1":
                run.held[of] = None
            elif (name := _name(fields.get("name"))) and run.held.get(of, []) is not None:
                run.held.setdefault(of, []).append(name)
        elif kind == "gnend":
            try:
                run.expected = int(float(fields.get("n") or ""))
            except ValueError:
                run.expected = None
            self.open = None
            # A run with fewer gn lines than gnend counted lost lines: not a reading to compare.
            if run.expected is not None and run.expected != run.lines:
                return None
            self.done = run
            return run
        return None


def parse(line: str):
    """(kind, fields, date) of a generals line, or None."""
    if "|gn" not in line:
        return None
    from .adapters.logtail import engine_date, parse_line

    try:
        parsed = parse_line(line)
    except ValueError:
        return None
    if parsed is None or parsed[0] not in KINDS:
        return None
    return parsed[0], parsed[1], engine_date(line) or ""


def _captor_text(new_captors: set[str], captors: set[str]) -> str:
    if len(new_captors) == 1:
        return f" by {next(iter(new_captors))}"
    if len(captors) == 1:
        return f" by {next(iter(captors))}"
    if captors:
        return " by one of " + ", ".join(sorted(captors))
    return ""


class Watch:
    """The country's general notifications from its lines: one when a general's state changes."""

    def __init__(self, tag: str):
        self.tag = (tag or "").upper()
        self.runs = Runs(self.tag)
        self.last: Reading | None = None

    def feed(self, lines, date: str = "") -> list:
        from . import alerts as A

        out = []
        for line in lines:
            parsed = parse(line)
            if parsed is None:
                continue
            kind, fields, day = parsed
            reading = self.runs.feed(kind, fields, day or date)
            if reading is not None:
                if self.last is not None:
                    out += self._compare(self.last, reading, A)
                self.last = reading
        return out

    def _alert(self, A, severity: int, name: str, text: str, day: str):
        return A.Alert("generals", severity, self.tag, text, day, f"gn|{name}")

    def _compare(self, was: Reading, now: Reading, A) -> list:
        out, day = [], now.date
        new_captors = now.captors - was.captors
        for name, conds in sorted(now.ours.items()):
            before = was.ours.get(name, frozenset())
            if "captured" in conds and "captured" not in before:
                out.append(self._alert(A, A.WAKE, f"captured|{name}",
                                       f"Notification: our general {name} was captured"
                                       f"{_captor_text(new_captors, now.captors)}: taken prisoner and "
                                       "cannot lead our troops", day))
            if "wounded" in conds and "wounded" not in before:
                out.append(self._alert(A, A.WAKE, f"wounded|{name}",
                                       f"Notification: our general {name} was wounded and is taken to "
                                       "the rear to recover: half skill and no abilities until the wound "
                                       "heals (90 days)", day))
            if "sick" in conds and "sick" not in before:
                out.append(self._alert(A, A.WAKE, f"sick|{name}",
                                       f"Notification: our general {name} has fallen ill: half skill and "
                                       "no abilities until recovered (30 days)", day))
        for name, before in sorted(was.ours.items()):
            conds = now.ours.get(name, frozenset())
            if "captured" in before and "captured" not in conds:
                out.append(self._alert(A, A.WAKE, f"released|{name}",
                                       f"Notification: our general {name} is free: no longer in "
                                       "captivity, back in our ranks and can lead our troops again", day))
            healed = [c for c in ("wounded", "sick") if c in before and c not in conds]
            if healed:
                what = " and ".join("the wound has healed" if c == "wounded" else "recovered from illness"
                                    for c in healed)
                out.append(self._alert(A, A.NOTE, f"healed|{name}", f"Our general {name}: {what}", day))
        for of, names in sorted(now.held.items()):
            old = was.held.get(of, [])
            if names is None:
                if of not in was.held:
                    out.append(self._alert(A, A.WAKE, f"took|{of}",
                                           f"Notification: we captured a {of} general (other countries "
                                           f"hold {of} generals too, so the mod cannot name ours)", day))
                continue
            for name in names:
                if old is not None and name not in old:
                    out.append(self._alert(A, A.WAKE, f"took|{of}|{name}",
                                           f"Notification: {name} has been captured: our forces overran "
                                           f"the {of} commander's division and hold the commander "
                                           "prisoner", day))
        return out


def detect(owner, lines, date: str = "") -> list:
    """The responder's call (``responder.line_alerts``); the watch lives on ``owner``."""
    watch = owner.__dict__.get("_generals_watch")
    if watch is None or watch.tag != (owner.tag or "").upper():
        watch = owner.__dict__["_generals_watch"] = Watch(owner.tag)
    return watch.feed(lines, date)


# --- the captured generals window ------------------------------------------------------------------

_LOCK = threading.Lock()
_STORE: dict[str, Runs] = {}


@hooks.news
def news(line: str, tag: str) -> str | None:
    """Keep the newest reading for the view; says nothing (the wakes come from :func:`detect`)."""
    if "|gn" not in line:
        return None
    parsed = parse(line)
    if parsed is None:
        return None
    me = str(tag).upper()
    with _LOCK:
        _STORE.setdefault(me, Runs(me)).feed(*parsed)
    return None


def window(reading: Reading | None, me: str) -> dict:
    """The captured generals window and the leaders' status, as the model reads it."""
    if reading is None:
        return {"view": "captured_generals", "country": me,
                "note": "no generals line has arrived yet (one comes each game day while the game "
                        "runs with the harness mod)"}
    ours_captured, wounded, sick = [], [], []
    for name, conds in sorted(reading.ours.items()):
        if "captured" in conds:
            ours_captured.append(name)
        if "wounded" in conds:
            wounded.append(name)
        if "sick" in conds:
            sick.append(name)
    held = []
    for of, names in sorted(reading.held.items()):
        held.append(f"{of}: some (other countries hold {of} generals too)" if names is None
                    else f"{of}: " + ", ".join(names))
    out = {"view": "captured_generals", "country": me, "as_of": reading.date,
           "our_generals_captured": ours_captured or "none",
           "held_by": sorted(reading.captors) or "nobody",
           "enemy_generals_we_hold": held or "none",
           "wounded": wounded or "none", "ill": sick or "none",
           "note": "wounded and ill generals lead at half skill and cannot use abilities until they "
                   "recover; a captured general leads nothing until released"}
    return out


@hooks.view("captured_generals", "the captured generals window: our generals held by the enemy and "
                                 "by whom, enemy generals we hold, and our wounded or ill generals, "
                                 "live (daily)")
def captured_generals(ctx: hooks.ViewContext, ident: str | None) -> dict:
    me = str(ctx.tag).upper()
    if ident and len(ident.strip()) == 3 and ident.strip().upper() != me:
        return {"error": "another country's captured generals window is not on your screens"}
    with _LOCK:
        runs = _STORE.get(me)
        reading = runs.done if runs else None
    return window(reading, me)
