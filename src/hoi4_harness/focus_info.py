"""What a national focus gives and costs, read from the focus files, as a player reads the tree.

The focus screen shows each focus's reward, its days, the condition it needs and the focuses it
closes; ``line`` is the one-line form for the plan's reference sheet and ``view`` the screen the
model opens on demand (``focus``: one focus in full, or every focus whose prerequisites are met).

Rewards and conditions are cut from the file text in source order (``raw``): the parsed form
folds repeated keys together, which put an ``else`` after the wrong ``if`` (review 12-16).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import gencache
from .event_steer import _Doc, _flat

DAYS_PER_COST = 7
_CONST = re.compile(r"^\s*@([A-Za-z0-9_]+)\s*=\s*(-?[\d.]+)", re.M)


@dataclass
class Raw:
    """One focus as its file says it: days, reward, the condition to start it, and its bypass."""
    days: int | None
    reward: str
    available: str
    bypass: str


def _cost_days(value: str | None, consts: dict[str, float]) -> int | None:
    if value is None:
        return None
    try:
        cost = consts[value[1:]] if value.startswith("@") else float(value)
    except (KeyError, ValueError):
        return None
    return round(cost * DAYS_PER_COST)


def _inner(doc: _Doc, start: int, end: int, key: str) -> str:
    found = doc.blocks(start, end, key)
    return " ".join(_flat(doc.text[a + 1:b], 2500) for a, b in found)


def _file_raw(path) -> list[tuple[str, Raw]]:
    """One focus file's focuses, in the file's order. A file that cannot be read or cut is
    skipped (``gencache.Skip``)."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        consts = {name: float(v) for name, v in _CONST.findall(text)}
        doc = _Doc(text, strict=False)
    except (OSError, ValueError) as exc:
        raise gencache.Skip(str(path)) from exc
    blocks = []
    for a, b in doc.blocks(0, len(text), "focus_tree"):
        blocks += doc.blocks(a + 1, b, "focus")
    blocks += doc.blocks(0, len(text), "shared_focus")
    found = []
    for a, b in blocks:
        ident = doc.value(a + 1, b, "id")
        if ident:
            found.append((ident, Raw(_cost_days(doc.value(a + 1, b, "cost"), consts),
                                     _inner(doc, a + 1, b, "completion_reward"),
                                     _inner(doc, a + 1, b, "available"),
                                     _inner(doc, a + 1, b, "bypass"))))
    return found


def raw(index) -> dict[str, Raw]:
    """Every focus of the playset's focus files, from the text (a later file of a name wins).

    Each file's focuses are kept in the generated-files cache (#1005): cutting the game's
    10,911 took about 3 s of every responder's first read of a save, and the files are the
    same ones from one start to the next."""
    if index is None or not hasattr(index, "playset"):
        return {}
    cached = getattr(index, "_focus_raw", None)
    if cached is not None:
        return cached
    out: dict[str, Raw] = {}
    files = index.playset.layered("common/national_focus")
    for found in gencache.of_files("focus_raw", files, _file_raw):
        out.update(found)
    try:
        index._focus_raw = out    # on the index: an id() key could be reused by a later index
    except AttributeError:
        pass
    return out


def script(value, limit: int = 1500) -> str:
    """A parsed script block as compact game script: the fallback when the file text is not at
    hand. Repeated keys come out grouped, so an if/else chain may read out of order."""
    out: list[str] = []

    def walk(item) -> None:
        if sum(len(s) for s in out) > limit:
            return
        if isinstance(item, dict):
            for key, val in item.items():
                for one in (val if isinstance(val, list) else [val]):
                    if key == "_items" and not isinstance(one, dict):
                        out.append(str(one))  # a bare token: the parts of ``a > 0``
                    elif isinstance(one, dict):
                        out.append(f"{key} = {{")
                        walk(one)
                        out.append("}")
                    else:
                        out.append(f"{key} = {one}")
        elif item is not None:
            out.append(str(item))

    walk(value)
    text = " ".join(out)
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def days(focus, info: Raw | None = None) -> int | None:
    if info is not None and info.days is not None:
        return info.days
    return None if focus.cost is None else round(focus.cost * DAYS_PER_COST)


def line(focus, name: str | None = None, info: Raw | None = None) -> str:
    """``id (name) <- prerequisites [70d] x other/another (if)``: one focus on the sheet; ``(if)``
    marks a focus with a condition of its own."""
    need = " | ".join("/".join(group) for group in focus.prerequisites)
    d = days(focus, info)
    return (focus.id + (f" ({name})" if name and name != focus.id else "")
            + (f" <- {need}" if need else "") + (f" [{d}d]" if d is not None else "")
            + (" x " + "/".join(focus.exclusive) if focus.exclusive else "")
            + (" (if)" if info is not None and info.available else ""))


def _closed(focuses: dict, done: set[str]) -> set[str]:
    """Focuses an exclusive partner of a taken (or started) focus has closed, both ways."""
    out = set()
    for f in focuses.values():
        if f.id in done:
            out.update(f.exclusive)
        elif any(x in done for x in f.exclusive):
            out.add(f.id)
    return out


def _reward(index, focus, info: Raw | None, full: bool = False) -> str:
    """The reward as the focus tooltip says it (#1314): effects in words, hidden_effect and the
    AI's weights left out."""
    from .effect_words import words_for

    text = info.reward if info is not None else (script(focus.reward, 10 ** 6) if focus.reward else "")
    return words_for(index).of_script(text, full=True) if text else ""


def _detail(index, focus, done: set[str], current: str | None, closed: set[str],
            info: Raw | None) -> dict:
    name = index.focus_name(focus.id) if hasattr(index, "focus_name") else None
    reward = _reward(index, focus, info, full=True)
    out = {"id": focus.id, "name": name or focus.id, "days": days(focus, info),
           "prerequisites": focus.prerequisites, "closes": focus.exclusive,
           "reward": reward or "(no completion reward)"}
    if info is not None and info.available:
        out["condition"] = info.available
    if info is not None and info.bypass:
        out["bypassed_when"] = info.bypass
    if focus.id in done:
        out["status"] = "completed"
    elif focus.id == current:
        out["status"] = "in progress"
    elif focus.id in closed:
        out["status"] = "closed (an exclusive focus was taken or started)"
    return out


def available(focuses: dict, completed, current: str | None = None) -> list:
    """Focuses whose every prerequisite group is met, not taken, not in progress, not closed.
    A focus's own condition (``available``) is not checked here: the view shows it."""
    done = set(completed)
    closed = _closed(focuses, done | ({current} if current else set()))
    return [f for f in focuses.values()
            if f.id not in done and f.id != current and f.id not in closed
            and all(set(group) & done for group in f.prerequisites)]


#: The focus screen without an id stays under this (live 12-16 it was 33k characters).
SUMMARY_CHARS = 6000
#: A summary line's reward is cut to this many characters.
GIST_CHARS = 120


def gist(text: str, limit: int = GIST_CHARS) -> str:
    """The start of a reward, cut on a word to at most ``limit`` characters."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit - 4].rsplit(" ", 1)[0] + " ..."


def summary_line(index, focus, info: Raw | None, done: set[str]) -> str:
    """``id (name) [70d] needs a_root (met) x other (if): reward gist``: one focus you can take."""
    name = index.focus_name(focus.id) if hasattr(index, "focus_name") else None
    d = days(focus, info)
    need = " | ".join("/".join(group) for group in focus.prerequisites)
    reward = _reward(index, focus, info)
    return (focus.id + (f" ({name})" if name and name != focus.id else "")
            + (f" [{d}d]" if d is not None else "")
            + (f" needs {need} (met)" if need else "")
            + (" x " + "/".join(focus.exclusive) if focus.exclusive else "")
            + (" (if)" if info is not None and info.available else "")
            + ": " + (gist(reward) or "(no completion reward)"))


def view(index, tag: str, ident: str | None, completed, current: str | None = None) -> dict:
    """The ``focus`` screen: ``ident`` a focus id for that focus in full; no id, one line per focus
    of ``tag`` whose prerequisites are met (under SUMMARY_CHARS); ``all`` for every one of those in
    full. ``completed`` and ``current`` come from the save."""
    if index is None or not hasattr(index, "focuses_for"):
        return {"error": "the focus files could not be read"}
    focuses = index.focuses_for(tag)
    texts = raw(index)
    done = set(completed or ())
    closed = _closed(focuses, done | ({current} if current else set()))
    if ident and ident.lower() != "all":
        focus = focuses.get(ident)
        if focus is None:
            return {"error": f"there is no focus {ident!r} in {tag}'s tree"}
        out = _detail(index, focus, done, current, closed, texts.get(focus.id))
        out["leads_to"] = [f.id for f in focuses.values()
                           if any(focus.id in group for group in f.prerequisites)]
        return {"view": "focus", **out}
    if ident:
        return {"view": "focus", "completed": len(done), "in_progress": current,
                "prerequisites_met": [_detail(index, f, done, current, closed, texts.get(f.id))
                                      for f in available(focuses, done, current)],
                "note": "a focus with a condition can be started only while the condition holds"}
    lines, used, more = [], 0, 0
    for f in available(focuses, done, current):
        text = summary_line(index, f, texts.get(f.id), done)
        if used + len(text) + 4 > SUMMARY_CHARS - 400:
            more += 1
            continue
        lines.append(text)
        used += len(text) + 4
    out = {"view": "focus", "completed": len(done), "in_progress": current, "can_start": lines,
           "how": "open focus with id=<focus id> for what it gives in full, its condition and "
                  "what it leads to; (if) marks a focus with a condition of its own"}
    if more:
        out["more"] = f"{more} more focuses can be started: open focus with id=all for every one"
    return out
