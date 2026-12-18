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
* **War length** (the second): live, from the day the war ledger first saw the war, or from the
  save's ``war_relation`` ``start_date``.
* **War score** (the third): only the save's raw tallies (``war_score_first_vs_second`` and the
  reverse: equipment damage, province capture, ...), summed per side. They are labelled raw, and
  the share computed from them is labelled inferred: the game's own percentage is on its tooltip
  and has not been compared with them (live test D, ``docs/peace-surrender-live-tests.md``).
* **War leader / strongest opponent** (the fourth and fifth): the save names no war leader. The
  country of each side with the highest raw war score is shown, labelled inferred (live test E).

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
    "its allies fight, and nothing is split until one whole side is out; then a peace conference "
    "splits what the winners hold (your peace aims count only then). The one shortcut is a "
    "Conditional Surrender: the losing side's war leader offers it to the strongest opponent on "
    "the diplomacy screen, and if accepted the war ends in a peace conference where the winner "
    "gets a share of the conference points. The game allows the offer only when the one offering "
    "has some surrender progress, the war has gone on for at least 3 months, the war score favours "
    "the other side by at least 50%, and it goes from the losing side's war leader to the "
    "strongest opponent. The game's AI decides, for you too, whether to offer one and whether to "
    "accept one; you cannot make or answer an offer yourself. The State of the war says what "
    "stands in the way of an offer either way, in the game's words; talk about it as a player "
    "would, and promise no surrender or peace you cannot deliver.")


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
    """(ratio, months) from the playset's defines; the 1.20 defaults when unreadable."""
    ratio, months = RATIO, MONTHS
    playset = getattr(index, "playset", None)
    if playset is None:
        return ratio, months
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


def _who(progress: float | None, since: str | None, today: str | None, months: int) -> str:
    reasons = live_reasons(progress, since, today, months)
    progress_text = f"surrender progress {percent(progress)}"
    if reasons:
        return "not now: " + "; ".join(reasons) + f" ({progress_text})"
    length = months_between(since, today)
    if progress is None or length is None:
        return f"not known yet ({progress_text}; war length unknown)"
    return (f"not ruled out by progress or length ({progress_text}, the war {length} months old); "
            "still needs the war score and the war leaders right")


def ledger_lines(me: str, *, own: float | None, enemies: dict[str, float | None],
                 since: dict[str, str], today: str | None, fighting, person: str | None = None,
                 months: int = MONTHS) -> list[str]:
    """The Conditional Surrender lines of the State of the war block (war_ledger.WarLedger.text):
    whether ``me`` could offer one now, and whether ``person`` (the human, when we fight them)
    could offer one to ``me``. ``own``: our surrender progress (0-1); ``enemies``: theirs;
    ``since``: tag -> the day the war with it began; ``fighting``: the enemies we fight now.
    [] when we fight nobody."""
    fighting = [t for t in fighting]
    if not fighting:
        return []
    # A war leader surrenders the whole side: the war that counts is the oldest one we fight.
    starts = [since[t] for t in fighting if since.get(t)]
    first = min(starts) if starts else None
    lines = [TITLE, f"  - you offering one: {_who(own, first, today, months)}"]
    if person and person.upper() in {t.upper() for t in fighting}:
        p = person.upper()
        lines.append(f"  - {p} (the person) offering one to you: "
                     f"{_who(enemies.get(p), since.get(p) or first, today, months)}")
    lines.append(f"  - the war score (the other side at least {int(RATIO * 100)}%) and who leads each "
                 "side are not in the live log: view peace shows the save's raw tallies and the "
                 "inferred leaders")
    return lines


# --- from the save (peace.SaveFacts) ---------------------------------------------------------------


def _side_total(facts, members: set[str], against: set[str]) -> dict[str, float]:
    out = {}
    for tag in members:
        out[tag] = round(sum(w.total(tag) for w in facts.wars
                             if tag in (w.first, w.second)
                             and (w.second if w.first == tag else w.first) in against), 1)
    return out


def war_view(facts, me: str, today: str | None = None, months: int = MONTHS,
             ratio: float = RATIO, person: str | None = None) -> dict:
    """The Conditional Surrender picture of ``me``'s war from the save: the raw war score of each
    side, the share computed from it (inferred), the war's length and each side's inferred leader;
    and whether ``me`` (and ``person``) could offer one by the checks the save can make."""
    me = me.upper()
    foes = facts.enemies(me)
    if not foes:
        return {}
    ours = facts.side(me)
    theirs = set(foes)
    for w in facts.wars:          # everyone at war with a member of our side is on theirs
        for a, b in ((w.first, w.second), (w.second, w.first)):
            if a in ours and b not in ours:
                theirs.add(b)
    us_scores = _side_total(facts, ours, theirs)
    them_scores = _side_total(facts, theirs, ours)
    us_total, them_total = round(sum(us_scores.values()), 1), round(sum(them_scores.values()), 1)
    whole = us_total + them_total
    starts = [w.start for w in facts.wars if me in (w.first, w.second) and w.start]
    first = min(starts, key=lambda s: _day(s) or _date.max) if starts else ""
    today = today or facts.date
    length = months_between(first, today)
    our_leader = max(sorted(us_scores), key=lambda t: us_scores[t]) if us_scores else ""
    their_leader = max(sorted(them_scores), key=lambda t: them_scores[t]) if them_scores else ""
    out: dict = {
        "what": ("Conditional Surrender: the losing side's war leader offers it to the strongest "
                 "opponent; the game's AI answers. Checks from the save; surrender progress is in "
                 "the State of the war (live)"),
        "war_began": ".".join(first.split(".")[:3]) if first else "unknown",
        "war_months": length,
        "raw_war_score": {"your_side": us_total, "their_side": them_total,
                          "note": "raw: the save's tallies (equipment, provinces, casualties, ...), "
                                  "not the percentage the game's tooltip shows"},
        "their_share_inferred": round(them_total / whole, 3) if whole else None,
        "your_share_inferred": round(us_total / whole, 3) if whole else None,
        "leaders_inferred": {"your_side": our_leader, "their_side": their_leader,
                             "how": "the country with the highest raw war score on each side; the "
                                    "save names no war leader"},
    }

    def checks(offerer_side_leader: str, offerer: str, share_for_other: float | None,
               opponent_leader: str) -> list[str]:
        why = []
        if length is not None and length < months:
            why.append(DURATION_TOO_SHORT.format(duration=length, limit=months))
        if share_for_other is not None and share_for_other < ratio:
            why.append(NOT_WARSCORE_ENOUGH.format(limit=f"{int(ratio * 100)}%",
                                                  warscore=f"{int(round(share_for_other * 100))}%")
                       + " (inferred from raw tallies)")
        if offerer_side_leader and offerer_side_leader != offerer:
            why.append(YOU_NOT_WAR_LEADER + f" (inferred: {offerer_side_leader} leads)")
        if opponent_leader:
            why.append(f"to {opponent_leader} only: "
                       + THEY_NOT_WAR_LEADER.format(leader=opponent_leader) + " (inferred)")
        return why

    out["you_offering"] = checks(our_leader, me, out["their_share_inferred"], their_leader)
    if person and person.upper() in theirs:
        p = person.upper()
        out[f"{p}_offering_to_you"] = checks(their_leader, p, out["your_share_inferred"], our_leader)
    return out
