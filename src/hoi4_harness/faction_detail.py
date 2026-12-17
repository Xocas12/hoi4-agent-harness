"""The faction screen in full: influence, initiative, contribution, manifest and goals (view
``faction_detail``), and the faction initiative the AI spends (order
``faction_initiative_priority``).

``world_full.view_faction`` already gives the members, the rules and the goals' status. A
player on the faction screen also sees each member's faction influence (and its sources on
hover), the share that decides who may take the lead, the faction initiative points and the
member's contribution, and what each goal asks for. That is here.

Where it comes from (checked 12-16 on a 1.20 autosave of 1939 and the 1.20 install):

* top-level ``faction={ }`` blocks: ``members`` (the leader first), ``template``, ``ideology``,
  ``rule_status.rules``, ``goal_status`` (``manifest``, ``goals`` with ``status``,
  ``completed_goals``), ``power_projection_from_effects``;
* top-level ``faction_system.countries``: ``{ index=<country index> data={ influence_status
  initiative contribution completed_faction_goals } }``, the index being the country's place in
  ``countries`` (savescan.SaveScan.order). ``influence_status`` holds up to five sources by
  number. Their meaning was read off that save against the defines (``NFactions``) and the
  tooltip's five lines (factions_l_english.yml ``*_INFLUENCE``): 0 war score (steps of 0.1:
  FACTION_INFLUENCE_WAR_SCORE_FACTOR), 1 events and effects, 2 industrial capacity (multiples
  of 5: FACTION_INFLUENCE_INDUSTRIAL_CAPACITY_FACTOR), 3 contribution (equal to the member's
  ``contribution``), 4 the leader's default influence (200: FACTION_INFLUENCE_LEADER_BONUS).
  Sources 0 and 1 are told apart by those steps only; treat their split as likely, the total as
  exact;
* ``common/factions/goals/*.txt``: each goal's ``name``, ``description``, ``category`` and the
  ``completed`` trigger, the manifest's ``is_manifest = yes``; ``common/factions/rules`` for the
  rule names (localisation keys are the rule ids).

Visibility: your own faction in full. Another faction's members, leader, manifest and goals are
on its faction page for anyone (as world_full.view_faction has it); its influence split is not.
"""

from __future__ import annotations

from . import hooks
from . import savescan as S
from .baked_effects import _marker
from .event_steer import _Doc
from .spirits import _children

SOURCES = {"0": "war score", "1": "events and effects", "2": "industrial capacity",
           "3": "contribution", "4": "faction leader default"}
#: NFactions.BECOME_FACTION_LEADER_INFLUENCE_THRESHOLD in common/defines/00_defines.lua (1.20).
TAKE_LEAD_SHARE = 0.4
#: The ids the game's AI spends faction initiative on (common/factions/_documentation.md,
#: "AI Faction Initiative Spending"; used in common/ai_strategy/default.txt).
INITIATIVE_IDS = ("program", "unlock_doctrine_sharing", "unlock_faction_commander")

REFUSED = {
    "set_faction_rule": (
        "changing a rule costs 1 faction initiative (FACTION_INITIATIVE_CHANGE_RULE_COST) and no "
        "trigger reads the initiative a faction has, so the cost cannot be checked before it is "
        "charged; set_faction_rule alone would make it free"),
    "take_faction_lead": (
        "set_faction_leader skips the faction's change-leader rules and the 40% influence share "
        "the game asks; use steer_spending pp become_faction_leader (the AI does it at the "
        "game's price when the rules let it)"),
    "faction_goal_slot": "add_faction_goal_slot gives a slot the game never sells",
}


def _goals(index) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for path in S.files(index, "common/factions/goals"):
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for goal, a, b in _children(doc, -1, len(text)):
            out[goal] = {"name": doc.value(a + 1, b, "name") or goal,
                         "description": doc.value(a + 1, b, "description") or "",
                         "category": doc.value(a + 1, b, "category") or (
                             "manifest" if doc.value(a + 1, b, "is_manifest") == "yes" else ""),
                         "completed": S.inner(doc, a, b, "completed", 600),
                         "on_complete": S.inner(doc, a, b, "complete_effect", 400)}
    return out


def _templates(index) -> dict[str, str]:
    """faction template id -> its ``name`` (a localisation key, or the name itself)."""
    out: dict[str, str] = {}
    for path in S.files(index, "common/factions/templates"):
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for template, a, b in _children(doc, -1, len(text)):
            out[template] = doc.value(a + 1, b, "name") or template
    return out


def _goal_names(index, ids) -> dict[str, str]:
    defs = S.cached(index, "faction_goals", _goals) if index is not None else {}
    keys = {defs.get(g, {}).get("name", g) for g in ids}
    names = S.loc(index, keys) if index is not None else {}
    return {g: S.clean(names.get(defs.get(g, {}).get("name", g), "")) or g for g in ids}


def _members_data(scan: S.SaveScan) -> dict[str, dict]:
    """tag -> its ``faction_system`` entry (influence by source, initiative, contribution)."""
    system = scan.top("faction_system") or {}
    out = {}
    for entry in S.items(system.get("countries")):
        if not isinstance(entry, dict):
            continue
        tag = scan.tag_of(entry.get("index"))
        data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
        if not tag:
            continue
        sources = {}
        for src in S.items(data.get("influence_status")):
            if isinstance(src, dict) and str(src.get("index")) in SOURCES:
                sources[SOURCES[str(src.get("index"))]] = round(S.num(src.get("data")), 1)
        out[tag] = {"sources": sources, "total": round(sum(sources.values()), 1),
                    "initiative": round(S.num(data.get("initiative")), 2),
                    "contribution": round(S.num(data.get("contribution")), 1),
                    "completed_goals": [str(g) for g in S.items(data.get("completed_faction_goals"))
                                        if isinstance(g, str)],
                    "member_upgrades": [str(u) for u in S.items(data.get("member_upgrades"))
                                        if isinstance(u, str)]}
    return out


def _faction_of(scan: S.SaveScan, tag: str) -> dict | None:
    for block in scan.tops("faction"):
        members = [str(m) for m in S.items(block.get("members")) if isinstance(m, str)]
        if tag in members:
            return {**block, "_members": members}
    return None


def view(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    if ident and not scan.has_country(ident.upper()):
        defs = S.cached(index, "faction_goals", _goals) if index is not None else {}
        if ident in defs:
            d = defs[ident]
            names = S.loc(index, {d["name"], d["description"]})
            return {"view": "faction_detail", "goal": ident,
                    "name": S.clean(names.get(d["name"], "")) or ident, "category": d["category"],
                    "description": S.cut(S.clean(names.get(d["description"], "")), 500),
                    "done_when": d["completed"] or "(no completion trigger: never completes)",
                    "on_complete": d["on_complete"]}
        return {"error": f"no country {ident!r} in the last save and no faction goal of that id"}
    tag = (ident or me).upper()
    faction = _faction_of(scan, tag)
    if faction is None:
        return {"view": "faction_detail", "country": tag, "faction": None,
                "note": f"{tag} is in no faction"}
    members = faction["_members"]
    status = faction.get("goal_status") if isinstance(faction.get("goal_status"), dict) else {}
    manifest = str(status.get("manifest", ""))
    goals = [g for g in S.items(status.get("goals")) if isinstance(g, dict) and g.get("goal")
             and str(g.get("goal")) != manifest]
    completed = [str(g) for g in S.items(status.get("completed_goals")) if isinstance(g, str)]
    ids = [str(g["goal"]) for g in goals] + completed + ([manifest] if manifest else [])
    names = _goal_names(index, ids)
    defs = S.cached(index, "faction_goals", _goals) if index is not None else {}
    rules = [str(r) for r in S.items((faction.get("rule_status") or {}).get("rules"))
             if isinstance(r, str)]
    rule_names = S.loc(index, rules) if index is not None else {}
    template = str(faction.get("template", ""))
    key = (S.cached(index, "faction_templates", _templates) if index is not None else {}).get(template)
    name = (S.name_of(index, key, key) if key else "") or template.replace("faction_template_", "")
    out = {"view": "faction_detail", "country": tag,
           "faction": str(faction.get("name") or "") or name,
           "ideology": faction.get("ideology"), "leader": members[0] if members else None,
           "members": members,
           "manifest": {"id": manifest, "name": names.get(manifest, manifest)} if manifest else None,
           "goals": [{"id": str(g["goal"]), "name": names.get(str(g["goal"])),
                      "category": defs.get(str(g["goal"]), {}).get("category", ""),
                      "status": g.get("status")} for g in goals],
           "completed_goals": [names.get(g, g) for g in completed],
           "rules": [S.clean(rule_names.get(r, "")) or r for r in rules],
           "power_projection_from_effects": S.num(faction.get("power_projection_from_effects"))}
    if me not in members:
        out["note"] = ("you are not a member: the members' influence, initiative and contribution "
                       "are on the faction screen of its members only")
        return out
    data = _members_data(scan)
    total = sum(data.get(m, {}).get("total", 0.0) for m in members) or 0.0
    ranked = sorted(members, key=lambda m: -data.get(m, {}).get("total", 0.0))
    rows = []
    for rank, member in enumerate(ranked, 1):
        d = data.get(member, {})
        share = d.get("total", 0.0) / total if total > 0 else 0.0
        row = {"tag": member, "influence": d.get("total", 0.0), "share_pct": round(100 * share, 1),
               "rank": rank}
        if member == me or len(rows) < 6:
            row["sources"] = d.get("sources", {})
            row["initiative"] = d.get("initiative", 0.0)
            row["contribution"] = d.get("contribution", 0.0)
        rows.append(row)
    mine = next(r for r in rows if r["tag"] == me)
    out["influence"] = rows[:12] + ([mine] if mine not in rows[:12] else [])
    out["you"] = {"rank": mine["rank"], "share_pct": mine["share_pct"], "lead": members[0] == me,
                  "take_lead_needs_share_pct": round(100 * TAKE_LEAD_SHARE)}
    out["orders"] = {
        "faction_initiative_priority": "weights what the game's AI spends your faction "
                                       "initiative on: " + ", ".join(INITIATIVE_IDS),
        "add_faction_goal": "as leader, adds a goal",
        **{k: f"refused: {v}" for k, v in REFUSED.items()}}
    return out


@hooks.view("faction_detail", "your faction in full as its screen shows it: each member's "
                              "influence (share, rank and sources), initiative and contribution, "
                              "the manifest and goals by name; id=TAG: that country's faction "
                              "(influence only if it is yours); id=faction goal id: what the goal "
                              "asks and gives")
def faction_detail_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return view(scan, ctx.index, ctx.tag, ident)


@hooks.order("faction_initiative_priority",
             "Weight what the game's AI spends your faction initiative on (its own choice, at the "
             "game's price): program (joint special project facilities), unlock_doctrine_sharing, "
             "unlock_faction_commander. value: weight, e.g. 10 (the game's own default uses 2-10); "
             "negative to avoid. Runs while you are in a faction.",
             {"type": "object", "properties": {
                 "spend_on": {"type": "string", "enum": list(INITIATIVE_IDS)},
                 "value": {"type": "number", "minimum": -100, "maximum": 100}},
              "required": ["spend_on", "value"]})
def faction_initiative_priority(args: dict, tag: str, index) -> list[str]:
    spend_on = str(args.get("spend_on") or "")
    if spend_on not in INITIATIVE_IDS:
        raise hooks.OrderError(f"spend_on is one of {', '.join(INITIATIVE_IDS)}, got {spend_on!r}")
    try:
        value = float(args.get("value"))
    except (TypeError, ValueError):
        raise hooks.OrderError(f"value is a number, got {args.get('value')!r}") from None
    if not -100 <= value <= 100:
        raise hooks.OrderError("value is between -100 and 100 (the game's own weights are 2-10)")
    value = round(value)       # ai_strategy values are whole numbers (a save stores them so)
    # the marker inside the guard: the rule's done-flag is set only a week the guard held
    mark = _marker("faction_initiative_priority", {"spend_on": spend_on, "value": value})
    return [f"if = {{ limit = {{ is_in_faction = yes }} add_ai_strategy = {{ type = "
            f"spent_faction_initiative_priority id = {spend_on} value = {value} }} {mark} }}"]


# --- the live channel (Track 5's mb_ops collects LIVE_OPS) ----------------------------------------


def _live_initiative(tag: str, args: dict) -> str:
    return " ".join(faction_initiative_priority(args, tag, None))


def _live_ops():
    from .domain_glue import LiveOp

    return [LiveOp("faction_initiative_priority",
                   {"spend_on": {"type": "string", "enum": list(INITIATIVE_IDS)},
                    "value": {"type": "number", "minimum": -100, "maximum": 100}},
                   _live_initiative, "weight what the AI spends faction initiative on "
                                     "(add_ai_strategy, spent_faction_initiative_priority)")]


LIVE_OPS = _live_ops()
