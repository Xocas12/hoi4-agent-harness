"""Happenings a human player gets a message or popup for, from the mod's ``happen`` lines.

The perception audit (docs/perception-coverage.md, package P3) found game happenings the mod did
not hook at all, so the model never heard of them: its generals and admirals winning and losing
battles (rows B18, F10), and more to come in this module. The mod's
``common/on_actions/llm_bridge_events2_on_actions.txt`` logs one ``LLMB|v5|happen|k=<kind>|...``
line per happening; this module turns a line into

* :func:`detect_lines` -> alerts for the responder (``Responder.line_alerts``): a wake where a
  human is interrupted by it, a note where the human only gets a message at the bottom of the
  screen;
* :func:`news_items` -> items for the World news section (world_news.parse calls it for a
  ``happen`` line), the words the model reads in every prompt.

Fog: a human is told of their own country's battles, nobody else's. The mod logs battles only
for a harness country (a human player's included), and both functions here drop a line whose
``tag`` is not the reader's.

Battles (``k=battle``, ``dom`` land or naval, ``won`` 1 or 0, ``leader`` the general or admiral):
a won battle is a note; a lost naval battle wakes the model (a fleet is a few ships, each one a
loss a player stops for); a lost land battle is a note, and the day's losses wake the model once
they reach LAND_LOSSES_WAKE, again at each further multiple (a front giving way, not one division
pushed back). The hooks name neither the enemy nor the place (llm_bridge_events2_on_actions.txt).

Politics (#836): an election held in the country (``k=election``) and a war goal of its own
expiring unused (``k=wargoal_expired``, ``other`` the target when the game names it) are its own
news and wake it. A civil war (``k=civil_war``, ``on`` 1 or 0) and a border war (``k=border_war``
``on`` 1 or 0, ``k=border_war_with`` naming the other side, ``k=border_war_lost`` the state it was
over) are on every player's map: a World news line for every country, a wake for the countries
in it (a civil war also for the countries in the reader's interest: its allies, the other LLM
countries).

A country's own progress (#837): an MIO growing a size (``k=mio_size``, the MIO's name) and a
special project finished (``k=project_done``) wake it, as the alert strip and the popup do; a
leader's skill level (``k=level_up``) and its aces (``k=ace``, ``ev`` what happened) are notes and
own news. The pride of the fleet sunk (``k=pride_sunk``, ``tag`` the ship's owner, ``other`` the
sinker) wakes the owner and is news for the sinker.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .alerts import NOTE, WAKE, Alert

#: The mod line's kind.
KIND = "happen"
_LINE = re.compile(r"LLMB\|v\d+\|happen\|(?P<rest>.*)$")
_STAMP = re.compile(r"^\[[^\]]*\]\[(?P<y>\d{4})\.(?P<m>\d{1,2})\.(?P<d>\d{1,2})")
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")

#: Land battles lost in one game day that wake the model (and each further multiple of it).
LAND_LOSSES_WAKE = 3


def parse_line(line: str) -> dict[str, str] | None:
    """The fields of a ``happen`` line, with ``day`` (ISO) from the log stamp; None otherwise.
    A field the game left unexpanded (``[ROOT.GetName]``) is left out."""
    m = _LINE.search(line or "")
    if not m:
        return None
    out: dict[str, str] = {}
    for part in m["rest"].rstrip("\r").split("|"):
        key, sep, value = part.partition("=")
        if sep and not value.startswith("["):
            out[key] = value.strip()
    s = _STAMP.match(line or "")
    out["day"] = f"{int(s['y']):04d}-{int(s['m']):02d}-{int(s['d']):02d}" if s else ""
    if "tag" in out:
        out["tag"] = out["tag"].upper()
    return out


def _leader(row: dict) -> str:
    who = row.get("leader", "")
    return f" ({who})" if who else ""


def _battle_words(row: dict) -> tuple[str, str]:
    """('land'|'naval', the sentence) of a battle line, for its own country."""
    naval = row.get("dom") == "naval"
    won = row.get("won") == "1"
    who = "your admiral" if naval else "your general"
    what = "a naval battle" if naval else "a land battle"
    verb = "won" if won else "lost"
    return ("naval" if naval else "land"), f"{who}{_leader(row)} {verb} {what}"


@dataclass
class BattleTally:
    """Land battles the country lost, per game day: what makes a run of them one wake."""
    lost: dict[str, list[str]] = field(default_factory=dict)

    def add(self, tag: str, day: str, leader: str) -> int:
        key = f"{tag}|{day}"
        if key not in self.lost:
            # one day at a time is enough: drop the other days of this country
            self.lost = {k: v for k, v in self.lost.items() if not k.startswith(f"{tag}|")}
            self.lost[key] = []
        self.lost[key].append(leader)
        return len(self.lost[key])

    def leaders(self, tag: str, day: str) -> list[str]:
        return list(dict.fromkeys(x for x in self.lost.get(f"{tag}|{day}", []) if x))


def detect_lines(lines, tag: str, date: str = "", tally: BattleTally | None = None,
                 interest=None) -> list[Alert]:
    """The alerts the ``happen`` lines make for the country ``tag``; ``interest`` the countries
    whose civil war wakes it besides its own (its allies, the other LLM countries)."""
    tag = (tag or "").upper()
    near = {t.upper() for t in (interest or ())} | {tag}
    out: list[Alert] = []
    for line in lines or []:
        row = parse_line(line)
        if not row:
            continue
        day = row.get("day") or (date or "")[:10]
        k = row.get("k")
        if k == "battle" and row.get("tag") == tag:
            out += _battle_alerts(row, tag, day, tally)
        elif k == "civil_war" and row.get("tag") in near:
            text = _civil_war_text(row, tag)
            out.append(Alert("civil_war", WAKE, tag, text, day,
                             f"{tag}:civil_war:{row['tag']}:{row.get('on', '1')}:{day}"))
        elif k in ("border_war", "border_war_with", "border_war_lost") and tag in _border_tags(row):
            out.append(Alert(k, WAKE, tag, _border_text(row, tag), day,
                             f"{tag}:{k}:{row.get('tag')}:{row.get('other', row.get('state', ''))}:"
                             f"{row.get('on', '')}:{day}"))
        elif k == "election" and row.get("tag") == tag:
            out.append(Alert("election", WAKE, tag, ELECTION, day, f"{tag}:election:{day}"))
        elif k == "wargoal_expired" and row.get("tag") == tag:
            out.append(Alert("wargoal_expired", WAKE, tag, _wargoal_text(row), day,
                             f"{tag}:wargoal_expired:{row.get('other', '')}:{day}"))
        elif k == "pride_sunk" and tag in (row.get("tag"), row.get("other")):
            ours = row.get("tag") == tag
            out.append(Alert("pride_sunk", WAKE if ours else NOTE, tag, _pride_text(row, tag), day,
                             f"{tag}:pride_sunk:{row.get('tag')}:{row.get('other', '')}:{day}"))
        elif k in OWN_KINDS and row.get("tag") == tag:
            sev, text = OWN_KINDS[k], _own_text(row)
            if text:
                out.append(Alert(k, sev, tag, text, day,
                                 f"{tag}:{k}:{row.get('ev', '')}:{text}:{day}"))
    return out


#: A country's own progress (#837) and the severity of its alert: an MIO size-up (the alert
#: strip's industrial_org_sizeup, a trait point to spend) and a finished special project wake;
#: a leader's level and an ace are a message, a note.
OWN_KINDS = {"mio_size": WAKE, "project_done": WAKE, "level_up": NOTE, "ace": NOTE}

#: An ace line's ``ev`` -> its words; ``{ace}`` ours, ``{enemy}`` theirs.
ACE_WORDS = {
    "promoted": "a pilot of yours became an ace: {ace}{type}",
    "killed": "your ace {ace} was killed",
    "accident": "your ace {ace} died in an accident",
    "killed_by_ace": "your ace {ace} was shot down by the enemy ace {enemy}",
    "both_killed": "your ace {ace} and the enemy ace {enemy} shot each other down",
    "killed_enemy": "your ace {ace} shot down the enemy ace {enemy}",
    "enemy_killed": "your pilots shot down the enemy ace {enemy}",
}


def _own_text(row: dict) -> str:
    k = row.get("k")
    if k == "mio_size":
        mio = row.get("mio", "")
        what = f"your military-industrial organisation {mio}" if mio else \
            "a military-industrial organisation of yours"
        return what + " grew a size (a trait point to spend)"
    if k == "project_done":
        project = row.get("project", "")
        what = f"your special project {project}" if project else "a special project of yours"
        return what + " is finished"
    if k == "level_up":
        skill = row.get("skill", "")
        who = row.get("leader", "") or "a leader of yours"
        return f"{who} gained a skill level" + (f" (now {skill})" if skill else "")
    if k == "ace":
        words = ACE_WORDS.get(row.get("ev", ""))
        if not words:
            return ""
        kind = row.get("type", "")
        return words.format(ace=row.get("ace", "") or "(unnamed)", enemy=row.get("enemy", "") or "(unnamed)",
                            type=f" ({kind})" if kind else "")
    return ""


def _pride_text(row: dict, me: str) -> str:
    a, b = row.get("tag", ""), row.get("other", "")
    if a == me:
        return "the pride of your fleet was sunk" + (f" by {b}" if _TAG.match(b) else "")
    return f"you sank the pride of {a}'s fleet"


#: An election held in the country (on_new_term_election). The result is the party line's (evt
#: 38, world_news' government item) when the government changes.
ELECTION = "your country held an election (a new term; a change of government, if any, follows)"


def _who(tag: str, me: str) -> str:
    return "you" if tag == me else tag


def _civil_war_text(row: dict, me: str) -> str:
    a = row.get("tag", "")
    if row.get("on", "1") == "0":
        return "your civil war is over" if a == me else f"{a}'s civil war is over"
    return "a civil war is being fought in your country" if a == me else f"a civil war is being fought in {a}"


def _border_tags(row: dict) -> set[str]:
    if row.get("k") == "border_war_lost":
        return {row.get("tag", ""), row.get("ctl", "")} - {""}
    return {row.get("tag", ""), row.get("other", "")} - {""}


def _border_text(row: dict, me: str) -> str:
    k, a, b = row.get("k"), row.get("tag", ""), row.get("other", "")
    if k == "border_war_lost":
        state, ctl = row.get("state", "?"), row.get("ctl", "")
        held = f", held by {_who(ctl, me)}" if ctl and ctl != a else ""
        return (f"a border war over state {state} ({'yours' if a == me else a + chr(39) + 's'}{held}) "
                "was decided")
    if k == "border_war_with":
        return f"{_who(a, me)} {'are' if a == me else 'is'} in a border war with {_who(b, me)}"
    if row.get("on", "1") == "0":
        return "your border war is over" if a == me else f"{a}'s border war is over"
    return f"{_who(a, me)} {'are' if a == me else 'is'} in a border war"


def _wargoal_text(row: dict) -> str:
    b = row.get("other", "")
    return (f"your war goal against {b} expired unused" if _TAG.match(b)
            else "a war goal of yours expired unused")


def _battle_alerts(row: dict, tag: str, day: str, tally: BattleTally | None) -> list[Alert]:
    dom, text = _battle_words(row)
    won = row.get("won") == "1"
    leader = row.get("leader", "")
    key = f"{tag}:battle:{dom}:{'won' if won else 'lost'}:{leader}:{day}"
    if won or dom == "land":
        out = [Alert(f"battle_{'won' if won else 'lost'}", NOTE, tag, text, day, key)]
    else:
        out = [Alert("battle_lost", WAKE, tag, text, day, key)]
    if dom == "land" and not won and tally is not None:
        n = tally.add(tag, day, leader)
        if n % LAND_LOSSES_WAKE == 0:
            names = ", ".join(tally.leaders(tag, day))
            out.append(Alert("battles_lost", WAKE, tag,
                             f"your generals lost {n} land battles on {day}"
                             + (f" ({names})" if names else ""),
                             day, f"{tag}:battles_lost:{day}:{n}"))
    return out


def news_items(line: str, me: str) -> list:
    """The World news items of one ``happen`` line for the country ``me``: its own battles,
    election and war goals; every country's civil wars and border wars (the map shows them to
    every player); [] for what a human in ``me``'s seat is not told."""
    from .playset_countries import majors
    from .world_news import MAJORS, R_FACTION, R_NEWS, R_OWN, R_WAR_MAJOR, Item

    row = parse_line(line)
    me = (me or "").upper()
    if not row or not _TAG.match(me):
        return []
    day, k, a = row.get("day", ""), row.get("k"), row.get("tag", "")
    if k == "battle" and a == me:
        dom, text = _battle_words(row)
        verb = "won" if row.get("won") == "1" else "lost"
        # One item per leader and result: the same again is counted (x2) and dated by the newest.
        return [Item(day, "own", text, R_OWN, f"battle|{me}|{dom}|{verb}|{row.get('leader', '')}", (me,))]
    if k == "election" and a == me:
        return [Item(day, "own", ELECTION, R_OWN, f"election|{me}|{day}", (me,))]
    if k == "wargoal_expired" and a == me:
        return [Item(day, "own", _wargoal_text(row), R_OWN, f"wargoal|{me}|{row.get('other', '')}|{day}",
                     (me,))]
    if k in OWN_KINDS and a == me:
        text = _own_text(row)
        if not text:
            return []
        rank = R_FACTION if OWN_KINDS[k] >= WAKE else R_OWN
        # One item per happening and day; the same again (an ace's name twice) is counted.
        return [Item(day, "own", text, rank, f"{k}|{me}|{text}|{day}", (me,))]
    if k == "pride_sunk" and me in (a, row.get("other")):
        tags = tuple(t for t in (a, row.get("other", "")) if _TAG.match(t))
        return [Item(day, "own", _pride_text(row, me), R_FACTION, f"pride|{a}|{day}", tags)]
    if k == "civil_war" and _TAG.match(a):
        rank = R_WAR_MAJOR if a == me or a in majors(MAJORS) else R_FACTION
        # The war's latest state: its end replaces its start.
        return [Item(day, "civil", _civil_war_text(row, me), rank, f"civil|{a}", (a,), state=True,
                     on=row.get("on", "1") != "0")]
    if k in ("border_war", "border_war_with") and _TAG.match(a):
        b = row.get("other", "")
        tags = (a, b) if _TAG.match(b) else (a,)
        rank = R_FACTION if me in tags or any(t in majors(MAJORS) for t in tags) else R_NEWS
        return [Item(day, "border", _border_text(row, me), rank, f"border|{a}", tags, state=True,
                     on=row.get("on", "1") != "0")]
    if k == "border_war_lost" and row.get("state"):
        tags = tuple(sorted(_border_tags(row)))
        rank = R_FACTION if me in tags else R_NEWS
        return [Item(day, "border", _border_text(row, me), rank, f"border_lost|{row['state']}|{day}", tags)]
    return []
