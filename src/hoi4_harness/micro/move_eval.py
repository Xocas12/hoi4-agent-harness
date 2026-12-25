"""What became of a front intent's move, read from saves (#540).

The tactical controller's acks say a unit order was taken. They do not say it lasted: on a
country the game's AI runs, the allocator re-tasks a moved division at its next pass (the rig
session of 2026-12-25, docs/front-intent.md). So the measure is the saves. For a run folder's
intents (``front_intents.json``) and two or more saves of the same game, ``report`` gives, per
intent and per save:

* how many of the country's divisions stand at the source (read as it was when the intent was
  given: in the state, or next to it when the model named the enemy state) and in the
  destination state;
* what became of the divisions the intent ordered (``tactical.outcomes``): arrived, on the way,
  back at the source, gone;
* the game days since the intent was given, or since the first save when the intent carries no
  date (the probe gives it none).

``compare`` puts two reports side by side, intent by intent: a run with the mod steering beside
the unit orders (``--command-route fronts``) against one without (``fronts-unpaired``), or either
against a run with no intent at all. It gives numbers, not a verdict: the readings are a day and
two weeks after the move, and what counts as held is the reader's to say.

Nothing here touches a game: it reads saves and one JSON file.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from . import tactical

#: Two readings are the same moment of two runs when their days since the intent differ by at
#: most this. It is below the gap between the readings that matter (the intent's day and the
#: day after), so a baseline is never paired with a reading after the move.
SAME_DAY_SLACK = 0.9


@dataclass
class Save:
    """One save's reading: its name, its game date and the country's divisions in it."""

    name: str
    date: str | None
    divisions: list


def _hour(date) -> int | None:
    from .. import watch

    return watch.game_hour(date)


def _days(since: int | None, date) -> float | None:
    now = _hour(date)
    if since is None or now is None:
        return None
    return round((now - since) / 24, 1)


def count_at(divisions: Iterable, state: int | None) -> int | None:
    """The divisions standing in ``state`` (None without a state)."""
    if state is None:
        return None
    return sum(1 for d in divisions if d.state == int(state))


def _inside(intent) -> bool:
    """How the intent's source is read in every save: as it was read when the intent was given
    (``Intent.source_inside``), by the state itself when that was not recorded. Fixed per
    intent: ``tactical.standing_at`` turns to the neighbouring provinces when a state is empty,
    and a source that a move has emptied would then count the very divisions that left it."""
    inside = getattr(intent, "source_inside", None)
    return True if inside is None else bool(inside)


def reading(intent, save: Save, layer=None, since: int | None = None) -> dict:
    """One intent in one save."""
    divisions = list(save.divisions)
    out = {
        "save": save.name, "date": save.date, "days": _days(since, save.date),
        "at_source": len(tactical.at_source(divisions, intent.state, layer, _inside(intent))),
        "at_destination": count_at(divisions, intent.to_state),
    }
    if intent.ordered:
        out.update(tactical.outcomes(intent, divisions, layer, by_state=_inside(intent)))
    return out


def steering(intent) -> list[str]:
    """The front orders posted for the intent and taken, ``"<order>@<state>"``."""
    return [f"{p['order']}@{p['state']}" for p in intent.posts
            if p.get("ok") and p.get("order") != "clear"]


def report(intents: Iterable, saves: Sequence[Save], layer=None, *, label: str = "") -> dict:
    """Every intent that moves or steers divisions between states, read in each save, oldest
    first. ``label`` names the run (``paired``, ``unpaired``)."""
    ordered = sorted(saves, key=lambda s: (_hour(s.date) is None, _hour(s.date) or 0))
    first = _hour(ordered[0].date) if ordered else None
    rows = []
    for intent in intents:
        if intent.action not in tactical.UNIT_ACTIONS:
            continue
        given = intent.hour if intent.hour is not None else _hour(intent.date)
        since = given if given is not None else first
        readings = [reading(intent, save, layer, since) for save in ordered]
        base = readings[0] if readings else None
        for row in readings:
            for key in ("at_source", "at_destination"):
                row[f"{key}_change"] = (row[key] - base[key]
                                        if row[key] is not None and base[key] is not None else None)
        rows.append({
            "intent": intent.id, "words": intent.words(), "action": intent.action,
            "state": intent.state, "to_state": intent.to_state,
            "asked": intent.divisions, "ordered": len(intent.ordered),
            "route": intent.route, "route_why": intent.route_why,
            "paired": bool(getattr(intent, "paired", True)), "steering": steering(intent),
            "counted_from": "the intent" if given is not None else "the first save",
            "readings": readings,
        })
    return {"label": label, "saves": [{"save": s.name, "date": s.date} for s in ordered],
            "intents": rows}


def _same(a: dict, b: dict) -> bool:
    return all(a[k] == b[k] for k in ("action", "state", "to_state", "asked"))


def _pairs(mine: list[dict], theirs: list[dict]) -> list[tuple[dict, dict | None]]:
    """Each reading of ``mine`` with the reading of ``theirs`` taken at the same moment: the
    nearest in days since the intent within SAME_DAY_SLACK that no earlier reading took, else
    the one in the same position when neither run has days; None when there is none. A reading
    of ``theirs`` nobody took comes last, with None for ``mine``."""
    out, used = [], set()
    for i, row in enumerate(mine):
        match = None
        if row["days"] is not None:
            near = [j for j, r in enumerate(theirs) if j not in used and r["days"] is not None
                    and abs(r["days"] - row["days"]) <= SAME_DAY_SLACK]
            if near:
                match = min(near, key=lambda j: abs(theirs[j]["days"] - row["days"]))
        elif i < len(theirs) and i not in used and theirs[i]["days"] is None:
            match = i
        if match is not None:
            used.add(match)
        out.append((row, theirs[match] if match is not None else None))
    out += [(None, r) for j, r in enumerate(theirs) if j not in used]
    return out


def compare(a: dict, b: dict) -> dict:
    """Run ``a`` beside run ``b``, for the intents both carry (same action, states and count).
    Per moment: the arrived, back-at-the-source and on-the-way counts of each run, and the
    change at the source and at the destination since each run's first save. An intent only one
    run has is listed under ``unmatched``; a reading with no partner within SAME_DAY_SLACK days
    is listed with the other side empty, and no reading is used twice."""
    out = {"a": a.get("label") or "a", "b": b.get("label") or "b", "intents": [], "unmatched": []}
    left = list(b["intents"])
    for mine in a["intents"]:
        theirs = next((x for x in left if _same(mine, x)), None)
        if theirs is None:
            out["unmatched"].append({"run": out["a"], "intent": mine["intent"], "words": mine["words"]})
            continue
        left.remove(theirs)
        moments = []
        for row, other in _pairs(mine["readings"], theirs["readings"]):
            moments.append({"days": (row or other)["days"], "a": _brief(row), "b": _brief(other)})
        out["intents"].append({
            "words": mine["words"],
            "a": {k: mine[k] for k in ("intent", "ordered", "route", "paired", "steering")},
            "b": {k: theirs[k] for k in ("intent", "ordered", "route", "paired", "steering")},
            "moments": moments})
    out["unmatched"] += [{"run": out["b"], "intent": x["intent"], "words": x["words"]} for x in left]
    return out


_BRIEF = ("save", "date", "days", "ordered", "arrived", "on_the_way", "sent_back", "gone",
          "at_source", "at_destination", "at_source_change", "at_destination_change")


def _brief(row: dict | None) -> dict | None:
    return {k: row[k] for k in _BRIEF if k in row} if row is not None else None


# --- what a person reads --------------------------------------------------------------------------


def _n(value) -> str:
    return "-" if value is None else str(value)


def _signed(value) -> str:
    return "-" if value is None else f"{value:+d}"


def render(rep: dict) -> str:
    """One run as Markdown: a table per intent, a row per save."""
    lines = [f"## Front moves{': ' + rep['label'] if rep.get('label') else ''}", ""]
    if not rep["intents"]:
        lines.append("No intent in this run folder moves divisions.")
        return "\n".join(lines) + "\n"
    for it in rep["intents"]:
        how = (f"command route, {it['ordered']} unit order(s)" if it["route"] == "command"
               or it["ordered"] else f"mod route ({it['route_why']})")
        steer = ", ".join(it["steering"]) or "none"
        if it["ordered"] and not it["paired"]:
            steer += " (unpaired: the control arm)"
        lines += [f"### {it['intent']}: {it['words']}", "",
                  f"{how}; steering in force: {steer}; days counted from {it['counted_from']}.", "",
                  "| save | date | days | at source | at destination | arrived | on the way | "
                  "back at source | gone |", "|---|---|---|---|---|---|---|---|---|"]
        for r in it["readings"]:
            lines.append(
                f"| {r['save']} | {r['date'] or '-'} | {_n(r['days'])} | "
                f"{_n(r['at_source'])} ({_signed(r['at_source_change'])}) | "
                f"{_n(r['at_destination'])} ({_signed(r['at_destination_change'])}) | "
                f"{_n(r.get('arrived'))} | {_n(r.get('on_the_way'))} | {_n(r.get('sent_back'))} | "
                f"{_n(r.get('gone'))} |")
        lines.append("")
    return "\n".join(lines)


def render_compare(cmp: dict) -> str:
    """Two runs as Markdown: per intent, a row per moment with both runs' counts."""
    a, b = cmp["a"], cmp["b"]
    lines = [f"## Front moves: {a} against {b}", ""]
    for it in cmp["intents"]:
        lines += [f"### {it['words']}", ""]
        for name, side in ((a, it["a"]), (b, it["b"])):
            lines.append(f"- {name}: {side['ordered']} unit order(s), steering "
                         f"{', '.join(side['steering']) or 'none'}"
                         + ("" if side["paired"] or not side["ordered"] else " (unpaired)"))
        lines += ["", f"| days | {a}: arrived / ordered | {a}: back at source | {a}: source, "
                      f"destination change | {b}: arrived / ordered | {b}: back at source | "
                      f"{b}: source, destination change |", "|---|---|---|---|---|---|---|"]
        for m in it["moments"]:
            cells = []
            for side in (m["a"], m["b"]):
                if side is None:
                    cells += ["no reading", "-", "-"]
                    continue
                cells += [f"{_n(side.get('arrived'))} / {_n(side.get('ordered'))}",
                          _n(side.get("sent_back")),
                          f"{_signed(side['at_source_change'])}, "
                          f"{_signed(side['at_destination_change'])}"]
            lines.append(f"| {_n(m['days'])} | " + " | ".join(cells) + " |")
        lines.append("")
    for row in cmp["unmatched"]:
        lines.append(f"- only in {row['run']}: {row['intent']} ({row['words']})")
    if not cmp["intents"]:
        lines.append("No intent stands in both runs (same action, states and count).")
    return "\n".join(lines) + "\n"
