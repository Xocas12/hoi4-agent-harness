"""Conditional Surrender: whether a side of a war could offer one now, in the game's own words (#394).

HoI4 1.20 has one way to end a war short of a whole side capitulating: the losing side's war leader
offers the strongest opponent a Conditional Surrender (the diplomacy screen's "Conditional
Surrender", ``DIPLOMACY_PEACE_PROPOSAL_*`` in ``localisation/english/diplomacy_l_english.yml``).
If it is accepted the war ends in a peace conference, and the winner "will receive N of maximum
available conference points" (``:53``, ``:56``). The game refuses the offer with one of five
reasons, quoted here as the tooltip words them (``:55``, ``:956-959``), and its thresholds are two
defines (``common/defines/00_defines.lua:171-172``): the war score in favour of the other side at
least ``BASE_CONDITIONAL_PEACE_WARESCORE_RATIO = 0.5``, and the war at least
``BASE_CONDITIONAL_PEACE_MONTHS = 3`` months long. Whether an AI accepts is the game's AI's call
(``DIPLOMACY_ACCEPT_CONDITIONAL_SURRENDER_*``, ``:2464-2469``: manpower in the field, world tension,
war support, embargoes, its own surrender progress, a minor war).

What this module checks, and from what:

* **Surrender progress** (the first reason): live, from the mod's ``surr=`` on the state line (the
  country's own) and on each war line (the enemy's). The war screen shows every participant's
  surrender progress to every player (``waroverview_l_english.yml`` ``SURRENDER``), so the enemy's
  is no fog breach.
* **War length** (the second): live, from the day the war began where the log showed it begin
  (WarLedger.began: a declaration, an entry, or a war line a day after a tick without it; never the
  day the log first showed a war already under way, as after a save loaded mid-war), or from the
  save's ``war_relation`` ``start_date``. Per war: enemies whose wars began on different days are
  checked apart, since the offer ends one war.
* **War score** (the third): only the save's raw tallies (``war_score_first_vs_second`` and the
  reverse: equipment damage, province capture, ...) of each pair (the save does not group pairs
  into wars). They are labelled raw, and
  the share computed from them is labelled inferred: the game's own percentage is on its tooltip
  and has not been compared with them (live test D, ``docs/peace-surrender-live-tests.md``).
* **War leader / strongest opponent** (the fourth and fifth): the save names no war leader and no
  war's members, so these are listed as not checked, never as refusals; the country of each side
  with the highest raw war score is named as a guess, nobody when no score is above 0 or two tie
  (live test E).

Read-only. The AI player cannot make or answer an offer through this: the game's AI does both for
it. The held directives (``offer_conditional_surrender``, ``accept_surrender``,
``refuse_surrender``, modgen.SURRENDER_STRATEGIES) steer that AI and are off by default
(config.surrender_directives_enabled).
"""

from __future__ import annotations

import re
from datetime import date as _date

#: ``BASE_CONDITIONAL_PEACE_WARESCORE_RATIO`` and ``BASE_CONDITIONAL_PEACE_MONTHS`` (1.20 defaults).
RATIO = 0.5
MONTHS = 3

#: The game's refusal reasons (diplomacy_l_english.yml), with their placeholders filled by
#: :func:`reason`.
MUST_BE_LOSING = "We have no Surrender Progress."
DURATION_TOO_SHORT = "War has only been raging for {duration} of the {limit} months needed for surrendering"
NOT_WARSCORE_ENOUGH = "War score in favor for the other side must be at least {limit}, currently {warscore}"
YOU_NOT_WAR_LEADER = "You are not war leader for the losing side."
THEY_NOT_WAR_LEADER = "You can only surrender to the strongest opponent, {leader}"

#: The title of the lines in the State of the war block.
TITLE = ("- Conditional Surrender (the diplomacy screen's offer to end a war; the game checks the "
         "rules, the game's AI answers):")

#: What the system text tells the model (responder.py). Plain facts of the game, no order: the
#: model has no lever on it while the held directives are off.
SYSTEM_TEXT = (
    "How a war ends: a country that capitulates is out of the fighting, but its war goes on while "
    "its allies fight (a faction leader's capitulation included), and nothing is split until one "
    "whole side is out; then a peace conference splits what the winners hold (your peace aims count "
    "only then). Some event chains end a particular war early with a white peace or a limited peace "
    "conference (Italy's war on Ethiopia can). The one shortcut open to any war is a "
    "Conditional Surrender: the losing side's war leader offers it to the strongest opponent on "
    "the diplomacy screen, and if accepted the war ends in a peace conference where the winner "
    "gets a share of the conference points. The game allows the offer only when the one offering "
    "has some surrender progress, the war has gone on for at least 3 months, the other side holds at "
    "least half of the war score (the game's \"War score in favor for the other side must be at "
    "least 50%\"), and it goes from the losing side's war leader to the "
    "strongest opponent. The game's AI decides, for you too, whether to offer one and whether to "
    "accept one; you cannot make or answer an offer yourself. The State of the war says what "
    "stands in the way of an offer either way, in the game's words.")


#: Added to SYSTEM_TEXT while the held directives are switched on (config.SURRENDER_SWITCH).
SWITCH_TEXT = (
    " With the planning tools you can lean the game's AI towards it: the directives "
    "offer_conditional_surrender, accept_surrender and refuse_surrender on a country (set_ai_directive) "
    "raise or lower the AI's wish to offer one to that country or to accept one from it; the game "
    "still checks the rules and the AI still decides. These are untested in a live game.")


def system_text(enabled: bool | None = None) -> str:
    """SYSTEM_TEXT, with SWITCH_TEXT when the held directives are on (``enabled`` None: the
    config switch decides)."""
    if enabled is None:
        from .config import surrender_directives_enabled

        enabled = surrender_directives_enabled()
    return SYSTEM_TEXT + (SWITCH_TEXT if enabled else "")


def rules(index) -> tuple[float, int]:
    """(ratio, months) from the playset's defines; the 1.20 defaults when unreadable. Read once
    per index, as peace.rules is: the peace page asked twice on every pass of the world tree,
    and each answer read the defines files again (#928)."""
    ratio, months = RATIO, MONTHS
    playset = getattr(index, "playset", None)
    if playset is None:
        return ratio, months
    cached = getattr(index, "_surrender_rules", None)
    if isinstance(cached, tuple) and len(cached) == 2:
        return cached
    pattern = re.compile(r"^\s*(BASE_CONDITIONAL_PEACE_WARESCORE_RATIO|BASE_CONDITIONAL_PEACE_MONTHS)"
                         r"\s*=\s*([\d.]+)", re.M)
    try:
        paths = list(playset.layered("common/defines", "*.lua"))
    except Exception:  # noqa: BLE001 - the defaults stand
        return ratio, months
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for name, value in pattern.findall(text):
            try:
                if name.endswith("RATIO"):
                    ratio = float(value)
                else:
                    months = int(float(value))
            except ValueError:
                continue
    try:
        index._surrender_rules = (ratio, months)
    except AttributeError:
        pass
    return ratio, months


def _day(text: str | None) -> _date | None:
    if not text:
        return None
    parts = re.split(r"[.\-]", str(text).strip())
    try:
        return _date(int(parts[0]), int(parts[1]), int(parts[2]))
    except (ValueError, IndexError):
        return None


def months_between(start: str | None, today: str | None) -> int | None:
    """Whole calendar months from ``start`` to ``today`` (``1939.9.1`` or ``1939-09-01``)."""
    a, b = _day(start), _day(today)
    if a is None or b is None or b < a:
        return None
    n = (b.year - a.year) * 12 + (b.month - a.month)
    return n - 1 if b.day < a.day else n


def percent(progress: float | None) -> str:
    """Surrender progress (0-1) as a player reads the bar: rounded to 5%, never 0 when above it."""
    if progress is None:
        return "unknown"
    if progress <= 0:
        return "0%"
    if progress < 0.05:
        return "under 5%"
    return f"about {int(round(progress * 20) * 5)}%"


def live_reasons(progress: float | None, since: str | None, today: str | None,
                 months: int = MONTHS) -> list[str]:
    """The refusal reasons that the live numbers already show (surrender progress, war length).
    [] when neither stands in the way, or neither is known."""
    out = []
    if progress is not None and progress <= 0:
        out.append(f'"{MUST_BE_LOSING}"')
    length = months_between(since, today)
    if length is not None and length < months:
        out.append('"' + DURATION_TOO_SHORT.format(duration=length, limit=months) + '"')
    return out


UNKNOWN_START = ("war length not known: the war began before this log showed it (a loaded save, "
                 "or the harness started mid-war); view peace has the save's start date")


def _who(progress: float | None, since: str | None, today: str | None, months: int) -> str:
    """``since``: the day the war began, None when the log does not show it."""
    reasons = live_reasons(progress, since, today, months)
    progress_text = f"surrender progress {percent(progress)}"
    if reasons:
        return "not now: " + "; ".join(reasons) + f" ({progress_text})"
    length = months_between(since, today)
    if progress is None:
        return f"not known yet ({progress_text})"
    if length is None:
        return f"not known yet ({progress_text}; {UNKNOWN_START})"
    return (f"not ruled out by progress or length ({progress_text}, the war {length} months old); "
            "still needs the war score and the war leaders right")


#: At most this many wars get a line of their own; the rest are counted.
MAX_WARS = 4


def ledger_lines(me: str, *, own: float | None, enemies: dict[str, float | None],
                 since: dict[str, str], today: str | None, fighting, person: str | None = None,
                 months: int = MONTHS) -> list[str]:
    """The Conditional Surrender lines of the State of the war block (war_ledger.WarLedger.text):
    whether ``me`` could offer one now, and whether ``person`` (the human, when we fight them)
    could offer one to ``me``. ``own``: our surrender progress (0-1); ``enemies``: theirs;
    ``since``: tag -> the day the war with it began, only where the log showed it begin
    (WarLedger.began); ``fighting``: the enemies we fight now. [] when we fight nobody.

    A Conditional Surrender ends one war, and each war is as old as its own start: enemies whose
    wars began on different days get a line each (the log does not say which enemies share a war,
    so it goes by the day)."""
    fighting = [t for t in fighting]
    if not fighting:
        return []
    groups: dict[str | None, list[str]] = {}
    for t in sorted(fighting):
        groups.setdefault(since.get(t) or None, []).append(t)
    lines = [TITLE]
    if len(groups) == 1:
        start = next(iter(groups))
        lines.append(f"  - you offering one: {_who(own, start, today, months)}")
    else:
        order = sorted(groups, key=lambda d: (d is None, d or ""))
        for start in order[:MAX_WARS]:
            tags = ", ".join(groups[start])
            when = f"since {start}" if start else "start not in this log"
            lines.append(f"  - you offering one in the war with {tags} ({when}): "
                         f"{_who(own, start, today, months)}")
        if len(order) > MAX_WARS:
            lines.append(f"  - ... {len(order) - MAX_WARS} more wars")
    if person and person.upper() in {t.upper() for t in fighting}:
        p = person.upper()
        lines.append(f"  - {p} (the person) offering one to you: "
                     f"{_who(enemies.get(p), since.get(p) or None, today, months)}")
    lines.append(f"  - the war score (the other side at least {int(RATIO * 100)}% of it) and who leads "
                 "each side are not in the live log: view peace shows the save's raw tallies")
    return lines


# --- from the save (peace.SaveFacts) ---------------------------------------------------------------


def _side_total(facts, members: set[str], against: set[str]) -> dict[str, float]:
    out = {}
    for tag in members:
        out[tag] = round(sum(w.total(tag) for w in facts.wars
                             if tag in (w.first, w.second)
                             and (w.second if w.first == tag else w.first) in against), 1)
    return out


def _top(scores: dict[str, float]) -> str:
    """The one country with the highest raw war score; "" when no score is above 0 or two tie (a
    tie, or a new war with no tallies yet, names nobody rather than the first tag)."""
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    if not ranked or ranked[0][1] <= 0 or (len(ranked) > 1 and ranked[1][1] == ranked[0][1]):
        return ""
    return ranked[0][0]


def war_view(facts, me: str, today: str | None = None, months: int = MONTHS,
             ratio: float = RATIO, person: str | None = None) -> dict:
    """The Conditional Surrender picture of ``me``'s wars from the save, one entry per enemy: the
    war's start and length (its ``war_relation`` ``start_date``), the raw war score of the two
    countries and the share computed from it (inferred), and the refusals those show, for ``me``
    offering and for ``person`` offering to ``me``.

    The save keeps one ``war_relation`` per pair of countries and does not say which pairs make
    one war, nor who leads a side. So each enemy is checked on its own pair, which is never older
    than the war it belongs to; allies' tallies are summed only in ``raw_war_score``, labelled as
    such; and the war leader rules are listed as unchecked, never as refusals."""
    me = me.upper()
    wars = sorted((w for w in facts.wars if me in (w.first, w.second)),
                  key=lambda w: (_day(w.start) or _date.max, w.second if w.first == me else w.first))
    if not wars:
        return {}
    today = today or facts.date
    foes = facts.enemies(me)
    ours = facts.side(me)
    us_scores = _side_total(facts, ours, foes)
    them_scores = _side_total(facts, foes, ours)
    us_total, them_total = round(sum(us_scores.values()), 1), round(sum(them_scores.values()), 1)
    our_top, their_top = _top(us_scores), _top(them_scores)
    pct = f"{int(ratio * 100)}%"

    def refusals(length: int | None, share_for_other: float | None) -> list[str]:
        why = []
        if length is not None and length < months:
            why.append(DURATION_TOO_SHORT.format(duration=length, limit=months))
        if share_for_other is not None and share_for_other < ratio:
            why.append(NOT_WARSCORE_ENOUGH.format(limit=pct,
                                                  warscore=f"{int(round(share_for_other * 100))}%")
                       + " (inferred from this pair's raw tallies)")
        return why

    p = (person or "").upper()
    entries = []
    for w in wars:
        them = w.second if w.first == me else w.first
        mine, theirs = w.total(me), w.total(them)
        whole = mine + theirs
        their_share = round(theirs / whole, 3) if whole else None
        your_share = round(mine / whole, 3) if whole else None
        length = months_between(w.start, today)
        entry = {"against": them,
                 "began": ".".join(w.start.split(".")[:3]) if w.start else "unknown",
                 "months": length,
                 "raw_war_score": {"you": mine, "them": theirs},
                 "their_share_inferred": their_share,
                 "you_offering": refusals(length, their_share)}
        if them == p:
            entry[f"{p}_offering_to_you"] = refusals(length, your_share)
        entries.append(entry)
    return {
        "what": ("Conditional Surrender: the losing side's war leader offers it to the strongest "
                 "opponent; the game's AI answers. Checked per enemy from the save; surrender "
                 "progress is in the State of the war (live). An empty list: nothing the save "
                 "shows stands in the way"),
        "wars": entries,
        "raw_war_score": {"your_side": us_total, "their_side": them_total,
                          "note": "raw: the save's tallies (equipment, provinces, casualties, ...) "
                                  "of every country at war with your enemies, though the save does "
                                  "not say which war each fights in; not the percentage the game's "
                                  "tooltip shows"},
        "not_checked": [
            f'"{YOU_NOT_WAR_LEADER}" and "{THEY_NOT_WAR_LEADER.format(leader="X")}": the save '
            "names no war leader and does not group countries into wars. Highest raw war score "
            f"on your side: {our_top or 'nobody yet'}; on theirs: {their_top or 'nobody yet'} "
            "(a guess at the leaders, not a rule)"],
    }
