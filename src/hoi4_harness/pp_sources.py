"""Where the political power and stability totals come from (#1135; rows C2 and C4).

A player hovers the political power and stability numbers on the top bar and reads a list: each
law, spirit, advisor and leader trait with its share. The live ``cmod`` line (country_screens.py)
gives only the totals (``modifier@political_power_gain`` and the rest). This rebuilds the list from
what the country holds in the save (``politics.ideas``: laws and spirits; the dynamic modifiers and
their current values; the hired advisors' traits; the leader's traits) and what each of those does
in the playset's own files (``common/ideas``, ``common/dynamic_modifiers``,
``common/country_leader``: ``Playset.layered``, so a mod's copy wins over the game's).

A list is shown only when it adds up: the sum of the sources is within TOLERANCE of the live total.
Otherwise something the save does not name feeds the total (a focus's or a decision's hidden
modifier, an occupation penalty, a source a mod adds some other way, or a change since the save),
and the view shows the total alone and says the breakdown is incomplete, with the gap.
"""

from __future__ import annotations

import re

from . import savescan as S

#: The tokens rebuilt, as the cmod ``politics`` line carries them.
TOKENS = ("political_power_gain", "political_power_factor", "stability_factor", "stability_weekly",
          "party_popularity_stability_factor")
#: How far the sum of the sources may be from the live total and still be shown as its
#: breakdown. The live line prints three decimals (``[?llmb_cmN]``), so its rounding is at most
#: 0.0005; the files' values are exact. 0.002 leaves room for four rounded terms and no more.
TOLERANCE = 0.002
_NUM = re.compile(r"^-?\d+(?:\.\d+)?$")


def _values(text: str, part_prefix: str | None) -> dict[str, float | None]:
    """The TOKENS set in ``text`` (None for a value that is not a number, such as a variable).
    ``part_prefix``: for an idea's ``"modifier: ... | research_bonus: ..."``, only the parts that
    start with it are read."""
    if part_prefix is not None:
        text = " ".join(p.strip()[len(part_prefix):] for p in text.split(" | ")
                        if p.strip().startswith(part_prefix))
    else:
        # A trait's line (leader_info._traits): its own lines, then each block as "<kind>: ...".
        # Its own lines and its modifier blocks count; targeted and equipment ones do not.
        cut = re.split(r"(?<![A-Za-z0-9_])(equipment_bonus|targeted_modifier|modifier):", text)
        text = " ".join([cut[0], *(body for kind, body in zip(cut[1::2], cut[2::2], strict=True)
                                   if kind == "modifier")])
    out: dict[str, float | None] = {}
    for token in TOKENS:
        for value in re.findall(rf"(?<![A-Za-z0-9_]){token}\s*=\s*(\S+)", text):
            got = float(value) if _NUM.match(value) else None
            if token in out and (out[token] is None or got is None):
                out[token] = None
            else:
                out[token] = (out.get(token) or 0.0) + got if got is not None else None
    return out


def held_sources(scan: S.SaveScan, index, tag: str, dynamic: dict | None = None) -> list[dict]:
    """Every source the save names for TAG, with what it adds to each token it touches."""
    from .leader_info import _traits, advisors, leader
    from .spirits import _ideas

    if index is None or not scan.text:
        return []
    ideas = S.cached(index, "spirit_ideas", _ideas)
    politics = scan.country(tag, "politics") or {}
    out: list[dict] = []
    for ident in (str(i) for i in S.items(politics.get("ideas")) if isinstance(i, str)):
        idea = ideas.get(ident)
        if idea is None:
            continue
        got = _values(idea.effects, "modifier:")
        if got:
            kind = "law" if idea.law else "spirit"
            out.append({"from": f"{kind}: {S.clean(S.name_of(index, ident, ident))}", "id": ident,
                        "adds": got})
    for ident, values in (dynamic or {}).items():
        idea = ideas.get(ident)
        if idea is None or not idea.keys:
            continue
        got: dict[str, float | None] = {}
        if len(values) == len(idea.keys):
            got = {k: float(v) for k, v in zip(idea.keys, values, strict=True) if k in TOKENS}
        else:
            got = {k: None for k in idea.keys if k in TOKENS}
        if got:
            out.append({"from": f"spirit: {S.clean(S.name_of(index, ident, ident))}", "id": ident,
                        "adds": got})
    # a trait's numbers from its file text (the look's "effects" are words since #1314)
    raw = S.cached(index, "leader_traits", _traits)
    government, military = advisors(scan, index, tag)
    for person in [*government, *military]:
        for trait in person.get("traits", []):
            got = _values(raw.get(trait["id"], ""), "modifier:")
            if got:
                out.append({"from": f"{person['slot']}: {person['name']} ({trait['trait']})",
                            "id": trait["id"], "adds": got})
    head = leader(scan, index, tag) or {}
    for trait in head.get("traits") or []:
        got = _values(raw.get(trait["id"], ""), "modifier:")
        if got:
            out.append({"from": f"leader: {head.get('leader')} ({trait['trait']})", "id": trait["id"],
                        "adds": got})
    return out


def breakdown(totals: dict[str, float], sources: list[dict]) -> dict[str, dict]:
    """Per token with a live total or a source: the total, and either the sources (they add up
    within TOLERANCE) or ``incomplete`` with what the save's sources do and do not explain."""
    out: dict[str, dict] = {}
    for token in TOKENS:
        live = float(totals.get(token) or 0.0)
        mine = [(s["from"], s["adds"][token]) for s in sources if token in s["adds"]]
        if not mine and abs(live) <= TOLERANCE:
            continue
        unknown = [name for name, v in mine if v is None]
        known = sum(v for _n, v in mine if v is not None)
        entry: dict = {"total": round(live, 3)}
        if not unknown and abs(known - live) <= TOLERANCE:
            entry["sources"] = [{"from": name, "adds": round(v, 3)} for name, v in mine]
        else:
            entry["incomplete"] = True
            parts = [f"the sources the save names add {known:+.3f}"]
            if unknown:
                parts.append("some are set by a variable the files do not fix: " + ", ".join(unknown))
            else:
                parts.append(f"{live - known:+.3f} comes from something the save does not name "
                             "(a focus or decision modifier, occupation, war, or a change since "
                             "the save)")
            entry["why"] = "; ".join(parts)
        out[token] = entry
    return out
