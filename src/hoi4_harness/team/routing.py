"""Which member an alert belongs to (docs/team-play.md, "Who is woken").

An alert goes to the owner of its area straight away; the head is not asked first. The table names
areas (control-profile domains), not members, so it follows the areas when they move. An alert no
row knows goes to ``strategy``, which is the head's: a new kind of alert is never lost.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

#: Alert kind -> areas. The first area is the one that must act; the others need to know as well.
KINDS: dict[str, tuple[str, ...]] = {
    "control": ("fronts",),
    "landing": ("fronts", "navy"),
    "breakthrough": ("fronts",), "sector_collapsing": ("fronts",), "army_collapsing": ("fronts",),
    "pocket_forming": ("fronts",), "front_losing": ("fronts",), "enemy_offensive": ("fronts",),
    "battle_lost": ("fronts",), "battles_lost": ("fronts",), "battle_won": ("fronts",),
    "unassigned_divisions": ("fronts",), "battleplans_with_no_divs": ("fronts",),
    "headquarter_admiral": ("navy",), "generals": ("fronts",), "core": ("fronts",),
    "doctrine": ("doctrines",),
    "bombed": ("air",), "wings_delivered": ("air",),
    "raid_stuck": ("raids",), "raid_ready": ("raids",), "raid_completed": ("raids",),
    "raid_detected": ("raids",), "got_raided": ("raids",),
    "pride_sunk": ("navy",),
    "parties": ("politics",), "election": ("politics",), "pick_new_idea": ("politics",),
    "autonomy": ("diplomacy",), "diplo_paused": ("diplomacy",), "request": ("diplomacy",),
    "person_request": ("diplomacy",), "focus_stall": ("focus",),
    "research_idle": ("research",), "outdated_equipment": ("production",),
    "construction_done": ("construction",), "facility_captured": ("projects",),
    "bomb_ready": ("strategy", "raids"), "nuke": ("strategy",),
    "relations": ("strategy", "diplomacy"), "wargoal_expired": ("strategy", "diplomacy"),
    "civil_war": ("strategy", "fronts", "politics"), "evt": ("strategy",),
    "stale_log": ("strategy",), "stale_ledger": ("strategy",), "save_contradicted": ("strategy",),
    "fog_unreadable": ("intelligence",), "perception_dropped": ("strategy",),
}
#: The same by the alert's key, first match wins: a ``topbar`` or ``country_watch`` alert is about
#: one of a dozen things, and the timeline keeps only the key.
KEYS: tuple[tuple[re.Pattern, tuple[str, ...]], ...] = tuple((re.compile(p), a) for p, a in (
    (r"^ctl\|", ("fronts",)), (r"^core\|", ("fronts",)), (r"^landing\|", ("fronts", "navy")),
    (r"^front[:|]", ("fronts",)), (r"^contact\|", ("fronts",)), (r"^battleplans", ("fronts",)),
    (r"^gn\|", ("fronts",)), (r"^cw\|inv", ("fronts", "navy")), (r"^cw\|mine", ("navy",)),
    (r"^cw\|(trains|power|exp)", ("production",)),
    (r"^topbar\|(short_|idle_mil|low_fuel)", ("production",)), (r"^topbar\|idle_civ", ("construction",)),
    (r"^topbar\|idle_doc", ("doctrines",)), (r"^topbar\|(idle_res|research)", ("research",)),
    (r"^topbar\|few_manpower", ("politics",)), (r"^topbar\|(focus|no_focus)", ("focus",)),
    (r"^topbar\|(pp|law|advisor|idea|polit)", ("politics",)),
    (r"^picks\|", ("politics",)), (r"^pw\|", ("politics",)), (r"^au\|", ("diplomacy",)),
    (r"^fd\|", ("focus",)), (r"^fac\|", ("projects",)), (r"^bomb\|", ("air",)),
    (r"air_dm|air_subdoctrine", ("doctrines",)), (r"^dmt?\|", ("doctrines",)),
    (r"^diplo\|", ("diplomacy",)), (r"^outdated", ("production",)),
    (r"^stale_ledger", ("strategy",)),
    (r"(enemy_air_mission|planes_lost|air_superiority|wing)", ("air",)),
    (r"(enemy_fleet|ship_|naval_supremacy|convoy|battle:naval|pride_sunk)", ("navy",)),
    (r":(battles?_lost|battle:land|battle_)", ("fronts",)),
    (r":(spy|cipher|agency|operation|operative|enemy_operative|intel_band)", ("intelligence",)),
    (r":(mio_size|project_done|project|scientist|facility)", ("projects",)),
    (r":(market)", ("trade",)), (r":(resistance|compliance)", ("politics",)),
    (r":(mission_due|proposal|decision)", ("politics",)), (r":election", ("politics",)),
    (r":raid|got_raided", ("raids",)), (r"^nuke", ("strategy",)),
    (r":(civil_war)", ("strategy", "fronts", "politics")), (r":wargoal", ("strategy", "diplomacy")),
))
#: ``evt|<kind>|a|b``: wars, peace, factions (the head and the diplomat), requests (the diplomat).
_EVT_DIPLOMACY = ("60", "61")
_EVT = re.compile(r"^evt\|(\d+)\|")
UNKNOWN = ("strategy",)
#: Prefixes of kinds a module names itself (``spy_caught``, ``dlc_raid_...``).
PREFIXES = (("spy_", ("intelligence",)), ("dlc_raid", ("raids",)), ("dlc_project", ("projects",)),
            ("dlc_mio", ("projects",)), ("dlc_market", ("trade",)),
            ("dlc_op", ("intelligence",)), ("dlc_agency", ("intelligence",)),
            ("air_", ("air",)), ("navy_", ("navy",)), ("ship_", ("navy",)), ("convoy_", ("navy",)),
            ("naval_", ("navy",)), ("planes_", ("air",)), ("enemy_air", ("air",)),
            ("enemy_fleet", ("navy",)))


def areas_of(ident: str = "", kind: str = "") -> tuple[str, ...]:
    """The areas an alert touches, the one that must act first."""
    if m := _EVT.match(ident or ""):
        return ("diplomacy",) if m[1] in _EVT_DIPLOMACY else KINDS["relations"]
    for pattern, areas in KEYS:
        if ident and pattern.search(ident):
            return areas
    if kind in KINDS:
        return KINDS[kind]
    for prefix, areas in PREFIXES:
        if kind.startswith(prefix):
            return areas
    return UNKNOWN


def split(alerts: Iterable, owners: dict[str, str]) -> dict[str, list]:
    """member -> its alerts, in the order they came. Only the owner of the first area is woken; an
    alert of severity 3 also reaches the owners of its other areas."""
    out: dict[str, list] = {}
    for alert in alerts:
        areas = areas_of(getattr(alert, "ident", ""), getattr(alert, "kind", ""))
        wanted = areas if getattr(alert, "severity", 0) >= 3 else areas[:1]
        for who in dict.fromkeys(owners.get(a, "head") for a in wanted):
            out.setdefault(who, []).append(alert)
    return out
