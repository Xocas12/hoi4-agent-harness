"""Espionage (#14): the intelligence agency screen, and orders for operatives, operations,
agency upgrades and decryption.

**What the model sees** (view ``intelligence_agency``), read from the newest save:

* its own agency in full, as the agency screen shows it: name, founded or not, upgrades and their
  levels, the upgrade in progress, operative slots, counter-intelligence, every operative (skill,
  traits, status, mission or operation, target and state), the recruitment pool, captured
  operatives, cipher targets and how far each is decrypted, operations in progress and the ones
  finished, and its intel networks (``strategic_operatives``);
* the intel ledger: its own civilian/army/navy/air intel on every other country, with what the game
  shows at that level (intel.py's bands). Another country's agency, operatives and operations are
  never shown: no screen of the game shows them.

Save paths (1.20 autosave, 1939, read 12-16): ``countries/<TAG>/intelligence_agency``,
``countries/<TAG>/operations/{running,finished}``, ``countries/<TAG>/intel/intel`` (a list in the
order of ``countries``, entry 0 unused, so entry i is ``country_order[i - 1]``, as the networks'
``strategic_operatives/strategic_operative/<i>``).

**What the model can order.** Script has no faithful effect for any of it: ``upgrade_intelligence_agency``
and ``create_intelligence_agency`` skip the 30 days and the factories a player spends
(``AGENCY_UPGRADE_DAYS``/``AGENCY_CREATION_DAYS``, ``modifiers_during_progress``),
``create_operative_leader`` adds an operative no slot paid for, ``add_decryption`` gives cipher
progress for nothing. So every order steers the game's own AI through ``ai_strategy`` blocks
(``common/ai_strategy/_documentation.md``) gated on a country flag the plan sets; the AI then runs
the mission, the operation or the upgrade through the game's mechanics and pays what a player pays
(operatives, network strength, equipment, civilian factories, days):

* ``spy_mission``: ``operative_mission`` with ``mission_target`` and ``state``;
* ``spy_operation``: ``operative_operation`` with ``operation_target``, ``state``/``region``, plus
  ``operation_equipment_priority`` and a ``build_intel_network`` mission on the target, the set the
  game's own ``generic_operation_strats.txt`` and ``GER_operation_strats.txt`` use;
* ``agency_upgrade``: ``intelligence_agency_branch_desire_factor`` for the upgrade's branch and the
  pace (``agency_ai_base_num_factories_factor``/``agency_ai_per_upgrade_factories_factor``, as
  ``default.txt``'s ``more_upgrades_as_spymaster``), until ``has_done_agency_upgrade``;
* ``decrypt_cipher``: ``decrypt_target`` (id = the country), whose value the game's
  ``ai_decryption_target_scorer`` adds to that country's score (``FROM.ai_strategy_decrypt_target@THIS``),
  until ``is_fully_decrypted``;
* ``recruit_operative``: a script order, faithful because it recruits only into a slot the game
  has opened. The order adds to the country variable ``llmb_spy_recruit`` (how many to recruit);
  ``llm_bridge_spy_recruit_tick`` (mod/llm_bridge/common/scripted_effects/llm_bridge_spy.txt),
  run by the order itself, by the hourly chain (``llm_bridge_spy_hourly``) and daily, recruits one
  while ``num_free_operative_slots > 0`` (triggers_documentation.md, "the number of operative a
  country can recruit right now") with ``create_operative_leader = { bypass_recruitment = yes }``
  (effects_documentation.md), exactly as the game's own recruit_in_<region> decisions do
  (common/decisions/lar_agent_recruitment_decisions.txt:105-121). Recruiting costs a player
  nothing but the slot, so nothing else is charged.

``LIVE_OPS`` (Track 5's live channel): ``recruit_operative`` (the same body), ``agency_branch`` (a
branch weight that needs no plan-time block: ``llm_bridge_spy.txt`` has one ai_strategy block per
branch keyed on a flag), and ``spy_mission``, ``spy_operation``, ``decrypt_cipher`` and
``agency_upgrade`` (#413): the same steers, through a per-country table of blocks the plan install
writes (``live_strategy_file``) and a number the op puts in a country array (see "the live
channel's per-country tables" below). ``states``, ``regions`` and ``times`` do not travel live: an
order that gives one goes into the plan instead (PLAN_ONLY_ARGS).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import hooks
from .event_steer import _Doc, _flat
from .spirits import _children

PLUGIN = "espionage"
FLAG_PREFIX = "llmb_esp_"
LEVELS = ("more", "much_more")
STOP = "stop"
#: Values per level. The game's own files: operative_mission 100 (operatives_default.txt) and 800
#: (generic_operation_strats.txt), 1000 (GER_operation_strats.txt); operative_operation 900
#: (generic) and 1200 (GER); pace -50/-25 (default.txt). Branch desire is a percent on the AI's
#: weight, and default.txt's add_intelligence_agency_normal_upgrade_prio already gives every country
#: +100 (operative) to +2000 (crypto), so a named upgrade needs 1000/2500 to be felt at all.
#: decrypt_target adds to a score of base 100 (ai_decryption_scorer.txt). A starting point, not
#: measured.
VALUES = {
    "mission": {"more": 500, "much_more": 1000},
    "operation": {"more": 900, "much_more": 1200},
    "network": {"more": 800, "much_more": 1000},
    "branch": {"more": 1000, "much_more": 2500},
    "decrypt": {"more": 200, "much_more": 1000},
}
PACE = {"more": (-25, -10), "much_more": (-50, -25)}
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_ID = re.compile(r"^[A-Za-z0-9_]{1,80}$")
VIEW_CHARS = 14000


def file_for(tag: str) -> str:
    return f"common/ai_strategy/llmb_{tag.upper()}_espionage.txt"


# --- the game's files ----------------------------------------------------------------------------


@dataclass
class Operation:
    id: str
    days: int | None
    network_strength: int | None
    operatives: int | None
    equipment: str
    visible: str
    available: str
    requirements: str
    risk: str | None
    #: The operation's ``allowed`` (the origin country, checked once at game start).
    allowed: str = ""
    #: Its ``visible`` uncut (``visible`` above is cut for the view): the target rule lives in it.
    visible_full: str = ""


@dataclass
class Upgrade:
    id: str
    branch: str
    levels: int
    factories: str | None
    available: str
    visible: str
    effects: str
    #: what each level adds to the country's crypto_strength
    crypto: tuple[float, ...] = ()


#: NOperatives CRYPTO_BASE_CRYPTO_LEVEL and CRYPTO_CRYPTO_LEVEL_PER_CRYPTO_UPGRADE (00_defines.lua)
CRYPTO_BASE, CRYPTO_STEP = 12000.0, 4250.0


@dataclass
class Catalog:
    operations: dict[str, Operation] = field(default_factory=dict)
    upgrades: dict[str, Upgrade] = field(default_factory=dict)
    #: mission -> the target kinds its AI scorer names (empty: the AI ignores the mission).
    missions: dict[str, list[str]] = field(default_factory=dict)
    #: The ids an ``operative_mission`` ai_strategy takes: the playset's
    #: ``script_enum_operative_mission_type`` (common/script_enums.txt), or 1.20's when it could
    #: not be read (#511).
    strategy_missions: tuple[str, ...] = field(default_factory=lambda: STRATEGY_MISSIONS)


def _int(value: str | None) -> int | None:
    try:
        return round(float(value)) if value is not None else None
    except ValueError:
        return None


def _inner(doc: _Doc, a: int, b: int, key: str, limit: int = 600) -> str:
    return " ".join(_flat(doc.text[x + 1:y], limit) for x, y in doc.blocks(a + 1, b, key))


def _docs(index, folder: str):
    if index is None or not hasattr(index, "playset"):
        return
    for path in index.playset.layered(folder):
        if Path(path).name.startswith("_"):
            continue
        try:
            text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
            if text.startswith(hooks.PATCHED):
                continue
            yield text, _Doc(text, strict=False)
        except (OSError, ValueError):
            continue


#: 1.20's ``script_enum_operative_mission_type`` (common/script_enums.txt lines 1-7): the only ids
#: the ``mission`` of an ``operative_mission`` ai_strategy takes. propaganda, boost_ideology and
#: diplomatic_pressure have AI scorers but are not in it, and the game logs "propaganda not in
#: script_enum_operative_mission_type" for every block that names one (rehearsal 8, #511).
STRATEGY_MISSIONS = ("build_intel_network", "counter_intelligence", "quiet_network",
                     "root_out_resistance", "control_trade")
_MISSION_ENUM = re.compile(r"\bscript_enum_operative_mission_type\s*=\s*\{([^{}]*)\}")


def strategy_missions(index) -> tuple[str, ...]:
    """The playset's ``script_enum_operative_mission_type``, in its order; 1.20's when the
    playset's common/script_enums.txt cannot be read or does not define it."""
    found: tuple[str, ...] = ()
    if index is not None and hasattr(index, "playset"):
        playset = index.playset
        roots = [getattr(playset, "game_dir", None)] + [getattr(m, "path", None)
                                                         for m in getattr(playset, "mods", ())]
        # the file a later mod gives replaces the earlier one, as the game loads it
        for path in [Path(r) / "common" / "script_enums.txt" for r in roots if r]:
            try:
                text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            m = _MISSION_ENUM.search(re.sub(r"#[^\n]*", "", text))
            if m:
                found = tuple(re.findall(r"[A-Za-z0-9_]+", m.group(1)))
    return found or STRATEGY_MISSIONS


def _crypto(doc, a: int, b: int) -> float:
    """The crypto_strength one upgrade level gives."""
    return sum(_f(doc.value(x + 1, y, "crypto_strength")) for x, y in doc.blocks(a + 1, b, "modifier"))


def cipher_need(index, upgrades: dict | None) -> float | None:
    """The decryption a cipher takes, from its country's agency upgrades: the game's own sum
    (0x149ce10), CRYPTO_BASE_CRYPTO_LEVEL and one step per point of crypto_strength. A level that is
    done adds to those before it. None without the game's files."""
    if index is None:
        return None
    known, strength = catalog(index).upgrades, 0.0
    for ident, level in (upgrades or {}).items():
        if ident in known:
            strength += sum(known[ident].crypto[:int(_f(level))])
    return CRYPTO_BASE + CRYPTO_STEP * round(strength)


def agency_upgrades(text: str):
    """``tag -> the upgrades of its agency`` (None without any) in a text save."""
    from .savescan import SaveScan

    scan = SaveScan(text)

    def upgrades(tag: str) -> dict | None:
        ups = (scan.country(tag, "intelligence_agency") or {}).get("upgrades")
        return ups if isinstance(ups, dict) else None
    return upgrades


def cipher_needs(text: str, index):
    """``tag -> cipher_need`` of the countries in a text save."""
    upgrades = agency_upgrades(text)
    return lambda tag: cipher_need(index, upgrades(tag))


def catalog(index) -> Catalog:
    """Operations, agency upgrades and the AI's mission scorers of the playset (cached on the index)."""
    cached = getattr(index, "_espionage_catalog", None)
    if cached is not None:
        return cached
    out = Catalog(strategy_missions=strategy_missions(index))
    for text, doc in _docs(index, "common/operations"):
        for ident, a, b in _children(doc, -1, len(text)):
            out.operations[ident] = Operation(
                ident, _int(doc.value(a + 1, b, "days")), _int(doc.value(a + 1, b, "network_strength")),
                _int(doc.value(a + 1, b, "operatives")), _inner(doc, a, b, "equipment", 200),
                _inner(doc, a, b, "visible"), _inner(doc, a, b, "available"),
                _inner(doc, a, b, "requirements"), doc.value(a + 1, b, "risk_chance"),
                _inner(doc, a, b, "allowed", 100000), _inner(doc, a, b, "visible", 100000))
    for text, doc in _docs(index, "common/intelligence_agency_upgrades"):
        for branch, a, b in _children(doc, -1, len(text)):
            for ident, ua, ub in _children(doc, a, b):
                levels = doc.blocks(ua + 1, ub, "level")
                factories = None
                for x, y in doc.blocks(ua + 1, ub, "modifiers_during_progress"):
                    factories = doc.value(x + 1, y, "civilian_factory_use")
                effects = " | ".join(_inner(doc, x, y, "modifier", 200) for x, y in levels)
                out.upgrades[ident] = Upgrade(ident, branch, len(levels), factories,
                                              _inner(doc, ua, ub, "available", 300),
                                              _inner(doc, ua, ub, "visible", 300), effects,
                                              tuple(_crypto(doc, x, y) for x, y in levels))
    for text, doc in _docs(index, "common/scorers/country"):
        for ident, a, b in _children(doc, -1, len(text)):
            m = re.fullmatch(r"operative_mission_(\w+)_scorer", ident)
            if not m or m.group(1) == "no_mission":
                continue
            kinds = []
            for x, y in doc.blocks(a + 1, b, "targets"):
                body = doc.text[x + 1:y]
                kinds += re.findall(r"target_array\s*=\s*([\w.]+)", re.sub(r"#[^\n]*", "", body))
                for z, w in doc.blocks(x + 1, y, "targets"):
                    kinds += re.findall(r"[\w.]+", _flat(doc.text[z + 1:w]))
            out.missions[m.group(1)] = kinds
    try:
        index._espionage_catalog = out
    except AttributeError:
        pass
    return out


# --- orders --------------------------------------------------------------------------------------


@dataclass
class Steer:
    kind: str
    key: str
    level: str
    strategies: list[str]
    #: Extra conditions of the block's ``enable`` (the steer ends when the goal is reached).
    until: str = ""

    def flag(self, level: str | None = None) -> str:
        return f"{FLAG_PREFIX}{self.key}_{level or self.level}"


def _key(kind: str, args: dict, tag: str) -> str:
    """The steer's name: the tag is in it, since every AI country's file is loaded together and two
    countries giving the same order must not define the same ai_strategy block."""
    keep = {k: v for k, v in sorted(args.items()) if k != "level"}
    text = json.dumps([kind, keep], sort_keys=True, separators=(",", ":"), default=str)
    return f"{tag.upper()}_{kind[:4]}{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}"


def _level(args: dict) -> str:
    level = str(args.get("level") or "more")
    if level not in (*LEVELS, STOP):
        raise hooks.OrderError(f"level is one of {', '.join((*LEVELS, STOP))}, not {level!r}")
    return level


def _target(args: dict, tag: str, index, own_ok: bool = False) -> str:
    target = str(args.get("target") or "").upper()
    if not _TAG.match(target):
        raise hooks.OrderError(f"target {args.get('target')!r} is not a country tag")
    if target == tag and not own_ok:
        raise hooks.OrderError("the target is your own country")
    tags = getattr(index, "tags", None)
    if tags and target not in tags and not re.match(r"^D\d{2}$", target):
        raise hooks.OrderError(f"there is no country {target} in this game")
    return target


def _numbers(args: dict, key: str) -> list[int]:
    value = args.get(key) or []
    if not isinstance(value, list) or not all(
            not isinstance(v, bool) and (isinstance(v, int) or re.fullmatch(r"[0-9]{1,6}", str(v)))
            for v in value):
        raise hooks.OrderError(f"{key} is a list of ids (numbers)")
    return [int(v) for v in value][:10]


def _places(field_: str, ids: list[int]) -> str:
    return "".join(f" {field_} = {i}" for i in ids) + (" priority = 100" if ids else "")


def _mission(args: dict, tag: str, index) -> Steer:
    mission = str(args.get("mission") or "")
    if not _ID.match(mission):
        raise hooks.OrderError(f"{mission!r} is not a mission id")
    cat = catalog(index)
    known = cat.missions
    if known and mission not in known:
        raise hooks.OrderError(f"{mission!r} is not an operative mission of this playset; one of "
                               + ", ".join(sorted(known)))
    if known and not known[mission]:
        raise hooks.OrderError(
            f"the game's AI never runs {mission}: its scorer (common/scorers/country/"
            f"operative_mission_{mission}_scorer) names no target, and 'a scorer has to yield a target "
            "or the mission will be ignored'. Operatives you have may still run it if the game's AI "
            "picks it; no order can make it")
    if mission not in cat.strategy_missions:
        raise hooks.OrderError(_not_steerable(mission, cat))
    self_only = bool(known.get(mission)) and set(known[mission]) <= {"this"}
    if self_only:
        if str(args.get("target") or tag).upper() != tag:
            raise hooks.OrderError(f"{mission} works only in your own country")
        target = tag
    elif mission == "counter_intelligence" and not args.get("target"):
        target = tag
    else:
        target = _target(args, tag, index, own_ok=mission == "counter_intelligence")
    level = _level(args)
    states = _numbers(args, "states")
    value = VALUES["mission"].get(level, 0)
    strategy = (f"type = operative_mission mission = {mission} value = {value} "
                f"mission_target = {target}{_places('state', states)}")
    return Steer("mission", _key("mission", {**args, "target": target}, tag), level, [strategy])


def _not_steerable(mission: str, cat: Catalog) -> str:
    return (f"no order can make the game's AI run {mission}: an operative_mission ai_strategy only "
            "takes the ids of script_enum_operative_mission_type (common/script_enums.txt: "
            + ", ".join(cat.strategy_missions) + f"), and the game rejects {mission}. Operatives "
            "may still run it if the game's AI picks it on its own")


def _operation(args: dict, tag: str, index) -> Steer:
    operation = str(args.get("operation") or "")
    if not _ID.match(operation):
        raise hooks.OrderError(f"{operation!r} is not an operation id")
    known = catalog(index).operations
    if known and operation not in known:
        raise hooks.OrderError(f"there is no operation {operation!r} in this playset (the "
                               "intelligence_agency view, id=operations, lists them)")
    if index is not None and hasattr(index, "playset") and not known:
        raise hooks.OrderError("this playset has no operations (common/operations): they come "
                               "with La Resistance")
    target = _target(args, tag, index)
    found = known.get(operation)
    if found is not None and not operation_allowed(found, tag):
        raise hooks.OrderError(f"{operation} is not an operation {tag} can run (its allowed rules "
                               f"{tag} out: {found.allowed})")
    if found is not None and not operation_targets(found, [target]):
        raise hooks.OrderError(f"{operation} cannot target {target} (its visible names the target: "
                               f"{_flat(found.visible_full, 300)})")
    level = _level(args)
    states, regions = _numbers(args, "states"), _numbers(args, "regions")
    times = args.get("times")
    if times is not None and (isinstance(times, bool) or not isinstance(times, int)
                              or not 1 <= times <= 50):
        raise hooks.OrderError("times is how many to finish against the target, 1 to 50")
    strategies = [
        f"type = operative_operation operation = {operation} value = "
        f"{VALUES['operation'].get(level, 0)} operation_target = {target}"
        + _places("state", states) + "".join(f" region = {r}" for r in regions),
        "type = operation_equipment_priority value = 100",
        f"type = operative_mission mission = build_intel_network value = "
        f"{VALUES['network'].get(level, 0)} mission_target = {target}",
    ]
    until = ""
    if times:
        until = (f"num_finished_operations = {{ target = {target} operation = {operation} "
                 f"value < {times} }}")
    return Steer("operation", _key("operation", {**args, "target": target}, tag), level, strategies,
                 until)


def _upgrade(args: dict, tag: str, index) -> Steer:
    upgrade = str(args.get("upgrade") or "")
    if not _ID.match(upgrade):
        raise hooks.OrderError(f"{upgrade!r} is not an agency upgrade id")
    known = catalog(index).upgrades
    if not known:
        raise hooks.OrderError("the agency upgrades (common/intelligence_agency_upgrades) could not "
                               "be read")
    if upgrade not in known:
        raise hooks.OrderError(f"there is no agency upgrade {upgrade!r}; one of "
                               + ", ".join(sorted(known)))
    level = _level(args)
    branch = known[upgrade].branch
    base, per = PACE.get(level, (0, 0))
    strategies = [
        f"type = intelligence_agency_branch_desire_factor id = {branch} "
        f"value = {VALUES['branch'].get(level, 0)}",
        f"type = agency_ai_base_num_factories_factor value = {base}",
        f"type = agency_ai_per_upgrade_factories_factor value = {per}",
    ]
    return Steer("upgrade", _key("upgrade", args, tag), level, strategies,
                 f"NOT = {{ has_done_agency_upgrade = {upgrade} }}")


def _decrypt(args: dict, tag: str, index) -> Steer:
    target = _target(args, tag, index)
    level = _level(args)
    if args.get("activate"):
        # activate_crypto: an ai_strategy type of common/ai_strategy/_documentation.md:64 whose id
        # is the target country (dynamic_variables_documentation.md:68,
        # ai_strategy_activate_crypto@TAG), read by the engine's own activation rule (NAI
        # CRYPTO_ACTIVATION_*, 00_defines.lua:3394-3403). No vanilla file uses it, so its value
        # scale is the decrypt_target one, unmeasured; llm_bridge_spy_on_actions.txt logs
        # on_activated_active_decryption_bonuses (k=activated), the overnight evidence.
        return Steer("activate", _key("activate", {**args, "target": target}, tag), level,
                     [f"type = decrypt_target id = {target} value = {VALUES['decrypt'].get(level, 0)}",
                      f"type = activate_crypto id = {target} value = {VALUES['decrypt'].get(level, 0)}"],
                     f"NOT = {{ is_active_decryption_bonuses_enabled = {target} }}")
    return Steer("decrypt", _key("decrypt", {**args, "target": target}, tag), level,
                 [f"type = decrypt_target id = {target} value = {VALUES['decrypt'].get(level, 0)}"],
                 f"NOT = {{ is_fully_decrypted = {target} }}")


def _effect(steer: Steer) -> list[str]:
    """Clear the steer's other levels and set this one; ``stop`` clears them all."""
    if steer.level == STOP:
        return [f"clr_country_flag = {steer.flag(lv)}" for lv in LEVELS]
    return ([f"clr_country_flag = {steer.flag(lv)}" for lv in LEVELS if lv != steer.level]
            + [f"set_country_flag = {steer.flag()}"])


BUILDERS = {"spy_mission": _mission, "spy_operation": _operation, "agency_upgrade": _upgrade,
            "decrypt_cipher": _decrypt}
_LEVEL = {"type": "string", "enum": [*LEVELS, STOP],
          "description": "more (default), much_more, or stop to end this steer"}
_TARGET = {"type": "string", "description": "A country tag, e.g. GER"}
_STATES = {"type": "array", "items": {"type": "integer"},
           "description": "Optional: state ids the operatives should prefer"}


def _register(name: str, description: str, parameters: dict) -> None:
    def fn(args: dict, tag: str, index) -> list[str]:
        return _effect(BUILDERS[name](args, tag.upper(), index))
    hooks.order(name, description, parameters)(fn)


_register("spy_mission",
          "Send operatives on a mission (build_intel_network, counter_intelligence, "
          "root_out_resistance) against a country, optionally in given states (not while the game runs). "
          "Your agency's AI "
          "assigns its free operatives by the game's rules; the mission costs what it costs a player "
          "(an operative's time, and the risk). Missions the game's AI never runs, and missions no "
          "ai_strategy can name (propaganda, boost_ideology, diplomatic_pressure), are refused. The AI "
          "only weighs the targets the mission's scorer names (intelligence_agency id=missions), "
          "so a target outside them is ignored.",
          {"type": "object", "properties": {"mission": {"type": "string"}, "target": _TARGET,
                                            "states": _STATES, "level": _LEVEL},
           "required": ["mission"]})
_register("spy_operation",
          "Run an operation (ids in the intelligence_agency view, id=operations) against a country: "
          "the agency's AI builds the intel network it needs, keeps the equipment for it and "
          "starts it when the game's conditions hold, paying the operatives, equipment, civilian "
          "factories and days the game charges. times: stop after that many finished against the "
          "target. states, regions and times only in a plan written before the game starts; while it "
          "runs the order also keeps the network on the target until you stop that mission.",
          {"type": "object", "properties": {"operation": {"type": "string"}, "target": _TARGET,
                                            "states": _STATES,
                                            "regions": {"type": "array", "items": {"type": "integer"}},
                                            "times": {"type": "integer", "minimum": 1}, "level": _LEVEL},
           "required": ["operation", "target"]})
_register("agency_upgrade",
          "Push the agency towards an upgrade (ids in the intelligence_agency view, id=upgrades): "
          "its branch is weighed up and the AI upgrades sooner, paying the civilian factories and "
          "30 days per upgrade as a player does, until that upgrade is done. The AI picks within "
          "the branch by the game's weights, so a sibling may come first.",
          {"type": "object", "properties": {"upgrade": {"type": "string"}, "level": _LEVEL},
           "required": ["upgrade"]})
_register("decrypt_cipher",
          "Make a country's cipher the cryptology department's target, until it is fully "
          "decrypted. Needs the agency's cryptology upgrades; takes the time the game takes. The "
          "game's scorer only weighs enemies, enemies of allies, neighbours and majors "
          "(ai_decryption_scorer.txt), so another target is ignored. activate: true also asks the "
          "AI to activate the decrypted cipher's bonuses against it (by the game's own activation "
          "rule), until they are active.",
          {"type": "object", "properties": {"target": _TARGET, "level": _LEVEL,
                                            "activate": {"type": "boolean"}},
           "required": ["target"]})


RECRUIT_VAR = "llmb_spy_recruit"
#: NOperatives MAX_RECRUITED_OPERATIVES (00_defines.lua) is 10: more cannot be held anyway.
RECRUIT_MAX = 10


def recruit_lines(count: int) -> list[str]:
    """The effect lines of a recruit order: queue ``count`` and try at once."""
    return [f"add_to_variable = {{ {RECRUIT_VAR} = {count} }}",
            f"clamp_variable = {{ var = {RECRUIT_VAR} min = 0 max = {RECRUIT_MAX} }}",
            "llm_bridge_spy_recruit_tick = yes"]


def _recruit_count(args: dict) -> int:
    count = args.get("count", 1)
    if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= RECRUIT_MAX:
        raise hooks.OrderError(f"count is how many operatives to recruit, 0 to {RECRUIT_MAX} "
                               "(0 cancels the ones still waiting)")
    return count


@hooks.order("recruit_operative",
             "Recruit operatives as soon as the game opens a slot for them, as a player clicks "
             "'recruit' on a free slot: checked at once and every game hour while it waits. "
             "count: how many (default 1; 0 cancels the waiting ones). Nothing is recruited "
             "into a slot the game has not opened (num_free_operative_slots), and without an "
             "agency nothing happens until it is founded.",
             {"type": "object", "properties": {
                 "count": {"type": "integer", "minimum": 0, "maximum": RECRUIT_MAX,
                           "description": "how many operatives (default 1, 0 cancels)"}},
              "required": []})
def recruit_operative(args: dict, tag: str, index) -> list[str]:
    count = _recruit_count(args)
    if count == 0:
        return [f"set_variable = {{ {RECRUIT_VAR} = 0 }}"]
    return recruit_lines(count)


#: The agency branches of 1.20 (common/intelligence_agency_upgrades/intelligence_agency_upgrades.txt
#: lines 4, 94, 164, 280, 398); llm_bridge_spy_strategy.txt has one ai_strategy block per branch and
#: level keyed on the flag ``llmb_esp_live_<branch>_<level>``.
BRANCHES = ("branch_intelligence", "branch_defense", "branch_operation", "branch_operative",
            "branch_crypto")


def _live_recruit(tag: str, args: dict) -> str:
    return " ".join(recruit_operative(args, tag, None))


def _live_branch(tag: str, args: dict) -> str:
    branch, level = str(args.get("branch") or ""), str(args.get("level") or "more")
    if branch not in BRANCHES:
        raise hooks.OrderError(f"branch is one of {', '.join(BRANCHES)}")
    if level not in (*LEVELS, STOP):
        raise hooks.OrderError(f"level is one of {', '.join((*LEVELS, STOP))}")
    flags = [f"llmb_esp_live_{branch}_{lv}" for lv in LEVELS]
    out = [f"clr_country_flag = {f}" for f in flags]
    if level != STOP:
        out.append(f"set_country_flag = llmb_esp_live_{branch}_{level}")
    return " ".join(out)


# --- the live channel's per-country tables (#413) --------------------------------------------------
#
# The game reads common/ai_strategy only at launch, so a live order cannot write a block. The plan
# install writes every block a live order can switch on, for each country (live_strategy_file):
# each mission the game's AI runs and each operation the country may run, against each country of
# the live target table, at each level; each cipher target; each agency upgrade. A block is on
# while its number is in the country's array ``llmb_esp_more`` or ``llmb_esp_much_more``. The live
# order only moves that number between the arrays (llm_bridge_esp_set, llm_bridge_spy.txt): the
# number is computed in the game from the mailbox cells, so each op is one leaf whatever its
# arguments (the per-country op files are near their 12 MB budget, test_349_mod_static).
#
# The number of a steer (steer_number): 100000 + mission * 1000 + target (target 0 is your own
# country), 200000 + operation * 1000 + target, 300000 + target (decrypt), 301000 + target (decrypt
# and activate the bonuses), 400000 + upgrade * 1000. mission, operation and upgrade are 1-based
# rows of LIVE_MISSIONS, LIVE_OPERATIONS and LIVE_UPGRADES; target is the 1-based row of the
# install's live target table ``ai.targets`` (live_targets).

#: The missions an order can steer in 1.20: their scorers (common/scorers/country) name targets
#: AND an operative_mission ai_strategy may name them (STRATEGY_MISSIONS). quiet_network,
#: boost_ideology, control_trade and diplomatic_pressure name no target, and "a scorer has to yield
#: a target or the mission will be ignored"; propaganda names targets but is not in
#: script_enum_operative_mission_type, so the game rejects the block (#511). No order makes them.
LIVE_MISSIONS = ("build_intel_network", "counter_intelligence", "root_out_resistance")
#: Missions whose scorer names only the country itself (target "this").
SELF_MISSIONS = ("root_out_resistance",)
#: Missions that also target the country itself (counter_intelligence: faction members, subjects,
#: the overlord and "this").
OWN_OK_MISSIONS = ("counter_intelligence", "root_out_resistance")
#: The operations of 1.20 (common/operations, all DLC), sorted: the live table's rows.
LIVE_OPERATIONS = (
    "FRA_coup_in_central_africa", "FRA_coup_in_indochina", "FRA_coup_in_madagascar",
    "FRA_coup_in_north_africa", "FRA_coup_in_syria", "FRA_coup_in_west_africa",
    "FRA_instigate_workers_revolution_britain", "FRA_instigate_workers_revolution_germany",
    "FRA_instigate_workers_revolution_italy", "FRA_instigate_workers_revolution_spain",
    "bruneval_raid", "capture_tito", "heavy_water_raid", "murder_trotsky", "nuclear_espionage",
    "operation_SIA_sabotage_indochina_ports", "operation_boost_resistance",
    "operation_capture_cipher", "operation_collaboration_government", "operation_coordinated_strike",
    "operation_coup_government", "operation_fake_intel", "operation_infiltrate_armed_forces_airforce",
    "operation_infiltrate_armed_forces_army", "operation_infiltrate_armed_forces_navy",
    "operation_infiltrate_civilian", "operation_make_resistance_contacts",
    "operation_rescue_general", "operation_rescue_operative", "operation_steal_tech_airforce",
    "operation_steal_tech_army", "operation_steal_tech_civilian", "operation_steal_tech_navy",
    "operation_targeted_sabotage_industry", "operation_targeted_sabotage_infrastructure",
    "operation_targeted_sabotage_resources", "operation_warsaw_uprising", "raid_trotskys_villa",
    "rescue_mussolini",
)
#: The agency upgrades of 1.20 (common/intelligence_agency_upgrades), sorted.
LIVE_UPGRADES = (
    "upgrade_airforce_department", "upgrade_anti_partisan", "upgrade_army_department",
    "upgrade_blueprint_stealing", "upgrade_commando_training", "upgrade_crypto_strength",
    "upgrade_crypto_strength_2", "upgrade_decryption_boost", "upgrade_decryption_boost_2",
    "upgrade_diplo_training", "upgrade_economy_civilian", "upgrade_form_department",
    "upgrade_interrogation_techniques", "upgrade_invisible_ink", "upgrade_naval_department",
    "upgrade_passive_defense", "upgrade_plastic_explosives", "upgrade_portable_radios",
    "upgrade_psycho_warfare", "upgrade_suicide_pills", "upgrade_training_centers",
)
BASE = {"mission": 100000, "operation": 200000, "decrypt": 300000, "activate": 301000,
        "upgrade": 400000}
#: level -> the country array whose numbers are on at that level (stop: in neither).
LIVE_ARRAYS = {"more": "llmb_esp_more", "much_more": "llmb_esp_much_more"}
#: The mailbox tables the ops read: the install's live target table (mb_ops.live_tables), the
#: level table agency_branch already brings, and the enum tables of the TABLES_OP op.
TARGET_TABLE = "ai.targets"
LEVEL_TABLE = "espionage.agency_branch.level"
TABLES_OP = "spy_tables"
#: Order arguments the mailbox does not carry. Each op lists them against a one-row table, so a live
#: post that gives one fails to encode and the order goes into the plan instead of reaching the game
#: with them dropped (mb_ops.order_to_op keeps only the arguments an op names). A plan written
#: before the game keeps them.
PLAN_ONLY_ARGS = ("states", "regions", "times")
PLAN_ONLY_TABLE = "not_while_the_game_runs"


def live_targets(index) -> tuple[str, ...]:
    """The live target table ``ai.targets`` of an install for this playset, in its order: what
    mb_ops.live_tables builds (modgen.target_tags: every tag of the playset, #703)."""
    from . import modgen

    return modgen.target_tags(getattr(index, "tags", None) or ())


def live_rows(index=None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(operations, upgrades)`` in the live tables' row order: 1.20's, then the ones a mod's
    playset adds, sorted (#1191), so vanilla's rows never move. ``index``: else the playset the
    live ops are bound to (mb_ops.install_live)."""
    if index is None:
        from .projects_raids import _bound_index

        index = _bound_index()
    if getattr(index, "playset", None) is None:
        return LIVE_OPERATIONS, LIVE_UPGRADES
    cat = catalog(index)
    return ((*LIVE_OPERATIONS, *sorted(set(cat.operations) - set(LIVE_OPERATIONS))),
            (*LIVE_UPGRADES, *sorted(set(cat.upgrades) - set(LIVE_UPGRADES))))


def steer_number(kind: str, row: int = 0, target: int = 0) -> int:
    """The number a live steer puts in the level array (see above)."""
    if kind in ("decrypt", "activate"):
        return BASE[kind] + target
    return BASE[kind] + row * 1000 + target


#: The row of build_intel_network: an operation's order also builds the network it needs, as the
#: plan's block does (``_operation``).
NETWORK_ROW = LIVE_MISSIONS.index("build_intel_network") + 1


def _tokens(text: str) -> list[str]:
    return re.findall(r"[{}]|[<>!]?=|[<>]|[^\s{}=<>!]+", text or "")


def _parse(tokens: list[str], i: int = 0) -> tuple[list, int]:
    out: list = []
    while i < len(tokens) and tokens[i] != "}":
        key = tokens[i]
        if i + 2 < len(tokens) and tokens[i + 1] in ("=", "<", ">", "!=", "<=", ">="):
            if tokens[i + 2] == "{":
                inner, i = _parse(tokens, i + 3)
                out.append((key, inner))
                i += 1
            else:
                out.append((key, tokens[i + 2]))
                i += 3
        else:
            i += 1
    return out, i


def _truth(items: list, tag: str, how: str = "AND") -> bool | None:
    """A tiny trigger evaluator for ``allowed``: tag, original_tag, AND, OR, NOT (NOR), always.
    Anything else is unknown (None), and an unknown never excludes the operation."""
    values: list[bool | None] = []
    for key, value in items:
        if key in ("tag", "original_tag") and isinstance(value, str):
            # a scope word (ROOT, FROM, PREV...) is not a tag: unknown, never a "no"
            values.append(value == tag if _TAG.match(value) else None)
        elif key == "always" and isinstance(value, str):
            values.append(value == "yes")
        elif isinstance(value, list) and key in ("AND", "OR", "NOT"):
            inner = _truth(value, tag, "OR" if key in ("OR", "NOT") else "AND")
            values.append(None if inner is None else (not inner if key == "NOT" else inner))
        else:
            values.append(None)
    if how == "OR":
        return True if True in values else (None if None in values else False)
    return False if False in values else (None if None in values else True)


def operation_allowed(op: Operation, tag: str) -> bool:
    """False only when the operation's ``allowed`` (checked once, at game start) rules ``tag``
    out for certain (FRA's coups for GER, heavy_water_raid for GER)."""
    if not op.allowed:
        return True
    return _truth(_parse(_tokens(op.allowed))[0], tag.upper()) is not False


def operation_targets(op: Operation, targets) -> list[str]:
    """The targets the operation can be visible against: its ``visible`` ``FROM = { ... }`` blocks
    (the target's scope), judged per target with the evaluator above. Only a target that is ruled
    out for certain (FRA's revolution in Britain against anyone but ENG) is left out."""
    tree = _parse(_tokens(op.visible_full))[0]
    rules = [value for key, value in tree if key == "FROM" and isinstance(value, list)]
    if not rules:
        return list(targets)
    return [t for t in targets if all(_truth(rule, t) is not False for rule in rules)]


def _block(tag: str, name: str, numbers: list[int], level: str, strategies: list[str],
           until: str = "") -> list[str]:
    tests = [f"is_in_array = {{ array = {LIVE_ARRAYS[level]} value = {n} }}" for n in numbers]
    enable = tests[0] if len(tests) == 1 else "OR = { " + " ".join(tests) + " }"
    return [f"llmb_{tag}_esl_{name}_{level} = {{", f"\tallowed = {{ tag = {tag} }}",
            f"\tenable = {{ {enable}{' ' + until if until else ''} }}",
            "\tabort_when_not_enabled = yes",
            *(f"\tai_strategy = {{ {s} }}" for s in strategies), "}"]


def live_strategy_file(index, tag: str) -> str:
    """``tag``'s live espionage table: every block a live espionage order can switch on."""
    tag = tag.upper()
    targets = live_targets(index)
    cat = catalog(index)
    own = targets.index(tag) + 1 if tag in targets else None
    # #703: ai.targets holds every tag of the playset, modgen.DEFAULT_TAGS' rows first. Blocks are
    # written for the countries with steer blocks only (diplo_live.table_for: DEFAULT_TAGS, and in
    # a mod the countries of its own that hold land, #1191): every tag made this file 8.4 MB, over
    # its bound. An order naming another target is refused before it is posted (live_branches).
    # The rows keep their numbers either way.
    from .diplo_live import table_for

    steer = table_for(index).steer
    rows = [(r, t) for r, t in enumerate(targets, 1) if t in steer]
    operations, upgrades = live_rows(index)
    lines = [f"# GENERATED by src/hoi4_harness/espionage.py (live_strategy_file) for {tag}. Do not "
             "edit by hand.",
             "# The live channel's espionage orders (#413): a block is on while its number is in "
             f"{tag}'s array llmb_esp_more or",
             "# llmb_esp_much_more (llm_bridge_esp_set). Numbers: 100000 + mission*1000 + target, "
             "200000 + operation*1000 + target,",
             "# 300000 (+1000 to activate) + target, 400000 + upgrade*1000; target 0 is the country "
             "itself, else its row in:",
             "# " + " ".join(f"{i}={t}" for i, t in enumerate(targets, 1)), ""]

    def add(name, numbers, level, strategies, until=""):
        lines.extend(_block(tag, name, numbers, level, strategies, until))
        lines.append("")

    for level in LEVELS:
        for m_row, mission in enumerate(LIVE_MISSIONS, 1):
            if cat.missions and not cat.missions.get(mission):
                continue
            if mission not in cat.strategy_missions:
                continue
            value = VALUES["mission"][level]
            for t_row, target in [(0, tag)] + rows:
                if target == tag and mission not in OWN_OK_MISSIONS:
                    continue
                if target != tag and mission in SELF_MISSIONS:
                    continue
                if t_row and t_row == own:
                    continue                    # the own row is written with row 0 below
                numbers = [steer_number("mission", m_row, t_row)]
                if t_row == 0 and own:
                    numbers.append(steer_number("mission", m_row, own))
                add(f"m_{mission}_{target}", numbers, level,
                    [f"type = operative_mission mission = {mission} value = {value} "
                     f"mission_target = {target}"])
        for o_row, operation in enumerate(operations, 1):
            op = cat.operations.get(operation)
            if cat.operations and (op is None or not operation_allowed(op, tag)):
                continue
            value = VALUES["operation"][level]
            allowed = set(operation_targets(op, targets)) if op is not None else set(targets)
            for t_row, target in rows:
                if target == tag or target not in allowed:
                    continue
                add(f"o_{operation}_{target}", [steer_number("operation", o_row, t_row)], level,
                    [f"type = operative_operation operation = {operation} value = {value} "
                     f"operation_target = {target}"])
        value = VALUES["decrypt"][level]
        for t_row, target in rows:
            if target == tag:
                continue
            add(f"d_{target}", [steer_number("decrypt", 0, t_row)], level,
                [f"type = decrypt_target id = {target} value = {value}"],
                f"NOT = {{ is_fully_decrypted = {target} }}")
            add(f"a_{target}", [steer_number("activate", 0, t_row)], level,
                [f"type = decrypt_target id = {target} value = {value}",
                 f"type = activate_crypto id = {target} value = {value}"],
                f"NOT = {{ is_active_decryption_bonuses_enabled = {target} }}")
        base, per = PACE[level]
        for u_row, upgrade in enumerate(upgrades, 1):
            found = cat.upgrades.get(upgrade)
            if cat.upgrades and found is None:
                continue
            branch = found.branch if found else _UPGRADE_BRANCH.get(upgrade)
            if not branch:
                continue
            add(f"u_{upgrade}", [steer_number("upgrade", u_row)], level,
                [f"type = intelligence_agency_branch_desire_factor id = {branch} "
                 f"value = {VALUES['branch'][level]}",
                 f"type = agency_ai_base_num_factories_factor value = {base}",
                 f"type = agency_ai_per_upgrade_factories_factor value = {per}"],
                f"NOT = {{ has_done_agency_upgrade = {upgrade} }}")
    # An operation's equipment is kept for it while any operation steer is on (the plan's block
    # carries operation_equipment_priority with each operation): any_of over both arrays.
    lo, hi = BASE["operation"], BASE["decrypt"]
    ranges = " ".join(
        f"any_of = {{ array = {array} value = llmb_esp_x check_variable = {{ llmb_esp_x > {lo - 1} }} "
        f"check_variable = {{ llmb_esp_x < {hi} }} }}" for array in LIVE_ARRAYS.values())
    lines += [f"llmb_{tag}_esl_operation_equipment = {{", f"\tallowed = {{ tag = {tag} }}",
              f"\tenable = {{ OR = {{ {ranges} }} }}", "\tabort_when_not_enabled = yes",
              "\tai_strategy = { type = operation_equipment_priority value = 100 }", "}", ""]
    return "\n".join(lines)


#: upgrade -> branch, for a playset whose upgrades could not be read (1.20's own file).
_UPGRADE_BRANCH = {
    **{u: "branch_crypto" for u in ("upgrade_crypto_strength", "upgrade_crypto_strength_2",
                                    "upgrade_decryption_boost", "upgrade_decryption_boost_2",
                                    "upgrade_form_department")},
    **{u: "branch_defense" for u in ("upgrade_anti_partisan", "upgrade_passive_defense")},
    **{u: "branch_intelligence" for u in ("upgrade_airforce_department", "upgrade_army_department",
                                          "upgrade_economy_civilian", "upgrade_naval_department")},
    **{u: "branch_operation" for u in ("upgrade_blueprint_stealing", "upgrade_invisible_ink",
                                       "upgrade_plastic_explosives", "upgrade_portable_radios",
                                       "upgrade_suicide_pills")},
    **{u: "branch_operative" for u in ("upgrade_commando_training", "upgrade_diplo_training",
                                       "upgrade_interrogation_techniques", "upgrade_psycho_warfare",
                                       "upgrade_training_centers")},
}


def live_file_for(tag: str) -> str:
    return f"common/ai_strategy/llmb_{tag.upper()}_espionage_live.txt"


#: A block's array test in :func:`live_strategy_file`: the number that switches it on.
_ON_NUMBER = re.compile(r"is_in_array = \{ array = llmb_esp_more value = (\d+) \}")


def live_branches(index, tag: str) -> dict[str, tuple[tuple[int, ...], set[tuple[int, ...]]]]:
    """``{op: (cells, values)}``: what each live espionage op can switch on in ``tag``'s installed
    table, read from the table itself (#1191). A post whose cells are not among the values would
    be acknowledged and do nothing, so the session refuses it (mb_ops.LiveOp.branches)."""
    cache = index.__dict__.setdefault("_espionage_branches", {}) if hasattr(index, "__dict__") else {}
    if tag in cache:
        return cache[tag]
    missions, operations, decrypt, upgrades = set(), set(), set(), set()
    for number in map(int, _ON_NUMBER.findall(live_strategy_file(index, tag))):
        row, target = divmod(number % 100000, 1000)
        if number >= BASE["upgrade"]:
            upgrades.add((row,))
        elif number >= BASE["decrypt"]:
            decrypt.add((target,))          # decrypt and activate are written for the same rows
        elif number >= BASE["operation"]:
            operations.add((row, target))
        else:
            missions.add((row, target))
    cache[tag] = {"spy_mission": ((0, 1), missions), "spy_operation": ((0, 1), operations),
                  "decrypt_cipher": ((0,), decrypt), "agency_upgrade": ((0,), upgrades)}
    return cache[tag]


def _branches(name: str):
    def fn(index, tag: str):
        return live_branches(index, tag)[name]
    return fn


def _no_leaf(tag: str, args: dict) -> str:
    raise ValueError("spy_tables only brings the number tables; it is never posted")


def _call(effect: str):
    def body(tag: str, args: dict) -> str:  # noqa: ARG001 - the effect reads the cells itself
        return f"{effect} = yes"
    return body



def _live_ops():
    from .domain_glue import LiveOp

    operations, upgrades = live_rows()

    def arg(name: str, table: str, optional: bool = False) -> tuple:
        # (name, table, limit, optional, carry): mb_ops.Arg's fields. Carried: the leaf is the
        # same for every value and the scripted effect reads the cell (llmb_mb_aN), so each op
        # is one leaf in the per-country op file, not one per mission x target x level.
        return (name, table, 0, optional, True)

    plan_only = {k: arg(k, f"espionage.{TABLES_OP}.{PLAN_ONLY_TABLE}", True) for k in PLAN_ONLY_ARGS}

    return [
        LiveOp("recruit_operative", {"count": {"type": "integer", "minimum": 0,
                                               "maximum": RECRUIT_MAX}}, _live_recruit,
               "recruit into the next free operative slots", order="recruit_operative"),
        LiveOp("agency_branch", {"branch": {"type": "string", "enum": list(BRANCHES)},
                                 "level": {"type": "string", "enum": [*LEVELS, STOP]}},
               _live_branch, "weigh an agency branch up for the AI's next upgrades"),
        LiveOp(TABLES_OP, {"type": "object", "properties": {
                   "mission": {"type": "string", "enum": list(LIVE_MISSIONS)},
                   "operation": {"type": "string", "enum": list(operations)},
                   "upgrade": {"type": "string", "enum": list(upgrades)},
                   "activate": {"type": "boolean"},
                   PLAN_ONLY_TABLE: {"type": "string", "enum": ["(none)"]}}, "required": []},
               _no_leaf, "the number tables the four ops below read; it has no leaf of its own"),
        LiveOp("spy_mission", (arg("mission", f"espionage.{TABLES_OP}.mission"),
                               arg("target", TARGET_TABLE, True), arg("level", LEVEL_TABLE, True),
                               plan_only["states"]),
               _call("llm_bridge_esp_mission"), "steer the agency's AI onto a mission",
               order="spy_mission", branches=_branches("spy_mission")),
        LiveOp("spy_operation", (arg("operation", f"espionage.{TABLES_OP}.operation"),
                                 arg("target", TARGET_TABLE), arg("level", LEVEL_TABLE, True),
                                 *plan_only.values()),
               _call("llm_bridge_esp_operation"), "steer the agency's AI onto an operation",
               order="spy_operation", branches=_branches("spy_operation")),
        LiveOp("decrypt_cipher", (arg("target", TARGET_TABLE), arg("level", LEVEL_TABLE, True),
                                  arg("activate", f"espionage.{TABLES_OP}.activate", True)),
               _call("llm_bridge_esp_decrypt"), "steer the cryptology department's target",
               order="decrypt_cipher", branches=_branches("decrypt_cipher")),
        LiveOp("agency_upgrade", (arg("upgrade", f"espionage.{TABLES_OP}.upgrade"),
                                  arg("level", LEVEL_TABLE, True)),
               _call("llm_bridge_esp_upgrade"), "steer the agency's AI towards an upgrade",
               order="agency_upgrade", branches=_branches("agency_upgrade")),
    ]


class _LiveOps:
    """``LIVE_OPS``, built from the bound playset each time mb_ops collects it (as
    projects_raids'), so a mod's own operations and upgrades have rows."""

    def __iter__(self):
        return iter(_live_ops())

    def __len__(self) -> int:
        return len(_live_ops())

    def __bool__(self) -> bool:
        return True


LIVE_OPS = _LiveOps()


# --- the mod file --------------------------------------------------------------------------------


def steers(plan: dict, tag: str, index) -> list[Steer]:
    """Every espionage steer the plan sets (stop orders and refused ones left out)."""
    out, seen = [], set()
    for rule in (plan or {}).get("rules") or []:
        for action in (rule or {}).get("do") or []:
            if not isinstance(action, dict) or action.get("name") not in BUILDERS:
                continue
            try:
                steer = BUILDERS[action["name"]](dict(action.get("arguments") or {}), tag, index)
            except ValueError:
                continue
            if steer.level != STOP and steer.flag() not in seen:
                seen.add(steer.flag())
                out.append(steer)
    return out


def strategy_file(tag: str, found: list[Steer]) -> str:
    tag = tag.upper()
    lines = ["# GENERATED by src/hoi4_harness/espionage.py for the baked plan. Do not edit by hand.",
             f"# {tag}'s espionage steers: one block per order and level, on while {tag} has its flag.",
             ""]
    for steer in found:
        lines += [f"{steer.flag()} = {{",
                  f"\tallowed = {{ tag = {tag} }}",
                  f"\tenable = {{ has_country_flag = {steer.flag()}"
                  + (f" {steer.until}" if steer.until else "") + " }",
                  "\tabort_when_not_enabled = yes",
                  *(f"\tai_strategy = {{ {s} }}" for s in steer.strategies),
                  "}", ""]
    return "\n".join(lines)


@hooks.mod_files
def mod_files(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
    """The plan's own steers, and the country's live table (``live_strategy_file``): written with
    every plan install, since the game reads ai_strategy only at launch and a live order can only
    switch on a block that is already there."""
    found = steers(plan, tag, index)
    out = {file_for(tag): strategy_file(tag, found)} if found else {}
    if index is not None and hasattr(index, "playset") and getattr(index, "tags", None):
        out[live_file_for(tag)] = live_strategy_file(index, tag)
    return out


# --- the intelligence screen's own commands (#1075) ------------------------------------------------

#: Tags whose intelligence orders go through the command DLL in this process (cli._command_routes
#: puts a tag here once spycmd.SpyRoute is built and may post).
ROUTED: set[str] = set()
#: What the view tells such a country.
COMMANDED = ("you run the agency yourself; nobody does it for you: run_agency (found it, queue "
             "upgrades), hire_operative (from recruitable, by id, into free_slots), "
             "set_operative_mission (by id; one with no mission goes on "
             "counter-intelligence at home), run_decryption (choose the cipher, use a "
             "decrypted one), prepare_operation (then launch_operation "
             "when it is ready)")


#: What each mission asks (spy_plan's rules, in words), for a country that sets them itself.
MISSION_RULES = {
    "build_intel_network": "a state of a country that is no ally, with a city worth 15 or more or a "
                           "capital in it; the network spreads from there",
    "quiet_network": "a state your network reaches: keeps the network at less risk, but puts all of it "
                     "to sleep: no effects, no operation from it, and your others on it are sent home",
    "boost_ideology": "a state your network reaches; your own ideology, unless a rule opens others",
    "propaganda": "a state your network reaches: lowers its stability and war support",
    "root_out_resistance": "a state you control where resistance is active",
    "counter_intelligence": "your own country or an ally's",
    "control_trade": "any country but yours and your enemies",
    "diplomatic_pressure": "the same, and not a member of a faction you fight",
    "none": "stops the mission; the game then puts the operative on counter-intelligence at home",
}


def _carried(name: str, tag: str, args: dict) -> list[str]:
    """The order goes by command (spycmd.SpyRoute); in a plan the game reads it only logs."""
    if tag.upper() not in ROUTED:
        raise hooks.OrderError(
            f"{name} is carried only by the command DLL (the intelligence screen's own command): "
            "this game has no such route (intelligence=command and --command-dll). "
            "steer_intelligence, spy_mission and agency_upgrade weight the game's AI instead")
    from .projects_raids import _marker

    return [_marker(name, args)]


_OPERATIVE = {"operative": {"type": "integer", "minimum": 1,
                            "description": "The operative's id (intelligence_agency view)."}}


@hooks.order("run_agency",
             "Run your intelligence agency yourself, by the intelligence screen's own command "
             "(DLL). action: found (5 civilian factories for 30 days), cancel_founding, "
             "queue_upgrade (30 days each, one at a time, its civilian factories held meanwhile), "
             "unqueue_upgrade, cancel_upgrade (the one under way). The game's "
             "own check decides, and you are told what the next save shows.",
             {"type": "object", "properties": {
                 "action": {"type": "string", "enum": ["found", "cancel_founding", "queue_upgrade",
                                                       "unqueue_upgrade", "cancel_upgrade",
                                                       "become_spy_master", "ask_for_spy_master",
                                                       "take_faction_post", "ask_for_faction_post",
                                                       "operations_priority",
                                                       "appoint_post_advisor",
                                                       "leave_faction_post"]},
                 "post": {"type": "string",
                          "enum": ["cryptology", "counter_intelligence", "operations",
                                   "spy_master"],
                          "description": "For the faction post actions; spy_master only for "
                                         "appoint_post_advisor."},
                 "advisor": {"type": "string", "description": "For appoint_post_advisor: the id."},
                 "priority": {"type": "string", "enum": ["low", "normal", "high"],
                              "description": "For operations_priority."},
                 "upgrade": {"type": "string",
                             "description": "The upgrade id (intelligence_agency, id=upgrades)."}},
              "required": ["action"]})
def run_agency(args: dict, tag: str, index) -> list[str]:
    if str(args.get("action") or "") in ("queue_upgrade", "unqueue_upgrade"):
        upgrade = str(args.get("upgrade") or "")
        if not _ID.match(upgrade):
            raise hooks.OrderError("upgrade is an agency upgrade id")
        known = catalog(index).upgrades if index is not None else {}
        if known and upgrade not in known:
            raise hooks.OrderError(f"there is no agency upgrade {upgrade!r}; one of "
                                   + ", ".join(sorted(known)))
    return _carried("run_agency", tag, args)


@hooks.order("hire_operative",
             "Hire an operative on offer into a free slot, by the intelligence screen's own command "
             "(DLL). The view intelligence_agency lists who is on offer with skill, traits and "
             "nationalities (an operative works better where its nationality fits), and the free "
             "slots.", {"type": "object", "properties": _OPERATIVE, "required": ["operative"]})
def hire_operative(args: dict, tag: str, index) -> list[str]:
    return _carried("hire_operative", tag, args)


@hooks.order("dismiss_operative",
             "Dismiss an operative of yours for good, by the intelligence screen's own command "
             "(DLL). Not one who is captured or on an operation.",
             {"type": "object", "properties": _OPERATIVE, "required": ["operative"]})
def dismiss_operative(args: dict, tag: str, index) -> list[str]:
    return _carried("dismiss_operative", tag, args)


@hooks.order("set_operative_mission",
             "Give operatives of yours a mission, by the intelligence screen's own command (DLL). "
             "Each keeps it until you change it. build_intel_network, quiet_network (keeps the "
             "network at less risk but asleep: no effects, no operation, and your other operatives on "
             "it are sent home; an active mission there later sends the quiet ones "
             "home), boost_ideology and propaganda take a state: the first in a state "
             "with a large city (victory points 15 or more) or a capital of a country that is not "
             "your ally, the others where your network reaches. root_out_resistance takes a state "
             "you control with active resistance. counter_intelligence takes a country, yours or an "
             "ally's (yours when left out); control_trade and diplomatic_pressure take a country "
             "that is no enemy. none stops the mission: the game puts a free operative on "
             "counter_intelligence at home. Refused with the screen's reason when it would "
             "not offer it; you are told what the next save shows.",
             {"type": "object", "properties": {
                 "operatives": {"type": "array", "items": {"type": "integer"}, "minItems": 1,
                                "maxItems": 10,
                                "description": "Operative ids (intelligence_agency view)."},
                 "mission": {"type": "string",
                             "enum": ["build_intel_network", "quiet_network",
                                      "counter_intelligence", "root_out_resistance",
                                      "boost_ideology", "control_trade", "diplomatic_pressure",
                                      "propaganda", "none"]},
                 "state": {"type": "integer", "description": "The state id."},
                 "target": {"type": "string", "description": "A country tag, e.g. GER."},
                 "ideology": {"type": "string",
                              "description": "For boost_ideology: an ideology group; your own when "
                                             "left out (another needs a rule that allows it)."},
                 "others_go_home": {"type": "boolean",
                                    "description": "true to go on when the order is refused because "
                                                   "it sends other operatives of yours home."}},
              "required": ["operatives", "mission"]})
def set_operative_mission(args: dict, tag: str, index) -> list[str]:
    from .spy_plan import MISSIONS

    ids, name = args.get("operatives"), str(args.get("mission") or "")
    if not isinstance(ids, list) or not _numbers(args, "operatives"):
        raise hooks.OrderError("operatives is a list of operative ids")
    if name not in MISSIONS:
        raise hooks.OrderError(f"mission is one of {', '.join(MISSIONS)}")
    kind = MISSIONS[name][1]
    if kind == "state" and not str(args.get("state") or "").isdigit():
        raise hooks.OrderError(f"{name} needs state, a state id")
    if kind == "country" and name != "counter_intelligence":
        _target(args, tag, index)
    return _carried("set_operative_mission", tag, args)


@hooks.order("run_decryption",
             "Work on a country's cipher, by the intelligence screen's own command (DLL). action: "
             "start, stop, or use (spend a fully decrypted cipher for its 30 days of combat and "
             "naval bonuses; the enemy then changes it and you start again).",
             {"type": "object", "properties": {
                 "target": _TARGET,
                 "action": {"type": "string", "enum": ["start", "stop", "use"]}},
              "required": ["target", "action"]})
def run_decryption(args: dict, tag: str, index) -> list[str]:
    _target(args, tag, index)
    return _carried("run_decryption", tag, args)


_CREW = {"type": "array", "items": {"type": "integer"}, "maxItems": 10,
         "description": "Operative ids (intelligence_agency view)."}
_OPERATION = {"operation": {"type": "integer", "minimum": 1,
                            "description": "The id of your operation (intelligence_agency view)."}}


@hooks.order("prepare_operation",
             "Prepare an operation against a country, by the operations screen's own command (DLL). "
             "It needs your network there at the operation's strength; preparing takes its civilian "
             "factories, days and equipment, and holds the operatives you name (as many as it "
             "asks). When ready it waits for launch_operation (the game drops it after 60 days "
             "ready), or starts by itself with auto_launch. state: only for an operation that "
             "aims at a place (resistance contacts and the like). Refused with the screen's reason; "
             "you are told its id and what it still lacks.",
             {"type": "object", "properties": {
                 "operation": {"type": "string",
                               "description": "The operation id (intelligence_agency, "
                                              "id=operations)."},
                 "target": _TARGET, "operatives": _CREW,
                 "state": {"type": "integer", "description": "The target's state to aim at."},
                 "auto_launch": {"type": "boolean"},
                 "repeat": {"type": "boolean", "description": "Prepare it again when done."}},
              "required": ["operation", "target"]})
def prepare_operation(args: dict, tag: str, index) -> list[str]:
    ident = str(args.get("operation") or "")
    if not _ID.match(ident):
        raise hooks.OrderError("operation is an operation id")
    known = catalog(index).operations if index is not None else {}
    if known and ident not in known:
        raise hooks.OrderError(f"there is no operation {ident!r}; one of "
                               + ", ".join(sorted(known)))
    _target(args, tag, index)
    if args.get("operatives"):
        _numbers(args, "operatives")
    return _carried("prepare_operation", tag, args)


@hooks.order("crew_operation",
             "Put operatives of yours in an operation you are preparing, by the operations screen's "
             "own command (DLL): empty slots first, then in place of those you do not name. Not "
             "once it has started.",
             {"type": "object", "properties": {**_OPERATION, "operatives": {**_CREW, "minItems": 1}},
              "required": ["operation", "operatives"]})
def crew_operation(args: dict, tag: str, index) -> list[str]:
    if not _numbers(args, "operatives"):
        raise hooks.OrderError("operatives is a list of operative ids")
    return _carried("crew_operation", tag, args)


@hooks.order("launch_operation",
             "Launch an operation of yours that is ready, by the operations screen's own command "
             "(DLL). Its operatives are away until it ends, and it cannot be cancelled. If it is "
             "not ready you are told what is missing.",
             {"type": "object", "properties": _OPERATION, "required": ["operation"]})
def launch_operation(args: dict, tag: str, index) -> list[str]:
    return _carried("launch_operation", tag, args)


@hooks.order("cancel_operation",
             "Cancel an operation of yours that has not started, by the operations screen's own "
             "command (DLL): its equipment goes back to the stockpile and its operatives are free.",
             {"type": "object", "properties": _OPERATION, "required": ["operation"]})
def cancel_operation(args: dict, tag: str, index) -> list[str]:
    return _carried("cancel_operation", tag, args)


@hooks.order("change_operation",
             "Change an operation of yours, by the operations screen's own command (DLL). change: "
             "move (state: another state of the same country to aim at, only for an operation that "
             "aims at a place), auto_launch (on: it starts by itself when ready), repeat (on: it is "
             "prepared again when done). move and auto_launch only before it has started. Refused "
             "with the screen's reason; you are told what the next save shows.",
             {"type": "object", "properties": {
                 **_OPERATION,
                 "change": {"type": "string", "enum": ["move", "auto_launch", "repeat"]},
                 "state": {"type": "integer", "description": "For move: the state to aim at."},
                 "on": {"type": "boolean", "description": "For auto_launch and repeat."}},
              "required": ["operation", "change"]})
def change_operation(args: dict, tag: str, index) -> list[str]:
    return _carried("change_operation", tag, args)


# --- the save ------------------------------------------------------------------------------------


def _items(value) -> list:
    if isinstance(value, dict):
        return list(value["_items"]) if "_items" in value else [value]
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _name(token) -> str:
    text = re.sub(r"^[A-Z][A-Z0-9]{2}_", "", str(token or "?")).replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _ref(value) -> str | None:
    if isinstance(value, dict):
        return str(value.get("id")) if value.get("id") is not None else None
    return None if value is None else str(value)


def on_offer(agency: dict) -> list[dict]:
    """Every operative on offer. The save writes up to three lists (``recruitable_operatives``,
    ``.._not_to_spy_master``, ..) and the recruit screen offers them as one (0x161d3c0); a script's
    own operatives (all of KaiserreduX's) are in the second."""
    pool = agency.get("recruitment")
    return [op for key, ops in (pool.items() if isinstance(pool, dict) else ())
            if str(key).startswith("recruitable_operatives") for op in _items(ops)
            if isinstance(op, dict)]


def read_operatives(agency: dict) -> list[dict]:
    out = []
    for op in _items(agency.get("operative")):
        if not isinstance(op, dict):
            continue
        one = {**({"id": int(ident)} if (ident := _ref(op.get("id")) or "").isdigit() else {}),
               "name": _name(op.get("name")), "skill": int(_f(op.get("skill"))),
               "traits": [str(t).replace("operative_", "") for t in _items(op.get("traits"))],
               "status": str(op.get("state") or "?").replace("_", " ")}
        mission = op.get("mission")
        if isinstance(mission, dict):
            for kind, detail in mission.items():
                detail = detail if isinstance(detail, dict) else {}
                one["mission"] = kind
                for key in ("target", "state", "ideology"):
                    if detail.get(key):
                        one[key] = detail[key]
        if op.get("operation") is not None:
            one["operation"] = _ref(op.get("operation"))
        nations = [str(n) for n in _items(op.get("nationalities"))]
        if nations:
            one["nationalities"] = nations
        out.append(one)
    return out


def read_operations(block: dict) -> tuple[list[dict], dict[str, dict[str, int]]]:
    """Operations under way (``running`` entries not yet ``completed``) and the finished counts
    (``finished``: per operation a ``{ TAG n TAG n }`` list)."""
    ops = block.get("operations") if isinstance(block.get("operations"), dict) else {}
    running = []
    for kind, entries in (ops.get("running") or {}).items():
        for entry in _items(entries):
            if not isinstance(entry, dict) or entry.get("completed") == "yes":
                continue
            resources = entry.get("resources") if isinstance(entry.get("resources"), dict) else {}
            cost = {k: v for k, v in resources.items() if not isinstance(v, dict)}
            factories = resources.get("civilian_factories")
            if isinstance(factories, dict):
                cost["civilian_factories"] = f"{factories.get('amount')} for {factories.get('days')} days"
            one = {"operation": kind, "id": _ref(entry.get("id")), "target": entry.get("target"),
                   "phases": [str(p) for p in _items(entry.get("phases"))], "cost": cost,
                   "operatives": len(_items(entry.get("operative_slots")))}
            if entry.get("date"):
                one["started"] = ".".join(str(entry["date"]).split(".")[:3])
                one["days"] = int(_f(entry.get("duration")))
            else:       # no start date yet: its equipment and factories are still being gathered
                one["status"] = "preparing"
            running.append({k: v for k, v in one.items() if v not in (None, [], {})})
    finished: dict[str, dict[str, int]] = {}
    for kind, pairs in (ops.get("finished") or {}).items():
        flat = [str(x) for x in _items(pairs)]
        finished[kind] = {flat[i]: int(_f(flat[i + 1])) for i in range(0, len(flat) - 1, 2)}
    return running, finished


def read_ledger(block: dict, order: list[str], me: str) -> dict[str, dict[str, float]]:
    """Own intel on each country in percent (``countries/<me>/intel/intel``, entry i is
    ``order[i - 1]``). The ledger caps what it shows at 100%."""
    intel = block.get("intel") if isinstance(block.get("intel"), dict) else {}
    out = {}
    for i, entry in enumerate(_items(intel.get("intel"))):
        if i == 0 or i > len(order) or not isinstance(entry, dict) or not entry:
            continue
        tag = order[i - 1]
        if tag == me:
            continue
        # A level of 0 is left out of the save's row: it is 0, as the ledger screen shows (#1209).
        out[tag] = {k: min(100.0, round(_f(entry.get(k, 0)), 1))
                    for k in ("civilian", "army", "navy", "airforce")}
    return out


def cipher_targets(block: dict) -> list[dict]:
    """The countries whose ciphers the agency of the save block ``block`` has worked on."""
    agency = block.get("intelligence_agency")
    crypto = agency.get("cryptology") if isinstance(agency, dict) else None
    return [t for t in _items(crypto.get("targets") if isinstance(crypto, dict) else None)
            if isinstance(t, dict)]


def read_ciphers(targets: list[dict], need) -> list[dict]:
    """The ciphers of ``targets`` (cipher_targets). ``need``: tag -> cipher_need."""
    # A target gets a ``date`` when its cipher is fully decrypted and keeps it for good: using the
    # bonus halves ``amount`` and the work starts again from there (#1334), so only the amount says
    # whether it is decrypted now. ``decryption=yes`` marks what the department works on.
    ciphers = []
    for t in targets:
        amount, full = _f(t.get("amount")), need(str(t.get("target")))
        one = {"target": t.get("target"), "progress": int(amount),
               "decrypted": bool(t.get("date")) if full is None else amount >= full}
        if full is not None:
            one["needed"] = int(full)
        if t.get("active") == "yes":
            one |= {"decrypted": False, "bonus_days_left": int(_f(t.get("days")))}
        if t.get("date"):
            one["decrypted_on"] = ".".join(str(t["date"]).split(".")[:3])
        if t.get("decryption") == "yes":
            one["selected"] = True
        ciphers.append(one)
    return ciphers


def read_agency(block: dict, need=lambda tag: None) -> dict:
    agency = block.get("intelligence_agency")
    if not isinstance(agency, dict):
        return {"founded": False}
    upgrades = {k: int(_f(v)) for k, v in (agency.get("upgrades") or {}).items() if _f(v)}
    ciphers = read_ciphers(cipher_targets(block), need)
    pool = [{k: v for k, v in one.items() if k != "status"}
            for one in read_operatives({"operative": on_offer(agency)})]
    captured = [{"country": c.get("country"), "intel": {k: round(_f(v), 1) for k, v in
                                                         (c.get("intel") or {}).items()}}
                for c in _items(agency.get("captured")) if isinstance(c, dict)]
    operatives = read_operatives(agency)
    # usable_operative_slots is the number of slots the agency has (it equals the operatives held,
    # captured ones included, in every agency of the 1.20 save), not the free ones.
    slots = int(_f(agency.get("usable_operative_slots", agency.get("max_operative_count"))))
    out = {"name": agency.get("name"), "founded": agency.get("is_created") == "yes",
           "upgrades": upgrades, "upgrades_done": sum(upgrades.values()),
           "operative_slots": slots, "free_slots": max(0, slots - len(operatives)),
           "days_toward_next_slot": int(_f(agency.get("elapsed_days_for_next_slot"))) or None,
           "counter_intelligence": round(_f(agency.get("defense")), 2),
           "operatives": operatives, "recruitable": pool,
           "captured": captured, "ciphers": ciphers}
    if isinstance(agency.get("upgrade"), str):
        out["upgrading"] = agency["upgrade"]
        out["upgrade_progress_days"] = int(_f(agency.get("upgrade_progress")))
    return {k: v for k, v in out.items() if v not in (None, [], {})}


@dataclass
class Picture:
    agency: dict
    running: list[dict]
    finished: dict[str, dict[str, int]]
    networks: list[dict]
    ledger: dict[str, dict[str, float]]
    date: str = ""


#: (save path, mtime, size) -> {tag: Picture}: a save's pictures, for every country asked
#: (hooks.SAVES_KEPT saves).
_CACHE: dict[tuple, dict[str, Picture]] = hooks.per_save({})


def picture(ctx) -> Picture | None:
    """The country's espionage from the save (None without a save), cached per save file."""
    if ctx.save_path is None:
        return None
    # the save the context's text is, not the file's stat (#905)
    key = hooks.save_stamp(ctx) or (str(ctx.save_path),)
    held = _CACHE.get(key, {}).get(ctx.tag)
    if held is not None:
        return held
    from . import readings

    text = ctx.text()
    if not text:
        return None
    index = getattr(ctx, "index", None)
    sent = readings.sent(text, "espionage.picture", ctx.tag)
    if sent is not None:
        # #1591: the save worker has read all but what a cipher takes (the game's files say)
        pic, targets, upgrades = sent
        if targets:
            ciphers = read_ciphers(targets, lambda tag: cipher_need(index, upgrades[tag]))
            pic = replace(pic, agency={**pic.agency, "ciphers": ciphers})
    else:
        pic = picture_of(text, ctx.tag, cipher_needs(text, index))
    if key not in _CACHE:
        hooks.make_room(_CACHE, key)
    _CACHE.setdefault(key, {})[ctx.tag] = pic
    return pic


def picture_to_send(text: str, tag: str) -> tuple[Picture, list[dict], dict[str, dict | None]]:
    """``tag``'s picture from a save's text alone, for the save worker (readings.of_text), with
    what ``picture`` still needs for its ciphers: the targets, and their agencies' upgrades."""
    from .domain_glue import own_block

    upgrades = agency_upgrades(text)
    targets = cipher_targets(own_block(text, tag))
    return (picture_of(text, tag, lambda _tag: None), targets,
            {who: upgrades(who) for who in {str(t.get("target")) for t in targets}})


def picture_of(text: str, tag: str, need) -> Picture:
    """``tag``'s espionage in a save's text. ``need``: tag -> cipher_need (read_agency)."""
    from . import world_full as F
    from .adapters import savegame as sg
    from .domain_glue import own_block

    block = own_block(text, tag)
    order = F.country_order(text)
    networks = []
    if tag in order:
        networks = F.read_networks(sg.top_block(text, "strategic_operatives"),
                                   order.index(tag) + 1)
    running, finished = read_operations(block)
    found = re.search(r'(?m)^date\s*=\s*"?([0-9.]+)', text[:4096])
    date = ".".join(found.group(1).split(".")[:3]) if found else ""
    return Picture(read_agency(block, need), running, finished, networks,
                   read_ledger(block, order, tag), date)


# --- the view ------------------------------------------------------------------------------------


def _band(percent: float | None, kind: str) -> str:
    from . import intel as I

    return I.band(None if percent is None else percent / 100.0,
                  {"airforce": "air", "civilian": "civilian"}.get(kind, kind))


def _ledger_line(tag: str, row: dict[str, float]) -> str:
    short = {"civilian": "civ", "army": "army", "navy": "navy", "airforce": "air"}
    return f"{tag} " + " ".join(f"{short[k]} {v:g}%" for k, v in row.items())


def _fit(out: dict) -> dict:
    text = json.dumps(out, default=str)
    if len(text) > VIEW_CHARS:
        for key in ("intel_ledger", "recruitable", "finished_operations", "networks"):
            if isinstance(out.get(key), list) and len(out[key]) > 10:
                out[key] = out[key][: max(10, len(out[key]) // 2)] + ["... (cut to fit)"]
                if len(json.dumps(out, default=str)) <= VIEW_CHARS:
                    break
    return out


def _commanded(ctx, target: str = "") -> dict:
    """What the orders by command need on top (#1077), for a country that has them; the view stands
    without it."""
    if ctx.tag not in ROUTED:
        return {}
    from . import spy_view

    try:
        return spy_view.country(ctx, target) if target else spy_view.overview(ctx)
    except Exception as exc:  # noqa: BLE001 - said, and the rest of the view is given
        return {"orders_unread": f"what your orders can do now could not be read ({exc})"}


def _overview(ctx, pic: Picture) -> dict:
    spied = {n.get("target") for n in pic.networks}
    ledger = sorted(pic.ledger.items(), key=lambda tr: (tr[0] != (ctx.player or "").upper(),
                                                         tr[0] not in spied,
                                                         -max(tr[1].values(), default=0)))
    finished = [f"{_name(k)} vs {t} x{n}" for k, by in pic.finished.items() for t, n in by.items()]
    out = {"view": "intelligence_agency", "country": ctx.tag, "date": pic.date,
           **pic.agency, "operations_in_progress": pic.running, "finished_operations": finished,
           "networks": [{k: n[k] for k in ("target", "strength", "nodes_active", "nodes")}
                        for n in pic.networks],
           "intel_ledger": [_ledger_line(t, r) for t, r in ledger[:80]],
           "intel_bands": "the game shows a country's numbers exactly from 70% intel (navy 80%), "
                          "as a range from 5%, and nothing below 5%",
           "drill_down": "id=TAG: your intel, network, operatives and operations on that country; "
                         "id=operations / id=upgrades / id=missions: what the playset offers; "
                         "id=<operation or upgrade id>: one in full",
           "orders": COMMANDED if ctx.tag in ROUTED else
                     "spy_mission, spy_operation, agency_upgrade, decrypt_cipher steer your agency's "
                     "AI (the game charges the cost), live while the game runs; recruit_operative "
                     "recruits into free slots; founding the agency cannot be ordered"}
    if not pic.agency.get("founded") and ctx.tag in ROUTED:
        out["note"] = "no agency yet: found it with run_agency (30 days, 5 civilian factories)"
    elif ctx.tag in ROUTED:
        out.update(_commanded(ctx))
        if out.get("your_operations"):
            out.pop("operations_in_progress", None)       # the same ones, by the id the orders take
    elif not pic.agency.get("founded"):
        out["note"] = ("no agency yet: the game's AI founds it (30 days, 5 civilian factories) once "
                       "it has the factories to spare")
    return _fit({k: v for k, v in out.items() if v not in (None, [], {})})


def _country(ctx, pic: Picture, target: str) -> dict:
    row = pic.ledger.get(target)
    out: dict = {"view": "intelligence_agency", "country": target}
    if row:
        out["intel_percent"] = row
        out["what_you_see"] = {k: _band(v, k) for k, v in row.items()}
    else:
        out["intel_percent"] = "none: the game shows you nothing of its forces beyond the map"
    out["network"] = next((n for n in pic.networks if n.get("target") == target), None)
    out["operatives_there"] = [o for o in pic.agency.get("operatives", []) if o.get("target") == target]
    out["operations_in_progress"] = [r for r in pic.running if r.get("target") == target]
    out["finished_operations"] = {_name(k): by[target] for k, by in pic.finished.items() if target in by}
    out["cipher"] = next((c for c in pic.agency.get("ciphers", []) if c.get("target") == target), None)
    out.update(_commanded(ctx, target))
    return {k: v for k, v in out.items() if v not in (None, [], {})}


def _operations(index) -> dict:
    cat = catalog(index)
    if not cat.operations:
        return {"error": "no operations in this playset (common/operations; La Resistance)"}
    rows = [f"{o.id}: {o.operatives} operative(s), network {o.network_strength}%, {o.days} days"
            + (f", equipment {o.equipment}" if o.equipment else "")
            for o in sorted(cat.operations.values(), key=lambda o: o.id)]
    return {"view": "intelligence_agency", "operations": rows,
            "note": "id=<operation id> for its conditions; the civilian factories an operation "
                    "takes are set by the game when it starts"}


def _upgrades(ctx, pic: Picture | None) -> dict:
    from . import spy_view

    cat = catalog(ctx.index)
    routed = ctx.tag in ROUTED
    ready = spy_view.upgrades(ctx) if routed and pic is not None else None
    done = (pic.agency.get("upgrades", {}) if pic else {})
    rows = []
    for u in sorted(cat.upgrades.values(), key=lambda u: (u.branch, u.id)):
        have = done.get(u.id, 0)
        rows.append(f"{u.branch.replace('branch_', '')}: {u.id} {have}/{u.levels}"
                    + (f", {u.factories} civ factories x30 days" if u.factories else "")
                    + (" (needs a condition)" if u.available else ""))
    return {"view": "intelligence_agency", "upgrades": rows,
            **({"you_can_queue_now": ready} if ready is not None else {}),
            "note": "id=<upgrade id> for its effects and condition; "
                    + ("run_agency queues one (its condition is checked by the game)" if routed
                       else "agency_upgrade steers the AI")}


def _odds(ctx, ident: str) -> dict:
    from . import spy_ops

    shape = spy_ops.shapes(ctx.index).get(ident)
    out = {"bonus_result_chance": shape.bonus, "needs_tokens": list(shape.tokens),
           "aims_at": shape.select and shape.select.replace("_", " ")
           + (" with active resistance" if shape.resistance else "")} if shape else {}
    return {k: v for k, v in out.items() if v not in (None, [], "")}


def _missions(index) -> dict:
    cat = catalog(index)

    def why(mission: str, kinds: list[str]) -> str:
        if not kinds:
            return "the game's AI never runs it (its scorer names no target)"
        if mission not in cat.strategy_missions:
            return ("no order can steer it: spy_mission refuses it (not in "
                    "script_enum_operative_mission_type, so no ai_strategy can name it)")
        return "the AI considers: " + ", ".join(kinds)

    return {"view": "intelligence_agency",
            "missions": {m: why(m, k) for m, k in sorted(cat.missions.items())}}


@hooks.view("intelligence_agency",
            "your agency: upgrades, operatives and their missions, operations, ciphers, intel "
            "networks and your intel ledger on every country; id=TAG for one country, "
            "id=operations|upgrades|missions for what the playset offers, id=<operation or "
            "upgrade id> for one in full")
def view(ctx, ident: str | None) -> dict:
    ident = (ident or "").strip()
    if ident.lower() == "operations":
        return _operations(ctx.index)
    if ident.lower() == "missions":
        return ({"view": "intelligence_agency", "missions": MISSION_RULES} if ctx.tag in ROUTED
                else _missions(ctx.index))
    cat = catalog(ctx.index) if ctx.index is not None else Catalog()
    if ident in cat.operations:
        o = cat.operations[ident]
        return {"view": "intelligence_agency", "operation": o.id, "operatives": o.operatives,
                "network_strength": o.network_strength, "days": o.days, "equipment": o.equipment,
                "risk_chance": o.risk, "visible_when": o.visible, "available_when": o.available,
                "requirements": o.requirements, **_odds(ctx, o.id)}
    if ident in cat.upgrades:
        u = cat.upgrades[ident]
        return {"view": "intelligence_agency", "upgrade": u.id, "branch": u.branch,
                "levels": u.levels, "civilian_factories_while_upgrading": u.factories,
                "effects_per_level": u.effects, "available_when": u.available or "always",
                "visible_when": u.visible or "always"}
    pic = picture(ctx)
    if ident.lower() == "upgrades":
        return _upgrades(ctx, pic)
    if pic is None:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    if ident:
        target = ident.upper()
        if not _TAG.match(target):
            return {"error": f"{ident!r} is not a country tag, an operation or an upgrade id"}
        return _country(ctx, pic, target)
    return _overview(ctx, pic)


@hooks.government
def government(ctx) -> list[str]:
    """One line: the agency at a glance."""
    try:
        pic = picture(ctx)
    except Exception:  # noqa: BLE001 - the header stands without it
        return []
    if pic is None:
        return []
    agency = pic.agency
    if not agency.get("founded"):
        return ["- intelligence agency: not founded yet (view intelligence_agency)"]
    ops = agency.get("operatives", [])
    busy = sum(1 for o in ops if o.get("mission") or o.get("operation"))
    return [f"- intelligence agency {agency.get('name') or ''}: {agency.get('upgrades_done', 0)} "
            f"upgrades, {len(ops)} operatives ({busy} busy), {len(pic.running)} operation(s) under "
            "way (view intelligence_agency)"]
