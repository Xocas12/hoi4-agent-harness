"""The game rules of this game, in plain words (view ``rules``).

The game rules screen is set before the game starts and every player sees it in the lobby:
which diplomatic acts are allowed, how far faction leaders can be taken over, whether the AI
follows its historical focuses, and which path each major's AI is set to. A model that does not
know them plans for a game that is not the one being played.

Where it comes from (checked 12-16 on the 1.20 install and its saves):

* ``common/game_rules/*.txt``: each rule's ``name``, its options (``option = { name text desc }``)
  and its ``default = { ... }`` (else the first option is the default, as the file's header says);
  names from the English localisation (``RULE_ALLOW_WARGOALS: "Wargoals"``);
* the save's top-level ``game_rules={ }`` lists only rules set away from their default
  (``GER_ai_behavior="FASCIST"`` in a game started with that one rule changed; empty in a game
  left at defaults), and ``gameplaysettings={ difficulty ironman historical }`` holds the
  difficulty, ironman and the Historical Focus setting (the ``is_historical_focus_on`` trigger).
"""

from __future__ import annotations

from . import hooks
from . import savescan as S

AI_GROUP = "RULE_GROUP_AI_BEHAVIOR"


def _rules(index) -> dict[str, dict]:
    from .pathchoice import _rule_blocks

    try:
        return _rule_blocks(index)
    except (AttributeError, OSError):
        return {}


def _options(block: dict) -> tuple[list[dict], dict | None]:
    """The rule's options in file order, and its default one."""
    default = block.get("default") if isinstance(block.get("default"), dict) else None
    options = [o for o in S.items(block.get("option")) if isinstance(o, dict)]
    if default is not None:
        options = [default, *options]
    elif options:
        default = options[0]
    return options, default


def _groups(block: dict) -> list[str]:
    return [str(g) for g in S.items(block.get("group"))]


def _chosen(save_rules: dict, token: str) -> str | None:
    for key, value in save_rules.items():
        if key.lower() == token.lower() and isinstance(value, str):
            return value
    return None


def describe(index, save_rules: dict, settings: dict) -> dict:
    """Every rule with the option this game has, the changed ones first and in full."""
    rules = S.cached(index, "game_rules", _rules) if index is not None else {}
    keys = set()
    for token, block in rules.items():
        keys.add(str(block.get("name", token)))
        for option in _options(block)[0]:
            keys |= {str(option.get("text", "")), str(option.get("desc", ""))}
    names = S.loc(index, keys) if index is not None else {}

    def text(key) -> str:
        return S.clean(names.get(str(key), "")) or str(key)

    changed, at_default, ai_default = [], [], []
    for token, block in rules.items():
        options, default = _options(block)
        chosen_name = _chosen(save_rules, token)
        chosen = next((o for o in options if str(o.get("name", "")).lower()
                       == str(chosen_name or "").lower()), None) if chosen_name else None
        title = text(block.get("name", token))
        if chosen is not None and chosen is not default:
            changed.append({"id": token, "rule": title, "option": text(chosen.get("text")),
                            "default": text(default.get("text")) if default else None,
                            "what": S.cut(text(chosen.get("desc")), 300)})
        elif chosen_name and chosen is None:
            changed.append({"id": token, "rule": title, "option": chosen_name,
                            "what": "(an option the playset's files do not define)"})
        elif AI_GROUP in _groups(block):
            ai_default.append(title)
        elif default is not None:
            at_default.append(f"{title}: {text(default.get('text'))}")
    known = {t.lower() for t in rules}
    for key, value in save_rules.items():
        if key.lower() not in known and isinstance(value, str):
            changed.append({"id": key, "rule": key, "option": value,
                            "what": "(a rule the playset's files do not define)"})
    historical = str(settings.get("historical", "")).strip('"') in ("1", "yes")
    out = {"view": "rules",
           "difficulty": str(settings.get("difficulty", "?")).strip('"'),
           "ironman": str(settings.get("ironman", "")).strip('"') in ("1", "yes"),
           "historical_focus": historical,
           "historical_focus_means": (
               "the AI follows its historical focus paths" if historical else
               "the AI does not follow historical focus paths: each country's AI takes the path "
               "its AI behaviour rule says, and on Default makes a weighted random choice of a "
               "game plan"),
           "changed_from_default": changed,
           "at_default": "; ".join(at_default)}
    if ai_default:
        out["ai_behaviour_at_default"] = (
            f"{len(ai_default)} countries' AI behaviour is Default: " + ", ".join(ai_default))
    if not rules:
        out["note"] = "the playset's common/game_rules could not be read: rule names are ids"
    return out


def one(index, token: str, save_rules: dict) -> dict:
    rules = S.cached(index, "game_rules", _rules) if index is not None else {}
    found = next((t for t in rules if t.lower() == token.lower()), None)
    if found is None:
        return {"error": f"no game rule {token!r}; open rules without an id for the list"}
    block = rules[found]
    options, default = _options(block)
    chosen = (_chosen(save_rules, found) or (default or {}).get("name", "")).lower()
    keys = {str(block.get("name", found))} | {str(o.get(k, "")) for o in options for k in ("text", "desc")}
    names = S.loc(index, keys)
    show = [{"option": S.clean(names.get(str(o.get("text")), "")) or o.get("name"),
             "id": o.get("name"),
             "what": S.cut(S.clean(names.get(str(o.get("desc")), "")), 400),
             **({"this_game": True} if str(o.get("name", "")).lower() == chosen else {}),
             **({"default": True} if o is default else {}),
             **({"needs_dlc": o["required_dlc"]} if o.get("required_dlc") else {})}
            for o in options]
    return {"view": "rules", "id": found,
            "rule": S.clean(names.get(str(block.get("name", found)), "")) or found,
            "options": show}


@hooks.view("rules", "the game rules of this game in plain words: difficulty, Historical Focus "
                     "on or off, every rule changed from its default and each country's AI "
                     "behaviour; id=rule id: that rule's options")
def rules_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    save_rules = scan.top("game_rules")
    if save_rules is None and not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    save_rules = save_rules or {}
    if ident:
        return one(ctx.index, ident, save_rules)
    return describe(ctx.index, save_rules, scan.top("gameplaysettings") or {})
