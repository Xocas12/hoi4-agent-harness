"""Track 9b: the espionage page of the world tree (``espionage.md``), its alerts, and the glue
the Track 9b modules share with Tracks 1, 3 and 5.

**The page** is what a player reads on the intelligence agency screen and the intel ledger: the
agency (upgrades, slots, the slot being earned), every operative with its mission, operations
under way and finished, ciphers, networks, captured operatives, and the ledger with what the game
shows of each country at that intel. Another country's agency, operatives and operations are
never on it: no screen of the game shows them. Hour-level lines from the mod
(``LLMB|v5|spy|...``, mod/llm_bridge/common/scripted_effects/llm_bridge_spy.txt and
common/on_actions/llm_bridge_spy_on_actions.txt) are added under "Since the save".

**Alerts** (``detect_save`` diffs two saves, ``detect_lines`` reads the mod's lines as they come):
an operative lost (captured, killed, harmed, gone), an enemy operative caught, an operation
finished, a cipher fully decrypted, an agency upgrade done, a free operative slot, and a country's
intel band changing on a country the model is at war with.

**Glue** (so this track composes with tracks that may not be on the same base yet):

* ``fog_module()``: Track 1's ``fog`` (``show``, ``allowed``, ``ledger``), else a fallback that
  shows "???" for every foreign number and allows nothing foreign: never the exact value.
* ``register_page(path, render)``: Track 1's ``world_file.register_page`` when it exists; the page
  is always kept in ``PAGES`` as well, so ``render_all(ctx)`` works on any base.
* ``Alert`` / ``register_detector``: Track 1's ``alerts`` when it exists, else local equivalents.
* ``LiveOp``: the shape Track 5's ``mb_ops`` collects from each domain module's ``LIVE_OPS``.
* ``view_context(ctx)``: a ``hooks.ViewContext`` for a page context, so a page can open the
  plugin views (``mio``, ``faction_detail`` ...) over the same save text without a second read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import espionage as E
from . import hooks
from .domain_glue import (  # noqa: F401 - re-exported for Track 3
    LOCAL_DETECTORS,
    PAGES,
    Alert,
    LiveOp,
    _FallbackFog,
    detector,
    fog_module,
    open_view,
    register_page,
    render_all,
    save_text_of,
    view_context,
)
from .world_news import iso_day

PAGE = "espionage.md"

# --- the page ------------------------------------------------------------------------------------

LEDGER_ROWS = 60
_SHORT = {"civilian": "civ", "army": "army", "navy": "navy", "airforce": "air"}


def _what_shown(fog, tag: str, row: dict[str, float], intel_obj) -> str:
    """What the game lets the player see of the country at this ledger row: per kind, exact /
    a range / nothing (Track 1's per-item thresholds when fog is present, else intel.py's)."""
    from . import intel as I

    parts = []
    for kind, value in row.items():
        short = _SHORT[kind]
        band = I.band(value / 100.0, {"airforce": "air"}.get(kind, kind))
        parts.append(f"{short} {band}")
    if fog is not _FallbackFog and intel_obj is not None:
        try:
            if fog.allowed("current_focus", intel_obj):
                parts.append("current focus shown")
        except Exception:  # noqa: BLE001 - an unknown item name is not shown
            pass
    return ", ".join(parts)


def _agency_lines(agency: dict) -> list[str]:
    if not agency.get("founded"):
        return ["Not founded yet. The game's AI founds it (30 days, 5 civilian factories: "
                "AGENCY_CREATION_DAYS/AGENCY_CREATION_FACTORIES) once it has the factories."]
    out = [f"Name: {agency.get('name') or '?'}",
           f"Upgrades done: {agency.get('upgrades_done', 0)}"
           + (f" ({', '.join(f'{k} {v}' for k, v in agency.get('upgrades', {}).items())})"
              if agency.get("upgrades") else ""),
           f"Operative slots: {agency.get('operative_slots', 0)}, operatives "
           f"{len(agency.get('operatives', []))}, free {agency.get('free_slots', 0)}"]
    if agency.get("days_toward_next_slot"):
        out.append(f"Next slot: {agency['days_toward_next_slot']} days earned toward it")
    if agency.get("upgrading"):
        out.append(f"Upgrading: {agency['upgrading']} ({agency.get('upgrade_progress_days', 0)} of "
                   "30 days)")
    out.append(f"Counter-intelligence (agency defence): {agency.get('counter_intelligence', 0)}")
    return out


def _operative_line(op: dict) -> str:
    where = " ".join(str(op[k]) for k in ("mission", "operation", "target", "state") if op.get(k))
    traits = ", ".join(op.get("traits") or []) or "no traits"
    nat = f"; nationalities {' '.join(op['nationalities'])}" if op.get("nationalities") else ""
    return f"- {op.get('name')}: skill {op.get('skill')}, {traits}; {op.get('status')}" \
           + (f" ({where})" if where else "") + nat


def render(ctx) -> str:
    """espionage.md for the context's country."""
    tag = str(ctx.tag).upper()
    text = save_text_of(ctx)
    lines = [f"# Espionage and intelligence: {tag}", ""]
    if not text:
        return "\n".join(lines + ["No save has been read yet (the game autosaves monthly).", ""])
    pic = E.picture(view_context(ctx))
    if pic is None:
        return "\n".join(lines + ["The save could not be read for the agency.", ""])
    lines += [f"Save date {pic.date}. Your own agency in full; another country's agency, operatives "
              "and operations are not shown (no screen of the game shows them).", "",
              "## Agency", *_agency_lines(pic.agency), ""]
    ops = pic.agency.get("operatives", [])
    if ops:
        lines += ["## Operatives", *(_operative_line(o) for o in ops), ""]
    if pic.agency.get("recruitable"):
        lines += ["## Recruitment pool",
                  *(f"- {o['name']}: skill {o['skill']}, {', '.join(o['traits']) or 'no traits'}"
                    for o in pic.agency["recruitable"]), ""]
    if pic.running:
        lines += ["## Operations under way"]
        for r in pic.running:
            cost = "; ".join(f"{k} {v}" for k, v in (r.get("cost") or {}).items())
            lines.append(f"- {r['operation']} against {r.get('target')}: "
                         + (f"started {r['started']}, {r.get('days')} days" if r.get("started")
                            else "preparing (equipment and factories being gathered)")
                         + (f"; cost {cost}" if cost else ""))
        lines.append("")
    if pic.finished:
        lines += ["## Operations finished",
                  *(f"- {k}: " + ", ".join(f"{t} x{n}" for t, n in by.items())
                    for k, by in pic.finished.items()), ""]
    if pic.agency.get("ciphers"):
        lines += ["## Ciphers"]
        for c in pic.agency["ciphers"]:
            of = f" of {c['needed']}" if c.get("needed") else ""
            state = (f"fully decrypted on {c.get('decrypted_on', '?')}" if c.get("decrypted")
                     else f"bonus in use, {c['bonus_days_left']} days left" if "bonus_days_left" in c
                     else f"progress {c.get('progress')}{of}")
            lines.append(f"- {c.get('target')}: {state}" + (" (selected)" if c.get("selected") else ""))
        lines.append("")
    if pic.networks:
        lines += ["## Intel networks"]
        for n in pic.networks:
            lines.append(f"- in {n.get('target')}: strength {n.get('strength')}, "
                         f"{n.get('nodes_active', '?')} of {n.get('nodes', '?')} states active")
        lines.append("")
    if pic.agency.get("captured"):
        lines += ["## Captured operatives (held by you)",
                  *(f"- from {c.get('country')}: intel yield "
                    + ", ".join(f"{k} {v}" for k, v in (c.get('intel') or {}).items())
                    for c in pic.agency["captured"]), ""]
    fog = fog_module()
    intel = getattr(ctx, "intel", None) or {}
    player = str(getattr(ctx, "player", "") or "").upper()
    ledger = sorted(pic.ledger.items(), key=lambda tr: (tr[0] != player,
                                                         -max(tr[1].values(), default=0)))
    lines += ["## Intel ledger (your intel on each country, %)",
              "What the game shows at that intel follows each row: exact, estimate (a range) or "
              "unknown.", ""]
    for other, row in ledger[:LEDGER_ROWS]:
        if not row:
            continue
        pct = " ".join(f"{_SHORT[k]} {v:g}" for k, v in row.items())
        lines.append(f"- {other}: {pct} -> {_what_shown(fog, other, row, intel.get(other))}")
    if len(ledger) > LEDGER_ROWS:
        lines.append(f"(+{len(ledger) - LEDGER_ROWS} more countries with intel)")
    lines += ["", "## Since the save (mod lines)"]
    recent = [f"- {a.text}" for a in detect_lines(getattr(ctx, "log_lines", None) or [], tag)]
    lines += recent[-20:] or ["- nothing reported"]
    lines += ["", "## Levers", *LEVERS, ""]
    return "\n".join(lines)


LEVERS = [
    "- spy_mission (build_intel_network, counter_intelligence, root_out_resistance: the missions "
    "the game's AI runs that an ai_strategy can name; propaganda is refused): steers the agency's "
    "AI, which assigns free operatives.",
    "- spy_operation: an operation against a country; the AI builds the network it needs and pays "
    "the game's costs. While the game runs: no states, regions or times.",
    "- agency_upgrade: the next upgrade's branch; 30 days and its factories, as a player pays.",
    "- decrypt_cipher: the cryptology department's target.",
    "- recruit_operative: recruit as soon as an operative slot is free (num_free_operative_slots > "
    "0), checked every game hour; nothing is recruited into a slot the game has not opened.",
    "- take_decision recruit_in_<region>: the game's own decisions that add operatives of another "
    "nationality (common/decisions/lar_agent_recruitment_decisions.txt).",
]

register_page(PAGE, render)


# --- alerts --------------------------------------------------------------------------------------

#: Statuses of an operative that mean it is out of play. "capture" covers the save's own
#: ``state=on_capture`` (read as "on capture": a captured operative stays listed in its agency).
_LOST = ("capture", "killed", "dead", "harmed", "hiding")


def snapshot(ctx) -> dict:
    """What the detectors compare between two saves: operatives by name, finished counts,
    decrypted ciphers, upgrades done, free slots, ledger bands."""
    text = save_text_of(ctx)
    if not text:
        return {}
    pic = E.picture(view_context(ctx))
    if pic is None:
        return {}
    from . import intel as I

    bands = {t: {k: I.band(v / 100.0, {"airforce": "air"}.get(k, k)) for k, v in row.items()}
             for t, row in pic.ledger.items()}
    return {"date": pic.date,
            "operatives": {o["name"]: o.get("status", "") for o in pic.agency.get("operatives", [])},
            "finished": {f"{k} {t}": n for k, by in pic.finished.items() for t, n in by.items()},
            "decrypted": {c["target"] for c in pic.agency.get("ciphers", []) if c.get("decrypted")},
            "upgrades": int(pic.agency.get("upgrades_done") or 0),
            "free": int(pic.agency.get("free_slots") or 0),
            "captured": len(pic.agency.get("captured") or []),
            "founded": bool(pic.agency.get("founded")),
            "bands": bands}


def compare(before: dict, after: dict, tag: str, enemies=()) -> list:
    """Alerts between two snapshots of one country's espionage."""
    if not before or not after:
        return []
    date, out = after.get("date", ""), []

    def add(kind, sev, text, key):
        out.append(Alert(kind, sev, tag, text, date, f"{tag}:{kind}:{key}"))

    for name, status in before.get("operatives", {}).items():
        now = after["operatives"].get(name)
        if now is None:
            add("operative_lost", 2, f"operative {name} is gone from your agency (captured, killed "
                                     "or turned)", name)
        elif any(w in now for w in _LOST) and not any(w in status for w in _LOST):
            add("operative_lost", 2, f"operative {name} is now {now}", f"{name}:{now}")
    for key, n in after.get("finished", {}).items():
        if n > before.get("finished", {}).get(key, 0):
            add("operation_done", 2, f"operation finished: {key}", f"{key}:{n}")
    for target in after.get("decrypted", set()) - before.get("decrypted", set()):
        add("cipher_decrypted", 2, f"cipher of {target} fully decrypted: its bonuses can be "
                                   "activated", target)
    if after.get("upgrades", 0) > before.get("upgrades", 0):
        add("agency_upgrade", 1, f"agency upgrade done ({after['upgrades']} in all)",
            str(after["upgrades"]))
    if after.get("founded") and not before.get("founded"):
        add("agency_founded", 2, "your intelligence agency is founded", "founded")
    if after.get("free", 0) > before.get("free", 0):
        add("operative_slot", 1, f"{after['free']} operative slot(s) free to recruit", str(after["free"]))
    if after.get("captured", 0) > before.get("captured", 0):
        add("enemy_operative_caught", 2, "your counter-intelligence caught an operative",
            str(after["captured"]))
    for other in enemies:
        was = before.get("bands", {}).get(other, {})
        now = after.get("bands", {}).get(other, {})
        for kind in ("army", "navy", "airforce"):
            if was.get(kind) and now.get(kind) and was[kind] != now[kind]:
                worse = ["unknown", "estimate", "exact"].index(now[kind]) < \
                    ["unknown", "estimate", "exact"].index(was[kind])
                add("intel_band", 2 if worse else 1,
                    f"your {_SHORT[kind]} intel on {other} is now {now[kind]} (was {was[kind]})",
                    f"{other}:{kind}:{now[kind]}")
    return out


def _enemies(ctx) -> list[str]:
    public = getattr(ctx, "public", None) or getattr(ctx, "world", None)
    tag = str(ctx.tag).upper()
    # world_public.PublicWorld.relations is {(kind, first, second): date}; wars are "war_relation".
    try:
        relations = public.relations
    except AttributeError:
        return []
    out = set()
    for key in relations:
        if len(key) == 3 and key[0] == "war_relation" and tag in (key[1], key[2]):
            out.add(key[2] if key[1] == tag else key[1])
    return sorted(out)


@detector
def detect_save(prev_ctx, ctx) -> list:
    """Track 1/3 detector: espionage changes between the previous and the newest save."""
    if prev_ctx is None or ctx is None:
        return []
    if save_text_of(prev_ctx) == save_text_of(ctx):
        return []
    return compare(_kept_snapshot(prev_ctx), _kept_snapshot(ctx), str(ctx.tag).upper(), _enemies(ctx))


def _kept_snapshot(ctx) -> dict:
    """``snapshot`` for the detector: a save's is kept until the save after it has been compared
    (readings.kept), by the country and the game's index it was read with."""
    from . import readings

    return readings.kept(save_text_of(ctx), "spy_page.snapshot", lambda: snapshot(ctx),
                         str(ctx.tag).upper(), objects=(getattr(ctx, "index", None),))


# The mod's lines (llm_bridge_spy.txt, llm_bridge_spy_on_actions.txt): severity by kind.
_LINE = re.compile(r"LLMB\|v5\|spy\|(?P<rest>.*)$")
LINE_KINDS = {
    "recruited": (1, "operative recruited into a free slot ({left} more wanted)"),
    "slot_free": (1, "an operative slot is free ({free} free)"),
    "ops": (1, "operatives now {n} (was {was})"),
    "spotted": (2, "your operative was spotted on a mission in {other}"),
    "detected": (2, "your operative was detected during an operation against {other}"),
    "caught": (2, "you caught an operative of {other}"),
    "own_caught": (3, "{other} captured one of your operatives"),
    "killed": (2, "an operative of yours was killed (by {other})"),
    "op_done": (2, "operation finished against {other}"),
    "decrypted": (2, "cipher of {other} fully decrypted"),
    "activated": (2, "decryption bonuses against {other} are active"),
}


def parse_line(line: str) -> dict | None:
    found = _LINE.search(line)
    if not found:
        return None
    out = {}
    for part in found.group("rest").split("|"):
        key, _, value = part.partition("=")
        if key:
            out[key] = value
    return out


def detect_lines(lines, tag: str) -> list:
    """Alerts from the mod's ``LLMB|v5|spy`` lines for ``tag`` (hour-level)."""
    tag = tag.upper()
    out = []
    for line in lines or []:
        row = parse_line(line)
        if not row or row.get("tag", "").upper() != tag:
            continue
        kind = row.get("k", "")
        if kind not in LINE_KINDS:
            continue
        sev, text = LINE_KINDS[kind]
        if kind == "killed" and not _is_other_tag(row.get("other", ""), tag):
            # on_operative_death's ROOT is "the killer country (optional)" (05_lar_on_actions.txt):
            # with no killer the token may print empty or unexpanded, so no "(by ...)" (#722).
            text = "an operative of yours was killed"
        if kind == "ops" and row.get("was") and row.get("n"):
            try:
                if float(row["n"]) < float(row["was"]):
                    sev = 2
            except ValueError:
                pass
        try:
            words = text.format_map(_Default(row))
        except (ValueError, IndexError):
            words = text
        # The mod's date is [GetDateText] (" 1:00, 18 December, 1939"): ISO for the alert's
        # game date, or a speak reason read "[0001-00-21] NOR captured one of your operatives"
        # (rehearsal 5; world_news.iso_day).
        out.append(Alert(f"spy_{kind}", sev, tag, words, iso_day(row.get("date", "")) or row.get("date", ""),
                         f"{tag}:spy:{kind}:{row.get('other', '')}:{row.get('date', '')}"))
    return out


_TAG = re.compile(r"[A-Z][A-Z0-9]{2}")


def _is_other_tag(value: str, tag: str) -> bool:
    """Whether a line's ``other`` is a country tag that is not ``tag`` itself."""
    value = value.strip().upper()
    return bool(_TAG.fullmatch(value)) and value != tag


class _Default(dict):
    def __missing__(self, key):
        return "?"


@hooks.news
def news(line: str, tag: str) -> str | None:
    """The chat hears the spy lines worth hearing (severity 2 and up)."""
    found = detect_lines([line], tag)
    return found[0].text if found and found[0].severity >= 2 else None


@dataclass
class SpyState:
    """Track 3 keeps one per country: the last snapshot, so ``step(ctx)`` returns new alerts."""
    last: dict = field(default_factory=dict)

    def step(self, ctx) -> list:
        now = snapshot(ctx)
        out = compare(self.last, now, str(ctx.tag).upper(), _enemies(ctx)) if self.last else []
        if now:
            self.last = now
        return out


# --- the mod files (Track 9b owns llm_bridge_spy*.txt) --------------------------------------------
# Every effect, trigger and on_action below is in the 1.20 documentation (the doc-grep test checks
# each keyword): effects_documentation.md create_operative_leader (:3184), add_to_variable,
# subtract_from_variable, clamp_variable (:2696), set_variable, set_temp_variable, log (:4803),
# set_country_flag; triggers_documentation.md has_intelligence_agency (:4121),
# num_free_operative_slots (:6753), num_of_operatives (:6900), check_variable, has_country_flag;
# dynamic_variables_documentation.md num_free_operative_slots (:582), num_of_operatives (:654);
# common/on_actions/_documentation.md:96-104 (La Resistance on_actions), scopes from vanilla's
# 05_lar_on_actions.txt comments (:3-10, :65-69, :119-123, :151-154, :186-191, :344-347).

MOD_HEADER = ("# GENERATED by src/hoi4_harness/spy_page.py (mod_texts) for Track 9b. Do not edit by "
              "hand:\n# change the generator and run `python -m hoi4_harness.spy_page --write "
              "mod/llm_bridge`.\n")
_LOGP = "LLMB|v5|spy|date=[GetDateText]"


def _effects_text() -> str:
    return MOD_HEADER + f"""
# Recruit one operative while the plan's recruit_operative order still wants some and the game has
# opened a slot (num_free_operative_slots: "the number of operative a country can recruit right
# now"). bypass_recruitment = yes puts the new operative straight into the slot, as vanilla's
# recruit_in_<region> decisions do (lar_agent_recruitment_decisions.txt:105-121). One per call:
# the slot count is checked again before the next.
llm_bridge_spy_recruit_tick = {{
	if = {{
		limit = {{
			check_variable = {{ llmb_spy_recruit > 0 }}
			has_intelligence_agency = yes
			num_free_operative_slots > 0
		}}
		create_operative_leader = {{ bypass_recruitment = yes }}
		subtract_from_variable = {{ llmb_spy_recruit = 1 }}
		log = "{_LOGP}|tag=[THIS.GetTag]|k=recruited|left=[?llmb_spy_recruit]"
	}}
}}

# Called by Track 5's hourly chain in the harness country's scope (and daily from
# llm_bridge_spy_on_actions.txt). Cheap: one recruit check and two counters, a line only on change.
llm_bridge_spy_hourly = {{
	llm_bridge_spy_recruit_tick = yes
	set_temp_variable = {{ llmb_spy_n = num_of_operatives }}
	set_temp_variable = {{ llmb_spy_f = num_free_operative_slots }}
	if = {{
		limit = {{ NOT = {{ has_country_flag = llmb_spy_seen }} }}
		set_country_flag = llmb_spy_seen
		set_variable = {{ llmb_spy_ops = llmb_spy_n }}
		set_variable = {{ llmb_spy_free = llmb_spy_f }}
	}}
	if = {{
		limit = {{ NOT = {{ check_variable = {{ llmb_spy_n = llmb_spy_ops }} }} }}
		log = "{_LOGP}|tag=[THIS.GetTag]|k=ops|n=[?llmb_spy_n]|was=[?llmb_spy_ops]"
		set_variable = {{ llmb_spy_ops = llmb_spy_n }}
	}}
	if = {{
		limit = {{ check_variable = {{ llmb_spy_f > llmb_spy_free }} }}
		log = "{_LOGP}|tag=[THIS.GetTag]|k=slot_free|free=[?llmb_spy_f]"
	}}
	set_variable = {{ llmb_spy_free = llmb_spy_f }}
}}
""" + _live_effects_text()


def _live_effects_text() -> str:
    """The live espionage orders (#413, espionage.LIVE_OPS): each op's one leaf calls one of these,
    which computes the steer's number from the mailbox cells (llmb_mb_a0..a2, set by the dispatch
    before it branches) and moves it between the country's level arrays. The per-country blocks
    that test those arrays are written by the plan install (espionage.live_strategy_file).
    is_in_array / add_to_array / remove_from_array: triggers_documentation.md:5750,
    effects_documentation.md:2279, :6017; multiply_temp_variable, add_to_temp_variable."""

    def number(base: int, row_cell: str | None, target_cell: str | None) -> str:
        out = []
        if row_cell:
            out += [f"\tset_temp_variable = {{ llmb_esp_v = {row_cell} }}",
                    "\tmultiply_temp_variable = { llmb_esp_v = 1000 }"]
            if target_cell:
                out.append(f"\tadd_to_temp_variable = {{ llmb_esp_v = {target_cell} }}")
        else:
            out.append(f"\tset_temp_variable = {{ llmb_esp_v = {target_cell} }}")
        out.append(f"\tadd_to_temp_variable = {{ llmb_esp_v = {base} }}")
        return "\n".join(out)

    fill = {
        "@MORE@": E.LIVE_ARRAYS["more"], "@MUCH@": E.LIVE_ARRAYS["much_more"], "@LOGP@": _LOGP,
        "@NET@": str(E.steer_number("mission", E.NETWORK_ROW)),
        "@ACTIVATE@": str(E.BASE["activate"] - E.BASE["decrypt"]),
        "@MISSION@": number(E.BASE["mission"], "llmb_mb_a0", "llmb_mb_a1"),
        "@OPERATION@": number(E.BASE["operation"], "llmb_mb_a0", "llmb_mb_a1"),
        "@DECRYPT@": number(E.BASE["decrypt"], None, "llmb_mb_a0"),
        "@UPGRADE@": number(E.BASE["upgrade"], "llmb_mb_a0", None),
    }
    text = _LIVE_EFFECTS
    for key, value in fill.items():
        text = text.replace(key, value)
    return text


_LIVE_EFFECTS = """
# The live espionage orders (espionage.LIVE_OPS, #413). The number of a steer is in llmb_esp_v,
# its level in llmb_esp_lv (0 or 1 more, 2 much_more, 3 stop: the level table's rows). It is taken
# out of both level arrays, then put in the one its level names; stop leaves it in neither, which
# turns the blocks of llmb_<TAG>_espionage_live.txt off (abort_when_not_enabled).
llm_bridge_esp_set = {
	if = {
		limit = { is_in_array = { array = @MORE@ value = llmb_esp_v } }
		remove_from_array = { array = @MORE@ value = llmb_esp_v }
	}
	if = {
		limit = { is_in_array = { array = @MUCH@ value = llmb_esp_v } }
		remove_from_array = { array = @MUCH@ value = llmb_esp_v }
	}
	if = {
		limit = { check_variable = { llmb_esp_lv < 2 } }
		add_to_array = { array = @MORE@ value = llmb_esp_v }
	}
	else_if = {
		limit = { check_variable = { llmb_esp_lv = 2 } }
		add_to_array = { array = @MUCH@ value = llmb_esp_v }
	}
	log = "@LOGP@|tag=[THIS.GetTag]|k=steer|v=[?llmb_esp_v]|lv=[?llmb_esp_lv]"
}

# spy_mission: a0 mission row, a1 target row (0: the country itself), a2 level.
llm_bridge_esp_mission = {
@MISSION@
	set_temp_variable = { llmb_esp_lv = llmb_mb_a2 }
	llm_bridge_esp_set = yes
}

# spy_operation: a0 operation row, a1 target row, a2 level. Unless it stops the operation, it also
# builds the intel network on the target at the same level, as the plan's block does; a network
# steer already on (a spy_mission order) keeps its own level.
llm_bridge_esp_operation = {
@OPERATION@
	set_temp_variable = { llmb_esp_lv = llmb_mb_a2 }
	llm_bridge_esp_set = yes
	set_temp_variable = { llmb_esp_v = llmb_mb_a1 }
	add_to_temp_variable = { llmb_esp_v = @NET@ }
	if = {
		limit = {
			check_variable = { llmb_mb_a2 < 3 }
			NOT = { is_in_array = { array = @MORE@ value = llmb_esp_v } }
			NOT = { is_in_array = { array = @MUCH@ value = llmb_esp_v } }
		}
		llm_bridge_esp_set = yes
	}
}

# decrypt_cipher: a0 target row, a1 level, a2 activate (2 = yes: the decrypt-and-activate steer).
llm_bridge_esp_decrypt = {
@DECRYPT@
	if = {
		limit = { check_variable = { llmb_mb_a2 = 2 } }
		add_to_temp_variable = { llmb_esp_v = @ACTIVATE@ }
	}
	set_temp_variable = { llmb_esp_lv = llmb_mb_a1 }
	llm_bridge_esp_set = yes
}

# agency_upgrade: a0 upgrade row, a1 level.
llm_bridge_esp_upgrade = {
@UPGRADE@
	set_temp_variable = { llmb_esp_lv = llmb_mb_a1 }
	llm_bridge_esp_set = yes
}
"""


def _on_actions_text() -> str:
    return MOD_HEADER + f"""
on_actions = {{
	# The recruit queue also runs once a day, so a recruit order works without the hourly chain.
	on_daily = {{
		effect = {{
			if = {{
				limit = {{ llm_bridge_is_harness = yes check_variable = {{ llmb_spy_recruit > 0 }} }}
				llm_bridge_spy_recruit_tick = yes
			}}
		}}
	}}
	# SCOPE the operative, ROOT the country it worked in, FROM the one it worked for (05_lar:3-10).
	on_operative_on_mission_spotted = {{
		effect = {{
			if = {{
				limit = {{ FROM = {{ llm_bridge_is_harness = yes }} }}
				log = "{_LOGP}|tag=[FROM.GetTag]|k=spotted|other=[ROOT.GetTag]"
			}}
		}}
	}}
	# SCOPE the operative; FROM the country that detected it (vanilla captures it with
	# captured_by = FROM, 05_lar:151-170); ROOT the operation's country.
	on_operative_detected_during_operation = {{
		effect = {{
			if = {{
				limit = {{ ROOT = {{ llm_bridge_is_harness = yes }} }}
				log = "{_LOGP}|tag=[ROOT.GetTag]|k=detected|other=[FROM.GetTag]"
			}}
		}}
	}}
	# ROOT the country the operative worked in (the captor), FROM the one it worked for (05_lar:65-69).
	# Both sides hear it: the captor ("caught") and the country whose operative is taken
	# ("own_caught"; the operative stays in its agency, state=on_capture, so the hourly count of
	# operatives does not drop).
	on_operative_captured = {{
		effect = {{
			if = {{
				limit = {{ ROOT = {{ llm_bridge_is_harness = yes }} }}
				log = "{_LOGP}|tag=[ROOT.GetTag]|k=caught|other=[FROM.GetTag]"
			}}
			if = {{
				limit = {{ FROM = {{ llm_bridge_is_harness = yes }} }}
				log = "{_LOGP}|tag=[FROM.GetTag]|k=own_caught|other=[ROOT.GetTag]"
			}}
		}}
	}}
	# ROOT the killer (optional), FROM the country the operative worked for (05_lar:119-123).
	on_operative_death = {{
		effect = {{
			if = {{
				limit = {{ FROM = {{ llm_bridge_is_harness = yes }} }}
				log = "{_LOGP}|tag=[FROM.GetTag]|k=killed|other=[ROOT.GetTag]"
			}}
		}}
	}}
	# THIS the operation, ROOT the initiating country, FROM the target (05_lar:186-191). Only the
	# initiator is told: a target learns of an operation only through what it does.
	on_operation_completed = {{
		effect = {{
			if = {{
				limit = {{ ROOT = {{ llm_bridge_is_harness = yes }} }}
				log = "{_LOGP}|tag=[ROOT.GetTag]|k=op_done|other=[FROM.GetTag]"
			}}
		}}
	}}
	# THIS the target, FROM the country activating its decryption bonuses (05_lar:349-353).
	on_activated_active_decryption_bonuses = {{
		effect = {{
			if = {{
				limit = {{ FROM = {{ llm_bridge_is_harness = yes }} }}
				log = "{_LOGP}|tag=[FROM.GetTag]|k=activated|other=[THIS.GetTag]"
			}}
		}}
	}}
	# THIS the country whose cipher is decrypted, FROM the decrypter (05_lar:344-347).
	on_fully_decrypted_cipher = {{
		effect = {{
			if = {{
				limit = {{ FROM = {{ llm_bridge_is_harness = yes }} }}
				log = "{_LOGP}|tag=[FROM.GetTag]|k=decrypted|other=[THIS.GetTag]"
			}}
		}}
	}}
}}
"""


def _strategy_text() -> str:
    """One ai_strategy block per agency branch and level, on while the live flag is set
    (common/ai_strategy/_documentation.md:402-409, intelligence_agency_branch_desire_factor)."""
    out = [MOD_HEADER, "# The live channel's agency_branch op sets one of these flags "
                       "(espionage.LIVE_OPS); no plan-time block is needed.", ""]
    for branch in E.BRANCHES:
        for level in E.LEVELS:
            flag = f"llmb_esp_live_{branch}_{level}"
            out += [f"{flag} = {{", "\tallowed = { always = yes }",
                    f"\tenable = {{ has_country_flag = {flag} }}", "\tabort_when_not_enabled = yes",
                    "\tai_strategy = { type = intelligence_agency_branch_desire_factor "
                    f"id = {branch} value = {E.VALUES['branch'][level]} }}", "}", ""]
    return "\n".join(out)


def mod_texts() -> dict[str, str]:
    """Track 9b's spy mod files, relative to mod/llm_bridge."""
    return {"common/scripted_effects/llm_bridge_spy.txt": _effects_text(),
            "common/on_actions/llm_bridge_spy_on_actions.txt": _on_actions_text(),
            "common/ai_strategy/llm_bridge_spy_strategy.txt": _strategy_text()}


def write_mod(root: Path) -> list[Path]:
    out = []
    for rel, text in mod_texts().items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        out.append(path)
    return out


if __name__ == "__main__":  # pragma: no cover
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "--write":
        for written in write_mod(Path(sys.argv[2])):
            print(written)
