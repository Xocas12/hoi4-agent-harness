"""Which countries the installed mod's generated AI strategies work for (#1283).

A block is limited to countries by ``allowed``. When a shared file names fewer
LLM countries than the session has, the others' orders set a flag nothing of
theirs reads, and every order still says ok (#1282).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

CHECK_FILE = "mod_check.json"
_BLOCK = re.compile(r"^[A-Za-z0-9_]+ *= *\{", re.M)
_ALLOWED = re.compile(r"allowed\s*=\s*\{.*#\s*llmb-allowed")
_TAG = re.compile(r"(?<!\w)tag\s*=\s*([A-Z0-9]{3})\b")
_ENABLE = re.compile(r"enable\s*=\s*\{.*")
_FLAG = re.compile(r"has_country_flag\s*=\s*(llmb_\w+)")


def scan(mod_dir: str | Path) -> dict:
    """``files``: path -> sha256 and allowed tags. ``flags``: country flag ->
    the tags a block reading it allows (None: a block with no limit)."""
    root = Path(mod_dir)
    files: dict[str, dict] = {}
    flags: dict[str, set | None] = {}
    for path in sorted((root / "common" / "ai_strategy").glob("*.txt")):
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig", "replace")
        starts = [m.start() for m in _BLOCK.finditer(text)]
        limited: set[frozenset] = set()
        for start, end in zip(starts, starts[1:] + [len(text)], strict=False):
            block = text[start:end]
            allowed = _ALLOWED.search(block)
            tags = frozenset(_TAG.findall(allowed.group(0))) if allowed else None
            if tags is not None:
                limited.add(tags)
            enable = _ENABLE.search(block)
            for flag in _FLAG.findall(enable.group(0)) if enable else []:
                if tags is None:
                    flags[flag] = None
                elif flags.get(flag, set()) is not None:
                    flags.setdefault(flag, set()).update(tags)
        files[path.relative_to(root).as_posix()] = {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "allowed": sorted(sorted(t) for t in limited),
        }
    return {
        "files": files,
        "flags": {k: None if v is None else sorted(v) for k, v in flags.items()},
    }


def missing(record: dict, tags: list[str]) -> dict[str, list[str]]:
    """Files with a country limit that leaves out an LLM country."""
    out: dict[str, list[str]] = {}
    if len(tags) < 2:
        return out
    for name, info in record["files"].items():
        if Path(name).name.startswith("llmb_"):
            continue  # one country's own file
        gone = sorted({t for limit in info["allowed"] for t in tags if t not in limit})
        if gone:
            out[name] = gone
    own = {Path(n).name for n in record["files"]}
    for family in ("diplo", "espionage_live", "production"):
        gone = [t for t in tags if f"llmb_{t}_{family}.txt" not in own]
        if gone and len(gone) < len(tags):  # one country has its own file, another none
            out[f"common/ai_strategy/llmb_<TAG>_{family}.txt"] = gone
    return out


def lines(record: dict, tags: list[str]) -> list[str]:
    return [
        f"MOD: {name} leaves out {', '.join(gone)}: their orders that go through it do nothing"
        for name, gone in missing(record, tags).items()
    ]


def record(mod_dir: str | Path, tags: list[str], session: str | Path) -> list[str]:
    """Keep what this launch's mod allowed in the run's own folder, so a later
    install cannot overwrite the evidence. Returns the warnings."""
    found = scan(mod_dir)
    found.update(ais=list(tags), missing=missing(found, tags))
    Path(session, CHECK_FILE).write_text(json.dumps(found), encoding="utf-8")
    return lines(found, tags)
