"""An ``allowed`` filter on every static llm_bridge ai_strategy entry (#699).

The committed ``common/ai_strategy/llm_bridge_*.txt`` files hold about 11,000 strategies (one
per directive and target, region, front order, research steer...), each gated by an ``enable``
on a flag only a harness country sets. Without ``allowed`` every AI country of the game evaluates
every ``enable``; ``common/ai_strategy/_documentation.md`` (1.20): "allowed ... Used as a
first-step filter, avoid expensive triggers". Vanilla gives 892 of its 984 strategies one.

The files in the repository stay what the generators write (the drift tests compare them). The
copy installed into a session's mod folder gets, on the line after each entry's opening, an
``allowed`` naming the session's harness countries (their tag or their original tag, so a
country that changed tag keeps its strategies), marked with ``ALLOWED_MARK`` so a later install
rewrites it. play-ai writes the session's countries once at prepare (``replace``); each
responder's live install adds its own (a union), which covers a responder started by hand."""

from __future__ import annotations

import re
from pathlib import Path

#: The comment that marks the line this module wrote.
ALLOWED_MARK = "# llmb-allowed (#699)"
FOLDER = "common/ai_strategy"
GLOB = "llm_bridge_*.txt"
_ENTRY = re.compile(r"^([A-Za-z0-9_]+) = \{[ \t]*$")
_OURS = re.compile(r"^\tallowed = \{.*\} " + re.escape(ALLOWED_MARK) + r"[ \t]*$")
_ALWAYS = re.compile(r"^\tallowed = \{ always = yes \}[ \t]*$")
_TAGS = re.compile(r"\btag = ([A-Z0-9]{3})\b")


def allowed_line(tags) -> str:
    names = sorted({str(t).upper() for t in tags})
    body = " ".join(f"tag = {t} original_tag = {t}" for t in names)
    return f"\tallowed = {{ OR = {{ {body} }} }} {ALLOWED_MARK}"


def restrict_text(text: str, tags, replace: bool = False) -> tuple[str, set[str]]:
    """``text`` with every top-level entry given ``allowed`` for ``tags`` (plus, unless
    ``replace``, the tags an earlier install named). The new text and the tags written."""
    lines = text.split("\n")
    names = {str(t).upper() for t in tags}
    if not replace:
        for line in lines:
            if _OURS.match(line):
                names |= set(_TAGS.findall(line))
                break
    if not names:
        return text, set()
    new = allowed_line(names)
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        if _ENTRY.match(line):
            following = lines[i + 1] if i + 1 < len(lines) else ""
            if _OURS.match(following) or _ALWAYS.match(following):
                i += 1                                   # ours, or the unfiltered placeholder
                out.append(new)
            elif not following.lstrip().startswith("allowed"):
                out.append(new)                          # its own allowed stays as it is
        i += 1
    return "\n".join(out), names


def restrict(mod_dir: Path, tags, replace: bool = False) -> list[Path]:
    """Rewrite the installed static strategy files of ``mod_dir`` (restrict_text). The paths
    changed. A file a per-country generator wrote (its entries already carry ``allowed = { tag
    = X }``) is left alone, as is any entry whose first line is an ``allowed`` of its own."""
    folder = Path(mod_dir) / FOLDER
    changed: list[Path] = []
    for path in sorted(folder.glob(GLOB)):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if "allowed = { tag =" in text or "allowed = { original_tag =" in text:
            continue                                     # a per-country file: filtered already
        new, _names = restrict_text(text, tags, replace=replace)
        if new != text:
            path.write_text(new, encoding="utf-8", newline="\n")
            changed.append(path)
    return changed
