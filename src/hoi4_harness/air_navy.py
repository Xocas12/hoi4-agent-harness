"""Air missions and naval task forces: what a player sees on the air and navy panels, and the
naval steering the game's AI really has (#9).

**Views** (read from the newest save's text, cached per save file):

* ``air_missions``: the country's air wings by strategic region, with mission, size and plane
  type, and the air map's colour over each region it flies in (airsup.estimate: own and faction
  fighters against the enemy's, as a band, never the enemy's plane count). The save's wing
  ``mission.type`` is a bit mask in the order of the air ``MISSION_COMMAND_POWER_COSTS`` list of
  common/defines/00_defines.lua (bit 0 AIR_SUPERIORITY ... bit 14 RECON, bit 15 NAVAL_PATROL):
  checked on a 1939 save, where every active wing's ``executing_mission`` agreed with its bit
  (1 = air_superiority, 16384 = recon) and each plane type's ``allow_mission_type`` mask held only
  missions that type can fly (fighters 2053 = superiority + interception + training).
* ``task_forces``: the country's fleets and task forces with ships, mission, region and admiral;
  enemy task forces only where a player would see them (below). The task force's
  ``mission.mission`` is an index into the naval ``MISSION_FUEL_COSTS`` list of the defines
  (0 HOLD ... 7 TRAIN, 8 RESERVE_FLEET, 9 NAVAL_INVASION_SUPPORT): checked on the same save, where
  every task force of a "Reserve fleet" read 8, and the one with ``num_convoys_in_regions`` read 4.

Enemy fleets: the save keeps no per-country record of which foreign ships were spotted, so this
shows an enemy task force only under a detection signal of ours or a partner's: a spotting process
on it (the defines' levels), a battle report of the last 72 hours that reached us (shown to us, or
our or a partner's ships in it; the report's ship list, not the task force as it is now), or, as a
low spot, a surface force in a sea region one of our task forces patrols or our naval-search planes
fly (naval strike, port strike, recon, naval patrol, mines). A fleet only sharing a region, or
docked by it, detects nothing. Submarine-only forces only by spotting or a report. Narrower than
the game (radar and coastal spotting are not modelled). No admiral, no organisation, no mission.

**Orders** (``compile_order``; each switches ``ai_strategy`` blocks by country flag, the blocks
being static mod files generated per playset by ``static_files``, so a baked plan rule and a live
mailbox op (``LIVE_OPS``) both reach the game within the hour; each prints an
``LLMB|v5|an|order|..`` marker line):

* ``naval_mission_priority``: ``naval_mission_threshold`` with a ``MISSION_*`` id. The value is
  added to the define ``MIN_NAVAL_MISSION_PRIO_TO_ASSIGN`` (patrol 200, convoy escort 100...), the
  priority a sea region needs to get that mission; vanilla JAP.txt raises convoy escort's by 150
  ("puts our threshold at 250"), ENG.txt lowers patrol's by 100.
* ``naval_invasion_priority``: ``naval_invasion_focus`` (how much the AI wants naval invasions,
  vanilla 10-400 in ENG.txt/JAP.txt), or with a sea region ``naval_invasion_support_priority``
  (ENG.txt: 200 for the Mediterranean, -100 to keep its navy out of the Bismarck Sea).
* ``invasion_sea_control``: ``naval_invasion_dominance_weight`` (documented with value 30).
* ``coast_defense`` and ``naval_blockade`` (ai_strategy/_documentation.md:708-722; no vanilla use,
  so the documentation's example values, unverified live). Blockades are written per plan.
* ``air_mission``: the region's ``strategic_air_importance`` (more / much_more: steering.py's
  blocks; avoid: -20000, the game's own value for keeping planes out). The AI picks each wing's
  mission itself from what the region holds; that loop's only script lever is the region weight.
  Missions flown over the wrong kind of region, and missions no AI request covers (paradrop,
  nuke, air supply, training, kamikaze), are refused with the reason.
* ``navy_reflex``: arms an hourly rule of the mod (navy_page.hourly_effect).

The world-tree pages are navy_page.py and air_page.py.

Not duplicated here: naval_dominance, naval_convoy_raid_region, naval_avoid_region,
strike_force_home_base and strategic_air_importance as such (set_region_order, steer_navy),
``invade`` (set_ai_directive invade). There is no separate region steer for the air
(``steer_air`` was removed as a duplicate of air_mission, #412): steering.py's ``air`` area holds
the importance blocks air_mission sets.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import hooks, navair_links
from .adapters import savegame as sg
from .game_calendar import MONTH_DAYS as _MONTH_DAYS

# --- what the save's numbers mean ----------------------------------------------------------------

#: Air missions in the order of ``MISSION_COMMAND_POWER_COSTS`` (00_defines.lua, NAir): bit i.
#: 1.20 has 18 (BARRAGE and SAM last: the NIntel AIR_MAPICON_MISSION_* lists, 00_defines.lua:4196-4215).
AIR_MISSIONS = ("air superiority", "close air support", "interception", "strategic bombing",
                "naval strike", "nuke drop", "paradrop", "naval kamikaze", "port strike",
                "logistics strike", "air supply", "training", "mine laying", "mine sweeping",
                "recon", "naval patrol", "barrage", "sam")
#: The save's ``executing_mission`` is the same list's define name in lower case (checked on 1937
#: saves: cas = bit 1, strategic_bomber = bit 3, attack_logistics = bit 9, naval_patrol = bit 15).
EXECUTING = dict(zip(("air_superiority", "cas", "interception", "strategic_bomber", "naval_bomber",
                      "drop_nuke", "paradrop", "naval_kamikaze", "port_strike", "attack_logistics",
                      "air_supply", "training", "naval_mines_planting", "naval_mines_sweeping",
                      "recon", "naval_patrol", "barrage", "sam"), AIR_MISSIONS, strict=True))
#: Naval missions in the order of ``MISSION_FUEL_COSTS`` (00_defines.lua, NNavy).
NAVAL_MISSIONS = ("hold", "patrol", "strike force", "convoy raiding", "convoy escort",
                  "mine laying", "mine sweeping", "training", "reserve fleet",
                  "naval invasion support")
#: Air missions over a sea region that look for ships (and so would show a player an enemy fleet).
SEARCHING = frozenset({"naval strike", "port strike", "recon", "naval patrol", "mine laying",
                       "mine sweeping", "naval kamikaze"})
PLANES = {"fighter": "fighter", "cv_fighter": "carrier fighter", "heavy_fighter": "heavy fighter",
          "cas": "CAS", "cv_cas": "carrier CAS", "tac_bomber": "tactical bomber",
          "strat_bomber": "strategic bomber", "nav_bomber": "naval bomber",
          "cv_nav_bomber": "carrier naval bomber", "scout_plane": "recon",
          "transport_plane": "transport", "interceptor": "interceptor",
          "maritime_patrol_plane": "maritime patrol", "suicide": "kamikaze"}
#: What airsup.estimate counts as a fighter (it compares the save's type names, pretty-printed).
_AIRSUP_TYPE = {"fighter": "fighter", "heavy_fighter": "heavy fighter", "interceptor": "interceptor",
                "cv_fighter": "cv fighter"}

MAX_CHARS = 14000


def air_mission(mask: int) -> str:
    """The missions a wing's ``mission.type`` names ('idle' for 0; several joined with ' + ', as a
    wing can hold CAS and logistics strike at once: 514 on a 1939 save)."""
    if mask <= 0:
        return "idle"
    names = [name for bit, name in enumerate(AIR_MISSIONS) if mask & (1 << bit)]
    return " + ".join(names) if names else f"mission {mask}"


def _flies(mission: str, wanted) -> bool:
    """Whether a wing's mission label holds one of ``wanted``."""
    return any(part in wanted for part in mission.split(" + "))


def _number(key: str) -> int | None:
    """A region id typed as ASCII digits; anything else (also '²', which isdigit() accepts) None."""
    return int(key) if re.fullmatch(r"[0-9]+", key) else None


def naval_mission(value: int) -> str:
    return NAVAL_MISSIONS[value] if 0 <= value < len(NAVAL_MISSIONS) else f"mission {value}"


# --- reading the save ---------------------------------------------------------------------------


def _int(value, default: int = 0) -> int:
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return default


def _num(value) -> float:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return 0.0


def _ref(value) -> int:
    """``{ id=5 type=65 }``, ``{ { id=5 ... } }`` or ``5`` -> 5."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        if "id" in value:
            return _int(value.get("id"))
        items = value.get("_items") or []
        return _ref(items[0]) if items else 0
    return _int(value)


def _block_at(text: str, key: str) -> str | None:
    """The root block ``key={...}`` (at column 0), braces included; None without one.

    str.find, not a multiline regex: on an 88 MB save the regex took 1.0-1.3 s per key, the find
    takes a few ms.

    The block is kept under what the text says (readings.mark), not under ``id(text)``: nothing
    here holds the text, so a later save of the same length can lie where it lay (#1591)."""
    from . import readings

    memo = (*readings.mark(text), key)
    if memo in _BLOCKS:
        return _BLOCKS[memo]
    if len(_BLOCKS) > 16:
        _BLOCKS.clear()
    head = f"{key}={{"
    at = 0 if text.startswith(head) else text.find("\n" + head)
    if at < 0:
        _BLOCKS[memo] = None
        return None
    open_at = text.index("{", at)
    _BLOCKS[memo] = text[open_at:sg.matching_brace(text, open_at)]
    return _BLOCKS[memo]


_BLOCKS: dict[tuple, str | None] = {}


def _starts(text: str, token: str, indent: str = "\t"):
    """Offsets just past ``token`` (e.g. ``fleet={``) wherever it starts a line after tabs or
    spaces: the fast form of ``(?m)^[ \t]*token``."""
    pos = 0
    needle = indent + token
    while True:
        at = text.find(needle, pos)
        if at < 0:
            return
        line = text.rfind("\n", 0, at) + 1
        if not text[line:at].strip(" \t"):
            yield at + len(needle)
        pos = at + len(needle)


def _country_blocks(body: str):
    """(tag, block text) for each country block one tab deep in a root block's text."""
    for match in re.finditer(r"\n\t([A-Z][A-Z0-9]{2})=\{", body):
        open_at = match.end() - 1
        yield match.group(1), body[open_at:sg.matching_brace(body, open_at)]


def read_air(text: str) -> tuple[dict[str, list[dict]], dict[int, int]]:
    """Every country's wings (``{tag: [wing]}``) and air base id -> state, from ``strategic_air``.

    Only the ``air_wing_pool`` blocks are parsed: the country blocks also hold the air combat
    record and mission statistics, most of the 4 MB, which a full parse spent 1.4-3 s on."""
    body = _block_at(text, "strategic_air")
    if body is None:
        return {}, {}
    bases = {bid: info["state"] for bid, info in read_air_bases(text).items() if info["state"]}
    out: dict[str, list[dict]] = {}
    for tag, block in _country_blocks(body):
        rows = out.setdefault(tag, [])
        pos = 0
        while True:
            at = block.find("\n\t\tair_wing_pool={", pos)
            if at < 0:
                break
            open_at = block.index("{", at)
            end = sg.matching_brace(block, open_at)
            pos = end
            pool = sg.parse_clausewitz(block[open_at + 1:end - 1])
            kind = str(pool.get("definition") or "?")
            base = _ref(pool.get("air_base"))
            for wing in sg._as_list(pool.get("air_wings")):
                if not isinstance(wing, dict):
                    continue
                mission = wing.get("mission") if isinstance(wing.get("mission"), dict) else {}
                mask = _int(mission.get("type"))
                name = air_mission(mask)
                if mission.get("executing_mission"):
                    raw = str(mission["executing_mission"])
                    name = EXECUTING.get(raw, raw.replace("_", " "))
                rows.append({
                    "wing": str(wing.get("name") or "?"), "kind": kind,
                    "type": PLANES.get(kind, kind.replace("_", " ")),
                    "planes": _int(wing.get("count")), "base": base, "state": bases.get(base),
                    "mission": name, "active": mission.get("active") == "yes",
                    "region": (_int(mission.get("strategic_region")) or None) if mask else None,
                    "efficiency": round(_num(mission.get("effectiveness")) * 100) if mask else None,
                    "experience": round(_num(wing.get("experience")), 1),
                    "can_fly": air_mission(_int(wing.get("allow_mission_type")))})
    return out, bases


def read_admirals(text: str) -> dict[int, str]:
    """Naval headquarters id -> its admiral's name (``navy_leader`` blocks of the characters)."""
    out: dict[int, str] = {}
    for end in _starts(text, "navy_leader={"):
        open_at = end - 1
        body = text[open_at:sg.matching_brace(text, open_at)]
        hq = re.search(r"naval_headquarter=\{\s*id=(\d+)", body)
        name = re.search(r'\bname=(?:"([^"]*)"|([^\s}]+))', body)
        if hq and name:
            out[int(hq.group(1))] = _person(name.group(1) or name.group(2) or "")
    return out


def _person(token: str) -> str:
    """``ENG_henry_harwood`` -> ``Henry Harwood``; a written name stays as it is."""
    if " " in token or "_" not in token:
        return token.strip() or "?"
    text = re.sub(r"^[A-Z][A-Z0-9]{2}_", "", token).replace("_", " ").strip()
    return text.title() or "?"


def read_fleets(text: str) -> list[dict]:
    """Every country's task forces, with the fleet each belongs to."""
    out: list[dict] = []
    pos = 0
    for after in _starts(text, "fleet={"):
        if after <= pos:
            continue
        open_at = after - 1
        end = sg.matching_brace(text, open_at)
        pos = end
        body = text[open_at:end]
        if "task_force=" not in body:
            continue
        fleet = sg.parse_clausewitz(body[1:-1])
        for tf in sg._as_list(fleet.get("task_force")):
            if not isinstance(tf, dict):
                continue
            ships: dict[str, int] = {}
            org = strength = 0.0
            for ship in sg._as_list(tf.get("ship")):
                if isinstance(ship, dict):
                    kind = str(ship.get("definition") or "?")
                    ships[kind] = ships.get(kind, 0) + 1
                    org += _num(ship.get("organisation"))
                    strength += _num(ship.get("strength"))
            count = sum(ships.values())
            mission = tf.get("mission") if isinstance(tf.get("mission"), dict) else {}
            regions = mission.get("accessible_regions")
            regions = [_int(r) for r in (regions.get("_items", []) if isinstance(regions, dict) else [])]
            combat = str(tf.get("last_combat_date") or "1.1.1.1")
            spotters = [_ref(x) for x in sg._as_list(tf.get("spotters"))]
            ship_ids = [_ref(ship.get("id")) for ship in sg._as_list(tf.get("ship"))
                        if isinstance(ship, dict)]
            out.append({
                "id": _ref(tf.get("id")),
                "spotting_target": _ref(mission.get("spotting_target")) or None,
                "spotting_process": _num(mission.get("spotting_process")),
                "spotters": [x for x in spotters if x],
                "ship_ids": [x for x in ship_ids if x],
                "tag": str(tf.get("logical_country") or "?"), "fleet": str(fleet.get("name") or "?"),
                "name": str(tf.get("name") or "?"), "ships": ships, "count": count,
                "location": _int(tf.get("location")), "home_base": _int(fleet.get("home_base")) or None,
                "mission": naval_mission(_int(mission.get("mission"))),
                "mission_regions": [r for r in regions if r],
                "hq": _ref(tf.get("naval_headquarter")),
                "org": round(org / count, 1) if count else None,
                "strength": round(strength / count, 1) if count else None,
                "last_combat": None if combat.startswith("1.1.1") else combat})
    return out


# --- what else the save keeps of the war at sea and in the air -------------------------------

#: Ship definitions by the categories the spotting ranges use (NNavy INTEL_LEVEL_*_MIN_CAPITALS,
#: 00_defines.lua:2018-2021): capital ships against the rest.
CAPITALS = frozenset({"battleship", "battle_cruiser", "battlecruiser", "super_heavy_battleship",
                      "heavy_cruiser", "carrier"})

#: The game counts time in hours from year -5000 (save ``time=`` fields: 60806017 on a 1941.5.1 save
#: is 1941.4.30 at 1h; checked against the newest air combat entries of that save).
_EPOCH_YEAR = -5000


def hours_date(hours: int) -> str:
    """A save ``time=`` hour count as ``Y.M.D.H`` (the game has no leap years)."""
    year, rest = divmod(int(hours), 8760)
    day, hour = divmod(rest, 24)
    month = 0
    while month < 11 and day >= _MONTH_DAYS[month]:
        day -= _MONTH_DAYS[month]
        month += 1
    return f"{year + _EPOCH_YEAR}.{month + 1}.{day + 1}.{hour}"


def date_hours(date: str) -> int | None:
    """``Y.M.D[.H]`` -> the game's hour count; None for a bad date."""
    try:
        parts = [int(x) for x in str(date).strip('"').split(".")]
    except ValueError:
        return None
    if len(parts) < 3:
        return None
    year, month, day = parts[:3]
    hour = parts[3] if len(parts) > 3 else 0
    if not 1 <= month <= 12:
        return None
    return ((year - _EPOCH_YEAR) * 365 + sum(_MONTH_DAYS[:month - 1]) + day - 1) * 24 + hour


def save_date(text: str) -> str:
    found = re.search(r'(?m)^date="([^"]+)"', text[:4000])
    return found.group(1) if found else ""


def read_air_bases(text: str) -> dict[int, dict]:
    """Air base id -> {state, capacity, level} (``strategic_air`` air_base blocks)."""
    body = _block_at(text, "strategic_air")
    out: dict[int, dict] = {}
    if body is None:
        return out
    for match in re.finditer(r"(?m)^\tair_base=\{", body):
        open_at = match.end() - 1
        chunk = body[open_at:sg.matching_brace(body, open_at)]
        ident = re.search(r"\bid=\{ id=(\d+)", chunk)
        state = re.search(r"(?m)^\t\tstate=(\d+)", chunk)
        cap = re.search(r"(?m)^\t\tcapacity=(\d+)", chunk)
        level = re.search(r"(?m)^\t\tlevel=(\d+)", chunk)
        if ident:
            out[int(ident.group(1))] = {"state": int(state.group(1)) if state else None,
                                        "capacity": int(cap.group(1)) if cap else None,
                                        "level": int(level.group(1)) if level else None}
    return out


def read_air_contacts(text: str, tag: str) -> dict[int, list[dict]]:
    """What ``tag``'s air force met, by strategic region: the ``combat_history`` of its block in
    ``strategic_air`` (each ``enemy`` entry: the other side's wing in an air fight, its tag, plane
    count, mission mask and hour). This is the country's own combat record, so it is what the game
    shows that country, not a look at the enemy's air force."""
    body = _block_at(text, "strategic_air")
    if body is None:
        return {}
    found = re.search(rf"(?m)^\t{re.escape(tag.upper())}=\{{", body)
    if not found:
        return {}
    open_at = found.end() - 1
    block = body[open_at:sg.matching_brace(body, open_at)]
    hist = re.search(r"(?m)^\t\tcombat_history=\{", block)
    if not hist:
        return {}
    start = hist.end() - 1
    parsed = sg.parse_clausewitz(block[start + 1:sg.matching_brace(block, start)])
    out: dict[int, list[dict]] = {}
    for key, entry in parsed.items():
        region = _number(str(key))
        if region is None or not isinstance(entry, dict):
            continue
        rows = []
        for enemy in sg._as_list(entry.get("enemy")):
            if isinstance(enemy, dict) and enemy.get("tag"):
                rows.append({"tag": str(enemy["tag"]), "planes": _int(enemy.get("count")),
                             "mission": air_mission(_int(enemy.get("mission"))),
                             "hours": _int(enemy.get("time"))})
        if rows:
            out[region] = rows
    return out


def read_dominance(text: str) -> dict[int, dict[str, float]]:
    """Strategic region -> {tag: naval dominance} (the top-level ``region`` block, 1.20 naval
    supremacy: ``dominance.values`` with each country's ``current``)."""
    body = _block_at(text, "region")
    out: dict[int, dict[str, float]] = {}
    if body is None:
        return out
    for match in re.finditer(r"(?m)^\t(\d+)=\{", body):
        open_at = match.end() - 1
        chunk = body[open_at:sg.matching_brace(body, open_at)]
        if "values=" not in chunk:
            continue
        values = {tag: float(cur) for tag, cur in
                  re.findall(r'\{ "([A-Z][A-Z0-9]{2})"\s*\{[^{}]*?current=([-0-9.]+)', chunk)}
        if values:
            out[int(match.group(1))] = values
    return out


def read_sunk_convoys(text: str) -> list[dict]:
    """``sunk_convoys_history``: {month (year*12 + month-1), convoys, killer, owner} rows."""
    body = _block_at(text, "sunk_convoys_history")
    if body is None:
        return []
    out = []
    for chunk in re.findall(r"sunk_convoy=\{([^{}]*)\}", body):
        month = re.search(r"\bmonth=(\d+)", chunk)
        convoys = re.search(r"\bconvoys=(\d+)", chunk)
        killer = re.search(r'killer_country="([^"]+)"', chunk)
        owner = re.search(r'owner="([^"]+)"', chunk)
        if month and convoys and killer and owner:
            out.append({"month": int(month.group(1)), "convoys": int(convoys.group(1)),
                        "killer": killer.group(1), "owner": owner.group(1)})
    return out


def month_label(month: int) -> str:
    return f"{month // 12}.{month % 12 + 1}"


def read_naval_combats(text: str) -> list[dict]:
    """The ``naval_combat_result`` blocks the save keeps (the game's battle reports): date, place,
    who was shown the report, and per side the ships with their tag and whether they sank."""
    out = []
    pos = 0
    while True:
        at = text.find("\nnaval_combat_result={", pos)
        if at < 0:
            break
        open_at = text.index("{", at)
        pos = open_at
        parsed = sg.parse_clausewitz(text[open_at + 1:sg.matching_brace(text, open_at)])
        shown = parsed.get("shown_to_countries")
        shown_tags = set(shown.get("_items", [])) if isinstance(shown, dict) else set()
        sides = {}
        for side in ("attacker", "defender"):
            rows = []
            block = parsed.get(side) if isinstance(parsed.get(side), dict) else {}
            for ship in sg._as_list(block.get("ship")):
                info = ship.get("cached_info") if isinstance(ship, dict) else None
                if isinstance(info, dict):
                    rows.append({"tag": str(info.get("tag") or "?"), "name": str(info.get("ship") or ""),
                                 "id": _ref(ship.get("unique_id")) or None,
                                 "kind": str(info.get("sprite") or "?"),
                                 "convoy": info.get("convoy") == "yes",
                                 "sunk": bool(info.get("sunk_by"))})
            sides[side] = rows
        out.append({"date": str(parsed.get("date") or ""), "location": _int(parsed.get("location")),
                    "shown": {str(t).strip('"') for t in shown_tags}, **sides})
    return out


_PICTURE: dict[tuple, dict] = {}
#: Save texts kept read: two, because the alert detectors compare the previous save with the
#: newest one, and with one entry each detector re-read both (four 88 MB parses per autosave).
PICTURES_KEPT = 2


def picture(text: str) -> dict:
    """Everything this module reads from one save text, read once (kept for the newest
    PICTURES_KEPT texts): ``air``, ``bases`` (base id -> state), ``base_info``, ``fleets``,
    ``admirals``, ``dominance``, ``sunk_convoys``, ``combats``, ``date``; ``contacts(tag)`` reads
    one country's air record."""
    # by identity: ``contacts`` holds the text for as long as its picture is kept, so no other
    # text can have its id meanwhile
    key = (id(text), len(text), text[:256], text[-64:])
    got = _PICTURE.pop(key, None)               # taken out and put back: most recently used last
    if got is None:
        from . import readings

        # #1591: the save worker's, when it has read this save for the detectors
        data, contacts = readings.sent(text, "air_navy.picture") or (read_picture(text), {})
        contacts = dict(contacts)               # contacts_of adds to it: the one sent stays as it is
        while len(_PICTURE) >= PICTURES_KEPT:
            hooks.drop_oldest(_PICTURE)

        def contacts_of(tag: str, _text=text, _cache=contacts) -> dict[int, list[dict]]:
            if tag not in _cache:
                _cache[tag] = read_air_contacts(_text, tag)
            return _cache[tag]

        contacts_of.save_text = text        # for _keep_pictures
        got = {**data, "contacts": contacts_of}
    _PICTURE[key] = got
    return got


def read_picture(text: str) -> dict:
    """``picture`` read from the text, without ``contacts``."""
    air, bases = read_air(text)
    return {"air": air, "bases": bases, "base_info": read_air_bases(text),
            "fleets": read_fleets(text), "admirals": read_admirals(text),
            "dominance": read_dominance(text), "sunk_convoys": read_sunk_convoys(text),
            "combats": read_naval_combats(text), "date": save_date(text)}


def picture_to_send(text: str, me: str) -> tuple[dict, dict]:
    """What the save worker sends of ``picture`` (readings.of_text): all of it but ``contacts``,
    and the contacts ``me`` has."""
    got = picture(text)
    return ({k: v for k, v in got.items() if k != "contacts"}, {me: got["contacts"](me)})


@hooks.by_text
def _keep_pictures(texts) -> None:
    """The pictures of any text but ``texts`` go, with the text each keeps for its contacts
    (hooks.settle_texts, #1418). The detectors compare the save before with the newest one in
    the first build from a new save only; its picture stayed until the save after."""
    for key, got in list(_PICTURE.items()):
        text = getattr(got.get("contacts"), "save_text", None)
        if not any(text is kept for kept in texts):
            _PICTURE.pop(key, None)


# --- the map: provinces to strategic regions, names -------------------------------------------

_MAPS: dict[int, tuple[dict[int, int], dict[int, str], set[int]]] = {}


def region_map(index) -> tuple[dict[int, int], dict[int, str], set[int]]:
    """(province -> strategic region, region -> name, sea region ids) of the playset."""
    if index is None or not hasattr(index, "playset"):
        return {}, {}, set()
    key = id(index)
    if key not in _MAPS:
        try:
            from .airsup import region_names
            from .regions import read_regions

            regions = read_regions(index.playset)
            provinces = {p: rid for rid, r in regions.items() for p in r.provinces}
            _MAPS[key] = (provinces, region_names(index), {rid for rid, r in regions.items() if r.sea})
        except Exception:  # noqa: BLE001 - no map files: region numbers only
            _MAPS[key] = ({}, {}, set())
    return _MAPS[key]


def province_kinds(index) -> dict[int, str]:
    """Province -> ``land``, ``sea`` or ``lake`` of the playset; empty without map files."""
    if index is None or not hasattr(index, "playset"):
        return {}
    try:
        from .regions import province_kinds as kinds

        return kinds(index.playset)
    except Exception:  # noqa: BLE001 - no map files: kinds unknown
        return {}


# --- what a player sees of enemy fleets ---------------------------------------------------------

#: Spotting progress (0-100) from which a spotted task force shows very coarse / coarse
#: information; 100 shows it exactly (NNavy SPOTTING_MISSION_DETECTION_THRESHOLD_LOW / _MEDIUM,
#: common/defines/00_defines.lua:2012-2013).
SPOT_LOW, SPOT_MEDIUM, SPOT_FULL = 10.0, 70.0, 100.0
#: level -> (half range as a share, at least this many ships, at least this many capitals)
#: (INTEL_LEVEL_LOW/MEDIUM_HALF_RANGE_PERCENTAGE, _MIN_SHIPS, _MIN_CAPITALS, 00_defines.lua:2016-2021).
SPOT_RANGE = {"low": (0.10, 3, 1), "medium": (0.05, 1, 1)}
#: Hours after a battle during which its report counts as what we know of the enemy ships in it.
COMBAT_SEEN_HOURS = 72
#: Naval missions whose task forces search their sea regions (a patrol's job is to find ships;
#: NNavy SPOTTING_* defines, 00_defines.lua:2010-2013, run the spotting process on them).
SEARCH_MISSIONS = frozenset({"patrol"})


def spot_range(true: int, level: str, seed: str, capitals: bool = False, total: int = 0) -> str:
    """A ship count as a spotted-but-not-fully-spotted task force shows it: a range of the defines'
    half width, placed by a stable hash (never centred on the truth). The seed must stay the same
    while the truth does (spotted_text: task force and true count, never the date), or ranges read
    on successive saves intersect down to the true number."""
    import zlib

    if level == "exact":
        return str(true)
    share, min_ships, min_caps = SPOT_RANGE[level]
    half = max(round(true * share), min_caps if capitals else min_ships)
    if capitals and level == "medium" and total < 4:
        half = 0    # INTEL_LEVEL_MEDIUM_HALF_RANGE_MIN_CAPITALS is overridden to 0 under 4 ships
    if half == 0:
        return str(true)
    where = (zlib.crc32(seed.encode("utf-8")) % 1000) / 1000.0
    low = max(0, round(true - where * 2 * half))
    return f"{low}-{low + 2 * half}"


def _our_reports(data: dict, me: str, friends: set[str], now: int | None) -> list[dict]:
    """The battle reports of the last COMBAT_SEEN_HOURS that reach ``me``: shown to us, or with
    one of our or a partner's ships on a side. Newest first."""
    out = []
    for c in data.get("combats", []):
        at = date_hours(c.get("date") or "")
        if at is None or (now is not None and now - at > COMBAT_SEEN_HOURS):
            continue
        ships = c.get("attacker", []) + c.get("defender", [])
        if me in c.get("shown", set()) or any(s["tag"] == me or s["tag"] in friends for s in ships):
            out.append(c)
    return sorted(out, key=lambda c: date_hours(c["date"]) or 0, reverse=True)


def _in_report(tf: dict, report: dict) -> dict[str, int]:
    """The task force's afloat ships as ``report`` lists them, matched by ship id (the report's
    ``unique_id`` is the ship's ``id`` in its task force); no ids, no match."""
    ids = set(tf.get("ship_ids") or ())
    ships = [s for side in ("attacker", "defender") for s in report.get(side, [])
             if s["tag"] == tf["tag"] and not s["sunk"] and s.get("id") in ids]
    out: dict[str, int] = {}
    for s in ships:
        out[s["kind"]] = out.get(s["kind"], 0) + 1
    return out


def spotted(data: dict, me: str, friends: set[str], foes: set[str], provinces: dict[int, int],
            sea: set[int] | None = None) -> list[dict]:
    """Enemy task forces ``me`` sees, with how well:

    * ``exact`` (spotting at 100; or the ships a battle report of the last COMBAT_SEEN_HOURS lists,
      a report shown to us or with our or a partner's ships in the battle: that report's ships,
      not the task force as it is now);
    * ``medium`` / ``low`` (a spotting process of ours or a partner's on it past the defines'
      thresholds);
    * ``low`` for a surface force in a sea region we or a partner search: a task force of ours on
      patrol there, or our search planes flying it.

    A friendly fleet merely sharing (or docked next to) a region detects nothing here. Faction
    partners share what they see. Submarine-only forces only by a spotting process or a report."""
    ours = [tf for tf in data["fleets"] if (tf["tag"] == me or tf["tag"] in friends) and tf["count"]]
    watched: set = set()
    for tf in ours:
        if tf["mission"] in SEARCH_MISSIONS:
            watched |= set(tf["mission_regions"]) or {provinces.get(tf["location"])}
    for tag, rows in data["air"].items():
        if tag == me or tag in friends:
            watched |= {w["region"] for w in rows if w["active"] and _flies(w["mission"], SEARCHING)}
    watched.discard(None)
    if sea:
        watched &= set(sea)
    process: dict[int, float] = {}
    for tf in ours:
        if tf.get("spotting_target"):
            process[tf["spotting_target"]] = max(process.get(tf["spotting_target"], 0.0),
                                                 tf.get("spotting_process") or 0.0)
    now = date_hours(data.get("date") or "")
    reports = _our_reports(data, me, friends, now)
    out = []
    for tf in data["fleets"]:
        if tf["tag"] not in foes or not tf["count"]:
            continue
        rid = provinces.get(tf["location"])
        level = None
        how = ""
        ships, count = dict(tf["ships"]), tf["count"]
        for report in reports:
            listed = _in_report(tf, report)
            if listed:
                level, how = "exact", f"in battle {report['date']}"
                ships, count = listed, sum(listed.values())
                break
        got = process.get(tf.get("id") or -1)
        if level is None and got is not None:
            level = ("exact" if got >= SPOT_FULL else "medium" if got >= SPOT_MEDIUM
                     else "low" if got >= SPOT_LOW else None)
            how = f"spotting {got:.0f}%"
        if level is None and rid in watched and not set(tf["ships"]) <= {"submarine"}:
            level, how = "low", "in a sea region we search"
        if level:
            out.append({"tag": tf["tag"], "region": rid, "id": tf.get("id"), "level": level,
                        "how": how, "ships": ships, "count": count})
    return out


def spotted_text(s: dict, date: str = "") -> str:
    """What the player reads of one spotted task force. The ranges are seeded on the task force
    and its true count only, so they hold still from save to save while the count does."""
    if s["level"] == "exact":
        return _ships(s["ships"])
    seed = f"{s['tag']}:{s.get('id')}:{s['count']}"
    caps = sum(n for k, n in s["ships"].items() if k in CAPITALS)
    return (f"{spot_range(s['count'], s['level'], seed)} ships, of them "
            f"{spot_range(caps, s['level'], f'{seed}:cap:{caps}', capitals=True, total=s['count'])}"
            f" capital ({s['level']} spotting: composition not known)")


# --- the views ----------------------------------------------------------------------------------

_CACHE: dict[tuple, dict] = hooks.per_save({})


def _read(ctx) -> dict:
    """The parsed air and navy of the newest save, kept while the file is unchanged."""
    path = getattr(ctx, "save_path", None)
    key: tuple = ("text", id(ctx))
    if path is not None:
        # the save the context's text is, not the file's stat (#905)
        key = hooks.save_stamp(ctx) or key
    held = _CACHE.get(key)
    if held is None:
        held = picture(ctx.text())
        hooks.make_room(_CACHE, key)
        _CACHE[key] = held
    return held


def sides(world, me: str) -> tuple[set[str], set[str]]:
    """(friends, enemies) of ``me`` from the public world: faction partners and wars."""
    friends: set[str] = set()
    foes: set[str] = set()
    if world is None:
        return friends, foes
    for _name, _ideology, members in getattr(world, "factions", []) or []:
        if me in members:
            friends |= set(members)
    for (kind, first, second) in (getattr(world, "relations", {}) or {}):
        if kind == "war_relation" and me in (first, second):
            foes.add(second if first == me else first)
    friends.discard(me)
    return friends - foes, foes


def _region(rid, names: dict[int, str]) -> str:
    return f"{names.get(rid) or 'region'} ({rid})" if rid else "?"


def _wing_line(w: dict) -> str:
    state = "" if w["active"] or w["mission"] == "idle" else ", not flying now"
    eff = f", {w['efficiency']}% efficiency" if w.get("efficiency") is not None and w["active"] else ""
    return (f"{w['wing']}: {w['planes']} {w['type']}, {w['mission']}{state}{eff}, "
            f"base state {w['state'] or '?'}, xp {w['experience']:g}")


def _fit(out: dict, key: str) -> dict:
    """Trim a list in ``out`` until the view fits the prompt budget."""
    import json

    while len(json.dumps(out)) > MAX_CHARS and out.get(key):
        out[key].pop()
        out["truncated"] = f"more {key} left out: open one with id"
    return out


@hooks.view("air_missions", "your air wings by region with mission, size, plane type, and the air "
            "map's colour where you fly; id=region id or wing name for the detail")
def air_view(ctx, ident: str | None) -> dict:
    from . import airsup

    data = _read(ctx)
    me = (ctx.tag or "").upper()
    mine = data["air"].get(me, [])
    _prov, names, _sea = region_map(ctx.index)
    friends, foes = sides(ctx.world, me)
    for_airsup = {tag: [{**w, "type": _AIRSUP_TYPE.get(w["kind"], w["type"]),
                         "mission": ("idle" if not w["active"] else "air_superiority" if _flies(
                             w["mission"], ("air superiority", "interception")) else "flying")}
                        for w in rows] for tag, rows in data["air"].items()}
    colour = {r: airsup.band(s) for r, s in airsup.estimate(for_airsup, me, friends, foes)}
    out: dict = {"view": "air_missions", "country": me}
    if not mine:
        return {**out, "note": "no air wings in the last save"}
    if ident:
        key = str(ident).strip()
        rid = _number(key)
        rows = ([w for w in mine if w["region"] == rid] if rid is not None
                else [w for w in mine if key.lower() in w["wing"].lower()])
        if not rows:
            return {**out, "error": f"no wing of yours flies in region {key} or is named like it"}
        if rid is not None:
            out["region"] = _region(rid, names)
            out["air"] = colour.get(rid, "no active mission of yours here, so no colour shown")
        out["wings"] = [_wing_line(w) for w in rows]
        return _fit(out, "wings")
    by_region: dict = {}
    idle: dict[str, int] = {}
    for w in mine:
        if w["mission"] == "idle" or not w["region"]:
            idle[w["type"]] = idle.get(w["type"], 0) + w["planes"]
            continue
        group = by_region.setdefault(w["region"], {})
        label = f"{w['type']} {w['mission']}" + ("" if w["active"] else " (not flying)")
        group[label] = group.get(label, 0) + w["planes"]
    regions = []
    for rid, group in sorted(by_region.items(), key=lambda kv: -sum(kv[1].values())):
        regions.append(f"{_region(rid, names)}: " + ", ".join(f"{n} {label}" for label, n in group.items())
                       + f"; air: {colour.get(rid, 'not shown (no active mission here)')}")
    out["regions"] = regions
    out["idle_planes"] = idle
    out["totals"] = {"wings": len(mine), "planes": sum(w["planes"] for w in mine)}
    out["note"] = ("air colour is an estimate from fighters on superiority/interception, yours and "
                   "your faction's against your enemies'; the enemy's plane count is not shown")
    return _fit(out, "regions")


def _ships(ships: dict[str, int]) -> str:
    return ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(ships.items(), key=lambda kv: -kv[1]))


def _where(tf: dict, provinces: dict[int, int], names: dict[int, str]) -> str:
    rid = provinces.get(tf["location"])
    return _region(rid, names) if rid else f"province {tf['location']}"


@hooks.view("task_forces", "your fleets and task forces with ships, mission, region, admiral; enemy "
            "task forces where your ships or search planes are; id=task force name or region id")
def navy_view(ctx, ident: str | None) -> dict:
    data = _read(ctx)
    me = (ctx.tag or "").upper()
    provinces, names, sea = region_map(ctx.index)
    friends, foes = sides(ctx.world, me)
    mine = [tf for tf in data["fleets"] if tf["tag"] == me]
    out: dict = {"view": "task_forces", "country": me}
    date = data.get("date") or save_date(ctx.text())
    seen = spotted({**data, "date": date}, me, friends, foes, provinces, sea)
    spotted_rows = [{"tag": x["tag"], "region": _region(x["region"], names),
                     "ships": spotted_text(x, date), "seen": x["how"]} for x in seen]

    def line(tf: dict) -> str:
        admiral = data["admirals"].get(tf["hq"])
        regions = (" in " + ", ".join(_region(r, names) for r in tf["mission_regions"][:4])
                   if tf["mission_regions"] else "")
        return (f"{tf['fleet']} / {tf['name']}: {_ships(tf['ships']) or 'no ships'}; "
                f"{tf['mission']}{regions}; at {_where(tf, provinces, names)}"
                + (f"; admiral {admiral}" if admiral else "")
                + (f"; org {tf['org']:g}" if tf["org"] is not None else "")
                + (f"; last combat {tf['last_combat']}" if tf["last_combat"] else ""))

    if ident:
        key = str(ident).strip()
        rid = _number(key)
        if rid is not None:
            out["region"] = _region(rid, names) + (" (sea)" if rid in sea else "")
            out["task_forces"] = [line(tf) for tf in mine
                                  if provinces.get(tf["location"]) == rid or rid in tf["mission_regions"]]
            out["enemy_spotted"] = [s for s in spotted_rows if s["region"].endswith(f"({rid})")]
        else:
            rows = [tf for tf in mine if key.lower() in (tf["name"] + " " + tf["fleet"]).lower()]
            if not rows:
                return {**out, "error": f"no task force or fleet of yours named like {key!r}"}
            out["task_forces"] = [line(tf) + f"; home base province {tf['home_base']}; "
                                  f"avg strength {tf['strength']}" for tf in rows]
        return _fit(out, "task_forces")
    if not mine:
        out["note"] = "no ships in the last save"
    out["task_forces"] = [line(tf) for tf in sorted(mine, key=lambda t: -t["count"])]
    out["enemy_spotted"] = spotted_rows[:30]
    out["note_enemy"] = ("enemy task forces you or your faction spot: exact at full spotting or as "
                         "a battle report you got lists them, otherwise ship-count ranges as the "
                         "game shows them; submarines only when spotted or in a report")
    return _fit(out, "task_forces")


# --- the orders ---------------------------------------------------------------------------------
#
# Every order sets country flags that switch ``ai_strategy`` blocks on (a block is on while the
# country carries its flag, ``llm_bridge_is_harness`` as in steering.py). The blocks are static
# files of the mod (``llm_bridge_navy_steer.txt``, ``llm_bridge_air_regions.txt``, generated per
# playset by ``static_files``), so the same flag works from a baked plan rule and from a live
# mailbox op (``LIVE_OPS``) without a relaunch. Only ``naval_blockade`` (a country times a sea
# region) is written per plan, to ``llmb_<TAG>_air_navy.txt``.
#
# Each order also prints ``LLMB|v5|an|order|tag=..|name=..|..`` when it runs: the marker the
# verifier and the overnight check look for (``log``, effects_documentation.md:4803).

#: The naval missions ``naval_mission_threshold`` takes (ai_strategy/_documentation.md:58).
NAVAL_THRESHOLD_IDS = {
    "patrol": "MISSION_PATROL", "convoy_escort": "MISSION_CONVOY_ESCORT",
    "strike_force": "MISSION_STRIKE_FORCE", "convoy_raiding": "MISSION_CONVOY_RAIDING",
    "mines_planting": "MISSION_MINES_PLANTING", "mines_sweeping": "MISSION_MINES_SWEEPING",
    "naval_invasion_support": "MISSION_NAVAL_INVASION_SUPPORT"}
#: The threshold is ADDED to: lower means more regions get the mission (ENG -100, JAP +150).
THRESHOLD = {"more": -100, "less": 150}
INVASION_FOCUS = {"more": 30, "much_more": 400}
INVASION_REGION = {"more": 200, "less": -100}
SEA_CONTROL = {"more": 30}
#: ``coast_defense`` (ai_strategy/_documentation.md:716-722): percent 0-100. No vanilla file uses
#: it, so the value is the documentation's example; unverified live.
COAST_DEFENSE = {"more": 100}
#: ``naval_blockade`` (ai_strategy/_documentation.md:708-714): percent, the documentation's example.
BLOCKADE = {"more": 100}
#: ``strategic_air_importance`` against a region: the game's own files keep planes out with
#: -20000 (24 uses in common/ai_strategy, "value of stocked main front in active combat is usually
#: around 35,000"). ``more`` / ``much_more`` are steering.py's blocks (10000 / 40000).
AIR_AVOID = {"avoid": -20000}

FILE = "common/ai_strategy/llmb_{tag}_air_navy.txt"
NAVY_STATIC = "common/ai_strategy/llm_bridge_navy_steer.txt"
AIR_STATIC = "common/ai_strategy/llm_bridge_air_regions.txt"
NAVY_HOURLY = "common/scripted_effects/llm_bridge_navy.txt"
AIR_HOURLY = "common/scripted_effects/llm_bridge_air.txt"
LOG = "LLMB|v5|an"


def _level(*values: str) -> dict:
    """The level field of one order: only the values its compile accepts."""
    return {"type": "string", "enum": [*values, "clear"],
            "description": " | ".join(values) + " | clear (clear: back to the game's own)"}


def flag(kind: str, ident: str, level: str) -> str:
    """The country flag that switches one static block on (the same for every country)."""
    return f"llmb_navy_{kind}_{str(ident).lower()}_{level}"


def blockade_flag(tag: str, target: str, region: str) -> str:
    return f"llmb_{tag.upper()}_navy_blockade_{target.upper()}_{region}"


def air_flag(region: str, level: str) -> str:
    if level == "avoid":
        return f"llmb_air_avoid_{region}"
    from . import steering

    return steering.flag("air", "importance", str(region), level)


def _levels(name: str, args: dict, allowed) -> str:
    level = str(args.get("level") or "").lower()
    if level != "clear" and level not in allowed:
        raise hooks.OrderError(f"{name}: level is one of {', '.join([*allowed, 'clear'])}, not {level!r}")
    return level


def _marker(name: str, **fields) -> str:
    rest = "".join(f"|{k}={v}" for k, v in fields.items())
    return f'log = "{LOG}|order|tag=[THIS.GetTag]|name={name}{rest}"'


def _switch(flags: list[str], on: str | None) -> list[str]:
    body = [f"clr_country_flag = {f}" for f in flags]
    if on:
        body.append(f"set_country_flag = {on}")
    return body


def _region_id(name: str, region, index, sea_only: bool) -> str:
    rid = str(region if region is not None else "").strip()
    if _number(rid) is None and rid:
        # a region name the model wrote ('Southern England'): the same resolver the live encoder
        # uses (mb_ops.normalise_order), so staging does not refuse what the mailbox would take
        from .mb_ops import region_id

        found = region_id(index, rid)
        if found is not None:
            rid = str(found)
    if _number(rid) is None:
        raise hooks.OrderError(f"{name}: region {region!r} is not a strategic region id (a number) "
                               "or the exact name of one")
    _prov, _names, sea = region_map(index)
    if sea_only and sea and int(rid) not in sea:
        raise hooks.OrderError(f"{name}: region {rid} is not a sea region")
    return rid


def strategy(name: str, args: dict, index) -> tuple[str, str, dict[str, int], str, str]:
    """(kind, id, levels, level, ai_strategy text without value) for one static-block order;
    refuses bad args."""
    if name == "naval_mission_priority":
        mission = str(args.get("mission") or "").lower()
        if mission not in NAVAL_THRESHOLD_IDS:
            raise hooks.OrderError(f"mission is one of {', '.join(NAVAL_THRESHOLD_IDS)}, not {mission!r}")
        level = _levels(name, args, THRESHOLD)
        return ("mission", mission, THRESHOLD, level,
                f"type = naval_mission_threshold id = {NAVAL_THRESHOLD_IDS[mission]}")
    if name == "naval_invasion_priority":
        region = args.get("region")
        if region in (None, ""):
            if str(args.get("level") or "").lower() == "less":
                raise hooks.OrderError("there is no documented way to make the AI want fewer naval "
                                       "invasions overall; name a sea region to keep its invasions out")
            return ("invfocus", "all", INVASION_FOCUS, _levels(name, args, INVASION_FOCUS),
                    "type = naval_invasion_focus")
        rid = _region_id(name, region, index, sea_only=True)
        return ("invregion", rid, INVASION_REGION, _levels(name, args, INVASION_REGION),
                f"type = naval_invasion_support_priority id = {rid}")
    if name == "invasion_sea_control":
        return ("invsea", "all", SEA_CONTROL, _levels(name, args, SEA_CONTROL),
                "type = naval_invasion_dominance_weight")
    if name == "coast_defense":
        rid = _region_id(name, args.get("region"), index, sea_only=True)
        return ("coast", rid, COAST_DEFENSE, _levels(name, args, COAST_DEFENSE),
                f"type = coast_defense id = {rid}")
    raise hooks.OrderError(f"{name} is not an air/navy order")


def compile_order(name: str, args: dict, tag: str, index=None) -> list[str]:
    """The effect lines of one air/navy order in the country's scope (OrderError to refuse).
    The same body serves the baked plan (``hooks.order``) and the live mailbox (``LIVE_OPS``)."""
    args = dict(args or {})
    if name in ("naval_mission_priority", "naval_invasion_priority", "invasion_sea_control",
                "coast_defense"):
        kind, ident, levels, level, _text = strategy(name, args, index)
        body = _switch([flag(kind, ident, lv) for lv in levels],
                       None if level == "clear" else flag(kind, ident, level))
        return [" ".join([*body, _marker(name, id=ident, level=level)])]
    if name == "naval_blockade":
        target = str(args.get("target") or "").upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", target):
            raise hooks.OrderError(f"naval_blockade: target is a country tag, not {target!r}")
        if target == tag.upper():
            raise hooks.OrderError("naval_blockade: a country does not blockade itself")
        rid = _region_id(name, args.get("region"), index, sea_only=True)
        level = _levels(name, args, BLOCKADE)
        on = None if level == "clear" else blockade_flag(tag, target, rid)
        body = _switch([blockade_flag(tag, target, rid)], on)
        return [" ".join([*body, _marker(name, target=target, id=rid, level=level)])]
    if name == "air_mission":
        return [air_mission_effect(args, index)]
    if name == "navy_reflex":
        return [reflex_effect(args, index)]
    raise hooks.OrderError(f"{name} is not an air/navy order")


# --- air missions: what the game lets a country's own AI be told -------------------------------
#
# A player picks a wing, a region and a mission. The game's AI (which runs an LLM country) picks
# its wings' missions itself: every DAYS_BETWEEN_AIR_PRIORITIES_UPDATE (4) days it scores each
# region (NAI, 00_defines.lua:2927) and asks for the missions the region's contents call for:
# CAS per enemy division and per combat (LAND_COMBAT_CAS_PER_ENEMY_ARMY / _PER_COMBAT), fighters
# per enemy plane, naval bombers per enemy ship (NAVAL_STRIKE_PLANES_PER_SHIP), port strike per
# ship in port, strategic bombers per factory (STR_BOMB_*), mine planes per home/enemy coast
# (MINES_PLANTING_*), 00_defines.lua:2950-3040. The one lever script has on that loop is the
# region's weight, ``strategic_air_importance`` (ai_strategy/_documentation.md:657-664). So
# ``air_mission`` raises (or lowers) the region the mission is for, and the AI sends the wings
# that suit what is there; a mission over the wrong kind of region is refused, and so are the
# missions no AI request covers. A mission written into a wing (memory) would be undone by the
# AI's next air update within 4 days, so the live channel carries the same flag, not a wing write.

#: mission -> (where it is flown: land | sea | any, what the AI asks for it in that region).
AIR_ORDER_MISSIONS = {
    "air_superiority": ("any", "fighters against the enemy planes it sees there"),
    "interception": ("any", "interceptors against enemy bombers passing through"),
    "cas": ("land", "close air support for every division and battle of yours there"),
    "close_air_support": ("land", "close air support for every division and battle of yours there"),
    "strategic_bombing": ("land", "strategic bombers on the enemy factories there"),
    "logistics_strike": ("land", "logistics strikes on the enemy armies there"),
    "naval_strike": ("sea", "naval bombers against the enemy ships there"),
    "naval_patrol": ("sea", "patrol planes that spot enemy fleets there"),
    "port_strike": ("sea", "port strikes on enemy ships in the ports of that region"),
    "mines_laying": ("sea", "mine laying off the coasts it borders"),
    "mines_sweeping": ("sea", "mine sweeping where the enemy laid mines"),
    "recon": ("any", "recon planes"),
}
#: missions no AI request covers, with what to do instead.
AIR_ORDER_REFUSED = {
    "paradrop": "a paradrop is a land operation: use the front orders' paradrop target (Track 8)",
    "nuke_drop": "the AI's nuclear strikes are not steered by any ai_strategy",
    "air_supply": "the AI flies air supply to its own cut-off divisions; there is no strategy for it",
    "training": "the AI trains idle wings in peace by itself; leave wings idle (air_mission avoid "
                "elsewhere) to let it",
    "naval_kamikaze": "kamikaze wings follow the naval strike requests: order naval_strike",
}
AIR_LEVELS = ("more", "much_more", "avoid")


def air_mission_effect(args: dict, index) -> str:
    mission = str(args.get("mission") or "").lower().replace(" ", "_")
    if mission in AIR_ORDER_REFUSED:
        raise hooks.OrderError(f"air_mission {mission}: {AIR_ORDER_REFUSED[mission]}")
    if mission not in AIR_ORDER_MISSIONS:
        raise hooks.OrderError(f"air_mission: mission is one of {', '.join(AIR_ORDER_MISSIONS)}, "
                               f"not {mission!r}")
    where, _what = AIR_ORDER_MISSIONS[mission]
    rid = _region_id("air_mission", args.get("region"), index, sea_only=False)
    _prov, _names, sea = region_map(index)
    if sea and where == "sea" and int(rid) not in sea:
        raise hooks.OrderError(f"air_mission {mission}: region {rid} is land; {mission} is flown "
                               "over a sea region")
    if sea and where == "land" and int(rid) in sea:
        raise hooks.OrderError(f"air_mission {mission}: region {rid} is a sea region; {mission} is "
                               "flown over land")
    level = str(args.get("level") or "more").lower()
    if level not in (*AIR_LEVELS, "clear"):
        raise hooks.OrderError(f"air_mission: level is one of {', '.join(AIR_LEVELS)} or clear, not "
                               f"{level!r}")
    body = _switch([air_flag(rid, lv) for lv in AIR_LEVELS],
                   None if level == "clear" else air_flag(rid, level))
    return " ".join([*body, _marker("air_mission", id=rid, mission=mission, level=level)])


# --- reflexes: rules the mod runs every game hour (llm_bridge_navy_hourly) ----------------------

#: convoy_threat (triggers_documentation.md:2364, 0-1) above which the escort reflex raises convoy
#: escort, and below which it lets it go again.
ESCORT_ON, ESCORT_OFF = 0.25, 0.10
REFLEXES = ("convoy_escort", "contest", "watch")


def reflex_flag(kind: str, region: str | None = None) -> str:
    return f"llmb_navy_reflex_{kind}" + (f"_{region}" if region else "")


#: What a reflex raises when it fires, on flags of its own that switch blocks of its own (in
#: llm_bridge_navy_steer.txt), so a reflex never sets or clears the flags of the model's orders:
#: the escort reflex's convoy escort threshold, and the contest reflex's naval dominance per region.
ESCORT_UP = "llmb_navy_reflex_escort_up"
#: naval_dominance value of a fired contest: steering's ``much_more`` for steer_navy dominance.
CONTEST_VALUE = 100


def contest_up_flag(region: str) -> str:
    return f"llmb_navy_reflex_contest_up_{region}"


def reflex_state(kind: str, region: str | None = None) -> list[str]:
    """The flags an armed reflex sets as it runs (its raise and the state it reads); disarming
    clears them, so nothing it turned on outlives it."""
    if kind == "convoy_escort":
        return [ESCORT_UP]
    if kind == "contest":
        return [contest_up_flag(region)]
    # watch: the control state it read, and the contest that only runs under a watch
    return [f"llmb_navy_enemy_ctl_{region}", f"llmb_navy_our_ctl_{region}",
            reflex_flag("contest", region), contest_up_flag(region)]


def reflex_effect(args: dict, index) -> str:
    """Arm or disarm one hourly reflex: ``convoy_escort`` (raise convoy escort while convoy_threat
    is over 25%), ``contest`` (seek naval dominance in a sea region the enemy takes control of),
    ``watch`` (log every change of naval control in a sea region, which wakes the model)."""
    kind = str(args.get("kind") or "").lower()
    if kind not in REFLEXES:
        raise hooks.OrderError(f"navy_reflex: kind is one of {', '.join(REFLEXES)}, not {kind!r}")
    on = args.get("on", True)
    on = on if isinstance(on, bool) else str(on).lower() in ("1", "yes", "true", "on")
    rid = None
    if kind in ("contest", "watch"):
        rid = _region_id("navy_reflex", args.get("region"), index, sea_only=True)
    name = reflex_flag(kind, rid)
    body = [f"set_country_flag = {name}" if on else f"clr_country_flag = {name}"]
    if not on:
        body += [f"clr_country_flag = {f}" for f in reflex_state(kind, rid)]
    if kind == "contest":
        # contest needs the watch on the same region (that is where control is read)
        body.append(f"set_country_flag = {reflex_flag('watch', rid)}" if on else "")
    return " ".join(b for b in [*body, _marker("navy_reflex", kind=kind, id=rid or "all",
                                                  on="yes" if on else "no")] if b)


def _plan_order(name: str):
    def fn(args: dict, tag: str, index) -> list[str]:
        return compile_order(name, args, tag, index)
    return fn


hooks.order("naval_mission_priority",
            "How readily your navy takes a mission (patrol, convoy_escort, strike_force, "
            "convoy_raiding, mines_planting, mines_sweeping, naval_invasion_support): more = more "
            "sea regions get it, less = fewer (the game's naval_mission_threshold); clear undoes it.",
            {"type": "object",
             "properties": {"mission": {"type": "string", "enum": list(NAVAL_THRESHOLD_IDS)},
                            "level": _level(*THRESHOLD)},
             "required": ["mission", "level"]})(_plan_order("naval_mission_priority"))
hooks.order("naval_invasion_priority",
            "How much your navy wants naval invasions (no region: more | much_more | clear), or how "
            "much it supports invasions through one sea region (region id: more | less | clear).",
            {"type": "object", "properties": {"level": _level("more", "much_more", "less"),
                                "region": {"type": ["string", "integer"],
                                           "description": "A sea region id (less needs one)."}},
             "required": ["level"]})(_plan_order("naval_invasion_priority"))
hooks.order("invasion_sea_control",
            "More of your navy fights for control of the sea regions your invasions cross "
            "(level more | clear).",
            {"type": "object", "properties": {"level": _level(*SEA_CONTROL)}, "required": ["level"]}
            )(_plan_order("invasion_sea_control"))
hooks.order("coast_defense",
            "Your navy guards the coast of one sea region (the game's coast_defense; level more | "
            "clear).",
            {"type": "object", "properties": {"region": {"type": ["string", "integer"]},
                                              "level": _level(*COAST_DEFENSE)},
             "required": ["region", "level"]})(_plan_order("coast_defense"))
hooks.order("naval_blockade",
            "Your navy blockades one country in one sea region (the game's naval_blockade; level "
            "more | clear). Takes effect with the next plan install, not live.",
            {"type": "object", "properties": {"target": {"type": "string"},
                                              "region": {"type": ["string", "integer"]},
                                              "level": _level(*BLOCKADE)},
             "required": ["target", "region", "level"]})(_plan_order("naval_blockade"))
hooks.order("air_mission",
            "Send your air force to a strategic region for a mission (air_superiority, "
            "interception, cas, strategic_bombing, logistics_strike, naval_strike, naval_patrol, "
            "port_strike, mines_laying, mines_sweeping, recon): level more | much_more raises the "
            "region in your AI's air plan, avoid keeps your planes out, clear undoes it. Your AI "
            "then flies the missions the region calls for with the planes that suit them (CAS where "
            "your divisions fight, naval strike where enemy ships are); it re-plans every 4 days.",
            {"type": "object",
             "properties": {"mission": {"type": "string", "enum": list(AIR_ORDER_MISSIONS)},
                            "region": {"type": ["string", "integer"]},
                            "level": {"type": "string", "enum": [*AIR_LEVELS, "clear"]}},
             "required": ["mission", "region"]})(_plan_order("air_mission"))
hooks.order("navy_reflex",
            "Arm (on=true) or disarm an hourly navy reflex the mod runs without waiting for you: "
            "convoy_escort (more convoy escort while convoy threat is over 25%, back under 10%), "
            "contest (seek naval dominance in a sea region as soon as the enemy controls it), "
            "watch (tell you within the hour when naval control of a sea region changes).",
            {"type": "object", "properties": {"kind": {"type": "string", "enum": list(REFLEXES)},
                                              "region": {"type": ["string", "integer"]},
                                              "on": {"type": "boolean"}},
             "required": ["kind"]})(_plan_order("navy_reflex"))

ORDER_NAMES = ("naval_mission_priority", "naval_invasion_priority", "invasion_sea_control",
               "coast_defense", "naval_blockade", "air_mission", "navy_reflex")


@hooks.mod_files
def strategy_file(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
    """The per-plan blocks: one naval_blockade block per (target, region) the plan uses. Every
    other air/navy order switches a static block of the mod (static_files)."""
    tag = tag.upper()
    blocks: dict[str, str] = {}
    for rule in (plan or {}).get("rules") or []:
        for action in (rule or {}).get("do") or []:
            if not isinstance(action, dict) or action.get("name") != "naval_blockade":
                continue
            args = dict(action.get("arguments") or {})
            try:
                compile_order("naval_blockade", args, tag, index)
            except ValueError:  # OrderError: the compiler named it already
                continue
            if str(args.get("level") or "").lower() == "clear":
                continue
            target = str(args["target"]).upper()
            rid = str(args["region"]).strip()
            name = blockade_flag(tag, target, rid)
            blocks[name] = "\n".join([
                f"{name} = {{",
                f"\tenable = {{ tag = {tag} has_country_flag = {name} }}",
                "\tabort_when_not_enabled = yes",
                f"\tai_strategy = {{ type = naval_blockade target_country = {target} id = {rid} "
                f"value = {BLOCKADE['more']} }}",
                "}", ""])
    if not blocks:
        return {}
    head = ("# WRITTEN by hoi4-harness (src/hoi4_harness/air_navy.py) for " + tag + ": naval "
            "blockades of the baked plan.\n# Each block is on while the country carries its flag "
            "(set by the plan's order). Do not edit by hand.\n\n")
    return {FILE.format(tag=tag): head + "\n".join(blocks[k] for k in sorted(blocks))}


@hooks.news
def hourly_news(line: str, tag: str) -> str | None:
    """A note for the chat from the hourly navy/air lines (ship or planes lost, naval control
    changed, a reflex acted) of ``tag``."""
    if "|an|" not in line:
        return None
    from . import air_page, navy_page

    found = navy_page.alerts_from_line(line, tag) + air_page.alerts_from_line(line, tag)
    return "; ".join(a.text for a in found) or None


# --- live ops (Track 5's mailbox: mb_ops collects LIVE_OPS by import) ---------------------------


_LIVE_INDEX: list = [None]


def bind_index(index) -> None:
    """Give the live ops the playset index, so they check sea against land regions as the plan
    path does. Until one is bound (or while its map cannot be read) a live op that names a region
    is refused rather than sent unchecked."""
    _LIVE_INDEX[0] = index


def _live_body(name: str):
    def body(tag: str, args: dict) -> str:
        index = _LIVE_INDEX[0]
        if args and args.get("region") not in (None, "") and (index is None
                                                              or not region_map(index)[2]):
            raise hooks.OrderError(f"{name}: no playset map is bound to the live channel "
                                   "(air_navy.bind_index), so region "
                                   f"{args.get('region')!r} cannot be checked as sea or land")
        return " ".join(compile_order(name, args, tag, index))
    return body


def _schema(name: str) -> dict:
    return hooks.ORDERS[name].parameters


#: Every order whose flags switch a static block: a mailbox write reaches the game within the
#: hour. naval_blockade is plan-only (its blocks are written per plan).
LIVE_OPS = [navair_links.live_op(f"an_{name}", _schema(name), _live_body(name))
            for name in ("naval_mission_priority", "naval_invasion_priority", "invasion_sea_control",
                         "coast_defense", "air_mission", "navy_reflex")]


# --- the static mod files, generated per playset ------------------------------------------------


def _static_block(name: str, strategy_text: str) -> list[str]:
    return [f"{name} = {{",
            f"\tenable = {{ llm_bridge_is_harness = yes has_country_flag = {name} }}",
            f"\tabort = {{ OR = {{ llm_bridge_is_harness = no NOT = {{ has_country_flag = {name} }} }} }}",
            f"\tai_strategy = {{ {strategy_text} }}",
            "}", ""]


def navy_static(sea: list[str]) -> str:
    out = ["# GENERATED by src/hoi4_harness/air_navy.py (static_files) from the playset's sea regions.",
           "# Do not edit by hand. One block per (order, id, level), on while the country carries its",
           "# flag (air_navy.flag); the plan's orders and the live mailbox set the flags.",
           "# Strategy types: ai_strategy/_documentation.md:54-61 (naval_mission_threshold,",
           "# naval_invasion_focus, naval_invasion_dominance_weight), :338-399, :716-722 (coast_defense).",
           ""]
    for mission, ident in NAVAL_THRESHOLD_IDS.items():
        for level, value in THRESHOLD.items():
            out += _static_block(flag("mission", mission, level),
                                 f"type = naval_mission_threshold id = {ident} value = {value}")
    # The reflexes' own blocks (navy_reflex): on while the hourly rule has fired, apart from the
    # model's order flags. naval_dominance: common/ai_strategy/_documentation.md:686-690.
    out += _static_block(ESCORT_UP, f"type = naval_mission_threshold id = "
                                    f"{NAVAL_THRESHOLD_IDS['convoy_escort']} value = {THRESHOLD['more']}")
    for level, value in INVASION_FOCUS.items():
        out += _static_block(flag("invfocus", "all", level), f"type = naval_invasion_focus value = {value}")
    for level, value in SEA_CONTROL.items():
        out += _static_block(flag("invsea", "all", level),
                             f"type = naval_invasion_dominance_weight value = {value}")
    for rid in sea:
        for level, value in INVASION_REGION.items():
            out += _static_block(flag("invregion", rid, level),
                                 f"type = naval_invasion_support_priority id = {rid} value = {value}")
        for level, value in COAST_DEFENSE.items():
            out += _static_block(flag("coast", rid, level),
                                 f"type = coast_defense id = {rid} value = {value}")
        out += _static_block(contest_up_flag(rid),
                             f"type = naval_dominance id = {rid} value = {CONTEST_VALUE}")
    return "\n".join(out)


def air_static(every: list[str]) -> str:
    out = ["# GENERATED by src/hoi4_harness/air_navy.py (static_files) from the playset's strategic",
           "# regions. Do not edit by hand. air_mission level=avoid: keep the AI's planes out of the",
           "# region (strategic_air_importance, ai_strategy/_documentation.md:657-664; the game's own",
           "# files use -20000 for this). more / much_more are steering.py's blocks",
           "# (llm_bridge_steer_regions.txt).",
           ""]
    for rid in every:
        out += _static_block(air_flag(rid, "avoid"),
                             f"type = strategic_air_importance id = {rid} value = {AIR_AVOID['avoid']}")
    return "\n".join(out)


def static_files(playset) -> dict[str, str]:
    """The playset's static navy/air files: steering blocks and the two hourly reflex effects."""
    from . import steering

    every, sea = steering.regions(playset)
    every_l = sorted(every, key=int)
    sea_l = sorted(sea, key=int)
    from . import air_page, navy_page

    return {NAVY_STATIC: navy_static(sea_l), AIR_STATIC: air_static(every_l),
            NAVY_HOURLY: navy_page.hourly_effect(sea_l), AIR_HOURLY: air_page.hourly_effect()}


def write_static(playset, mod_dir: Path) -> list[Path]:
    out = []
    for rel, text in static_files(playset).items():
        path = Path(mod_dir) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        out.append(path)
    return out
