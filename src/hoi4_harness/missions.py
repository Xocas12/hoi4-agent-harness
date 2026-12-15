"""Missions running out (#246 item 27).

A mission is a timed decision whose timeout fires its failure effect (Germany's MEFO bills, the
Soviet constitution...). The save's ``decision_status.active_timed_decision`` lists each with
``days`` left and ``state=active`` (checked on 1936-37 saves 11-29: MEFO 166 -> 118 -> 96 days;
a finished one reads ``state=re_enable_cooldown days=0``). The model only ever saw these on
``inspect_world view=research``; one about to fail now says so in the brief and wakes it.
Vanilla names every mission ``*_mission``; other timed decisions have no failure to warn of.
"""

from __future__ import annotations

import re

from .types import GameEvent

#: Days left at which a running mission wakes the model: two scheduled wakes at peace are 60 days
#: apart, so a fortnight is the last useful warning.
WARN_DAYS = 14
#: A mission a national focus ends warns this early: a focus takes 35-70 days, and the one that
#: ends it may not be next (live 12-15: Republican Spain's anarchist uprising, 246 days, ended only
#: by SPR_crush_the_revolution; the model was told "meet its condition" 12 days out and lost three
#: states and 13 divisions to it).
FOCUS_WARN_DAYS = 100

_FOCUS = re.compile(r"has_completed_focus\s*=\s*([A-Za-z0-9_.\-]+)")
_NOT_FOCUS = re.compile(r"NOT\s*=\s*\{\s*has_completed_focus\s*=\s*([A-Za-z0-9_.\-]+)\s*\}")


#: A mission this short whose condition is ``always = no`` is a scripted countdown, not a task.
SHORT_DAYS = 30


def _timeout(body: str) -> int:
    m = re.search(r"days_mission_timeout\s*=\s*(\d+)", body)
    return int(m.group(1)) if m else 10**6


def _block(text: str, start: int) -> str:
    """The text of the ``{ ... }`` block whose opening brace is at or after ``start``."""
    i = text.find("{", start)
    if i < 0:
        return ""
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1:j]
    return text[i + 1:]


def _sub(body: str, key: str) -> str:
    m = re.search(rf"(?<![A-Za-z0-9_]){key}\s*=\s*\{{", body)
    return _block(body, m.start()) if m else ""


def escapes_from_text(text: str, names: set[str]) -> dict[str, list[str]]:
    """Mission -> the national focuses that end it (complete it, cancel it, or hide it when it is
    cancelled once hidden), from a decisions file's text."""
    text = re.sub(r"#[^\n]*", "", text)
    out: dict[str, list[str]] = {}
    for name in names:
        m = re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}\s*=\s*\{{", text)
        if not m:
            continue
        body = _block(text, m.start())
        found: list[str] = []
        available = _sub(body, "available")
        if "always = no" not in re.sub(r"\s+", " ", available):
            found += _FOCUS.findall(available)
        found += _FOCUS.findall(_sub(body, "cancel_trigger"))
        if re.search(r"cancel_if_not_visible\s*=\s*yes", body):
            found += _NOT_FOCUS.findall(_sub(body, "visible"))
        if found:
            out[name] = list(dict.fromkeys(found))
        elif "always = no" in re.sub(r"\s+", " ", available) and _timeout(body) <= SHORT_DAYS:
            # a short scripted mission nothing ends (the civil war's 14-day offensives): no lever.
            # A long one (MEFO bills) keeps its warning: decisions elsewhere may bear on it.
            out[name] = []
    return out


_CACHE: dict[tuple[int, frozenset], dict[str, list[str]]] = {}


def escapes(playset, names) -> dict[str, list[str]]:
    """``escapes_from_text`` over the playset's decision files (later layers win); {} without one."""
    names = frozenset(n for n in names if n)
    if playset is None or not names:
        return {}
    key = (id(playset), names)
    if key not in _CACHE:
        out: dict[str, list[str]] = {}
        try:
            for path in playset.layered("common/decisions", "*.txt"):
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                wanted = {n for n in names if n in text}
                if wanted:
                    out.update(escapes_from_text(text, wanted))
        except Exception:  # noqa: BLE001 - no files: the plain warning
            out = {}
        _CACHE[key] = out
    return _CACHE[key]


_TOOLTIP = re.compile(r"custom_effect_tooltip\s*=\s*([\w.]+)")


def focus_says_from_text(focus_text: str, loc: dict[str, str], focuses) -> dict[str, str]:
    """What each focus's completion reward says in its own tooltips (``custom_effect_tooltip``),
    from a national-focus file's text and the localisation."""
    from .pathchoice import _clean

    text = re.sub(r"#[^\n]*", "", focus_text)
    out: dict[str, str] = {}
    for focus in focuses:
        m = re.search(rf"\bid\s*=\s*{re.escape(focus)}\b", text)
        if not m:
            continue
        start = text.rfind("focus", 0, m.start())
        brace = text.find("{", start)
        body = _block(text, brace) if start >= 0 and brace >= 0 else ""
        said = [_clean(loc[k]) for k in _TOOLTIP.findall(_sub(body, "completion_reward")) if loc.get(k)]
        said = [x for x in said if x and not x.endswith(":")]     # a heading for a list, not news
        if said:
            out[focus] = " ".join(said)
    return out


_SAYS: dict[tuple[int, frozenset], dict[str, str]] = {}


def focus_says(playset, focuses) -> dict[str, str]:
    """``focus_says_from_text`` over the playset's focus files and English localisation. Live 12-15:
    the brief said SPR_crush_the_revolution "ends" the anarchist uprising mission, and its tooltip
    says "The Non-Aligned supporters will start a civil war!": it ends the mission by starting
    the war the mission's failure would start."""
    focuses = frozenset(f for f in focuses if f)
    if playset is None or not focuses:
        return {}
    key = (id(playset), focuses)
    if key not in _SAYS:
        out: dict[str, str] = {}
        try:
            files = [p for p in playset.layered("common/national_focus", "*.txt")]
            keys: set[str] = set()
            texts = []
            for path in files:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                if any(f in text for f in focuses):
                    texts.append(text)
                    keys |= set(_TOOLTIP.findall(text))
            loc: dict[str, str] = {}
            for path in playset.layered("localisation", "*.yml"):
                if "english" not in path.as_posix().lower():
                    continue
                body = path.read_text(encoding="utf-8-sig", errors="replace")
                for k, v in re.findall(r'^\s*([\w.]+):\d*\s*"(.*)"', body, flags=re.M):
                    if k in keys:
                        loc[k] = v
            for text in texts:
                out.update(focus_says_from_text(text, loc, focuses))
        except Exception:  # noqa: BLE001 - without the files the line just does not say it
            out = {}
        _SAYS[key] = out
    return _SAYS[key]


def _escape_words(focuses: list[str], says: dict[str, str] | None = None) -> str:
    words = "completing focus " + " or ".join(focuses) + " ends it"
    said = [f"{f} says: \"{says[f]}\"" for f in focuses if (says or {}).get(f)]
    return words + ("; " + "; ".join(said) if said else "")


def running(decisions: dict | None, save_date: str | None, today: str | None) -> list[tuple[str, int]]:
    """``(decision, days left today)`` for the country's running missions, soonest first."""
    from .world import _days

    if not isinstance(decisions, dict):
        return []
    age = _days(save_date, today) if save_date and today else 0
    age = max(age or 0, 0)
    out = []
    for entry in decisions.get("timed_active") or []:
        name = str(entry.get("decision") or "")
        days = entry.get("days_left")
        if not name.endswith("_mission") or days is None:
            continue
        if entry.get("state", "active") != "active":
            continue
        out.append((name, int(days) - age))
    return sorted(out, key=lambda kv: kv[1])


def brief_lines(missions: list[tuple[str, int]], ends: dict[str, list[str]] | None = None,
                says: dict[str, str] | None = None) -> list[str]:
    if not missions:
        return []
    ends = ends or {}
    bits = [f"{name} {'EXPIRED' if days <= 0 else f'{days} days left'}"
            + (f" ({_escape_words(ends[name], says)})" if ends.get(name)
               else " (nothing you do ends it)" if name in ends else "")
            for name, days in missions[:4]]
    return ["  Missions running (a mission that times out fires its failure effect): "
            + "; ".join(bits)]


def alerts(missions: list[tuple[str, int]], today: str, seen: set[str],
           ends: dict[str, list[str]] | None = None,
           says: dict[str, str] | None = None) -> list[GameEvent]:
    """A critical event per mission at or under ``WARN_DAYS`` (``FOCUS_WARN_DAYS`` when a focus
    ends it), once per mission run."""
    ends = ends or {}
    out = []
    for name, days in missions:
        focus = ends.get(name)
        if name in ends and not focus:
            continue            # no lever: a wake for it is spent on nothing (live 12-15, SPA_*_offensive)
        if days > (FOCUS_WARN_DAYS if focus else WARN_DAYS) or name in seen:
            continue
        seen.add(name)
        warned = [f for f in focus or [] if (says or {}).get(f)]
        if warned:
            # the focus has its own consequence: the model times it, it is not told to rush it
            how = (f"{_escape_words(focus, says)}. Decide when to take it: the focus takes weeks, "
                   "and what it starts is better met with the divisions in place")
        elif focus:
            how = f"{_escape_words(focus)}: put it first in the focus tree now (a focus takes weeks)"
        else:
            how = "meet its condition"
        out.append(GameEvent("mission_expiring",
                             f"Mission {name} times out in {max(days, 0)} days: {how}, or take its "
                             "failure effect (inspect_world view=research)",
                             "critical", today))
    return out
