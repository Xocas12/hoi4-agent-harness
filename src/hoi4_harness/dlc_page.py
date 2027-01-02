"""Track 9b: the DLC systems of the world tree (``dlc/*.md``), their alerts, and the mod lines.

One page per system a player has a screen for, each built from the save the tree already holds
(no second read of the file) and the playset's definitions:

=========================  ==============================================  =====================
page                       what it shows (own country unless said)         levers (orders)
=========================  ==============================================  =====================
dlc/balance_of_power.md    value, sides, trend, the active range and its   take_decision (the
                           effects, every range with its bounds            BoP category)
dlc/mio.md                 the ``mio`` view + the tree of every MIO with   unlock_mio_trait,
                           unspent points                                  prefer_mio_trait,
                                                                           attach_mio_policy
dlc/special_projects.md    ``special_projects`` + ``nukes`` views          prefer_special_
                                                                           project
dlc/raids.md               ``raids`` view                                  raid_priority
dlc/faction.md             ``faction_detail`` view                         faction_initiative_
                                                                           priority, diplomacy
dlc/market.md              own offers, own contracts (bought and sold),    steer_market
                           every country's offers (the market screen)
dlc/occupation.md          own occupied areas: resistance, compliance,     set_occupation_law,
                           garrison fill; collaboration in other countries steer_production
                                                                           garrison, spy_mission
dlc/exile.md               exiled or not, host, legitimacy; exiles you     (none: the game's)
                           host and theirs (public on the diplomacy map)
dlc/volunteers_lend_lease  lend-lease sent and received, incoming          set_ai_directive
.md                        proposals, volunteers (world_public)            volunteers|lend_lease
dlc/decisions_missions.md  active missions with days left and deadline,    take_decision
                           timed decisions, cooldowns
dlc/characters.md          ``leader`` view (leader, advisors, traits),     hire_advisor,
                           scientists                                      fire_advisor
dlc/peace.md               ``peace`` view                                  peace_aims
dlc/claims.md              ``claims`` + ``proposals`` views                diplomacy_act ...
dlc/rules.md               ``rules`` view                                  (set before start)
dlc/INDEX.md               the table above with each page's state
=========================  ==============================================  =====================

Fog: every page holds the country's own screens, or what a player sees of everyone (the market's
offers, governments in exile and their hosts, the rules). Another country's balance of power,
contracts, missions, collaboration in third countries and occupation are not shown: no screen
shows them. Numbers about another country pass through ``fog.show`` where one is shown at all.

Alerts (``detect_save`` diffs two saves; ``detect_lines`` reads ``LLMB|v5|dlc|`` lines from
mod/llm_bridge/common/scripted_effects/llm_bridge_dlc.txt and ..._on_actions.txt): a BoP range
entered, a mission due within 30 / 7 days, an occupied area's resistance over 50%, a peace
conference, becoming a government in exile, a MIO with new unspent points, a special project
finished, a contract started or finished, new incoming lend-lease/requests, a faction goal done.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import gencache, hooks
from .adapters import savegame as sg
from .domain_glue import (
    _BLOCKS,
    Alert,
    LiveOp,  # noqa: F401 - the shape other modules' LIVE_OPS use
    _key,
    detector,
    open_view,
    own_block,
    register_page,
    save_date,
    save_text_of,
)
from .world_news import iso_day

# --- the save, read once per (save, country) ------------------------------------------------------

def _items(value) -> list:
    if isinstance(value, dict):
        return list(value["_items"]) if set(value) == {"_items"} else [value]
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


#: Per save: (save key, {(reader, tag): result}). The readers below are pure in (save, tag) and
#: every log pass renders the pages again (and alerts.run takes a snapshot): without this the
#: market and exile scans of an 88 MB save cost ~0.2 s a pass (the log-pass budget is 0.5 s).
_PER_SAVE: dict = {"key": None, "v": {}}


def _per_save(fn):
    import functools

    @functools.wraps(fn)
    def wrapper(text: str, tag: str):
        key = _key(text)
        memo = _PER_SAVE
        if memo["key"] != key:
            memo = {"key": key, "v": {}}
            _PER_SAVE.update(memo)
        slot = (fn.__name__, str(tag).upper())
        got = memo["v"].get(slot)
        if got is None:
            got = memo["v"][slot] = fn(text, tag)
        return got

    return wrapper


# Literal-prefixed patterns (no re.M): the engine skips to each "\n" fast on an 88 MB save.
_COUNTRY = re.compile(r"\n\t([A-Z][A-Z0-9]{2})=\{\n")
_TOP_KEY = re.compile(r"\n[a-z_]+=")


def country_starts(text: str) -> tuple[list[int], list[str]]:
    """Start offsets and tags of the ``countries`` children, by the layout the game writes (one
    tab, ``TAG={``); bisect an offset into them to know whose block a match is in."""
    key = ("starts", *_key(text))
    if key in _BLOCKS:
        return _BLOCKS[key]["v"]
    found = text.find("\ncountries={")
    start = re.compile(r"countries=\{").match(text, found + 1) if found >= 0 else None
    pos, tags = [], []
    if start:
        end = _TOP_KEY.search(text, start.end())
        for m in _COUNTRY.finditer(text, start.end(), end.start() if end else len(text)):
            pos.append(m.start() + 1)
            tags.append(m.group(1))
    _BLOCKS[key] = {"v": (pos, tags)}
    return pos, tags


def owner_at(text: str, offset: int) -> str | None:
    pos, tags = country_starts(text)
    i = bisect.bisect_right(pos, offset) - 1
    return tags[i] if i >= 0 else None


def _equipment_names(text: str) -> dict[str, str]:
    key = ("eq", *_key(text))
    if key not in _BLOCKS:
        _BLOCKS[key] = {"v": sg._equipment_names_fast(text)}
    return _BLOCKS[key]["v"]


def _eq_list(block, names: dict[str, str]) -> list[str]:
    out = []
    for e in _items((block or {}).get("equipment") if isinstance(block, dict) else None):
        if not isinstance(e, dict):
            continue
        ident = e.get("id")
        ident = ident.get("id") if isinstance(ident, dict) else ident
        amount = _f(e.get("amount"))
        if amount:
            out.append(f"{names.get(str(ident), 'equipment ' + str(ident))} x{amount:g}")
    return out


# --- balance of power -----------------------------------------------------------------------------

BOP_FOLDER = "common/bop"


@dataclass
class Range:
    id: str
    low: float
    high: float
    side: str = ""
    modifier: str = ""


@dataclass
class BopDef:
    id: str
    left: str = ""
    right: str = ""
    category: str = ""
    ranges: list[Range] = field(default_factory=list)


def _modifier_text(block) -> str:
    if not isinstance(block, dict):
        return ""
    return ", ".join(f"{k} {v}" for k, v in block.items() if k != "_items" and not isinstance(v, dict))


def parse_bop(text: str) -> dict[str, BopDef]:
    out = {}
    for bop_id, body in sg.parse_clausewitz(text).items():
        if not isinstance(body, dict) or bop_id.startswith("_"):
            continue
        d = BopDef(bop_id, str(body.get("left_side") or ""), str(body.get("right_side") or ""),
                   str(body.get("decision_category") or ""))
        for r in _items(body.get("range")):
            if isinstance(r, dict) and r.get("id"):
                d.ranges.append(Range(r["id"], _f(r.get("min")), _f(r.get("max")), "",
                                      _modifier_text(r.get("modifier"))))
        for side in _items(body.get("side")):
            if not isinstance(side, dict):
                continue
            for r in _items(side.get("range")):
                if isinstance(r, dict) and r.get("id"):
                    d.ranges.append(Range(r["id"], _f(r.get("min")), _f(r.get("max")),
                                          str(side.get("id") or ""), _modifier_text(r.get("modifier"))))
        d.ranges.sort(key=lambda r: r.low)
        out[bop_id] = d
    return out


def bop_defs(index=None, game_dir: Path | None = None) -> dict[str, BopDef]:
    """Every balance of power of the playset (or of an install folder)."""
    paths: list[Path] = []
    if index is not None and getattr(index, "playset", None) is not None:
        hit = getattr(index, "_llmb_bop", None)
        if hit is not None:
            return hit
        from . import industry_files as files

        paths = list(files.source_files(index, BOP_FOLDER).values())
    elif game_dir is not None:
        paths = sorted((Path(game_dir) / BOP_FOLDER).glob("*.txt"))
    out: dict[str, BopDef] = {}
    for path in paths:
        if path.name.startswith("_"):
            continue
        try:
            out.update(parse_bop(path.read_text(encoding="utf-8-sig", errors="replace")))
        except (OSError, ValueError):
            continue
    if index is not None and paths:
        try:
            index._llmb_bop = out
        except AttributeError:
            pass
    return out


@_per_save
def read_bop(text: str, tag: str) -> list[dict]:
    """The country's balances of power from the save's top-level ``power_balance`` (a balance
    without a ``countries`` list is taken as its template's tag's, as ITA's in the 1941 save)."""
    key = ("bop", *_key(text))
    if key not in _BLOCKS:
        _BLOCKS[key] = {"v": sg.top_block(text, "power_balance") or {}}
    block = _BLOCKS[key]["v"]
    out = []
    for b in _items((block.get("power_balances") or {}) if isinstance(block, dict) else None):
        if not isinstance(b, dict):
            continue
        holders = [str(c) for c in _items(b.get("countries"))]
        template = str(b.get("template") or "")
        if tag.upper() not in holders and not (not holders and template.startswith(tag.upper() + "_")):
            continue
        out.append({"id": template, "value": round(_f(b.get("value")), 3),
                    "left": b.get("left_side"), "right": b.get("right_side"),
                    "trending": b.get("trending_side"),
                    "modifiers": [str(m) for m in _items(b.get("modifier"))]})
    return out


def active_range(d: BopDef | None, value: float) -> Range | None:
    if d is None:
        return None
    inside = [r for r in d.ranges if r.low <= value <= r.high]
    if not inside:
        return None
    # On a shared bound the range nearer the centre is the one the game keeps (a value of
    # exactly -0.1 sits in both the centre and the side's weakest range): take the narrowest.
    return min(inside, key=lambda r: r.high - r.low)


def bop_page(ctx) -> str:
    tag, text = str(ctx.tag).upper(), save_text_of(ctx)
    lines = [f"# Balance of power: {tag}", ""]
    if not text:
        return "\n".join(lines + ["No save read yet.", ""])
    found = read_bop(text, tag)
    if not found:
        return "\n".join(lines + ["Your country has no balance of power in this save.", "",
                                  "Another country's balance is not shown: no screen of the game "
                                  "shows it.", ""])
    defs = bop_defs(getattr(ctx, "index", None), getattr(ctx, "game_dir", None))
    for b in found:
        d = defs.get(b["id"])
        now = active_range(d, b["value"])
        side = "right" if b["value"] > 0 else "left" if b["value"] < 0 else "centre"
        lines += [f"## {b['id']}", f"Value {b['value']:+.3f} (-1 {b['left']} ... +1 {b['right']}), "
                  f"leaning {side}; trending toward {b['trending']}."]
        if now is not None:
            lines.append(f"Active range: {now.id} ({now.low:+g} to {now.high:+g})"
                         + (f": {now.modifier}" if now.modifier else ""))
        if b["modifiers"]:
            lines.append("Modifiers on the balance: " + ", ".join(b["modifiers"]))
        if d is not None:
            lines += ["", "Ranges:"]
            for r in d.ranges:
                mark = " <- now" if now is not None and r.id == now.id else ""
                lines.append(f"- {r.id}: {r.low:+g} to {r.high:+g}"
                             + (f" ({r.side})" if r.side else "") + mark)
            if d.category:
                lines.append(f"\nDecisions that move it: category {d.category} (take_decision).")
        lines.append("")
    return "\n".join(lines)


# --- market ---------------------------------------------------------------------------------------


@_per_save
def read_market(text: str, tag: str) -> dict:
    """Own offers, own contracts, and every country's offers (the market screen lists them)."""
    tag = tag.upper()
    names = _equipment_names(text)
    own = own_block(text, tag)
    market = own.get("equipment_market") if isinstance(own.get("equipment_market"), dict) else {}
    offers = _eq_list(((market.get("market_stockpile") or {}).get("equipments")), names)
    key = ("market", *_key(text))
    if key not in _BLOCKS:
        _BLOCKS[key] = {"v": sg.top_block(text, "equipment_market") or {}}
    top = _BLOCKS[key]["v"]
    contracts = []
    for c in _items(((top.get("contracts") or {}) if isinstance(top, dict) else {}).get("purchase_contract")):
        if not isinstance(c, dict):
            continue
        draft = ((c.get("contract_definition") or {}).get("contract_draft") or {})
        seller, buyer = draft.get("seller"), draft.get("buyer")
        if tag not in (seller, buyer):
            continue
        meta = c.get("contract_meta") or {}
        prices = _eq_list(((c.get("contract_definition") or {}).get("prices")), {})
        contracts.append({"seller": seller, "buyer": buyer,
                          "equipment": _eq_list(draft.get("equipments"), names),
                          "price_cic": [p.split(" x")[-1] for p in prices],
                          "days": int(_f(c.get("days"))),
                          "completed": meta.get("completed") in ("1", "yes"),
                          "convoys": int(_f(meta.get("convoys")))})
    others: dict[str, list[str]] = {}
    needle = "\n\t\tequipment_market={\n\t\t\tmarket_stockpile={\n\t\t\t\tequipments={\n"
    at = text.find(needle)
    while at >= 0:
        owner = owner_at(text, at)
        body_at = at + len(needle)
        at = text.find(needle, body_at)
        if not owner or owner == tag:
            continue
        end = text.find("\n\t\t\t\t}", body_at)
        chunk = text[body_at:end if end > 0 else body_at]
        found = [f"{names.get(i, 'equipment ' + i)} x{float(a):g}" for i, a in
                 re.findall(r"id=\{ id=(\d+) type=\d+ \}\s*amount=([0-9.]+)", chunk)]
        if found:
            others[owner] = found
    return {"offers": offers, "contracts": contracts, "others": others}


def market_page(ctx) -> str:
    tag, text = str(ctx.tag).upper(), save_text_of(ctx)
    lines = [f"# International market: {tag}", ""]
    if not text:
        return "\n".join(lines + ["No save read yet.", ""])
    m = read_market(text, tag)
    lines += ["## Your offers", *([f"- {o}" for o in m["offers"]] or ["- none"]), "",
              "## Your contracts"]
    for c in m["contracts"]:
        role = f"bought from {c['seller']}" if c["buyer"] == tag else f"sold to {c['buyer']}"
        lines.append(f"- {role}: {', '.join(c['equipment']) or '?'}; {c['days']} days, "
                     f"{c['convoys']} convoys" + ("; completed" if c["completed"] else ""))
    if not m["contracts"]:
        lines.append("- none")
    lines += ["", "## Offers on the market (every seller, as the market screen lists them)"]
    for owner, items in sorted(m["others"].items()):
        items = _merged(items)
        lines.append(f"- {owner}: {', '.join(items[:8])}" + (" ..." if len(items) > 8 else ""))
    if not m["others"]:
        lines.append("- none")
    lines += ["", "Lever: steer_market buy/sell/buy_from/spend (the AI trades at the market's "
              "prices).", ""]
    return "\n".join(lines)


def _merged(items: list[str]) -> list[str]:
    """``["rifle x10", "rifle x5", "gun x1"]`` -> ``["rifle x15 (2 offers)", "gun x1"]``: one seller's
    offers of the same equipment as one entry (ARG listed infantry_equipment_0 four times)."""
    total: dict[str, float] = {}
    count: dict[str, int] = {}
    for item in items:
        name, sep, amount = item.rpartition(" x")
        try:
            value = float(amount) if sep else None
        except ValueError:
            value = None
        if value is None:
            name, value = item, 0.0
        total[name] = total.get(name, 0.0) + value
        count[name] = count.get(name, 0) + 1
    return [f"{n} x{total[n]:g}" + (f" ({count[n]} offers)" if count[n] > 1 else "") if total[n]
            else n for n in total]


# --- occupation, collaboration ----------------------------------------------------------------------


@_per_save
def read_occupation(text: str, tag: str) -> dict:
    own = own_block(text, tag)
    occ = own.get("occupation_status") if isinstance(own.get("occupation_status"), dict) else {}
    areas = []
    for owner, body in (occ.get("occupation") or {}).items():
        if not isinstance(body, dict) or owner == "_items":
            continue
        need = fill = 0.0
        garrison = body.get("state_garrison_data") or {}
        for _sid, g in garrison.items() if isinstance(garrison, dict) else []:
            if isinstance(g, dict):
                need += _f(g.get("garrison_required"))
                fill += _f(g.get("strength_ratio"))
        n = len([k for k in garrison if k != "_items"]) if isinstance(garrison, dict) else 0
        areas.append({"from": owner, "states": len(_items(body.get("states"))),
                      "resistance": round(_f(body.get("resistance")), 1),
                      "compliance": round(_f(body.get("compliance")), 1),
                      "garrison_fill": round(fill / n, 2) if n else None,
                      "garrison_need": round(need, 1)})
    collab = own.get("collaboration") if isinstance(own.get("collaboration"), dict) else {}
    # countries.<TAG>.collaboration: empty in every 1.20 save at hand; read as TAG -> share.
    collaboration = {k: round(_f(v) * (100 if _f(v) <= 1 else 1), 1) for k, v in collab.items()
                     if k != "_items" and not isinstance(v, dict)}
    return {"areas": sorted(areas, key=lambda a: -a["resistance"]), "collaboration": collaboration}


def occupation_page(ctx) -> str:
    tag, text = str(ctx.tag).upper(), save_text_of(ctx)
    lines = [f"# Occupation, resistance, collaboration: {tag}", ""]
    if not text:
        return "\n".join(lines + ["No save read yet.", ""])
    o = read_occupation(text, tag)
    lines.append("## Your occupied areas (resistance and compliance in %)")
    for a in o["areas"]:
        fill = f", garrison filled {a['garrison_fill']:.0%}" if a["garrison_fill"] is not None else ""
        lines.append(f"- from {a['from']}: {a['states']} states, resistance {a['resistance']}, "
                     f"compliance {a['compliance']}{fill}")
    if not o["areas"]:
        lines.append("- none")
    lines += ["", "## Collaboration in other countries (your agency's work)"]
    lines += [f"- {k}: {v}%" for k, v in sorted(o["collaboration"].items(), key=lambda kv: -kv[1])] \
        or ["- none"]
    lines += ["", "Levers: set_occupation_law, steer_production garrison, spy_mission "
              "root_out_resistance, spy_operation operation_collaboration_government, take_decision "
              "(collaboration governments).", ""]
    return "\n".join(lines)


# --- governments in exile ------------------------------------------------------------------------


@_per_save
def read_exile(text: str, tag: str) -> dict:
    """``countries.<X>.diplomacy.hosting_our_government_in_exile`` (the host) and ``legitimacy``,
    read on a 1943 save (7 exiles, ENG hosting)."""
    tag = tag.upper()
    out = {"exiled_in": None, "legitimacy": None, "exiles": []}
    needle = 'hosting_our_government_in_exile="'
    at = text.find(needle)
    while at >= 0:
        host = text[at + len(needle):at + len(needle) + 3]
        window = text[at:at + 400]
        legit = re.search(r"\n\t\t\tlegitimacy=([0-9.]+)", window)
        owner = owner_at(text, at)
        row = {"exile": owner, "host": host, "legitimacy": round(_f(legit.group(1)), 1) if legit else None}
        if owner == tag:
            out["exiled_in"], out["legitimacy"] = row["host"], row["legitimacy"]
        out["exiles"].append(row)
        at = text.find(needle, at + 1)
    return out


def exile_page(ctx) -> str:
    tag, text = str(ctx.tag).upper(), save_text_of(ctx)
    lines = [f"# Governments in exile: {tag}", ""]
    if not text:
        return "\n".join(lines + ["No save read yet.", ""])
    e = read_exile(text, tag)
    if e["exiled_in"]:
        lines.append(f"Your government is in exile in {e['exiled_in']}, legitimacy {e['legitimacy']}%.")
    else:
        lines.append("Your government is not in exile.")
    lines += ["", "## Governments in exile (the diplomacy map shows them and their hosts)"]
    for r in e["exiles"]:
        lines.append(f"- {r['exile']} in {r['host']}: legitimacy {r['legitimacy']}%"
                     + (" (you host it)" if r["host"] == tag else ""))
    if not e["exiles"]:
        lines.append("- none")
    lines.append("")
    return "\n".join(lines)


# --- lend-lease, volunteers -------------------------------------------------------------------------


def read_lend_lease(text: str, tag: str) -> dict:
    """Lend-lease from the country's ``diplomacy.active_relations.<other>.lend_lease = { first
    second start_date }`` (first sends to second; read on a 1943 save) with the
    ``lend_lease_to_allies_history`` totals, and the requests waiting in
    ``incoming_diplomatic_action``."""
    tag = tag.upper()
    own = own_block(text, tag)
    names = _equipment_names(text)
    dip = own.get("diplomacy") if isinstance(own.get("diplomacy"), dict) else {}
    sent, received = [], []
    for other, rel in (dip.get("active_relations") or {}).items():
        if not isinstance(rel, dict) or other == "_items":
            continue
        history = rel.get("lend_lease_to_allies_history")
        history = history if isinstance(history, dict) else {}
        for ll in _items(rel.get("lend_lease")):
            if not isinstance(ll, dict):
                continue
            row = {"since": ".".join(str(ll.get("start_date") or "").split(".")[:3])}
            if ll.get("first") == tag:
                sent.append({"to": other, **row, "ic_given": _f(history.get("ic_given"))})
            elif ll.get("second") == tag:
                received.append({"from": ll.get("first") or other, **row,
                                 "ic_received": _f(history.get("ic_received"))})
    incoming = []
    for _n, action in (own.get("incoming_diplomatic_action") or {}).items():
        if not isinstance(action, dict):
            continue
        for kind, body in action.items():
            if kind == "id" or not isinstance(body, dict):
                continue
            incoming.append({"kind": kind, "from": body.get("actor"),
                             "date": ".".join(str(body.get("date") or "").split(".")[:3]),
                             "equipment": _eq_list(body.get("equipment"), names)})
    return {"sent": sent, "received": received, "incoming": incoming}


def lend_lease_page(ctx) -> str:
    tag, text = str(ctx.tag).upper(), save_text_of(ctx)
    lines = [f"# Volunteers and lend-lease: {tag}", ""]
    if not text:
        return "\n".join(lines + ["No save read yet.", ""])
    ll = read_lend_lease(text, tag)
    lines.append("## Lend-lease you send")
    lines += [f"- to {s['to']} since {s['since']}" + (f", {s['ic_given']:g} IC given so far"
                                                       if s["ic_given"] else "") for s in ll["sent"]] \
        or ["- none"]
    lines += ["", "## Lend-lease you receive",
              *([f"- from {r['from']} since {r['since']}" + (f", {r['ic_received']:g} IC received"
                                                            if r["ic_received"] else "")
                 for r in ll["received"]] or ["- none"]),
              "", "## Requests and offers waiting for your answer"]
    lines += [f"- {i['kind']} from {i['from']} ({i['date']})"
              + (f": {', '.join(i['equipment'])}" if i["equipment"] else "") for i in ll["incoming"]] \
        or ["- none"]
    public = getattr(ctx, "public", None)
    vol = []
    try:
        # PublicWorld.Country.volunteers_sent counts divisions; volunteer_theatres names where
        # they fight (world_public.py:71-72). The save does not name the receiving country.
        for c in sorted(public.countries.values(), key=lambda c: c.tag):
            n = int(getattr(c, "volunteers_sent", 0) or 0)
            if n <= 0:
                continue
            where = ", ".join(sorted(getattr(c, "volunteer_theatres", None) or ())) or "theatre unknown"
            who = "you send" if c.tag == tag else f"{c.tag} sends"
            vol.append(f"- {who} {n} volunteer division(s) ({where})")
    except AttributeError:
        pass
    lines += ["", "## Volunteers", *(vol or ["- none known (see world/volunteers.md)"]), "",
              "Levers: set_ai_directive volunteers|lend_lease (the AI sends them at the game's "
              "conditions); proposals view for what waits.", ""]
    return "\n".join(lines)


# --- decisions and missions ------------------------------------------------------------------------


def _file_missions(path) -> list[str]:
    """One decisions file's missions, in the file's order; a file that cannot be read is
    skipped."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise gencache.Skip(str(path)) from exc
    found: list[str] = []
    name = None
    for line in text.splitlines():
        m = re.match(r"^\t([A-Za-z0-9_]+)\s*=\s*\{", line)
        if m:
            name = m.group(1)
        elif name and re.match(r"^\s*days_mission_timeout\s*=", line):
            found.append(name)
    return found


def mission_ids(index) -> set[str] | None:
    """Every decision with ``days_mission_timeout`` (a mission), or None without a playset.
    Each file's missions are kept in the generated-files cache (#1005)."""
    if index is None or getattr(index, "playset", None) is None:
        return None
    hit = getattr(index, "_llmb_missions", None)
    if hit is not None:
        return hit
    from . import industry_files as files

    out: set[str] = set()
    paths = files.source_files(index, "common/decisions").values()
    for found in gencache.of_files("mission_ids", paths, _file_missions):
        out.update(found)
    try:
        index._llmb_missions = out
    except AttributeError:
        pass
    return out


def _add_days(date: str, days: int) -> str:
    from .game_calendar import from_number, ymd_number

    try:
        y, m, d = (int(x) for x in date.split("-"))
        return from_number(ymd_number(y, m, d) + days)
    except (ValueError, OverflowError):
        return "?"


def _decision_status(own: dict) -> dict:
    return own.get("decision_status") if isinstance(own.get("decision_status"), dict) else {}


def _timed(own: dict) -> list[tuple[str, int, str]]:
    """(id, days, state) of the country's timed decisions."""
    return [(str(t.get("decision")), int(_f(t.get("days"))), str(t.get("state")))
            for t in _items(_decision_status(own).get("active_timed_decision")) if isinstance(t, dict)]


def _is_mission(name: str, known: set[str] | None) -> bool:
    """``known``: mission_ids; None without a playset."""
    return name in known if known is not None else "mission" in name


def read_decisions(text: str, tag: str, index=None) -> dict:
    own = own_block(text, tag)
    status = _decision_status(own)
    missions_known = mission_ids(index)
    date = save_date(text)
    missions, timed, cooldown = [], [], []
    for name, days, state in _timed(own):
        if state == "active":
            row = {"id": name, "days_left": days, "due": _add_days(date, days)}
            (missions if _is_mission(name, missions_known) else timed).append(row)
        elif days > 0:
            cooldown.append({"id": name, "days": days})
    for t in _items(status.get("decision_to_re_enable")):
        if isinstance(t, dict) and int(_f(t.get("days"))) > 0:
            cooldown.append({"id": str(t.get("decision")), "days": int(_f(t.get("days")))})
    targeted = [t for t in _items(status.get("active_targeted_decision"))
                if isinstance(t, dict) and t.get("state") == "active"]
    return {"date": date, "missions": sorted(missions, key=lambda r: r["days_left"]),
            "timed": timed, "cooldowns": cooldown,
            "targeted_active": [f"{t.get('decision')} on {t.get('target')}" for t in targeted],
            "taken": len(_items(status.get("decisions_taken")))}


def decisions_page(ctx) -> str:
    tag, text = str(ctx.tag).upper(), save_text_of(ctx)
    lines = [f"# Decisions and missions: {tag}", ""]
    if not text:
        return "\n".join(lines + ["No save read yet.", ""])
    d = read_decisions(text, tag, getattr(ctx, "index", None))
    lines.append(f"Save date {d['date']}.")
    lines += ["", "## Missions (fail when the timer runs out)"]
    lines += [f"- {m['id']}: {m['days_left']} days left, due {m['due']}" for m in d["missions"]] \
        or ["- none active"]
    lines += ["", "## Timed decisions running"]
    lines += [f"- {m['id']}: {m['days_left']} days left" for m in d["timed"]] or ["- none"]
    if d["targeted_active"]:
        lines += ["", "## Targeted decisions running", *(f"- {t}" for t in d["targeted_active"])]
    lines += ["", "## On cooldown"]
    lines += [f"- {c['id']}: {c['days']} days" for c in d["cooldowns"][:30]] or ["- none"]
    lines += ["", f"Decisions taken so far: {d['taken']}. Lever: take_decision (ids in the "
              "reference sheet).", ""]
    return "\n".join(lines)


# --- pages built from the plugin views ---------------------------------------------------------


def _view_page(title: str, views: list[tuple[str, str | None]], levers: str):
    def render(ctx) -> str:
        from .domain_glue import md

        lines = [f"# {title}: {str(ctx.tag).upper()}", ""]
        for name, ident in views:
            out = open_view(ctx, name, ident)
            lines += [f"## {name}" + (f" ({ident})" if ident else "")]
            lines += [md(out, cap=40) if "error" not in out else f"({out['error']})", ""]
        lines += [f"Levers: {levers}", ""]
        return "\n".join(lines)
    return render


def mio_page(ctx) -> str:
    from .domain_glue import md

    tag = str(ctx.tag).upper()
    lines = [f"# Military industrial organisations: {tag}", ""]
    out = open_view(ctx, "mio")
    if "error" in out:
        return "\n".join(lines + [f"({out['error']})", ""])
    lines += [md(out), ""]
    for row in out.get("mios", []):
        if row.get("can_take_now"):
            one = open_view(ctx, "mio", row["token"])
            if "error" not in one:
                lines += [f"## {row['token']} (unspent points)", md(one, cap=30), ""]
    lines += ["Levers: unlock_mio_trait (its next point), prefer_mio_trait (the way to a trait), "
              "attach_mio_policy (the AI attaches it, paying its political power).", ""]
    return "\n".join(lines)


PAGES = {
    "dlc/balance_of_power.md": bop_page,
    "dlc/mio.md": mio_page,
    "dlc/special_projects.md": _view_page("Special projects and nuclear weapons",
                                          [("special_projects", None), ("nukes", None)],
                                          "prefer_special_project (the AI starts it in the next "
                                          "free facility); take_decision where a project has one"),
    "dlc/raids.md": _view_page("Raids", [("raids", None)], "raid_priority"),
    "dlc/faction.md": _view_page("Faction", [("faction_detail", None)],
                                 "faction_initiative_priority, diplomacy_act leave_faction, "
                                 "steer_spending pp become_faction_leader, set_ai_directive ally"),
    "dlc/market.md": market_page,
    "dlc/occupation.md": occupation_page,
    "dlc/exile.md": exile_page,
    "dlc/volunteers_lend_lease.md": lend_lease_page,
    "dlc/decisions_missions.md": decisions_page,
    "dlc/characters.md": _view_page("Leader, advisors and characters", [("leader", None)],
                                    "hire_advisor, fire_advisor"),
    "dlc/peace.md": _view_page("Peace conference", [("peace", None)], "peace_aims"),
    "dlc/claims.md": _view_page("War goals, claims and proposals", [("claims", None),
                                                                     ("proposals", None)],
                                "diplomacy_act, set_ai_directive prepare_war"),
    "dlc/rules.md": _view_page("Game rules", [("rules", None)], "none (set before the game starts)"),
}


def index_page(ctx) -> str:
    lines = [f"# DLC systems: {str(ctx.tag).upper()}", "",
             "One page per system; each holds what its screen shows you and the orders that act on "
             "it.", ""]
    for path in PAGES:
        lines.append(f"- {path.split('/', 1)[1]}")
    lines += ["", "Espionage and the intelligence agency: espionage.md.", ""]
    return "\n".join(lines)


for _path, _fn in PAGES.items():
    register_page(_path, _fn)
register_page("dlc/INDEX.md", index_page)


# --- alerts ---------------------------------------------------------------------------------------

RESISTANCE_ALERT = 50.0


def snapshot(ctx) -> dict:
    from . import readings

    text, tag = save_text_of(ctx), str(ctx.tag).upper()
    if not text:
        return {}
    index = getattr(ctx, "index", None)
    defs = bop_defs(index, getattr(ctx, "game_dir", None))
    # #1591: the save worker's reading of the save when there is one, and here what takes the
    # game's files: the range a balance is in, and which timed decisions are missions
    got = dict(readings.sent(text, "dlc_page.facts", tag) or facts(text, tag))
    bop = {}
    for ident, value in got["bop"]:
        r = active_range(defs.get(ident), value)
        bop[ident] = r.id if r else f"{value:+.1f}"
    known = mission_ids(index)
    missions = [(name, days) for name, days in got.pop("timed") if _is_mission(name, known)]
    return {**got, "bop": bop, "missions": dict(sorted(missions, key=lambda row: row[1]))}


def facts(text: str, tag: str) -> dict:
    """What ``snapshot`` takes from the save's text alone: ``bop`` as (id, value) and ``timed``,
    the timed decisions that run, as (id, days left)."""
    occ = read_occupation(text, tag)
    ex = read_exile(text, tag)
    market = read_market(text, tag)
    own = own_block(text, tag)
    mio_points = {}
    for token, body in (((own.get("production") or {}).get("industrial_organisations") or {}).items()
                        if isinstance(own.get("production"), dict) else []):
        if isinstance(body, dict):
            mio_points[token] = int(_f(body.get("points")))
    projects = set()
    prog = own.get("program_status") if isinstance(own.get("program_status"), dict) else {}
    for pid, p in (((prog.get("project_pool") or {}).get("project") or {}).items()
                   if isinstance(prog.get("project_pool"), dict) else []):
        if isinstance(p, dict) and p.get("completed"):
            projects.add(pid)
    peace = sg.top_block(text, "peace_conference") or {}
    return {"date": save_date(text), "bop": [(b["id"], b["value"]) for b in read_bop(text, tag)],
            "timed": [(name, days) for name, days, state in _timed(own) if state == "active"],
            "resistance": {a["from"]: a["resistance"] for a in occ["areas"]},
            "exiled_in": ex["exiled_in"], "mio_points": mio_points, "projects": projects,
            "contracts": len(market["contracts"]),
            "incoming": len(read_lend_lease(text, tag)["incoming"]),
            "peace": bool([k for k in peace if k != "_items"])}


def compare(before: dict, after: dict, tag: str, today: str | None = None) -> list:
    out = []
    date = after.get("date", "") if after else ""

    def add(kind, sev, text, key):
        out.append(Alert(kind, sev, tag, text, date, f"{tag}:{kind}:{key}"))

    if not after:
        return out
    # Missions are checked on every snapshot, not only on change: a deadline is a standing alert.
    for mid, days in after.get("missions", {}).items():
        if today and after.get("date"):
            from .game_calendar import days_between

            try:
                gone = days_between(after["date"], today)
            except ValueError:
                gone = 0
            days -= max(0, gone)
        if days <= 7:
            add("mission_due", 3, f"mission {mid} fails in {days} days", f"{mid}:7")
        elif days <= 30:
            add("mission_due", 2, f"mission {mid} fails in {days} days", f"{mid}:30")
    if after.get("peace") and not (before or {}).get("peace"):
        add("peace_conference", 3, "a peace conference is open (dlc/peace.md)", date)
    if not before:
        return out
    for bid, r in after.get("bop", {}).items():
        if before.get("bop", {}).get(bid) not in (None, r):
            add("bop_range", 2, f"balance of power {bid} entered {r} (was {before['bop'][bid]})",
                f"{bid}:{r}")
    for area, res in after.get("resistance", {}).items():
        was = before.get("resistance", {}).get(area, 0.0)
        if res >= RESISTANCE_ALERT > was:
            add("resistance", 2, f"resistance in your occupied {area} is {res}%", area)
    if after.get("exiled_in") and not before.get("exiled_in"):
        add("exiled", 3, f"your government is now in exile in {after['exiled_in']}", after["exiled_in"])
    for token, pts in after.get("mio_points", {}).items():
        if pts > before.get("mio_points", {}).get(token, 0):
            add("mio_points", 1, f"MIO {token} has {pts} unspent trait point(s)", f"{token}:{pts}")
    for pid in after.get("projects", set()) - before.get("projects", set()):
        add("project_done", 2, f"special project {pid} is finished", pid)
    if after.get("contracts", 0) != before.get("contracts", 0):
        add("market", 1, f"market contracts now {after['contracts']} (were {before.get('contracts', 0)})",
            str(after["contracts"]))
    if after.get("incoming", 0) > before.get("incoming", 0):
        add("proposal", 2, f"{after['incoming']} request(s) wait for your answer (dlc/volunteers_"
                           "lend_lease.md)", str(after["incoming"]))
    return out


def _kept_snapshot(ctx) -> dict:
    """``snapshot`` for the detector: a save's is kept until the save after it has been compared
    (readings.kept), by the country, the game folder and the index it was read with."""
    from . import readings

    return readings.kept(save_text_of(ctx), "dlc_page.snapshot", lambda: snapshot(ctx),
                         str(ctx.tag).upper(), str(getattr(ctx, "game_dir", None) or ""),
                         objects=(getattr(ctx, "index", None),))


@detector
def detect_save(prev_ctx, ctx) -> list:
    """Track 1/3 detector: DLC-system changes between the previous and the newest save, plus
    the standing mission deadlines (counted from ``ctx.game_date`` when the context has it)."""
    if ctx is None:
        return []
    after = _kept_snapshot(ctx)
    same = prev_ctx is None or save_text_of(prev_ctx) == save_text_of(ctx)
    before = {} if same else _kept_snapshot(prev_ctx)
    return compare(before, after, str(ctx.tag).upper(), getattr(ctx, "game_date", None))


_LINE = re.compile(r"LLMB\|v5\|dlc\|(?P<rest>.*)$")
LINE_KINDS = {
    "bop": (2, "balance of power {id} entered {range}"),
    "exiled": (3, "your government went into exile in {other}"),
    "reinstated": (2, "your government is back home (was hosted by {other})"),
    "hosting_exile": (1, "{other} set up its government in exile with you"),
    "volunteers_sent": (1, "volunteers sent to {other}"),
    "volunteers_in": (2, "{other} sends you volunteers"),
    "volunteers_recalled": (1, "volunteers recalled from {other}"),
    "volunteers_out": (2, "{other} recalls its volunteers from you"),
    "faction_lead": (2, "faction leadership passed to {new} (from {other})"),
    "left_faction": (2, "{who} left the faction led by {other}"),
    "coup": (3, "a coup succeeded in {who}"),
}
# k=autonomy is still logged; autonomy_watch (#1052) says the change with both names and the new
# level, so it is not raised here as well.


def parse_line(line: str) -> dict | None:
    found = _LINE.search(line)
    if not found:
        return None
    return dict(p.partition("=")[::2] for p in found.group("rest").split("|") if p)


class _Default(dict):
    def __missing__(self, key):
        return "?"


def detect_lines(lines, tag: str) -> list:
    tag, out = tag.upper(), []
    for line in lines or []:
        row = parse_line(line)
        if not row or row.get("tag", "").upper() != tag or row.get("k") not in LINE_KINDS:
            continue
        sev, text = LINE_KINDS[row["k"]]
        # The mod's date is [GetDateText] (" 3:00, 19 February, 1942"): the alert's game date is
        # ISO, or a reason read "[0003-00-19]" (rehearsal 5's spy line, world_news.iso_day).
        out.append(Alert(f"dlc_{row['k']}", sev, tag, text.format_map(_Default(row)),
                         iso_day(row.get("date", "")) or row.get("date", ""),
                         f"{tag}:dlc:{row['k']}:{row.get('id', row.get('other', ''))}:"
                         f"{row.get('range', '')}:{row.get('date', '')}"))
    return out


@hooks.news
def news(line: str, tag: str) -> str | None:
    found = detect_lines([line], tag)
    return found[0].text if found and found[0].severity >= 2 else None


@dataclass
class DlcState:
    """Track 3 keeps one per country: ``step(ctx)`` returns the alerts since the last call."""
    last: dict = field(default_factory=dict)

    def step(self, ctx) -> list:
        now = snapshot(ctx)
        out = compare(self.last, now, str(ctx.tag).upper(), getattr(ctx, "game_date", None))
        if now:
            self.last = now
        return out


# --- the mod files (Track 9b owns llm_bridge_dlc*.txt) --------------------------------------------
# Keywords, all in the 1.20 documentation (the doc-grep test checks them): triggers
# has_any_power_balance (triggers_documentation.md:3217), has_power_balance (:4592),
# is_power_balance_in_range (:6193), has_country_flag, llm_bridge_is_harness (the mod's own
# scripted trigger); effects set_country_flag, clr_country_flag, log; on_actions
# (common/on_actions/_documentation.md) on_government_exiled (:64, ROOT the exile, FROM the host,
# 09_aat:219-220),
# on_exile_government_reinstated (:66, ROOT the exile, FROM the old host, 04_mtg:23-24),
# on_send_volunteers (:31, ROOT sender, FROM receiver, 06_bftb:521-522), on_recall_volunteers
# (:32, scopes assumed as on_send_volunteers), on_subject_autonomy_level_change (:61, ROOT
# subject, FROM overlord, 01_tfv:180),
# on_assume_faction_leadership (:55, ROOT new leader, FROM old, 04_mtg:3325), on_leave_faction
# (:56, FROM the leader, ROOT the leaver, 00_on_actions:511), on_coup_succeeded (:21); triggers
# effects every_allied_country (effects_documentation.md:3703), every_neighbor_country (:3978).

MOD_HEADER = ("# GENERATED by src/hoi4_harness/dlc_page.py (mod_texts) for Track 9b. Do not edit by "
              "hand:\n# change the generator and run `python -m hoi4_harness.dlc_page --write "
              "mod/llm_bridge <game dir>`.\n")
_LOGP = "LLMB|v5|dlc|date=[GetDateText]"


def _hourly_text(defs: dict[str, BopDef]) -> str:
    """One else_if chain per balance: the first range (narrowest first, as ``active_range``) the
    value is in wins, so a value on a shared bound never flips between two ranges hour by hour."""
    lines = [MOD_HEADER, "# Called by Track 5's hourly chain in the harness country's scope. A "
             "line only when a balance of", "# power enters another range "
             "(llmb_bop_<range> flags remember the one last reported).",
             "llm_bridge_dlc_hourly = {", "\tif = {", "\t\tlimit = { has_any_power_balance = yes }"]
    for bid in sorted(defs):
        d = defs[bid]
        lines += ["\t\tif = {", f"\t\t\tlimit = {{ has_power_balance = {{ id = {bid} }} }}"]
        for n, r in enumerate(sorted(d.ranges, key=lambda r: (r.high - r.low, r.low))):
            others = " ".join(f"clr_country_flag = llmb_bop_{o.id}" for o in d.ranges if o.id != r.id)
            lines += [f"\t\t\t{'if' if n == 0 else 'else_if'} = {{",
                      f"\t\t\t\tlimit = {{ is_power_balance_in_range = {{ id = {bid} range = {r.id} }} }}",
                      "\t\t\t\tif = {",
                      f"\t\t\t\t\tlimit = {{ NOT = {{ has_country_flag = llmb_bop_{r.id} }} }}",
                      f"\t\t\t\t\t{others}" if others else "",
                      f"\t\t\t\t\tset_country_flag = llmb_bop_{r.id}",
                      f'\t\t\t\t\tlog = "{_LOGP}|tag=[THIS.GetTag]|k=bop|id={bid}|range={r.id}"',
                      "\t\t\t\t}", "\t\t\t}"]
        lines.append("\t\t}")
    lines += ["\t}", "}", ""]
    return "\n".join(x for x in lines if x != "")


def _on_actions_text() -> str:
    def block(name: str, limit: str, tag: str, rest: str) -> str:
        return (f"\t{name} = {{\n\t\teffect = {{\n\t\t\tif = {{\n\t\t\t\tlimit = {{ {limit} }}\n"
                f'\t\t\t\tlog = "{_LOGP}|tag=[{tag}.GetTag]|{rest}"\n\t\t\t}}\n\t\t}}\n\t}}\n')

    def each(name: str, iterator: str, rest: str) -> str:
        """ROOT the harness logs itself; else every ``iterator`` country of ROOT that is the
        harness logs with its own tag (THIS), so every line carries the harness's tag."""
        return (f"\t{name} = {{\n\t\teffect = {{\n"
                f"\t\t\tif = {{\n\t\t\t\tlimit = {{ {harness} }}\n"
                f'\t\t\t\tlog = "{_LOGP}|tag=[ROOT.GetTag]|{rest}"\n\t\t\t}}\n'
                f"\t\t\telse = {{\n\t\t\t\t{iterator} = {{\n"
                f"\t\t\t\t\tlimit = {{ {harness} }}\n"
                f'\t\t\t\t\tlog = "{_LOGP}|tag=[THIS.GetTag]|{rest}"\n'
                f"\t\t\t\t}}\n\t\t\t}}\n\t\t}}\n\t}}\n")

    harness = "llm_bridge_is_harness = yes"
    return (MOD_HEADER + "\non_actions = {\n"
            # No on_mio_size_increased line: ROOT is the MIO (09_aat_on_actions.txt:4-5) and the
            # 1.20 documentation gives no scope from a MIO to its country there (the INDUSTRIAL_ORG
            # triggers, triggers_documentation.md:488-505, have none; FROM = country is documented
            # only for the MIO's own on-actions, organizations/_documentation.md:65). The save
            # detector reports unspent trait points (compare: mio_points).
            + block("on_government_exiled", f"ROOT = {{ {harness} }}", "ROOT", "k=exiled|other=[FROM.GetTag]")
            + block("on_exile_government_reinstated", f"ROOT = {{ {harness} }}", "ROOT",
                    "k=reinstated|other=[FROM.GetTag]")
            + "\t# The host hears of the exile it takes in (ROOT the exile, FROM the host).\n"
            + block("on_government_exiled", f"FROM = {{ {harness} }}", "FROM",
                    "k=hosting_exile|other=[ROOT.GetTag]")
            + block("on_send_volunteers", f"ROOT = {{ {harness} }}", "ROOT",
                    "k=volunteers_sent|other=[FROM.GetTag]")
            + block("on_send_volunteers", f"FROM = {{ {harness} }}", "FROM",
                    "k=volunteers_in|other=[ROOT.GetTag]")
            # on_recall_volunteers: listed in common/on_actions/_documentation.md:32, the authority,
            # though no vanilla file defines it. Its scopes are not documented: ASSUMED to mirror
            # on_send_volunteers (:31; ROOT the sender, FROM the receiver, 06_bftb:521-522).
            + block("on_recall_volunteers", f"ROOT = {{ {harness} }}", "ROOT",
                    "k=volunteers_recalled|other=[FROM.GetTag]")
            + block("on_recall_volunteers", f"FROM = {{ {harness} }}", "FROM",
                    "k=volunteers_out|other=[ROOT.GetTag]")
            # One block per side, each stamped with the harness's own tag (detect_lines keeps only
            # those): ROOT the subject, FROM the overlord (01_tfv:180).
            + block("on_subject_autonomy_level_change", f"ROOT = {{ {harness} }}", "ROOT",
                    "k=autonomy|other=[FROM.GetTag]")
            + block("on_subject_autonomy_level_change", f"FROM = {{ {harness} }}", "FROM",
                    "k=autonomy|other=[ROOT.GetTag]")
            # ROOT the new leader, FROM the old (04_mtg:3325); an ally of ROOT that is the harness
            # hears it through every_allied_country (effects_documentation.md:3703, "different
            # from the one in scope").
            + each("on_assume_faction_leadership", "every_allied_country",
                   "k=faction_lead|new=[ROOT.GetTag]|other=[FROM.GetTag]")
            + block("on_leave_faction", f"FROM = {{ {harness} }}", "FROM",
                    "k=left_faction|who=[ROOT.GetTag]|other=[FROM.GetTag]")
            # A coup in the harness or in a neighbour (every_neighbor_country,
            # effects_documentation.md:3978).
            + each("on_coup_succeeded", "every_neighbor_country", "k=coup|who=[ROOT.GetTag]")
            + "}\n")


def mod_texts(game_dir: Path | None = None, index=None) -> dict[str, str]:
    defs = bop_defs(index, game_dir)
    return {"common/scripted_effects/llm_bridge_dlc.txt": _hourly_text(defs),
            "common/on_actions/llm_bridge_dlc_on_actions.txt": _on_actions_text()}


def write_mod(root: Path, game_dir: Path) -> list[Path]:
    out = []
    for rel, text in mod_texts(game_dir).items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        out.append(path)
    return out


if __name__ == "__main__":  # pragma: no cover
    import sys

    if len(sys.argv) == 4 and sys.argv[1] == "--write":
        for written in write_mod(Path(sys.argv[2]), Path(sys.argv[3])):
            print(written)
