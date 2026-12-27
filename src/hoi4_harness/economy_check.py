"""The economy check: the five habits as numbers from the newest save, for the brief and the
economy pass (guidance/levels/basic.md, "Five habits and the economy pass").

Each check fires only on a clear miss, so the line stays short and is worth reading:

- production spread thin: many military lines, most on one factory (Germany 1940-02 under the
  AI: 13 of 21 military lines on a single factory);
- no fighter line while at war (1.20: ``small_plane_airframe`` is the fighter, and
  ``*_fighter_airframe``), once the country has the military factories to spare for one
  (``FIGHTER_MIL_MIN``): live 12-15 the check told Republican Spain, 5 military factories and an
  empty rifle stockpile, that "air superiority comes first", and the model put three lines on
  fighters while its divisions went without rifles;
- the rifle stockpile nearly empty at war: divisions cannot reinforce or deploy without it;
- volunteer-only conscription at war: manpower falls as divisions train and reinforce, which is
  manpower used, not lost (live 12-15 the model read the fall as a crisis and built fewer
  divisions, and the run ended with 376k manpower unspent);
- too many templates in use (more than three, non-obsolete, with divisions);
- the economic plan: a civilian or low-mobilisation economy law at war, or still civilian after
  mid-1938 (the community opener: civilian factories in 1936-37, military from 1938).
"""

from __future__ import annotations

import re

NAVAL = re.compile(r"^(ship_hull|convoy)")
FIGHTER = re.compile(r"^small_plane_airframe|fighter")
PEACE_LAWS = ("civilian_economy", "low_economic_mobilisation", "partial_economic_mobilisation")
SPREAD_LINES = 8          # military lines before "spread thin" is considered
TEMPLATES_MAX = 3
#: Military factories below which a fighter line is not asked for: with fewer, rifles,
#: support equipment and artillery take every factory there is.
FIGHTER_MIL_MIN = 10
#: Rifles in the stockpile below which a country at war is short (a 9-battalion infantry
#: division needs about 1,000 to deploy).
RIFLES_LOW = 1000
RIFLES = re.compile(r"^infantry_equipment")


def checks(production, industry: dict | None, templates_in_use: int, laws: list[str],
           at_war: bool, date: str | None, switch: str | None = None,
           stockpile: dict | None = None, conversion: bool = False, dated: bool = True) -> list[str]:
    """``conversion``: a total conversion, where vanilla's advice (fighters first, two or three
    templates) and its equipment names cannot be assumed. ``dated``: vanilla's calendar holds."""
    dated = dated and not conversion
    out = []
    mil = (industry or {}).get("mil")
    if at_war and stockpile is not None and (not conversion or any(RIFLES.match(k) for k in stockpile)):
        rifles = sum(v for k, v in stockpile.items() if RIFLES.match(k))
        if rifles < RIFLES_LOW:
            out.append(f"rifle stockpile nearly empty at war ({rifles:,} infantry equipment): "
                       "divisions cannot reinforce or deploy; infantry equipment before anything "
                       "else")
    military = [p for p in production if not NAVAL.match(p.equipment or "")]
    singles = [p for p in military if (p.factories or 0) <= 1]
    if len(military) >= SPREAD_LINES and len(singles) * 2 >= len(military):
        out.append(f"production spread thin: {len(singles)} of {len(military)} military lines run "
                   "on one factory; put several factories on the few lines your army needs")
    if (not conversion and at_war and military
            and not any(FIGHTER.search(p.equipment or "") for p in military)
            and (mil is None or mil >= FIGHTER_MIL_MIN)):
        out.append("no fighter line while at war: air superiority comes first")
    if not conversion and templates_in_use > TEMPLATES_MAX:
        out.append(f"{templates_in_use} templates in use: two or three are enough; retire the rest")
    economy = PEACE_LAWS + ("war_economy", "tot_economic_mobilisation")
    law = next((x for x in laws if x in economy), None)
    if law in PEACE_LAWS and at_war:
        out.append(f"at war on {law}: raise the economy law")
    elif dated and law == "civilian_economy" and date and switch and date >= switch:
        out.append(f"still on civilian_economy past the playbook's switch to military factories "
                   f"({switch})")
    elif dated and law == "civilian_economy" and date and not switch and date >= "1938-07-01":
        out.append("still on civilian_economy after mid-1938: the switch to military factories is due")
    if at_war and "volunteer_only" in laws:
        out.append("at war on volunteer_only: raise the conscription law (manpower falling as "
                   "divisions train and reinforce is manpower used, not lost; build divisions "
                   "while it lasts)")
    return out


def brief_lines(found: list[str]) -> list[str]:
    if not found:
        return []
    return ["  Economy check (the economy pass is where you act on these): " + "; ".join(found)]
