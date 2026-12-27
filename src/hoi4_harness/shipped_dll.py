"""The ready-made llmb_cmd.dll that ships with the package, so a player needs no compiler (#V1DLL).

One folder per game version under ``data/command_dll/``: the DLL, the ``signatures.h`` it was
compiled with, and ``manifest.json`` (the hoi4.exe it was built for, the hashes of the DLL and of
every source file it came from, the compiler). ``scripts/ship_command_dll.py`` writes all three.

The DLL is used only when the installed hoi4.exe is byte for byte the one it was built for, its own
bytes match the manifest, and the sources beside the package are the ones it was built from: a
stale or damaged DLL is refused, and the caller builds one or stays on the mod route. The DLL still
checks the running game's signatures itself and does nothing on a mismatch.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

SHIPPED = Path(__file__).resolve().parent / "data" / "command_dll"
MANIFEST = "manifest.json"
DLL = "llmb_cmd.dll"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def source_hashes() -> dict[str, str]:
    """Each source file the DLL comes from, hashed with LF line ends (a Windows checkout and a
    built package agree). OSError when one is missing."""
    from . import cmdchannel

    return {path.name: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for path in cmdchannel.dll_sources()}


def entries(root: Path | None = None) -> list[tuple[Path, dict]]:
    """``(folder, manifest)`` for every shipped DLL with a readable manifest, newest version first."""
    found = []
    for path in sorted(Path(root or SHIPPED).glob(f"*/{MANIFEST}"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("exe"), dict):
            found.append((path.parent, data))
    return found


def stale(folder: Path, manifest: dict) -> str | None:
    """Why the DLL in ``folder`` may not be used, or None when it is the one its manifest and the
    sources beside the package describe."""
    dll = Path(folder) / DLL
    try:
        if file_sha256(dll) != manifest.get("dll_sha256"):
            return "the ready-made DLL's file is not the one its manifest names"
        if source_hashes() != manifest.get("sources"):
            return "the ready-made DLL is older than its source"
    except OSError:
        return "the ready-made DLL or its source is missing from this install"
    return None


def find(exe: Path, root: Path | None = None) -> tuple[Path | None, str]:
    """``(dll, "")`` for the shipped DLL built for ``exe``, else ``(None, why not)``."""
    exe = Path(exe)
    shipped = entries(root)
    if not shipped:
        return None, "no ready-made DLL came with this install"
    try:
        size = exe.stat().st_size
        same_size = [(f, m) for f, m in shipped if m["exe"].get("size") == size]
        digest = file_sha256(exe) if same_size else None
    except OSError:
        return None, f"{exe} could not be read"
    for folder, manifest in same_size:
        if manifest["exe"].get("sha256") == digest:
            why = stale(folder, manifest)
            return (None, why) if why else (folder / DLL, "")
    versions = ", ".join(str(m.get("game_version")) for _, m in shipped)
    return None, f"the ready-made DLL is for game version {versions} and your hoi4.exe is another build"


def install(exe: Path, runs: Path, root: Path | None = None) -> Path | None:
    """A copy of the shipped DLL for ``exe`` under ``runs`` (the DLL writes its log beside itself,
    and a package upgrade must not meet a file the game holds open), or None."""
    source, _why = find(exe, root)
    if source is None:
        return None
    data = source.read_bytes()
    out = Path(runs) / "cmd_dll" / f"shipped-{hashlib.sha256(data).hexdigest()[:16]}"
    dll = out / DLL
    try:
        if dll.is_file() and dll.read_bytes() == data:
            return dll
        out.mkdir(parents=True, exist_ok=True)
        part = out / f"{DLL}.{os.getpid()}.part"
        part.write_bytes(data)
        os.replace(part, dll)                 # whole or not at all (#707)
    except OSError:
        return dll if dll.is_file() and dll.read_bytes() == data else None
    return dll
