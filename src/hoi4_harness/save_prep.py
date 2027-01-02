"""Prepare a start save without touching the game: a text copy with a few header edits (#571, #572).

A rehearsal or a benchmark run starts from a save the game loads from its own command line
(``play-ai --continue-save NAME``, #568), so nobody clicks through the menus. What differs between
runs is written into a copy of that save as text, before the game starts:

* ``historical``: the Historical AI Focuses rule (``gameplaysettings.historical``). With it on the
  game's AI follows its historical focus list and ignores ``ai_will_do`` (rehearsal 8, #439), so a
  test of a focus steer needs it off.
* ``seed``: the save header's ``multiplayer_random_seed``. A benchmark repeat writes its own seed
  so that repeats from one save are not the same game twice. That the game draws from this field
  after a load is NOT verified: docs/benchmark.md has the check (two runs of one seed against two
  seeds of the plain AI arm).

Only text saves (``HOI4txt``) are edited; a binary or ironman save is refused. The trailing
``checksum="..."`` line is left as it was: the game is not known to check it for a non-ironman
load, and rehearsal 10's first load of an edited copy is where that is seen.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .shared_read import copy_shared, open_text_shared, read_shared

HEADER_BYTES = 8192
#: How far in the game rules (``gameplaysettings``) are looked for: after the global flags,
#: about 5 KB into a 1939 save, but a long flag list moves them.
HEAD_SCAN = 400_000
TEXT_MAGIC = "HOI4txt"


class SaveRefused(ValueError):
    pass


def _header_set(text: str, key: str, value: str) -> str:
    """Set ``key=value`` in the header (the lines before the first block that is not part of it)."""
    head, rest = text[:HEADER_BYTES], text[HEADER_BYTES:]
    pat = re.compile(rf"(?m)^{re.escape(key)}=[^\n]*$")
    if not pat.search(head):
        raise SaveRefused(f"the save's header has no {key}= line")
    return pat.sub(f"{key}={value}", head, count=1) + rest


def set_seed(text: str, seed: int) -> str:
    return _header_set(text, "multiplayer_random_seed", str(int(seed) & 0x7FFFFFFF))


def set_historical(text: str, on: bool) -> str:
    m = re.search(r"(?m)^gameplaysettings=\{", text)
    if not m:
        raise SaveRefused("the save has no gameplaysettings block")
    end = text.find("\n}", m.end())
    if end < 0:
        raise SaveRefused("the save's gameplaysettings block has no closing brace")
    block = text[m.end():end]
    if re.search(r"(?m)^\thistorical=\d", block):
        block = re.sub(r"(?m)^\thistorical=\d", f"\thistorical={1 if on else 0}", block, count=1)
    else:
        block += f"\n\thistorical={1 if on else 0}"
    return text[:m.end()] + block + text[end:]


def header(text: str) -> dict[str, str]:
    """The header's simple ``key=value`` lines (player, date, seeds, ...), quotes removed."""
    out = {}
    for m in re.finditer(r'(?m)^([a-z_]+)=("?)([^"\n{]*)\2\s*$', text[:HEADER_BYTES]):
        out.setdefault(m.group(1), m.group(3))
    hist = re.search(r"(?m)^gameplaysettings=\{[^}]*?historical=(\d)", text)
    if hist:
        out["historical"] = hist.group(1)
    iron = re.search(r"(?m)^gameplaysettings=\{[^}]*?ironman=(\d)", text)
    if iron:
        out["ironman"] = iron.group(1)
    return out


def read_text_save(path: Path) -> str:
    raw = read_shared(Path(path))                # a save: never in the game's way (#1554)
    if not raw.startswith(TEXT_MAGIC.encode()):
        raise SaveRefused(f"{Path(path).name} is not a text save (it starts {raw[:7]!r}); "
                          "save with save_as_binary=no in settings.txt")
    text = raw.decode("utf-8", errors="surrogateescape")
    if header(text).get("ironman") == "1":
        raise SaveRefused(f"{Path(path).name} is an ironman save")
    return text


def prepare(source: Path, target: Path, *, historical: bool | None = None, seed: int | None = None,
            clock=time.time) -> dict:
    """Copy ``source`` to ``target`` with the edits asked for, newest mtime (the top of the Load
    list and of what the game's Continue names). Returns the copy's header."""
    source, target = Path(source), Path(target)
    if historical is None and seed is None:
        read_text_save(source)                     # refuse a binary or ironman save all the same
        target.parent.mkdir(parents=True, exist_ok=True)
        copy_shared(source, target)
    else:
        text = read_text_save(source)
        if historical is not None:
            text = set_historical(text, historical)
        if seed is not None:
            text = set_seed(text, seed)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(text.encode("utf-8", errors="surrogateescape"))
        os.replace(tmp, target)
    now = clock()
    os.utime(target, (now, now))
    with open_text_shared(target) as fh:
        return header(fh.read(HEAD_SCAN) + "\n")
