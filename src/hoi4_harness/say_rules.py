"""Say rules: lines an LLM country writes before launch, shown in the game as an event (docs/chat.md).

HOI4 1.20 loads no new text while it runs (docs/inbox.md), and script variables cannot carry
strings, so the only in-game text an LLM can show the person is text that was in the mod when the
game started. A say rule is that: at plan time the model writes ``{"when": ..., "say": {"to":
"person"|<TAG>, "title": ..., "text": ...}}``; Track 3 compiles ``when`` to a trigger with the
baked condition vocabulary and calls ``compile_say``. The rule becomes

* a country event ``llmb_say_<tag>.<n>`` (``is_triggered_only``, a letter picture, one option),
  fired at the recipient the first time the trigger holds in the sender's scope, guarded by a
  global done-flag so it fires once per game;
* its title and text in ``localisation/english/llm_bridge_say_<TAG>_l_english.yml``: UTF-8 with a
  BOM and ``l_english:``, as the game requires, one file per country so two countries never
  write the same file;
* an effect snippet for the plan's hourly or weekly check, which also logs
  ``LLMB|v5|say|tag=<TAG>|id=<rule>|to=<TO>`` so GameNews (and the model) knows it was shown.

The text is the model's, so it is sanitised for the loc format: no ``"`` (closes the string), no
``$ [ ] § £`` (variables, scripted loc, colour and icon codes), no line breaks except the game's
own ``\\n``. ``to`` is a country tag: the person's country for ``person`` (the caller resolves
it). An event sent to an AI country is answered by its AI at once; the log line is what the
other LLM sees.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

PICTURE = "GFX_report_event_generic_read_write"
TITLE_CHARS = 80
TEXT_CHARS = 1200
FLAG_PREFIX = "llmb_say_"
#: The log line a fired say writes (GameNews parses it).
SAY_LINE = re.compile(r"LLMB\|v\d+\|say\|tag=(?P<tag>[A-Z0-9]{3})\|id=(?P<id>[A-Za-z0-9_]+)"
                      r"\|to=(?P<to>[A-Z0-9]{3})")


def events_file(tag: str) -> str:
    return f"events/llm_bridge_say_{tag.upper()}.txt"


def loc_file(tag: str) -> str:
    return f"localisation/english/llm_bridge_say_{tag.upper()}_l_english.yml"


def namespace(tag: str) -> str:
    return f"llmb_say_{tag.lower()}"


@dataclass(frozen=True)
class SayFiles:
    """One say rule, compiled. ``event_txt`` and ``loc_yml`` are the rule's own blocks;
    ``files(...)`` / ``compile_says`` put a country's blocks into its two files."""
    tag: str
    rule_id: str
    event_id: str
    event_txt: str
    loc_yml: str
    on_action_snippet: str
    log_line: str


def _check_tag(tag: str, what: str) -> str:
    tag = (tag or "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", tag):
        raise ValueError(f"{what} {tag!r} is not a country tag")
    return tag


def _rule_id(rule_id: str) -> str:
    rid = re.sub(r"[^A-Za-z0-9_]", "_", str(rule_id or "").strip())[:40]
    if not rid:
        raise ValueError("a say rule needs an id")
    return rid


def clean_text(text: str, limit: int) -> str:
    """The model's text made safe for a loc string: one line, no quote or format codes."""
    text = str(text or "").replace("\r", "")
    text = text.replace('"', "'").replace("“", "'").replace("”", "'")
    for bad in ("$", "§", "£", "\\"):
        text = text.replace(bad, "")
    text = text.replace("[", "(").replace("]", ")")
    paragraphs = [" ".join(p.split()) for p in text.split("\n")]
    text = "\\n".join(p for p in paragraphs if p)
    if len(text) > limit:
        text = text[:limit - 3].rstrip() + "..."
    return text


def _number(tag: str, rid: str) -> int:
    """A stable event number for the rule (1-99999): the same rule keeps its event across
    compiles, so a saved game's pending event still resolves."""
    return int(hashlib.sha1(f"{tag}:{rid}".encode()).hexdigest()[:8], 16) % 99999 + 1


def compile_say(tag: str, rule_id: str, to: str, title: str, text: str, when: str,
                number: int | None = None) -> SayFiles:
    """Compile one say rule of country ``tag`` to ``to`` (a tag). ``when``: a HOI4 trigger
    block body, checked in ``tag``'s scope (``"always = yes"`` to say it at the first check)."""
    tag, to = _check_tag(tag, "sender"), _check_tag(to, "recipient")
    rid = _rule_id(rule_id)
    title, body = clean_text(title, TITLE_CHARS), clean_text(text, TEXT_CHARS)
    if not body:
        raise ValueError(f"say rule {rid}: the text is empty")
    when = " ".join(str(when or "").split())
    if not when or when.count("{") != when.count("}"):
        raise ValueError(f"say rule {rid}: the trigger {when!r} is empty or unbalanced")
    ns = namespace(tag)
    event_id = f"{ns}.{number or _number(tag, rid)}"
    key = f"{ns}_{rid}"
    flag = f"{FLAG_PREFIX}{tag}_{rid}_done"
    log_line = f"LLMB|v5|say|tag={tag}|id={rid}|to={to}"
    event_txt = (
        f"# say rule {rid}: {tag} to {to}\n"
        "country_event = {\n"
        f"\tid = {event_id}\n"
        f"\ttitle = {key}.t\n"
        f"\tdesc = {key}.d\n"
        f"\tpicture = {PICTURE}\n"
        "\tis_triggered_only = yes\n"
        "\toption = {\n"
        f"\t\tname = {key}.a\n"
        "\t}\n"
        "}\n")
    loc_yml = (f' {key}.t:0 "{title or "A message from " + tag}"\n'
               f' {key}.d:0 "{body}"\n'
               f' {key}.a:0 "Noted."\n')
    snippet = (f"if = {{ limit = {{ NOT = {{ has_global_flag = {flag} }} country_exists = {to} {when} }} "
               f"set_global_flag = {flag} {to} = {{ country_event = {{ id = {event_id} }} }} "
               f'log = "{log_line}" }}')
    return SayFiles(tag, rid, event_id, event_txt, loc_yml, snippet, log_line)


HEADER = ("# WRITTEN by hoi4-harness (src/hoi4_harness/say_rules.py): {tag}'s say rules.\n"
          "# The game reads it at launch. Do not edit by hand. See docs/chat.md.\n")


def compile_says(tag: str, says) -> tuple[dict[str, str], list[SayFiles], list[str]]:
    """A country's whole set of say rules: ``({rel_path: text}, compiled, refused)``.

    ``says``: ``[{"id", "to", "title", "text", "when"}]`` with ``when`` already a trigger. Event
    numbers stay stable per rule id; a clash between two ids is moved to the next free number.
    The files dict holds the events file and the loc file (BOM added by ``write``); the
    on_action snippets go into the plan's check (Track 3: ``"\\n".join(s.on_action_snippet``)."""
    tag = _check_tag(tag, "sender")
    compiled: list[SayFiles] = []
    refused: list[str] = []
    used: set[int] = set()
    seen: set[str] = set()
    for say in says or []:
        try:
            rid = _rule_id(say.get("id"))
            if rid in seen:
                raise ValueError(f"say rule {rid}: the id is used twice")
            n = _number(tag, rid)
            while n in used:
                n = n % 99999 + 1
            item = compile_say(tag, rid, say.get("to"), say.get("title", ""), say.get("text", ""),
                               say.get("when", ""), number=n)
        except (ValueError, AttributeError, TypeError) as exc:
            refused.append(f"say {say.get('id') if isinstance(say, dict) else say!r}: {exc}")
            continue
        used.add(n)
        seen.add(rid)
        compiled.append(item)
    if not compiled:
        return {}, [], refused
    head = HEADER.format(tag=tag)
    events = head + f"\nadd_namespace = {namespace(tag)}\n\n" + "\n".join(s.event_txt for s in compiled)
    loc = "l_english:\n" + "".join(s.loc_yml for s in compiled)
    return {events_file(tag): events, loc_file(tag): loc}, compiled, refused


def write(mod_dir: Path, files: dict[str, str]) -> list[Path]:
    """Write compiled say files into the mod: loc files as UTF-8 with a BOM (the game ignores a
    loc file without one), events as plain UTF-8."""
    out = []
    for rel, text in files.items():
        path = Path(mod_dir) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        encoding = "utf-8-sig" if rel.endswith(".yml") else "utf-8"
        path.write_text(text, encoding=encoding, newline="\n")
        out.append(path)
    return out


def install(mod_dir: Path, tag: str, says) -> tuple[list[Path], list[SayFiles], list[str]]:
    """Compile and write ``tag``'s say rules, removing its old files first (a plan with no says
    leaves none). Returns (written, compiled, refused). Call under baked's _INSTALL_LOCK."""
    uninstall(mod_dir, tag)
    files, compiled, refused = compile_says(tag, says)
    return write(mod_dir, files), compiled, refused


def uninstall(mod_dir: Path, tag: str | None = None) -> list[Path]:
    """Remove one country's say files, or every country's."""
    mod_dir = Path(mod_dir)
    if tag:
        paths = [mod_dir / events_file(tag), mod_dir / loc_file(tag)]
    else:
        paths = sorted((mod_dir / "events").glob("llm_bridge_say_*.txt")) + sorted(
            (mod_dir / "localisation" / "english").glob("llm_bridge_say_*_l_english.yml"))
    gone = []
    for path in paths:
        if path.exists():
            path.unlink()
            gone.append(path)
    return gone


def fired(line: str) -> dict | None:
    """``{"tag", "id", "to"}`` for a say log line, else None (GameNews / Track 3)."""
    match = SAY_LINE.search(line)
    return match.groupdict() if match else None
