"""Every effect, trigger and on_action the mod uses must be in the game's own documentation.

The game ignores an effect or trigger it does not know: a typo, or a keyword from another
version, is a line that silently does nothing (the spy-capture class of bug). This walks the
mod's script files with the order-keeping reader (modcontext.script) and lists every keyword in
an effect or trigger position that is neither documented in the 1.20 install's
``documentation/*.md`` / ``common/on_actions/_documentation.md``, nor defined by the mod itself
(a scripted effect or trigger), nor one of the language's structural words (``STRUCTURAL``, each
with the reason it is allowed).

The documented keywords are kept in ``data/hoi4_doc_keywords.json`` (keyword -> file:line),
built from the install by :func:`doc_index`, so the check also runs where HOI4 is not installed;
a test compares the snapshot with the install when there is one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

from .modcontext.script import parse

SNAPSHOT = Path(__file__).resolve().parent / "data" / "hoi4_doc_keywords.json"

#: Words of the script language that are not effects or triggers, and why each is allowed.
STRUCTURAL = {
    "limit": "the condition block of if/else_if and of scope iterators (every effect doc shows it)",
    "else": "if's alternative; used across vanilla (effects_documentation.md documents only `if`)",
    "else_if": "if's alternative; used across vanilla",
    "AND": "trigger combinator (triggers_documentation.md has `and` only in lowercase form)",
    "tooltip": "display-only parameter of iterators and triggers",
    "ELSE": "the uppercase form vanilla writes inside triggers (128 files under common/; law guards "
            "the baked compiler copies from common/ideas carry it)",
    "ELSE_IF": "the uppercase else_if vanilla writes next to ELSE",
}
#: on_actions the mod hooks only to probe them: missing from common/on_actions/_documentation.md,
#: found as an engine string in the 1.20 exe. Each with where it was found and what the probe
#: line settles; a probe that never fires live is taken out again.
PROBED_ON_ACTIONS = {
    "on_become_faction_member": "hoi4.exe 1.20 string table (parity audit D9); "
                                "llm_bridge_world_on_actions.txt logs `probe|k=on_become_faction_member` "
                                "to learn whether it fires for joins by add_to_faction",
    "on_project_completion": "defined by vanilla 12_wuw_on_actions.txt:1806 (\"ROOT Tag FROM Project\") and "
                             "a hoi4.exe 1.20 string; llm_bridge_events2_on_actions.txt logs "
                             "`happen|k=project_done` from it (#837)",
}
#: on_actions missing from common/on_actions/_documentation.md that vanilla's own on_actions files
#: hook, with the scopes their comments give: the engine fires them.
VANILLA_ON_ACTIONS = {
    "on_call_allies": "vanilla common/on_actions/12_wuw_on_actions.txt:1862 and "
                      "16_taog_on_actions.txt:1008 (ROOT the caller, FROM the country that joined); "
                      "llm_bridge_world_on_actions.txt logs evt kind 61 from it (#844)",
}
#: Vanilla's own scripted triggers (common/scripted_triggers) the committed mod asks, by where the
#: 1.20 install defines each: the officer corps spirits' conditions use them (#1551).
VANILLA_SCRIPTED_TRIGGERS = {
    "has_military_academy": "ETH_scripted_triggers.txt:26",
    "has_naval_academy": "ETH_scripted_triggers.txt:41",
    "has_air_academy": "ETH_scripted_triggers.txt:55",
    "has_air_force_command": "ETH_scripted_triggers.txt:68",
    "NOR_AAT": "NOR_scripted_triggers.txt:16",
}
#: Scope keywords (script_concept_documentation.md, "Supported Targets" lines of every entry).
SCOPES = {"ROOT", "THIS", "PREV", "FROM", "OWNER", "CONTROLLER", "CAPITAL", "OCCUPIED"}
#: Parameters of loop effects (effects_documentation.md:4313 for_loop_effect, :8585 while_loop_effect).
LOOP_PARAMS = {"start", "end", "compare", "add", "value", "break", "limit"}
#: Parameters of scope iterators (every_*/random_*/any_*/all_*).
ITERATOR_PARAMS = {"tooltip", "random_select", "display_individual_scopes", "include_invisible"}
#: Parameters of particular iterators, each where the documentation shows it (#459): the collection
#: a trigger walks and how many must hold (triggers_documentation.md:876 all_collection_elements,
#: :1295 any_collection_element), the original tag a *_country_with_original_tag walks
#: (triggers_documentation.md:946 and :1392, effects_documentation.md:3879 and :5391). Read as
#: statements, they left 45 faction goals out of the live faction file.
ITERATOR_EXTRA_PARAMS = {
    "all_collection_elements": {"collection"},
    "any_collection_element": {"collection", "count"},
    "all_country_with_original_tag": {"original_tag_to_check"},
    "any_country_with_original_tag": {"original_tag_to_check"},
    "every_country_with_original_tag": {"original_tag_to_check"},
    "random_country_with_original_tag": {"original_tag_to_check"},
    # not an iterator: a STATE trigger whose block is its arguments (triggers_documentation.md:1626
    # any_province_building_level: province, building, level; vanilla decisions/CZE.txt:3694)
    "any_province_building_level": {"province", "building", "level"},
}
LOOPS = {"for_loop_effect", "while_loop_effect"}
#: Effects whose body holds more effects or triggers.
CONTAINERS = {"if", "else_if", "else", "ELSE", "ELSE_IF", "limit", "AND", "OR", "NOT", "hidden_effect",
              "hidden_trigger",
              "custom_trigger_tooltip", "custom_effect_tooltip", "count_triggers"}
#: Event and decision keys that hold effects or triggers, and those that hold neither.
EVENT_BODIES = {"immediate", "trigger", "option", "mean_time_to_happen"}
EVENT_FIELDS = {"id", "hidden", "is_triggered_only", "title", "desc", "picture", "fire_only_once",
                "major", "name", "ai_chance", "timeout_days", "show_major"}
DECISION_BODIES = {"available", "visible", "allowed", "complete_effect", "remove_effect",
                   "cancel_trigger", "cancel_effect", "timeout_effect", "target_trigger"}
DECISION_FIELDS = {"icon", "cost", "fire_only_once", "days_re_enable", "days_remove", "ai_will_do",
                   "priority", "custom_cost_trigger", "custom_cost_text", "target_root_trigger"}
#: Mod folders the check walks (ai_strategy has its own grammar: type = ..., not effects).
FOLDERS = ("common/scripted_effects", "common/scripted_triggers", "common/on_actions", "events",
           "common/decisions")

_SOURCES = (
    ("documentation/effects_documentation.md", re.compile(r"^## (\w+)\s*$")),
    ("documentation/triggers_documentation.md", re.compile(r"^## (\w+)\s*$")),
    ("documentation/dynamic_variables_documentation.md", re.compile(r"^### (\w+)\s*$")),
    ("documentation/loc_objects_documentation.md", re.compile(r"^\*\*(\w+)\*\*\s*$")),
    ("common/on_actions/_documentation.md", re.compile(r"^- `(\w+)`")),
)


def doc_index(game_dir: Path) -> dict[str, str]:
    """keyword -> "file:line" from the install's documentation (first entry wins)."""
    out: dict[str, str] = {}
    for rel, pattern in _SOURCES:
        path = Path(game_dir) / rel
        if not path.exists():
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            m = pattern.match(line)
            if m:
                out.setdefault(m.group(1), f"{rel.rsplit('/', 1)[-1]}:{n}")
    return out


def load_snapshot(path: Path = SNAPSHOT) -> dict[str, str]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_snapshot(game_dir: Path, path: Path = SNAPSHOT) -> dict[str, str]:
    index = doc_index(game_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    return index


def _files(mod_dir: Path, extra: Iterable[tuple[str, str]] = ()) -> list[tuple[str, str]]:
    out = []
    for folder in FOLDERS:
        base = Path(mod_dir) / folder
        if base.is_dir():
            for path in sorted(base.rglob("*.txt")):
                out.append((path.relative_to(mod_dir).as_posix(),
                            path.read_text(encoding="utf-8-sig", errors="replace")))
    return out + list(extra)


def defined_names(files: Iterable[tuple[str, str]]) -> set[str]:
    """Scripted effects and triggers the mod defines (top-level keys of those folders)."""
    names = set()
    for rel, text in files:
        if rel.startswith(("common/scripted_effects", "common/scripted_triggers")):
            names.update(k for k, _, v in parse(text) if k and isinstance(v, list))
    return names


def _is_scope(key: str) -> bool:
    if key.isdigit() or re.fullmatch(r"[A-Z][A-Z0-9]{2}", key):
        return True                           # a state id or a country tag
    if re.fullmatch(r"var:\w+", key):
        # a scope held in a variable: vanilla common/scripted_effects/00_scripted_effects.txt:938
        # `var:country_to_initiate = { ... }`
        return True
    return all(part in SCOPES for part in key.split("."))


#: Triggers of the CHARACTER scope (triggers_documentation.md "Supported Scopes: CHARACTER").
CHARACTER_SCOPE_TRIGGERS = {"is_hired_as_advisor", "is_political_advisor", "has_advisor_role",
                            "is_advisor", "is_character_slot", "has_character_flag"}
#: The generated files that may use a character's token as a scope (#1238): the politics ops'
#: effects (politics_live) and each country's pick probe (picks).
CHARACTER_SCOPE_FILES = re.compile(
    r"^common/scripted_effects/(llm_bridge_politics|llmb_[A-Z][A-Z0-9]{2}_picks)\.txt$")


def _character_scope(value) -> bool:
    """A block of character triggers only: what a character's token opens as a scope
    (``DEN_christmas_moller = { is_hired_as_advisor = yes }``, vanilla common/characters/DEN.txt).
    Its body is still checked."""
    if not isinstance(value, list) or not value:
        return False
    return all(k in CHARACTER_SCOPE_TRIGGERS for k, _o, _v in value if k)


def _tested_characters(rel: str, text: str) -> set[str]:
    """The tokens a generated file opens as a character scope may only be ones it also tests
    with ``has_character`` (the generator writes the scope behind that test): a misspelt or
    hand-written token elsewhere is still reported."""
    if not CHARACTER_SCOPE_FILES.match(rel):
        return set()
    return set(re.findall(r"\bhas_character\s*=\s*([A-Za-z_][\w.]*)", text))


class Checker:
    def __init__(self, documented: dict[str, str], defined: set[str]):
        self.documented = documented
        self.lower = {k.lower() for k in documented}
        self.defined = defined | set(VANILLA_SCRIPTED_TRIGGERS)
        self.missing: list[tuple[str, str, str]] = []      # (file, keyword, where)
        self.used: dict[str, str] = {}                     # keyword -> citation
        #: file -> the character tokens it may open as a scope (#1238, ``_tested_characters``)
        self._characters: dict[str, set[str]] = {}

    def known(self, key: str) -> bool:
        if key in self.documented:
            self.used[key] = self.documented[key]
            return True
        return key.lower() in self.lower

    def statements(self, rel: str, nodes, where: str) -> None:
        for key, _, value in nodes:
            if key is None:
                continue
            here = f"{where}/{key}"
            if key in CONTAINERS or key in STRUCTURAL:
                if isinstance(value, list):
                    if key == "count_triggers":
                        # its amount is a parameter (triggers_documentation.md, count_triggers)
                        value = [n for n in value if n[0] != "amount"]
                    self.statements(rel, value, here)
                continue
            if _is_scope(key):
                if isinstance(value, list):
                    self.statements(rel, value, here)
                continue
            if key in self.defined:
                continue
            if key in self._characters.get(rel, ()) and _character_scope(value):
                self.statements(rel, value, here)
                continue
            if not self.known(key):
                self.missing.append((rel, key, here))
                continue
            if not isinstance(value, list):
                continue
            if key in LOOPS:
                self.statements(rel, [n for n in value if n[0] not in LOOP_PARAMS or n[0] == "limit"], here)
            elif key.startswith(("every_", "random_", "any_", "all_")) and key not in ("random_list",):
                params = ITERATOR_PARAMS | ITERATOR_EXTRA_PARAMS.get(key, set())
                self.statements(rel, [n for n in value if n[0] not in params], here)
            # any other documented key with a block takes arguments, not statements

    def file(self, rel: str, text: str) -> None:
        nodes = parse(text)
        self._characters[rel] = _tested_characters(rel, text)
        if rel.startswith(("common/scripted_effects", "common/scripted_triggers")):
            for key, _, value in nodes:
                if key and isinstance(value, list):
                    self.statements(rel, value, key)
        elif rel.startswith("common/on_actions"):
            for key, _, value in nodes:
                if key != "on_actions" or not isinstance(value, list):
                    continue
                for on, _, body in value:
                    if on is None:
                        continue
                    if not self.known(on) and on not in PROBED_ON_ACTIONS \
                            and on not in VANILLA_ON_ACTIONS:
                        self.missing.append((rel, on, "on_actions"))
                    for part, _, inner in body if isinstance(body, list) else []:
                        if part in ("effect", "trigger") and isinstance(inner, list):
                            self.statements(rel, inner, f"{on}/{part}")
        elif rel.startswith("events"):
            for key, _, value in nodes:
                if key == "add_namespace" or not isinstance(value, list):
                    continue
                if not self.known(key):
                    self.missing.append((rel, key, "event type"))
                for part, _, inner in value:
                    if part in EVENT_BODIES and isinstance(inner, list):
                        self.statements(rel, [n for n in inner if n[0] not in EVENT_FIELDS],
                                        f"{key}/{part}")
                    elif part not in EVENT_FIELDS and part is not None:
                        self.missing.append((rel, part, f"{key} field"))
        elif rel.startswith("common/decisions"):
            for _, _, category in nodes:
                for name, _, decision in category if isinstance(category, list) else []:
                    for part, _, inner in decision if isinstance(decision, list) else []:
                        if part in DECISION_BODIES and isinstance(inner, list):
                            self.statements(rel, inner, f"{name}/{part}")


def playset_defined(game_dir: Path) -> set[str]:
    """Scripted effects and triggers the game itself defines (common/scripted_*): the law and
    decision guards the baked compiler copies from vanilla call them."""
    names: set[str] = set()
    for folder in ("common/scripted_effects", "common/scripted_triggers"):
        for path in sorted((Path(game_dir) / folder).glob("*.txt")):
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            names.update(m.group(1) for m in re.finditer(r"(?m)^([A-Za-z_][\w.]*)\s*=\s*\{", text))
    return names


def check(mod_dir: Path, documented: dict[str, str] | None = None,
          extra: Iterable[tuple[str, str]] = (), also_defined: Iterable[str] = ()) -> Checker:
    """Walk the mod (plus ``extra`` (path, text) files, e.g. generated at install).
    ``also_defined``: scripted effects/triggers the playset defines (``playset_defined``)."""
    files = _files(mod_dir, extra)
    checker = Checker(documented if documented is not None else load_snapshot(),
                      defined_names(files) | set(also_defined))
    for rel, text in files:
        checker.file(rel, text)
    return checker
