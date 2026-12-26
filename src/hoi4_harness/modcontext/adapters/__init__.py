"""Per-mod adapters: thin data for what the generic layer cannot express (#657).

The generic layer (the surface catalog, the atlas, the probe, the press route, the map and the
state lookups) reads every mod the same way. An adapter exists only where a mod's key system is
not something those can see: one JSON file per mod in this folder, with

* ``mod``, ``workshop_id`` and ``match`` (descriptor names and Workshop ids it applies to);
* ``system``: what the system is;
* ``read``: how the harness reads it; ``act``: how it acts on it (or why it cannot);
* ``notes``: lines shown on you/systems.md when the mod is loaded;
* ``checks``: static checks that the mod still has what the adapter relies on, each a file
  (relative to the mod folder) and strings it must contain; ``scripts/mod_coverage.py`` and
  ``tests/test_657_adapters.py`` run them against the installed mod.

Most of the top 50 Workshop mods need none (docs/mod-coverage.md says which and why).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).parent
KEYS = ("mod", "workshop_id", "match", "system", "read", "act", "notes", "checks")


@dataclass(frozen=True)
class Adapter:
    file: str
    mod: str
    workshop_id: str
    names: tuple[str, ...]
    ids: tuple[str, ...]
    system: str
    read: str
    act: str
    notes: tuple[str, ...] = ()
    checks: tuple[dict, ...] = field(default=())

    def matches(self, mod) -> bool:
        rid = str(getattr(mod, "remote_file_id", "") or "")
        name = str(getattr(mod, "name", "") or "").strip().lower()
        return (rid and rid in self.ids) or name in {n.lower() for n in self.names}

    def run_checks(self, mod_dir: Path) -> list[str]:
        """What the installed mod no longer has (empty: every check holds)."""
        failed = []
        for check in self.checks:
            path = Path(mod_dir) / check["file"]
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                failed.append(f"{check['file']}: missing")
                continue
            squashed = " ".join(text.split())
            for needle in check.get("contains", ()):
                if " ".join(needle.split()) not in squashed:
                    failed.append(f"{check['file']}: no '{needle}'")
        return failed


def load_all(folder: Path = HERE) -> list[Adapter]:
    out = []
    for path in sorted(folder.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        missing = [k for k in KEYS if k not in raw]
        if missing:
            raise ValueError(f"adapter {path.name} lacks {', '.join(missing)}")
        match = raw["match"]
        out.append(Adapter(file=path.name, mod=raw["mod"], workshop_id=str(raw["workshop_id"]),
                           names=tuple(match.get("names", ())),
                           ids=tuple(str(i) for i in match.get("ids", ())),
                           system=raw["system"], read=raw["read"], act=raw["act"],
                           notes=tuple(raw["notes"]), checks=tuple(raw["checks"])))
    return out


def for_playset(playset) -> list[tuple[Adapter, object]]:
    """(adapter, mod) for each loaded mod an adapter applies to."""
    adapters = load_all()
    return [(a, m) for m in getattr(playset, "mods", ()) or () for a in adapters if a.matches(m)]


def notes_for(playset, tag: str = "") -> list[str]:
    out = []
    for adapter, mod in for_playset(playset):
        out += [f"{mod.name}: {note}" for note in adapter.notes]
    return out
