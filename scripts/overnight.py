"""The unattended overnight rig: one supervisor that runs HOI4 in its own user folder, checks it,
and always puts the machine back (docs/overnight.md).

    python scripts/overnight.py preflight            # Phase 0 checks, JSON per check; writes nothing real
    python scripts/overnight.py build                # make the rig folder (C:/dev/hoi4-overnight/<date>)
    python scripts/overnight.py probe p1             # one launch-option probe; PASS/FAIL JSON
    python scripts/overnight.py probe p2 ... p7
    python scripts/overnight.py hashes               # the real playset files' SHA-256, read-only
    python scripts/overnight.py teardown             # kill the rig's own PIDs, re-hash, restore, report
    python scripts/overnight.py run                  # everything: 0, P, 1, 2-3, teardown in finally

What it never does, by construction:

* **Touch the real playset.** The game runs with ``-userdir=<rig>/hoi4user``. The real
  ``dlc_load.json``, ``settings.txt``, ``pdx_settings.txt`` and ``launcher-v2.sqlite`` are hashed
  and copied at Phase 0 and re-hashed after every probe and at teardown; any change is a FAIL and
  is put back from the copies. The ``live_setup`` fallback (only when probe P1 fails) records the
  backup it makes and restores exactly that one, never "the newest".
* **Leave the game install changed.** The one write to the install folder, approved by the owner
  on 12-17 because HOI4 1.20.2.1 ignores ``-userdir``: with ``--isolation install-json``
  ``launcher-settings.json``'s ``gameDataPath`` names the rig's user folder for the night. The
  default, ``--isolation hook``, writes nothing to the install: a Frida helper (docs_hook.py,
  role ``hook`` in pids.json) answers the game's SHGetFolderPathW(CSIDL_PERSONAL) with
  ``<rig>/docs``, a junction to ``<rig>/hoi4user``; it is killed after the game.
  The original bytes are kept in ``<rig>/phase0`` and written back at teardown, on Ctrl+C,
  SIGTERM, any exception and at interpreter exit; a run that died anyway is undone by the next
  preflight (``C:/dev/hoi4-overnight/install-swap.json``). A failed restore is exit 3 and the
  first line of report.md.
* **Send input.** No key, click, focus change or window move, anywhere. Screenshots are taken by
  window handle (PrintWindow), only of a window owned by a recorded game PID, only while the
  person is idle.
* **Kill what it did not start.** ``<rig>/pids.json`` is the only kill list. A PID is killed only
  if its image name still matches the recorded one (a reused PID is left alone). Nothing is
  killed by image name. A hoi4.exe is adopted into the list only when its command line carries
  this rig's ``-userdir``.
* **Make a sound.** The rig's settings.txt has ``master_volume=0``, checked after every launch.
* **Run over the person.** Launches wait for 600 s of no input; when the person comes back the
  schedule pauses (no kill, no input) and resumes after 10 idle minutes.
* **Skip teardown.** It runs in ``finally``, on Ctrl+C and on every abort.
* **Print the save's player field.** ``redact`` strips ``player=`` from anything the rig copies.
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from hoi4_harness import docs_hook, native, paths  # noqa: E402

GAME_IMAGE = "hoi4.exe"
LAUNCHER_IMAGES = ("Paradox Launcher.exe", "dowser.exe")
#: The launcher's database with its rollback journal and write-ahead log: hashed, copied and put
#: back together, so a restored database never sits beside a journal from another moment.
LAUNCHER_DB = ("launcher-v2.sqlite", "launcher-v2.sqlite-journal", "launcher-v2.sqlite-wal")
REAL_TRACKED = ("dlc_load.json", "settings.txt", "pdx_settings.txt", *LAUNCHER_DB)
#: In the live_setup fallback the game runs in the real folder and rewrites these too.
FALLBACK_TRACKED = ("continue_game.json", "save games/autosave.hoi4")
DEFAULT_GAME_DIR = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
RIG_BASE = Path("C:/dev/hoi4-overnight")
MOD_ENTRY = "mod/llm_bridge.mod"
IDLE_NEEDED_S = 600.0
#: How long the night waits for the responders to install their plans and open their chats
#: before the launch (a first Sonnet plan plus the first read of an 88 MB save).
RESPONDER_READY_S = 1800.0
RESUME_IDLE_S = 600.0
PROBE_CAP_S = 600.0
#: ``--isolation hook``: the launch is refused unless the helper reports a rewrite this soon.
HOOK_REWRITE_S = docs_hook.REWRITE_TIMEOUT_S
MEMORY_CAP_GB = 20.0
#: Phase 0's free-disk minimum; ``--min-disk-gb`` overrides it. C: has about 19 GB free, and the
#: rig plus daily text autosaves of about 88 MB each needs far less (the 20 GB game private-memory
#: cap, MEMORY_CAP_GB, is a separate limit and stays).
DISK_NEEDED_GB = 12.0
#: The night's spend cap, in the environment of every responder the rig starts. Enforced by the
#: harness (src/hoi4_harness/spend.py): ClaudeCliClient and ClaudeSession add each call's cost to
#: one ledger in the rig's harness home and refuse to call once it is spent.
SPEND_CAP_ENV = "HOI4_SPEND_CAP_USD"
LOG_STALL_S = 600.0
WATCH_EVERY_S = 15.0
#: The responders' models (``baked --chat-model/--plan-model``), the same for every country:
#: each responder runs its chat on the first and its plan jobs on the second (#321).
CHAT_MODEL, PLAN_MODEL = "haiku", "sonnet"
#: S9 kills the game only after the autosave's size and mtime have held still this long.
SAVE_SETTLE_S = 30.0
KILL_WAIT_S = 60.0
#: Autosave choices, as the game's own settings enum spells them (hoi4.exe 1.20.2 strings).
AUTOSAVE_CHOICES = ("NEVER", "DAILY", "WEEKLY", "MONTHLY", "HALFYEAR", "YEARLY")
CREATE_NO_WINDOW = 0x08000000


# --- the rig folder ---------------------------------------------------------------------------------


@dataclass
class Rig:
    root: Path
    #: The live_setup fallback only (probe P1 failed): the game runs in the person's own
    #: folder, prepared and backed up first. Never set otherwise.
    user_override: Path | None = None
    #: How a launch lands in the rig's user folder (ISOLATIONS); main() sets it from --isolation.
    isolation: str = "userdir"

    @property
    def fallback(self) -> bool:
        return self.user_override is not None

    @property
    def user(self) -> Path:
        return self.user_override if self.user_override is not None else self.root / "hoi4user"

    @property
    def home(self) -> Path:
        return self.root / "harness-home"

    @property
    def docs(self) -> Path:
        """``--isolation hook``: the Documents folder the hooked game is given. Holds one junction,
        ``Paradox Interactive/Hearts of Iron IV`` -> ``hoi4user``."""
        return self.root / "docs"

    @property
    def hook_dir(self) -> Path:
        return self.root / "hook"

    @property
    def chat(self) -> Path:
        return self.home / "chat.jsonl"

    def fresh_chat(self, now: dt.datetime | None = None) -> Path | None:
        """Start the next run on an empty chat (#350): the last run's chat.jsonl is kept beside it
        as ``chat-<when>.jsonl`` for evidence, and the game date the responders wrote for it goes.
        On 12-18 a new run's transcript opened with the previous run's lines. Returns the kept
        file, or None when there was no chat to keep.

        The overlay's read markers (``overlay_seen.json``) go with the old chat: they are message
        ids, and the new chat counts from 1 again, so kept they would mark the new run's first
        lines as read. Raises OSError when the old chat cannot be moved (on Windows, while another
        process has it open); the old chat, its markers and its date are then left as they were."""
        stamp = (now or dt.datetime.now()).strftime("%Y%m%d-%H%M%S")
        kept = None
        try:
            empty = self.chat.stat().st_size == 0
        except FileNotFoundError:
            empty = None
        if empty:
            self.chat.unlink()
        elif empty is not None:
            kept = self.home / f"chat-{stamp}.jsonl"
            n = 1
            while kept.exists():
                n += 1
                kept = self.home / f"chat-{stamp}-{n}.jsonl"
            self.chat.replace(kept)
        for name in ("game_date.json", "overlay_seen.json"):
            (self.home / name).unlink(missing_ok=True)
        return kept

    @property
    def pids(self) -> Path:
        return self.root / "pids.json"

    @property
    def options(self) -> Path:
        return self.root / ("launch-options-fallback.json" if self.fallback else "launch-options.json")

    @property
    def evidence(self) -> Path:
        return self.root / "evidence"

    @property
    def phase0(self) -> Path:
        return self.root / "phase0"

    @property
    def state(self) -> Path:
        return self.root / "rig-state.json"

    @property
    def game_log(self) -> Path:
        return self.user / "logs" / "game.log"

    @property
    def error_log(self) -> Path:
        return self.user / "logs" / "error.log"

    def env(self, base: dict | None = None) -> dict:
        """The environment of every harness process the rig starts: all of it inside the rig."""
        env = dict(os.environ if base is None else base)
        env.pop("ANTHROPIC_API_KEY", None)          # the subscription CLI, never a metered key
        env[paths.USER_DIR_ENV] = str(self.user)
        env["HOI4_HARNESS_HOME"] = str(self.home)
        env["HOI4_CHAT"] = str(self.chat)
        env["HOI4_TREE_ROOT"] = str(self.world)
        # The ``world`` view's own builder (world_file_view.default_out_dir) also writes inside
        # the rig, never under %LOCALAPPDATA% (12-17 review).
        env["HOI4_WORLD_FILE_DIR"] = str(self.root / "world-file")
        # The children run ``python -m hoi4_harness.cli``: put this checkout's src first, so they
        # run the code that launched them and not whatever copy is installed (an editable install
        # of an older checkout had no ``baked`` command on 12-17, #321).
        src = REPO / "src"
        rest = [p for p in env.get("PYTHONPATH", "").split(os.pathsep)
                if p and Path(p).resolve() != src.resolve()]
        env["PYTHONPATH"] = os.pathsep.join([str(src), *rest])
        return env

    @property
    def world(self) -> Path:
        """The responders' world trees (world_file.TREE_ROOT): <rig>/world/<TAG>_vs_<PLAYER>."""
        return self.root / "world"

    def read_state(self) -> dict:
        try:
            return json.loads(self.state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def write_state(self, **changes) -> dict:
        data = self.read_state()
        data.update(changes)
        _write_json(self.state, data)
        return data


#: The rig folder the last ``build``, ``run`` or ``stack`` used: the default of every later command,
#: so a ``teardown`` after midnight still finds the night's pids.json (12-17 review).
CURRENT_POINTER = RIG_BASE / "current"


def default_rig(now: dt.datetime | None = None, *, pointer: Path | None = None) -> Rig:
    """The rig named in the ``current`` pointer file, else C:/dev/hoi4-overnight/<today>."""
    pointer = CURRENT_POINTER if pointer is None else pointer
    with contextlib.suppress(OSError):
        named = pointer.read_text(encoding="utf-8").strip()
        if named and Path(named).is_dir():
            return Rig(Path(named))
    return Rig(RIG_BASE / (now or dt.datetime.now()).strftime("%Y%m%d"))


def remember_rig(rig: Rig, *, pointer: Path | None = None) -> None:
    """Point ``current`` beside the rig folder at ``rig``: under C:/dev/hoi4-overnight that is the
    default of the commands that follow; a rig elsewhere (a test's) leaves the real one alone."""
    pointer = rig.root.parent / CURRENT_POINTER.name if pointer is None else pointer
    with contextlib.suppress(OSError):
        pointer.parent.mkdir(parents=True, exist_ok=True)
        pointer.write_text(str(rig.root) + "\n", encoding="utf-8")


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# --- the real playset: hash, copy, compare, put back ------------------------------------------------


def sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class RealFilesGuard:
    """The person's own files: hashed and copied once (Phase 0), compared any number of times.

    The copies live in ``<rig>/phase0/real-copies``; ``guard.json`` keeps the hashes so a
    teardown in a later process (``overnight.py teardown``) compares against the same ones.
    """

    def __init__(self, real_user: Path, rig: Rig, names: Sequence[str] = REAL_TRACKED):
        self.real_user, self.rig, self.names = Path(real_user), rig, tuple(names)
        self.copies = rig.phase0 / "real-copies"
        self.record = rig.phase0 / "guard.json"

    def snapshot(self, *, replace: bool = False) -> dict[str, str | None]:
        """Hash and copy every tracked file. An existing snapshot is kept, never overwritten,
        unless ``replace`` (the last teardown verified the files clean): a second preflight
        after an unclean night must not take an already-changed file as the original."""
        if self.record.is_file() and not replace:
            return self.hashes()
        hashes = {}
        for name in self.names:
            source = self.real_user / name
            hashes[name] = sha256(source)
            if hashes[name] is not None:
                target = self.copies / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                if sha256(target) != hashes[name]:
                    raise RuntimeError(f"the Phase 0 copy of {name} does not match: changing under us?")
        _write_json(self.record, {"real_user": str(self.real_user), "hashes": hashes,
                                  "taken": dt.datetime.now().isoformat(timespec="seconds")})
        return hashes

    def hashes(self) -> dict[str, str | None]:
        return json.loads(self.record.read_text(encoding="utf-8"))["hashes"]

    def changed(self) -> list[str]:
        before = self.hashes()
        return [name for name in before
                if name in self.names and sha256(self.real_user / name) != before[name]]

    def verify_and_restore(self) -> dict:
        """Compare the guarded names; put back anything changed from the Phase 0 copies."""
        changed = self.changed()
        restored, failed = [], []
        before = {k: v for k, v in self.hashes().items() if k in self.names}
        for name in changed:
            target, copy = self.real_user / name, self.copies / name
            try:
                if before[name] is None:
                    target.rename(target.with_name(f"{target.name}.created-by-rig"))
                else:
                    shutil.copyfile(copy, target)
                ok = sha256(target) == before[name]
            except OSError:
                ok = False
            (restored if ok else failed).append(name)
        return {"unchanged": not changed, "changed": changed, "restored": restored, "failed": failed,
                "hashes": {name: (h or "absent")[:12] for name, h in before.items()}}


# --- install-json isolation: the install's launcher-settings.json, swapped for the night -------------
#
# HOI4 1.20.2.1 ignores -userdir (12-17, docs/overnight.md): the user folder comes from the
# install's launcher-settings.json, field gameDataPath. The owner approved one exception to "never
# write to the game install folder": for the night only, that one field names the rig's user
# folder, and the original bytes go back at teardown.

LAUNCHER_SETTINGS = "launcher-settings.json"
#: The install's own gameDataPath, as the Steam install ships it (read 12-17).
DEFAULT_GAME_DATA_PATH = "%USER_DOCUMENTS%/Paradox Interactive/Hearts of Iron IV"
#: Beside the rig folders: names the swapped install while a night holds it, so a crashed run is
#: found and put back by the next preflight.
SWAP_POINTER = RIG_BASE / "install-swap.json"
ISOLATIONS = ("hook", "install-json", "userdir")
#: The default since 12-17: the game's SHGetFolderPathW(CSIDL_PERSONAL) answered by a Frida hook
#: (docs_hook.py). Nothing is written to the install.
DEFAULT_ISOLATION = "hook"
#: The exit code of a run, probe or teardown that could not put the install's file back.
EXIT_INSTALL_NOT_RESTORED = 3
_GAME_DATA_PATH = re.compile(rb'("gameDataPath"\s*:\s*")((?:[^"\\]|\\.)*)(")')


class InstallSwapRefused(RuntimeError):
    """The swap (or its undo) would not be safe; nothing was written to the install."""


def _settings_json(data: bytes) -> dict:
    try:
        parsed = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise InstallSwapRefused(f"{LAUNCHER_SETTINGS} is not JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise InstallSwapRefused(f"{LAUNCHER_SETTINGS} is not a JSON object")
    return parsed


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def swap_game_data_path(data: bytes, value: str) -> bytes:
    """``data`` with the top-level gameDataPath's string replaced by ``value`` and every other byte
    as it was (BOM, tabs, CRLF, key order). Re-parsed to prove only that field differs."""
    found = list(_GAME_DATA_PATH.finditer(data))
    if len(found) != 1:
        raise InstallSwapRefused(f"{LAUNCHER_SETTINGS} has {len(found)} gameDataPath fields, want exactly 1")
    hit = found[0]
    encoded = json.dumps(value, ensure_ascii=False)[1:-1].encode("utf-8")
    new = data[:hit.start(2)] + encoded + data[hit.end(2):]
    before, after = _settings_json(data), _settings_json(new)
    def others(parsed: dict) -> dict:
        return {k: v for k, v in parsed.items() if k != "gameDataPath"}

    if after.get("gameDataPath") != value or others(after) != others(before):
        raise InstallSwapRefused("the substitution changed more than gameDataPath: not writing it")
    return new


def _write_atomic(path: Path, data: bytes) -> None:
    """A temp file in the same folder, then ``os.replace``: the game never reads half a file."""
    tmp = path.with_name(path.name + ".rig-tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


class InstallSwap:
    """``--isolation install-json``: the install's launcher-settings.json names ``<rig>/hoi4user``
    for the night. The original bytes and their SHA-256 are kept in ``<rig>/phase0``
    (``launcher-settings.json.orig``), a marker (``<rig>/phase0/install-swap.json``) and a pointer
    beside the rig folders (C:/dev/hoi4-overnight/install-swap.json for the real rigs) say a swap
    is in force, so a run that died is found and undone by the next preflight."""

    def __init__(self, install: Path, rig: Rig, *, pointer: Path | None = None,
                 expected: str = DEFAULT_GAME_DATA_PATH):
        self.install, self.rig, self.expected = Path(install), Rig(Path(rig.root)), expected
        self.path = self.install / LAUNCHER_SETTINGS
        self.pointer = Path(pointer) if pointer is not None else self.rig.root.parent / SWAP_POINTER.name
        self.orig = self.rig.phase0 / (LAUNCHER_SETTINGS + ".orig")
        self.marker = self.rig.phase0 / "install-swap.json"
        self.record = self.rig.phase0 / "install-settings.json"

    @property
    def value(self) -> str:
        return self.rig.user.as_posix()

    def snapshot(self) -> str:
        """Phase 0: the file's SHA-256, recorded; refused unless gameDataPath is the default."""
        try:
            data = self.path.read_bytes()
        except OSError as exc:
            raise InstallSwapRefused(f"cannot read {self.path}: {exc}") from exc
        current = _settings_json(data).get("gameDataPath")
        if current != self.expected:
            raise InstallSwapRefused(f"gameDataPath is {current!r}, not the default {self.expected!r}: "
                                     "a swap from another run, or the person's own change; not touching it")
        sha = _sha_bytes(data)
        _write_json(self.record, {"path": str(self.path), "sha": sha, "gameDataPath": current,
                                  "taken": dt.datetime.now().isoformat(timespec="seconds")})
        return sha

    def active(self) -> bool:
        return _load(self.marker).get("state") in ("swapping", "swapped")

    def swap(self, ops, *, log: Callable[[str], None] = print) -> dict:
        """Point gameDataPath at the rig. Refused while a hoi4.exe runs, when the file is not the
        one preflight hashed, or when gameDataPath is not the default."""
        marker = _load(self.marker)
        if marker.get("state") == "swapped" and sha256(self.path) == marker.get("swapped_sha"):
            return marker
        if ops.running_images((GAME_IMAGE,)):
            raise InstallSwapRefused("a hoi4.exe is running: it read the old file, and the swap waits")
        snap = _load(self.record)
        if not snap.get("sha"):
            raise InstallSwapRefused("no Phase 0 hash of launcher-settings.json: run preflight first")
        data = self.path.read_bytes()
        if _sha_bytes(data) != snap["sha"]:
            raise InstallSwapRefused(f"{self.path} changed since preflight hashed it "
                                     f"({snap['sha'][:12]}): run preflight again")
        if _settings_json(data).get("gameDataPath") != self.expected:
            raise InstallSwapRefused(f"gameDataPath is not the default {self.expected!r}")
        new = swap_game_data_path(data, self.value)
        self.orig.parent.mkdir(parents=True, exist_ok=True)
        self.orig.write_bytes(data)
        if sha256(self.orig) != snap["sha"]:
            raise InstallSwapRefused(f"the copy {self.orig} does not match the original")
        marker = {"install": str(self.path), "original_sha": snap["sha"], "swapped_sha": _sha_bytes(new),
                  "original_value": self.expected, "value": self.value, "orig": str(self.orig),
                  "rig": str(self.rig.root), "state": "swapping",
                  "swapped_at": dt.datetime.now().isoformat(timespec="seconds")}
        # Marker and pointer first: a crash between here and the write leaves a trail, not a mystery.
        _write_json(self.marker, marker)
        _write_json(self.pointer, marker)
        try:
            _write_atomic(self.path, new)
        except OSError as exc:
            marker["state"] = "not-swapped"
            _write_json(self.marker, marker)
            with contextlib.suppress(OSError):
                self.pointer.unlink()
            raise InstallSwapRefused(f"could not write {self.path}: {exc}") from exc
        if sha256(self.path) != marker["swapped_sha"]:
            raise InstallSwapRefused(f"{self.path} does not hold what was written; teardown restores it")
        marker["state"] = "swapped"
        _write_json(self.marker, marker)
        _write_json(self.pointer, marker)
        log(f"rig: {self.path} gameDataPath -> {self.value} for the night (original kept at {self.orig}); "
            "a game the person starts before teardown also lands in the rig folder")
        return marker

    def problem(self) -> str | None:
        """Why a launch now would not land in the rig, or None. Only asked while a swap is in force."""
        marker = _load(self.marker)
        if marker.get("state") != "swapped":
            return None
        try:
            current = _settings_json(Path(marker["install"]).read_bytes()).get("gameDataPath")
        except (OSError, InstallSwapRefused) as exc:
            return f"cannot read the swapped {LAUNCHER_SETTINGS}: {exc}"
        if current != marker["value"]:
            return (f"the install's gameDataPath is {current!r}, not the rig ({marker['value']}): "
                    "something put it back; a launch would run in the person's folder")
        return None


def swap_problem(rig: Rig) -> str | None:
    """Why a launch in ``rig`` would not land in its user folder now, if this rig swapped the
    install's file (install-json): None otherwise, and None under -userdir isolation."""
    return InstallSwap(Path("."), rig).problem()


def _undo_swap(marker: dict, marker_path: Path | None, pointer: Path | None) -> dict:
    """Write the recorded original bytes back and prove it by SHA-256. Never writes a file that
    is neither the swapped one nor the original (someone else changed it: reported instead)."""
    path, orig = Path(marker["install"]), Path(marker["orig"])
    out = {"swapped": True, "restored": False, "ok": False, "equals_original": False,
           "path": str(path), "orig": str(orig), "detail": ""}
    current = sha256(path)
    if current == marker["original_sha"]:
        out.update(ok=True, equals_original=True, detail="already the original bytes")
    elif current is not None and current != marker.get("swapped_sha"):
        out["detail"] = (f"{path} is neither the original nor the rig's swap (sha {current[:12]}): "
                         f"left as it is; compare it with {orig} and copy that back by hand")
        return out
    else:
        try:
            data = orig.read_bytes()
        except OSError as exc:
            out["detail"] = f"the original copy {orig} is unreadable: {exc}"
            return out
        if _sha_bytes(data) != marker["original_sha"]:
            out["detail"] = f"the original copy {orig} does not match its recorded SHA-256"
            return out
        try:
            _write_atomic(path, data)
        except OSError as exc:
            out["detail"] = f"could not write {path}: {exc}"
            return out
        ok = sha256(path) == marker["original_sha"]
        out.update(restored=ok, ok=ok, equals_original=ok,
                   detail="original bytes written back, SHA-256 verified" if ok else
                   "written back but the SHA-256 does not match the original")
    if out["ok"]:
        done = {**marker, "state": "restored", "restored_at": dt.datetime.now().isoformat(timespec="seconds")}
        if marker_path is not None:
            _write_json(marker_path, done)
        if pointer is not None and _load(pointer).get("install") == marker["install"]:
            with contextlib.suppress(OSError):
                pointer.unlink()
    return out


def restore_install(rig: Rig, ops, *, book: PidBook | None = None,
                    log: Callable[[str], None] = print) -> dict:
    """Put the install's launcher-settings.json back, if this rig swapped it. The rig's own
    hoi4.exe processes are killed first (by recorded PID); while one still runs, nothing is
    written and the result says so. Safe to call any number of times."""
    swap = InstallSwap(Path("."), rig)
    marker = _load(swap.marker)
    snap = _load(swap.record)
    if marker.get("state") not in ("swapping", "swapped"):
        out = {"swapped": False, "restored": False, "ok": True, "equals_original": None,
               "detail": "no swap in force" if not marker else f"swap {marker.get('state')}"}
        if snap.get("sha"):
            out["equals_original"] = sha256(Path(snap["path"])) == snap["sha"]
            if not out["equals_original"]:
                out["detail"] += "; the file differs from its Phase 0 hash (not the rig's change: left alone)"
        return out
    book = book or PidBook(rig.pids)
    book.kill_all(ops, roles=["game"])
    # Rows a kill already left "still-running" (the teardown's own pass) count as much as live ones.
    running = [r["pid"] for r in book.entries() if r["role"] == "game"
               and r["status"] in ("live", "still-running") and ops.image_of(r["pid"]) is not None]
    if running:
        return {"swapped": True, "restored": False, "ok": False, "equals_original": False,
                "path": marker["install"], "orig": marker["orig"],
                "detail": f"the rig's hoi4.exe {running} is still running: not restored; "
                          "run `overnight.py teardown` again once it has exited"}
    out = _undo_swap(marker, swap.marker, swap.pointer)
    log(f"rig: install {LAUNCHER_SETTINGS}: {out['detail']}")
    return out


def recover_stale_swap(install: Path, rig: Rig, ops, *,
                       log: Callable[[str], None] = print) -> tuple[bool, str]:
    """Preflight: a run that died with the install swapped is undone before anything else. Found
    by the pointer beside the rig folders, or by the marker of the rig the file's gameDataPath
    names. Returns (ok, what happened)."""
    path = Path(install) / LAUNCHER_SETTINGS
    pointer = rig.root.parent / SWAP_POINTER.name
    candidates: list[tuple[dict, Path | None]] = []
    if pointer.is_file():
        candidates.append((_load(pointer), None))
    with contextlib.suppress(OSError, InstallSwapRefused):
        named = _settings_json(path.read_bytes()).get("gameDataPath")
        if named and named != DEFAULT_GAME_DATA_PATH:
            marker_path = Path(named).parent / "phase0" / "install-swap.json"
            if marker_path.is_file():
                candidates.append((_load(marker_path), marker_path))
    for marker, marker_path in candidates:
        if not marker.get("install") or native._norm(Path(marker["install"])) != native._norm(path):
            continue
        if marker_path is None and marker.get("rig"):
            marker_path = Path(marker["rig"]) / "phase0" / "install-swap.json"
        if sha256(path) == marker.get("original_sha"):
            _undo_swap(marker, marker_path if marker_path and marker_path.is_file() else None, pointer)
            return True, f"a stale pointer from {marker.get('rig')}; the install already holds the original"
        if ops.running_images((GAME_IMAGE,)):
            return False, f"{path} still names the rig {marker.get('rig')} and a hoi4.exe runs: not restoring"
        undone = _undo_swap(marker, marker_path, pointer)
        if not undone["ok"]:
            return False, (f"a crashed run left {path} swapped and it could not be put back: "
                           f"{undone['detail']}")
        log(f"rig: restored {path} left swapped by the run in {marker.get('rig')} ({undone['detail']})")
        return True, f"restored the swap left by {marker.get('rig')}"
    return True, "no stale swap"


# --- redaction ---------------------------------------------------------------------------------------

_PLAYER = re.compile(r'(?m)^(\s*player\s*=\s*)("[^"\r\n]*"|[^\s\r\n]+)')


def redact(text: str) -> str:
    """The save header's ``player=`` field, blanked wherever the rig copies save text."""
    return _PLAYER.sub(r'\1"<redacted>"', text)


def save_header(path: Path, limit: int = 4096) -> dict:
    """``date`` and ``ironman`` from a text save's first bytes; the player field is never returned."""
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return {}
    out = {}
    found = re.search(r'(?m)^\s*date\s*=\s*"?(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?"?', head)
    if found:
        y, m, d, h = (int(g) if g else 1 for g in found.groups())
        out["date"] = (y, m, d, h)
    out["ironman"] = bool(re.search(r"(?m)^\s*ironman\s*=\s*yes", head))
    out["text"] = head.startswith("HOI4txt")
    return out


def save_player_tag(path: Path) -> str | None:
    """The save's player tag, for internal comparison only: never printed or written."""
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(4096).decode("utf-8", errors="replace")
    except OSError:
        return None
    found = re.search(r'(?m)^\s*player\s*=\s*"?([A-Z0-9]{3})"?', head)
    return found.group(1) if found else None


# --- the kill list -------------------------------------------------------------------------------


class PidBook:
    """``<rig>/pids.json``: every process the rig started, and nothing else, ever, gets killed."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def entries(self) -> list[dict]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _save(self, rows: list[dict]) -> None:
        _write_json(self.path, rows)

    def add(self, pid: int, role: str, image: str) -> None:
        rows = self.entries()
        if any(r["pid"] == pid and r["status"] == "live" for r in rows):
            return
        rows.append({"pid": int(pid), "role": role, "image": image, "status": "live",
                     "started": dt.datetime.now().isoformat(timespec="seconds")})
        self._save(rows)

    def live(self, role: str | None = None) -> list[dict]:
        return [r for r in self.entries() if r["status"] == "live" and (role is None or r["role"] == role)]

    def mark(self, pid: int, status: str) -> None:
        rows = self.entries()
        for row in rows:
            if row["pid"] == pid and row["status"] == "live":
                row["status"] = status
        self._save(rows)

    def kill_all(self, ops, *, roles: Iterable[str] | None = None, wait_s: float = KILL_WAIT_S) -> dict:
        """Kill the live entries (of ``roles``, or all), each only if its image still matches.
        Then wait up to ``wait_s`` for them to be gone."""
        wanted = set(roles) if roles is not None else None
        killed, reused, gone_already = [], [], []
        targets = [r for r in self.live() if wanted is None or r["role"] in wanted]
        for row in targets:
            image = ops.image_of(row["pid"])
            if image is None:
                self.mark(row["pid"], "gone")
                gone_already.append(row["pid"])
            elif image.lower() != row["image"].lower() or _started_after(ops, row):
                # The same image is weak evidence for python.exe (other sessions run pytest
                # here): a process created after the row was booked is another one.
                self.mark(row["pid"], "reused-not-killed")
                reused.append(row["pid"])
            else:
                if row["role"] in TREE_ROLES:
                    # The responder's children (its claude stream-json sessions, plan jobs)
                    # are in no pids.json: end them with it.
                    ops.kill(row["pid"], tree=True)
                else:
                    ops.kill(row["pid"])
                killed.append(row["pid"])
        deadline = ops.clock() + wait_s
        left = list(killed)
        while left and ops.clock() < deadline:
            left = [pid for pid in left if ops.image_of(pid) is not None]
            if left:
                ops.sleep(1.0)
        for pid in killed:
            self.mark(pid, "still-running" if pid in left else "killed")
        return {"killed": killed, "still_running": left, "reused_not_killed": reused,
                "gone_already": gone_already}


#: Roles killed with their process tree (taskkill /T).
#: The hook helper is one too: Frida's spawn makes the game its child, and the helper is only
#: killed once its games are gone (kill_in_order).
TREE_ROLES = ("responder", "overlay", "hook")
#: The Frida helper of ``--isolation hook``: killed only after every game is gone (a game whose
#: hook is gone would get the person's real Documents on its next call).
HOOK_ROLE = "hook"


def kill_in_order(book: PidBook, ops, *, first: Iterable[str] | None = None,
                  wait_s: float = KILL_WAIT_S) -> dict:
    """``first`` (default: every role but the hook; the games among them), then the hook
    helpers. One result in ``kill_all``'s shape; ``order`` names the two passes."""
    others = sorted(set(first) if first is not None else {r["role"] for r in book.live()} - {HOOK_ROLE})
    first = book.kill_all(ops, roles=others, wait_s=wait_s)
    games_left = [pid for pid in first["still_running"]
                  if any(r["pid"] == pid and r["role"] == "game" for r in book.entries())]
    if games_left:
        # The hook stays while its game runs: the next teardown retries both.
        second = {"killed": [], "still_running": [r["pid"] for r in book.live(HOOK_ROLE)],
                  "reused_not_killed": [], "gone_already": []}
    else:
        second = book.kill_all(ops, roles=[HOOK_ROLE], wait_s=wait_s)
    return {key: first[key] + second[key] for key in first} | {
        "order": [others, [HOOK_ROLE]], "hook_kept_for_running_game": bool(games_left)}


def _started_after(ops, row: dict, slack_s: float = 5.0) -> bool:
    """True when the process now behind ``row["pid"]`` was created after the row was booked
    (``started``): the PID was reused. False when either time is unknown."""
    created = getattr(ops, "created_at", None)
    if created is None or not row.get("started"):
        return False
    try:
        when = created(row["pid"])
        booked = dt.datetime.fromisoformat(row["started"])
    except (ValueError, TypeError, OSError):
        return False
    return when is not None and (when - booked).total_seconds() > slack_s


def adopt_game_pids(book: PidBook, ops, user_dir: Path) -> list[int]:
    """hoi4.exe processes whose command line carries THIS rig's -userdir go into the kill list
    (the launcher stub's PID may not be the game's). Any other hoi4.exe is left alone."""
    marker = f"-userdir={Path(user_dir).as_posix()}".lower()
    known = {r["pid"] for r in book.live()}
    adopted = []
    for pid, cmdline in ops.game_processes():
        if pid not in known and marker in (cmdline or "").replace("\\", "/").lower():
            book.add(pid, "game", GAME_IMAGE)
            adopted.append(pid)
    return adopted


# --- the real machine ------------------------------------------------------------------------------


def _quiet(cmd: list[str], timeout: float = 60.0) -> subprocess.CompletedProcess | None:
    kwargs: dict = dict(capture_output=True, text=True, timeout=timeout)
    if sys.platform == "win32":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        return subprocess.run(cmd, **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None


class SystemOps:  # pragma: no cover - the real machine; tests use a fake with the same methods
    """Everything the rig does to the machine. Read-only except ``launch``, ``start_child`` and
    ``kill`` (one recorded PID)."""

    def __init__(self, game_dir: Path = DEFAULT_GAME_DIR):
        self.game_dir = Path(game_dir)
        self._children: dict[int, subprocess.Popen] = {}
        from hoi4_harness.rival.safety import system_input_watch

        self._watch = system_input_watch()

    clock = staticmethod(time.monotonic)
    wall = staticmethod(time.time)
    sleep = staticmethod(time.sleep)

    def now(self) -> dt.datetime:
        return dt.datetime.now()

    def launch(self, user_dir: Path, extra: Sequence[str]) -> int | None:
        return native.launch_isolated(self.game_dir, user_dir, extra)

    def launch_hook(self, argv: list[str]) -> int | None:
        """``--isolation hook``: start the Frida helper (``docs_hook run``) through WMI, so it
        belongs to no console and outlives this process; it spawns the game. The helper's PID."""
        from hoi4_harness.campaign.restart import _ps_quote

        if sys.platform != "win32":
            return None
        command = subprocess.list2cmdline(argv)
        script = (f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
                  f"@{{CommandLine={_ps_quote(command)}; CurrentDirectory={_ps_quote(str(REPO / 'src'))}}}; "
                  "if ($r.ReturnValue -eq 0) { $r.ProcessId } else { exit 1 }")
        out = _quiet(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script])
        try:
            return int(out.stdout.strip()) if out is not None and out.returncode == 0 else None
        except ValueError:
            return None

    def launch_real(self, extra: Sequence[str]) -> int | None:
        """The live_setup fallback: the person's own folder (prepared and backed up first)."""
        from hoi4_harness.campaign.restart import wmi_launch

        return wmi_launch(self.game_dir, ["-gdpr-compliant", native.DEBUG_FLAG, *extra])

    @staticmethod
    def _tasklist_row(pid: int) -> tuple[bool, str | None]:
        """(whether tasklist ran, the image listed for ``pid`` or None)."""
        out = _quiet(["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"])
        if out is None or out.returncode != 0:
            return False, None
        for line in out.stdout.splitlines():
            if line.startswith('"'):
                cells = line.split('","')
                if len(cells) > 1 and cells[1].strip('"') == str(int(pid)):
                    return True, cells[0].strip('"')
        return True, None

    def image_of(self, pid: int) -> str | None:
        return self._tasklist_row(pid)[1]

    def exited(self, pid: int) -> bool | None:
        """True only when ``pid`` has certainly exited; None when that cannot be told.

        A child this rig started is asked through its Popen handle. For any other PID a
        tasklist that ran and listed no such process means exited; a tasklist that failed or
        timed out (a loaded machine) says nothing, unlike ``image_of``'s None (#321)."""
        proc = self._children.get(int(pid))
        if proc is not None:
            return proc.poll() is not None
        ran, image = self._tasklist_row(pid)
        return (image is None) if ran else None

    def kill(self, pid: int, tree: bool = False) -> bool:
        from hoi4_harness.campaign.restart import kill_pid

        if tree:
            out = _quiet(["taskkill", "/PID", str(int(pid)), "/T", "/F"], timeout=30)
            return out is not None and out.returncode == 0
        return kill_pid(pid)

    def created_at(self, pid: int) -> dt.datetime | None:
        """The process's creation time (local), or None."""
        out = _quiet(["powershell", "-NoProfile", "-Command",
                      f"(Get-Process -Id {int(pid)}).StartTime.ToString('yyyy-MM-ddTHH:mm:ss')"], timeout=30)
        if out is None or out.returncode != 0:
            return None
        try:
            return dt.datetime.fromisoformat(out.stdout.strip())
        except ValueError:
            return None

    def game_processes(self) -> list[tuple[int, str]]:
        script = ("Get-CimInstance Win32_Process -Filter \"name='hoi4.exe'\" | "
                  "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
        out = _quiet(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script])
        rows = []
        for line in (out.stdout if out else "").splitlines():
            pid, _, cmd = line.partition("\t")
            if pid.strip().isdigit():
                rows.append((int(pid), cmd))
        return rows

    def running_images(self, names: Iterable[str]) -> set[str]:
        found = set()
        for name in names:
            out = _quiet(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"])
            if out is None or out.returncode != 0:
                raise RuntimeError(f"cannot read the process list for {name}")
            if any(line.lower().startswith(f'"{name.lower()}"') for line in out.stdout.splitlines()):
                found.add(name)
        return found

    def idle_seconds(self) -> float | None:
        return self._watch.idle_seconds()

    def private_gb(self, pid: int) -> float | None:
        from hoi4_harness.campaign.watch import pid_private_bytes

        used = pid_private_bytes(pid)
        return None if used is None else used / 1024 ** 3

    def audio_sessions(self) -> list[dict] | None:
        return windows_audio_sessions()

    def disk_free_gb(self, path: Path) -> float:
        probe = Path(path)
        while not probe.exists():
            probe = probe.parent
        return shutil.disk_usage(probe).free / 1024 ** 3

    def start_child(self, argv: list[str], env: dict, cwd: Path, log: Path) -> int:
        log.parent.mkdir(parents=True, exist_ok=True)
        handle = log.open("ab")
        flags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen(argv, env=env, cwd=str(cwd), stdout=handle, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, creationflags=flags)
        self._children[proc.pid] = proc
        return proc.pid

    def windows_of(self, pid: int) -> list[int]:
        return windows_of_pid(pid)

    def capture(self, hwnd: int, allowed_pids: Iterable[int]) -> bytes:
        from hoi4_harness.adapters.screen import capture_window

        return capture_window(hwnd, allowed_pids=allowed_pids)

    def claude_check(self, timeout: float = 120.0, spend_cap_usd: float | None = None) -> tuple[bool, str]:
        exe = shutil.which("claude")
        if exe is None:
            return False, "claude CLI not on PATH"
        env = dict(os.environ)
        env.pop("ANTHROPIC_API_KEY", None)
        kwargs: dict = dict(capture_output=True, text=True, timeout=timeout, env=env,
                            stdin=subprocess.DEVNULL)
        if sys.platform == "win32":
            kwargs["creationflags"] = CREATE_NO_WINDOW
        try:
            cap = ["--max-budget-usd", f"{spend_cap_usd:g}"] if spend_cap_usd else []
            out = subprocess.run([exe, "-p", 'Reply with exactly {"ok": true}', "--output-format", "json",
                                  "--model", "haiku", "--max-turns", "1", "--setting-sources", "", *cap],
                                 **kwargs)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"{type(exc).__name__}"
        try:
            data = json.loads(out.stdout)
        except ValueError:
            return False, f"exit {out.returncode}, not JSON"
        ok = out.returncode == 0 and not data.get("is_error")
        return ok, f"exit {out.returncode}, {data.get('duration_ms', '?')} ms"


def windows_of_pid(pid: int) -> list[int]:  # pragma: no cover - needs Windows
    """Visible top-level windows owned by exactly ``pid``."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[int] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(int(hwnd))
        return True

    user32.EnumWindows(proto(visit), 0)
    return found


def windows_audio_sessions() -> list[dict] | None:  # pragma: no cover - needs Windows audio
    """Every audio session on the active render devices: ``{pid, state, volume, muted}``.
    Read-only (Core Audio: IMMDeviceEnumerator -> IAudioSessionManager2 -> sessions). None when
    the API cannot be reached. Measured 2026-12-16: 4 sessions read in 0.010 s."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("d1", ctypes.c_ulong), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort),
                    ("d4", ctypes.c_ubyte * 8)]

    def guid(text):
        g = GUID()
        ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
        return g

    def vcall(obj, index, argtypes, *args):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(table[index])(obj, *args)

    def release(obj):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)

    pp = ctypes.POINTER(ctypes.c_void_p)
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx(None, 0)
    held: list = []
    out: list[dict] = []
    try:
        enum = ctypes.c_void_p()
        if ole32.CoCreateInstance(ctypes.byref(guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")), None, 0x17,
                                  ctypes.byref(guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")),
                                  ctypes.byref(enum)) != 0:
            return None
        held.append(enum)
        devices = ctypes.c_void_p()
        if vcall(enum, 3, [ctypes.c_int, wintypes.DWORD, pp], 0, 1, ctypes.byref(devices)) != 0:
            return None
        held.append(devices)
        count = wintypes.UINT()
        vcall(devices, 3, [ctypes.POINTER(wintypes.UINT)], ctypes.byref(count))
        iid_manager = guid("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
        iid_control2 = guid("{bfb7ff88-7239-4fc9-8fa2-07c950be9c6d}")
        iid_volume = guid("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
        for i in range(count.value):
            device = ctypes.c_void_p()
            if vcall(devices, 4, [wintypes.UINT, pp], i, ctypes.byref(device)) != 0:
                continue
            held.append(device)
            manager = ctypes.c_void_p()
            if vcall(device, 3, [ctypes.POINTER(GUID), wintypes.DWORD, ctypes.c_void_p, pp],
                     ctypes.byref(iid_manager), 0x17, None, ctypes.byref(manager)) != 0:
                continue
            held.append(manager)
            sessions = ctypes.c_void_p()
            if vcall(manager, 5, [pp], ctypes.byref(sessions)) != 0:
                continue
            held.append(sessions)
            n = ctypes.c_int()
            vcall(sessions, 3, [ctypes.POINTER(ctypes.c_int)], ctypes.byref(n))
            for k in range(n.value):
                control = ctypes.c_void_p()
                if vcall(sessions, 4, [ctypes.c_int, pp], k, ctypes.byref(control)) != 0:
                    continue
                held.append(control)
                state, pid = ctypes.c_int(), wintypes.DWORD()
                vcall(control, 3, [ctypes.POINTER(ctypes.c_int)], ctypes.byref(state))
                control2 = ctypes.c_void_p()
                if vcall(control, 0, [ctypes.POINTER(GUID), pp], ctypes.byref(iid_control2),
                         ctypes.byref(control2)) == 0:
                    held.append(control2)
                    vcall(control2, 14, [ctypes.POINTER(wintypes.DWORD)], ctypes.byref(pid))
                volume, level, muted = ctypes.c_void_p(), ctypes.c_float(-1.0), wintypes.BOOL()
                if vcall(control, 0, [ctypes.POINTER(GUID), pp], ctypes.byref(iid_volume),
                         ctypes.byref(volume)) == 0:
                    held.append(volume)
                    vcall(volume, 4, [ctypes.POINTER(ctypes.c_float)], ctypes.byref(level))
                    vcall(volume, 6, [ctypes.POINTER(wintypes.BOOL)], ctypes.byref(muted))
                out.append({"pid": int(pid.value), "state": int(state.value),
                            "volume": round(float(level.value), 3), "muted": bool(muted.value)})
        return out
    except OSError:
        return None
    finally:
        for obj in reversed(held):
            with contextlib.suppress(OSError):
                release(obj)
        ole32.CoUninitialize()


# --- game.log --------------------------------------------------------------------------------------

_STAMP = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]\[(\d+)\.(\d+)\.(\d+)\.(\d+)\]: ?(.*)$")
_DAYS_BEFORE = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)


@dataclass(frozen=True)
class LogLine:
    wall: int            # seconds since midnight, from the [hh:mm:ss] stamp
    game: tuple          # (year, month, day, hour)
    body: str

    @property
    def game_hours(self) -> int:
        return game_hours(*self.game)

    def field(self, key: str) -> str | None:
        found = re.search(rf"\|{re.escape(key)}=([^|]*)", self.body)
        return found.group(1) if found else None


def game_hours(year: int, month: int, day: int, hour: int = 0) -> int:
    """Hours since 0.1.1 on the game's calendar (365 days a year, no leap years)."""
    return ((year * 365 + _DAYS_BEFORE[max(1, min(12, month)) - 1] + day - 1) * 24) + hour


def parse_line(text: str) -> LogLine | None:
    found = _STAMP.match(text.rstrip("\r\n"))
    if not found:
        return None
    h, mi, s, y, mo, d, hr, body = found.groups()
    return LogLine(int(h) * 3600 + int(mi) * 60 + int(s), (int(y), int(mo), int(d), int(hr)), body)


class LogTail:
    """New stamped lines since the last read; a truncated (restarted) log is read from the top."""

    def __init__(self, path: Path, from_end: bool = False):
        self.path = Path(path)
        self.offset = 0
        if from_end:
            with contextlib.suppress(OSError):
                self.offset = self.path.stat().st_size

    def read(self) -> list[LogLine]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self.offset:
            self.offset = 0
        with self.path.open("rb") as handle:
            handle.seek(self.offset)
            data = handle.read()
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self.offset += cut + 1
        out = []
        for raw in data[: cut + 1].decode("utf-8", errors="replace").splitlines():
            line = parse_line(raw)
            if line is not None:
                out.append(line)
        return out


def read_lines(path: Path) -> list[LogLine]:
    return LogTail(path).read()


# --- building the rig folder --------------------------------------------------------------------------


def set_key(text: str, key: str, value: str, *, top_level: bool = True) -> str:
    """``key=value`` in a Paradox settings text: replaced where it is, appended (top level) if not.
    ``top_level`` matches only unindented lines (``master_volume``, ``autosave``); otherwise the
    first occurrence anywhere (``fullScreen`` sits inside ``graphics={}``)."""
    lead = r"^" if top_level else r"^[ \t]*"
    pattern = re.compile(rf"(?m)({lead}{re.escape(key)}[ \t]*=[ \t]*)(\"[^\"\r\n]*\"|[^\s\r\n]+)")
    if pattern.search(text):
        return pattern.sub(lambda m: m.group(1) + value, text, count=1)
    eol = "\r\n" if "\r\n" in text else "\n"
    return text + ("" if not text or text.endswith(("\n", "\r")) else eol) + f"{key}={value}{eol}"


def get_key(text: str, key: str) -> str | None:
    found = re.search(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=[ \t]*(\"[^\"\r\n]*\"|[^\s\r\n]+)", text or "")
    return found.group(1).strip('"') if found else None


def rig_settings(real_text: str | None, *, autosave: str = "DAILY", nosound: bool = False) -> str:
    """The rig's settings.txt: the person's own (for their graphics and keys), plus volume 0,
    text saves, the chosen autosave interval and a window."""
    if autosave not in AUTOSAVE_CHOICES:
        raise ValueError(f"autosave must be one of {AUTOSAVE_CHOICES}")
    text = real_text or ""
    text = set_key(text, "master_volume", "0.000000")
    # Which of the two the game applies under -debug_mode is not measured: both go to 0.
    text = set_key(text, "dev_master_volume", "0.000000")
    text = set_key(text, "save_as_binary", "no")
    text = set_key(text, "autosave", f'"{autosave}"')
    if get_key(text, "fullScreen") is not None:
        text = set_key(text, "fullScreen", "no", top_level=False)
    if nosound:
        text = set_key(text, "nosound", "yes")
    return text


_DISPLAY = re.compile(r'("display_mode"\s*=\s*\{\s*value\s*=\s*)"[^"]*"')
_RENDERER = re.compile(r'("renderer"\s*=\s*\{\s*value\s*=\s*)"[^"]*"')
PDX_MINIMAL = ('"Graphics"={\n\t"display_mode"={\n\t\tvalue="windowed"\n\t\tversion=0\n\t}\n'
               '\t"renderer"={\n\t\tvalue="dx11"\n\t\tversion=0\n\t}\n}\n')


def rig_pdx_settings(real_text: str | None) -> str:
    if not real_text or not _RENDERER.search(real_text):
        return PDX_MINIMAL
    text = _RENDERER.sub(lambda m: m.group(1) + '"dx11"', real_text, count=1)
    return _DISPLAY.sub(lambda m: m.group(1) + '"windowed"', text, count=1)


def volume_is_zero(settings_text: str | None) -> bool:
    """master_volume is 0, and dev_master_volume (the -debug_mode one, when present) too."""
    try:
        if float(get_key(settings_text or "", "master_volume") or "nan") != 0.0:
            return False
        dev = get_key(settings_text or "", "dev_master_volume")
        return dev is None or float(dev) == 0.0
    except ValueError:
        return False


def loud_sessions(sessions: Sequence[dict] | None) -> list[dict]:
    """The game's audio sessions that could make a sound: not muted and volume above 0."""
    out = []
    for x in sessions or []:
        try:
            volume = float(x.get("volume", 1.0))
        except (TypeError, ValueError):
            volume = 1.0
        if not x.get("muted") and volume > 0:
            out.append(x)
    return out


def build_rig(rig: Rig, *, real_user: Path, repo_mod: Path, saves: Sequence[Path],
              autosave: str = "DAILY", nosound: bool = False) -> dict:
    """Make ``<rig>/hoi4user``: llm_bridge only, volume 0, text saves, a window, dx11, the start
    saves and a continue_game.json naming the first. Reads the person's settings; writes only
    inside the rig."""
    if rig.fallback:
        raise ValueError("build_rig never writes the person's own folder")
    if not saves:
        raise ValueError("no start save")
    for save in saves:
        head = save_header(Path(save))
        if head.get("ironman"):
            raise ValueError(f"{Path(save).name} is an ironman save: the rig refuses it")
        if not head.get("text"):
            raise ValueError(f"{Path(save).name} is not a text save (HOI4txt)")
    user = rig.user
    (user / "mod").mkdir(parents=True, exist_ok=True)
    (user / "save games").mkdir(parents=True, exist_ok=True)
    rig.home.mkdir(parents=True, exist_ok=True)
    installed = user / "mod" / "llm_bridge"
    if installed.exists():
        shutil.rmtree(installed)
    shutil.copytree(Path(repo_mod) / "llm_bridge", installed)
    shutil.copyfile(Path(repo_mod) / "llm_bridge.mod", user / "mod" / "llm_bridge.mod")
    (user / "dlc_load.json").write_text(
        json.dumps({"enabled_mods": [MOD_ENTRY], "disabled_dlcs": []}, indent=4) + "\n", encoding="utf-8")

    def read(name):
        try:
            return (Path(real_user) / name).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    settings = rig_settings(read("settings.txt"), autosave=autosave, nosound=nosound)
    (user / "settings.txt").write_bytes(settings.encode("utf-8"))
    (user / "pdx_settings.txt").write_bytes(rig_pdx_settings(read("pdx_settings.txt")).encode("utf-8"))
    copied = []
    pristine = rig.root / START_SAVES
    pristine.mkdir(parents=True, exist_ok=True)
    for save in saves:
        target = user / "save games" / Path(save).name
        shutil.copyfile(save, target)
        shutil.copyfile(save, pristine / target.name)       # restore_start_save's source
        copied.append(target.name)
    write_continue(user, copied[0])
    manifest = {"built": dt.datetime.now().isoformat(timespec="seconds"), "saves": copied,
                "start_save": copied[0],
                "start_date": save_header(user / "save games" / copied[0]).get("date"),
                "autosave": autosave, "nosound": nosound,
                "mod_files": sum(1 for p in installed.rglob("*") if p.is_file())}
    if rig.isolation == "hook":
        manifest["docs_junction"] = str(docs_hook.ensure_docs(rig.docs, user))
    _write_json(rig.root / "rig.json", manifest)
    return manifest


#: ``<rig>/start-saves``: the start saves as built, untouched by any launch.
START_SAVES = "start-saves"


def restore_start_save(rig: Rig) -> str | None:
    """Put the start save back as it was built, and point continue_game.json at it. The probes
    run the game (P4 a week at speed 5) and are killed at any moment, and the start save is the
    autosave the game rewrites: the night must not load what a probe left (12-17 review).
    Returns the save's name, or None when the rig has no pristine copy."""
    manifest = _load(rig.root / "rig.json")
    name = manifest.get("start_save")
    source = rig.root / START_SAVES / str(name or "")
    if not name or not source.is_file():
        return None
    target = rig.user / "save games" / name
    shutil.copyfile(source, target)
    write_continue(rig.user, name)
    return name


def write_continue(user: Path, save_name: str) -> None:
    """``continue_game.json`` naming ``save_name`` (what ``-continuelastsave`` most likely reads;
    probe P2 is the check)."""
    stem = Path(save_name).stem
    _write_json(Path(user) / "continue_game.json",
                {"title": stem, "desc": "", "date": time.strftime("%a %b %d %H:%M:%S %Y\n"),
                 "filename": save_name, "is_remote": False})


def mod_matches(repo_mod: Path, installed: Path) -> list[str]:
    """Files that differ between the repo mod and the rig's copy (line endings ignored)."""

    def tree(root):
        return {p.relative_to(root).as_posix(): p.read_bytes().replace(b"\r\n", b"\n")
                for p in sorted(root.rglob("*")) if p.is_file()}

    want, have = tree(Path(repo_mod) / "llm_bridge"), tree(installed) if installed.is_dir() else {}
    return sorted(k for k in set(want) | set(have) if want.get(k) != have.get(k))


# --- Phase 0: preflight ------------------------------------------------------------------------------


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


def _snapshot_taken(guard: RealFilesGuard) -> str:
    try:
        return json.loads(guard.record.read_text(encoding="utf-8")).get("taken", "?")
    except (OSError, ValueError):
        return "?"


def wait_for_idle(ops, need_s: float, until: dt.datetime | None, poll_s: float = 60.0,
                  log: Callable[[str], None] = print) -> tuple[bool, float | None]:
    """Block until the person has been idle ``need_s``; False if ``until`` passes first. An idle
    clock the OS will not report counts as not idle."""
    said = False
    while True:
        idle = ops.idle_seconds()
        if idle is not None and idle >= need_s:
            return True, idle
        if until is not None and ops.now() >= until:
            return False, idle
        if not said:
            log(f"rig: waiting for {need_s:.0f} s of no input (now {idle})")
            said = True
        ops.sleep(poll_s)


def preflight(rig: Rig, ops, *, real_user: Path, need_idle_s: float = IDLE_NEEDED_S,
              idle_until: dt.datetime | None = None, check_claude: bool = True,
              spend_cap_usd: float | None = None, min_disk_gb: float = DISK_NEEDED_GB,
              game_dir: Path | None = None, isolation: str = "userdir",
              log: Callable[[str], None] = print) -> list[Check]:
    """Phase 0. Writes only inside the rig (the hash record and copies), except to undo a swap of
    the install's launcher-settings.json that a crashed run left behind."""
    checks: list[Check] = []
    try:
        running = ops.running_images((GAME_IMAGE, *LAUNCHER_IMAGES))
        checks.append(Check("no_game_or_launcher", not running,
                            f"running: {sorted(running)}" if running else "none running"))
    except RuntimeError as exc:
        checks.append(Check("no_game_or_launcher", False, str(exc)))
    if game_dir is not None:
        try:
            ok, detail = recover_stale_swap(game_dir, rig, ops, log=log)
        except (OSError, RuntimeError) as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        checks.append(Check("install_swap_stale", ok, detail))
    if isolation == "hook":
        found = importlib.util.find_spec("frida") is not None
        checks.append(Check("hook_frida", found, "frida importable: the game's Documents folder is "
                            "answered by the hook (docs_hook.py)" if found else
                            "frida is not installed (pip install frida): --isolation hook cannot run"))
        try:
            docs_hook.check_docs_path(rig.docs)
            checks.append(Check("hook_docs_path", True, f"{rig.docs} (junction to {rig.user} at launch)"))
        except docs_hook.HookError as exc:
            checks.append(Check("hook_docs_path", False, str(exc)))
    if isolation == "install-json":
        if game_dir is None:
            checks.append(Check("install_settings_snapshot", False,
                                "no game folder known: install-json isolation has nothing to swap"))
        else:
            try:
                sha = InstallSwap(game_dir, rig).snapshot()
                checks.append(Check("install_settings_snapshot", True,
                                    f"{LAUNCHER_SETTINGS}={sha[:12]}, gameDataPath the default; swapped "
                                    "for the night, must equal this after teardown"))
            except (OSError, InstallSwapRefused) as exc:
                checks.append(Check("install_settings_snapshot", False, str(exc)))
    ok, idle = wait_for_idle(ops, need_idle_s, idle_until, log=log)
    checks.append(Check("person_idle", ok, f"idle {idle} s, need {need_idle_s:.0f}"))
    free = ops.disk_free_gb(rig.root)
    checks.append(Check("disk_free", free >= min_disk_gb,
                        f"{free:.1f} GB free, need {min_disk_gb:g} (--min-disk-gb)"))
    if check_claude:
        good, detail = ops.claude_check(spend_cap_usd=spend_cap_usd)
        checks.append(Check("claude_cli_json", good,
                            detail + (" with --max-budget-usd" if spend_cap_usd else "")))
    # Named for what it proves: a cap was GIVEN. It reaches the responders as SPEND_CAP_ENV, and
    # the harness's claude clients enforce it there (spend.py: one ledger in the rig's home).
    checks.append(Check("spend_cap_given", bool(spend_cap_usd and spend_cap_usd > 0),
                        f"cap {spend_cap_usd} USD, passed to responders as {SPEND_CAP_ENV}; enforced "
                        "by the harness's claude clients (spend.jsonl in the rig's harness home)"
                        if spend_cap_usd else "no --spend-cap-usd given"))
    guard = RealFilesGuard(real_user, rig)
    state = rig.read_state()
    if guard.record.is_file() and state.get("launched_since_snapshot") and not state.get("clean_teardown"):
        # The rig launched the game since this snapshot and no teardown has verified the files
        # since: the files on disk may be the rig's changes, so neither keep a stale snapshot
        # silently nor take a new one. The operator runs teardown and reads its report first.
        checks.append(Check("real_files_snapshot", False,
                            f"the rig launched the game after the snapshot of {_snapshot_taken(guard)} and "
                            "no teardown has verified the real files since: run `overnight.py teardown`, "
                            "read report.md, then preflight again"))
    else:
        try:
            # A fresh snapshot for every run: an old one would 'restore' files the person changed
            # since (the launcher rewrites its database whenever it opens).
            hashes = guard.snapshot(replace=True)
            rig.write_state(clean_teardown=False, launched_since_snapshot=False)
            checks.append(Check("real_files_snapshot", True,
                                ", ".join(f"{k}={(v or 'absent')[:12]}" for k, v in hashes.items())))
        except (OSError, RuntimeError) as exc:
            checks.append(Check("real_files_snapshot", False, f"{type(exc).__name__}: {exc}"))
    real_dlc = Path(real_user) / "dlc_load.json"
    with contextlib.suppress(OSError, ValueError):
        mods = json.loads(real_dlc.read_text(encoding="utf-8-sig")).get("enabled_mods", [])
        checks.append(Check("real_playset_not_modded", MOD_ENTRY not in mods,
                            "llm_bridge is enabled in the real playset: restore it first"
                            if MOD_ENTRY in mods else f"{len(mods)} mods, no llm_bridge"))
    return checks


# --- Phase P: launch-option probes ----------------------------------------------------------------


@dataclass
class ProbeResult:
    probe: str
    result: str                  # PASS | FAIL | INCONCLUSIVE | SKIP | ERROR
    reason: str
    args: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    started: str = ""
    seconds: float = 0.0

    def to_json(self) -> dict:
        return asdict(self)


PROBES = {
    "p1": ("the rig's user folder isolates (hook, install-json swap or -userdir)", []),
    "p2": ("-continuelastsave loads the save with no input", ["-continuelastsave"]),
    "p3": ("-hands_off (or -human_ai) makes the player country AI", ["-continuelastsave", "-hands_off"]),
    "p4": ("-start_speed= (or -auto_run=) runs the clock with no input",
           ["-continuelastsave", "-start_speed=5"]),
    "p5": ("-start_tag=SOV starts a new game as SOV", ["-start_tag=SOV"]),
    "p6": ("nosound: the game opens no audio session", ["-continuelastsave", "-nosound"]),
    "p7": ("GUI and loc hot reload (Track 4's scripts/probe_gui_reload.py)", ["-continuelastsave"]),
}


class _GameRun:
    """One launch inside a probe or phase: start, adopt, and in ``close`` kill by PID."""

    def __init__(self, rig: Rig, ops, book: PidBook, args: list[str], *, real: bool = False):
        self.rig, self.ops, self.book, self.args, self.real = rig, ops, book, args, real
        self.pid: int | None = None
        self.launched_wall = 0.0
        #: ``--isolation hook``: the helper's report (docs_hook.Status) and why a launch was refused.
        self.hook: dict = {}
        self.refused: str | None = None

    @property
    def hooked(self) -> bool:
        return not self.real and self.rig.isolation == "hook"

    def start(self) -> int | None:
        self.launched_wall = self.ops.wall()
        self.launched_at = self.ops.clock()
        self.before = {pid for pid, _ in self.ops.game_processes()}
        if self.hooked:
            return self._start_hooked()
        self.pid = self.ops.launch_real(self.args) if self.real else self.ops.launch(self.rig.user, self.args)
        if self.pid:
            self.book.add(self.pid, "game", GAME_IMAGE)
        return self.pid

    def _start_hooked(self) -> int | None:
        """The helper spawns the game under the hook. Refused (the game killed at once, then the
        helper) unless the helper reports a rewrite of CSIDL_PERSONAL within HOOK_REWRITE_S."""
        docs_hook.ensure_docs(self.rig.docs, self.rig.user)
        args = native.isolated_args(self.rig.user, self.args)
        if "-nosound" not in args:
            args.append("-nosound")
        self.args_used = args
        status = self.rig.hook_dir / f"status-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        status.parent.mkdir(parents=True, exist_ok=True)
        self.status_path = status
        python = docs_hook.helper_python(sys.executable)
        # src: the helper imports this checkout, not an installed copy of another one.
        argv = docs_hook.helper_argv(python, docs=self.rig.docs, status=status,
                                     game_dir=getattr(self.ops, "game_dir", DEFAULT_GAME_DIR), args=args,
                                     src=REPO / "src")
        helper = self.ops.launch_hook(argv)
        if not helper:
            self.refused = "Windows did not start the hook helper"
            return None
        # The image Windows reports (a venv's pythonw.exe redirector starts the base one).
        self.book.add(helper, HOOK_ROLE, self.ops.image_of(helper) or python.name)
        got = docs_hook.wait_for_rewrite(status, clock=self.ops.clock, sleep=self.ops.sleep,
                                         timeout_s=HOOK_REWRITE_S)
        if got.game_pid:
            self.book.add(int(got.game_pid), "game", GAME_IMAGE)
        self.hook = got.to_json() | {"status_file": str(status), "helper_pid": helper}
        if not got.rewrites:
            why = "; ".join(got.errors) or ("the helper killed the game: no rewrite"
                                            if got.killed_no_rewrite else "no rewrite reported")
            self.refused = (f"the hook did not report a Documents rewrite within {HOOK_REWRITE_S:.0f} s "
                            f"({why}): the game was killed")
            self.hook["kill"] = kill_in_order(self.book, self.ops, first=["game"])
            return None
        self.pid = int(got.game_pid)
        return self.pid

    def adopt(self) -> list[int]:
        if not self.real:
            return adopt_game_pids(self.book, self.ops, self.rig.user)
        # Fallback: no -userdir to recognise it by. Only a hoi4.exe that was not running before
        # this launch, seen within 120 s of it, is ours; the probe refused to start while any ran.
        if self.ops.clock() - self.launched_at > 120:
            return []
        known = {r["pid"] for r in self.book.live()}
        adopted = [pid for pid, _ in self.ops.game_processes() if pid not in self.before and pid not in known]
        for pid in adopted:
            self.book.add(pid, "game", GAME_IMAGE)
        return adopted

    def pids(self) -> list[int]:
        return [r["pid"] for r in self.book.live("game")]

    def alive(self) -> bool:
        return any(self.ops.image_of(pid) is not None for pid in self.pids())

    def close(self) -> dict:
        if self.hooked:
            return kill_in_order(self.book, self.ops, first=["game"])
        return self.book.kill_all(self.ops, roles=["game"])


def _wait(ops, cap_s: float, poll_s: float, done: Callable[[], object]) -> object:
    start = ops.clock()
    while True:
        value = done()
        if value:
            return value
        if ops.clock() - start >= cap_s:
            return None
        ops.sleep(poll_s)


def run_probe(name: str, rig: Rig, ops, *, real_user: Path, cap_s: float = PROBE_CAP_S,
              poll_s: float = 5.0, need_idle_s: float = IDLE_NEEDED_S, variant: str | None = None,
              p7_script: Path | None = None, log: Callable[[str], None] = print) -> ProbeResult:
    """One probe, from launch to kill. The real files are compared before and after; a change
    is a FAIL whatever the probe saw, and is put back. In the fallback (``rig.fallback``) the
    prepared playset files are expected to differ, so only launcher-v2.sqlite is guarded here;
    the teardown restores the rest with the recorded backup."""
    name = name.lower()
    if name not in PROBES:
        raise ValueError(f"unknown probe {name!r}; one of {sorted(PROBES)}")
    started = dt.datetime.now().isoformat(timespec="seconds")
    t0 = ops.clock()
    args = list(PROBES[name][1])
    if variant:
        args = _variant_args(name, variant, args)
    result = ProbeResult(name.upper(), "ERROR", "not run", args, {}, started)
    guard = RealFilesGuard(real_user, rig, LAUNCHER_DB if rig.fallback else REAL_TRACKED)
    if not guard.record.is_file():
        result.reason = "no Phase 0 snapshot of the real files: run `overnight.py preflight` first"
        return result
    if rig.fallback and name == "p1":
        result.result, result.reason = "SKIP", "P1 is the -userdir probe; the fallback has no -userdir"
        return result
    if not rig.fallback and name != "p1":
        p1 = (_load(rig.options).get("P1") or {}).get("result")
        if p1 != "PASS":
            # Without a P1 PASS, -userdir is not known to isolate: a launch "in the rig" runs in
            # the person's own folder, loads their last save and can autosave over it (12-17).
            result.result = "SKIP"
            result.reason = (f"P1 has no PASS in this rig (recorded: {p1 or 'nothing'}): a launch "
                             "would run in the person's own user folder")
            return result
    if not (rig.user / "dlc_load.json").is_file():
        result.reason = "no rig folder: run `overnight.py build` first"
        return result
    if not rig.fallback and swap_problem(rig):
        result.reason = swap_problem(rig)
        return result
    if name == "p7" and not (p7_script or REPO / "scripts" / "probe_gui_reload.py").is_file():
        result.result, result.reason = "SKIP", "Track 4's scripts/probe_gui_reload.py is not in this tree"
        return result
    try:
        if ops.running_images((GAME_IMAGE,)):
            result.reason = "a hoi4.exe is already running: refusing to start a second"
            return result
    except RuntimeError as exc:
        result.reason = str(exc)
        return result
    idle = ops.idle_seconds()
    if idle is None or idle < need_idle_s:
        result.reason = f"the person is not idle ({idle} s < {need_idle_s:.0f} s): not launching"
        return result
    outside = guard.changed()
    if outside:
        result.reason = (f"the real files changed since the Phase 0 snapshot of {_snapshot_taken(guard)}, "
                         f"before this probe launched anything ({outside}): those are the person's changes, "
                         "left alone; run `overnight.py preflight` again for a fresh snapshot")
        return result
    real_log = Path(real_user) / "logs" / "game.log"
    real_log_mtime = _mtime(real_log)
    real_system_log = Path(real_user) / "logs" / "system.log"
    real_system_mtime = _mtime(real_system_log)
    autosave_was = None
    if not rig.fallback:
        # A probe's game must not rewrite the start save (it is killed at any moment).
        autosave_was = get_key(_read_text(rig.user / "settings.txt") or "", "autosave")
        _set_rig_setting(rig, "autosave", '"NEVER"')
    p7_mod = rig.user / "mod" / "llm_bridge"
    if name == "p7":
        prepared = _quiet([sys.executable, str(p7_script or REPO / "scripts" / "probe_gui_reload.py"),
                           "prepare", "--mod-dir", str(p7_mod)], timeout=120)
        if prepared is None or prepared.returncode != 0:
            result.reason = "probe_gui_reload.py prepare failed"
            if autosave_was is not None:
                _set_rig_setting(rig, "autosave", f'"{autosave_was}"')
            return result
    if name == "p6" and not rig.fallback:
        _set_rig_setting(rig, "nosound", "yes" if variant != "arg" else None)
    if name == "p6" and rig.fallback:
        args = [a for a in args if a != "-nosound"] + ["-nosound"]      # never edit the real settings
    book = PidBook(rig.pids)
    game = _GameRun(rig, ops, book, args, real=rig.fallback)
    rig.write_state(launched_since_snapshot=True)
    try:
        if not game.start():
            result.reason = game.refused or "Windows did not start hoi4.exe"
            return result
        log(f"rig: {name.upper()} launched pid {game.pid} with {' '.join(args) or '(userdir only)'}"
            + (f" under the hook (helper pid {game.hook.get('helper_pid')}, "
               f"{game.hook.get('rewrites')} rewrite(s))" if game.hooked else ""))
        verdict = _PROBE_CHECKS[name](rig, ops, game, cap_s, poll_s, real_log, real_log_mtime,
                                      p7_script=p7_script)
        result.result, result.reason, result.evidence = verdict
    except Exception as exc:  # noqa: BLE001 - a probe that broke is an ERROR, and teardown still runs
        result.result, result.reason = "ERROR", f"{type(exc).__name__}: {exc}"
    finally:
        result.evidence["kill"] = game.close()
        if game.hooked:
            result.evidence["isolation"] = "hook"
            result.evidence["hook"] = game.hook
            status = getattr(game, "status_path", None)
            if status is not None:
                # After the kill: the helper's last rows (detached, exit) are in.
                final = docs_hook.summarize(docs_hook.read_events(status))
                result.evidence["hook"].update(rewrites=final.rewrites, calls=final.calls,
                                               unhandled=final.unhandled, exited=final.exited)
        settings = _read_text(rig.user / "settings.txt")
        result.evidence["volume_zero_after"] = volume_is_zero(settings)
        if name == "p6" and not rig.fallback:
            _set_rig_setting(rig, "nosound", None)
        if autosave_was is not None:
            _set_rig_setting(rig, "autosave", f'"{autosave_was}"')
        if name == "p7":
            _quiet([sys.executable, str(p7_script or REPO / "scripts" / "probe_gui_reload.py"),
                    "clean", "--mod-dir", str(p7_mod)], timeout=120)
        guarded = guard.verify_and_restore()
        result.evidence["real_files"] = guarded
        if not rig.fallback:
            result.evidence["real_game_log_mtime_unchanged"] = _mtime(real_log) == real_log_mtime
            result.evidence["real_system_log_mtime_unchanged"] = _mtime(real_system_log) == real_system_mtime
            if not result.evidence["real_system_log_mtime_unchanged"] and result.result == "PASS":
                result.result = "FAIL"
                result.reason = "the real logs/system.log changed: the game wrote the person's folder"
        if not guarded["unchanged"]:
            result.result = "FAIL"
            result.reason = (f"the real playset changed ({guarded['changed']}); "
                             f"restored: {guarded['restored']}")
        if result.evidence["kill"]["still_running"]:
            result.result = "FAIL"
            result.reason += f"; still running after kill: {result.evidence['kill']['still_running']}"
        result.seconds = round(ops.clock() - t0, 1)
        record_probe(rig, result)
    return result


def _variant_args(name: str, variant: str, args: list[str]) -> list[str]:
    table = {("p3", "human_ai"): ["-continuelastsave", "-human_ai"],
             ("p3", "hands_off"): ["-continuelastsave", "-hands_off"],
             ("p4", "auto_run"): ["-continuelastsave", "-auto_run=1"],
             ("p4", "start_speed"): ["-continuelastsave", "-start_speed=5"],
             ("p5", "hands_off"): ["-start_tag=SOV", "-hands_off"],
             ("p6", "setting"): ["-continuelastsave"],
             ("p6", "arg"): ["-continuelastsave", "-nosound"]}
    if (name, variant) not in table:
        raise ValueError(f"no variant {variant!r} for {name}")
    return table[(name, variant)]


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _read_text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return None


def _set_rig_setting(rig: Rig, key: str, value: str | None) -> None:
    """Set (or, with None, drop) a top-level key in the RIG's settings.txt only."""
    path = rig.user / "settings.txt"
    text = _read_text(path) or ""
    if value is None:
        text = re.sub(rf"(?m)^{re.escape(key)}[ \t]*=[^\r\n]*(\r?\n)?", "", text)
    else:
        text = set_key(text, key, value)
    path.write_bytes(text.encode("utf-8"))


def record_probe(rig: Rig, result: ProbeResult) -> None:
    data = {}
    with contextlib.suppress(OSError, ValueError):
        data = json.loads(rig.options.read_text(encoding="utf-8"))
    key = result.probe + (f"-{'-'.join(a.lstrip('-') for a in result.args[1:])}" if result.probe in (
        "P3", "P4", "P5", "P6") and len(result.args) > 1 else "")
    data[key] = result.to_json()
    _write_json(rig.options, data)


def _rig_log_ready(rig: Rig, game: _GameRun) -> bool:
    stamp = _mtime(rig.game_log)
    return stamp is not None and stamp / 1e9 >= game.launched_wall - 2


def _p1(rig, ops, game, cap_s, poll_s, real_log, real_mtime, **_):
    appeared = _wait(ops, cap_s, poll_s, lambda: (game.adopt() or True) and _rig_log_ready(rig, game))
    unchanged = _mtime(real_log) == real_mtime
    evidence = {"rig_game_log": str(rig.game_log), "rig_log_appeared": bool(appeared),
                "real_game_log_mtime_unchanged": unchanged, "game_pids": game.pids()}
    if appeared and unchanged:
        return "PASS", "the rig's game.log appeared and the real one was not touched", evidence
    if not appeared:
        return "FAIL", f"no fresh game.log under the rig within {cap_s:.0f} s", evidence
    return "FAIL", "the real game.log changed: the rig's user folder was not used", evidence


def _boot_lines(rig: Rig, game: _GameRun) -> list[LogLine]:
    if not _rig_log_ready(rig, game):
        return []
    return boot_marks(read_lines(rig.game_log))


def boot_marks(lines: Sequence[LogLine]) -> list[LogLine]:
    """The lines that say a game is running: the LLMB boot lines, and where a country has none,
    its first state line. on_startup prints the boot line on a new game only: the 12-16 game.log
    (one session from a 1936 save, 4 reloads) holds none, so a save loaded by -continuelastsave
    or a relaunch is told by its first daily state line (12-17 review)."""
    boots = [line for line in lines if line.body.startswith("LLMB|v5|boot|")]
    have = {line.field("tag") for line in boots}
    for line in lines:
        if line.body.startswith("LLMB|v5|state|") and line.field("tag") not in have:
            have.add(line.field("tag"))
            boots.append(line)
    return sorted(boots, key=lambda line: line.game_hours)


def _start_save(rig: Rig) -> Path | None:
    with contextlib.suppress(OSError, ValueError):
        name = json.loads((rig.user / "continue_game.json").read_text(encoding="utf-8"))["filename"]
        return rig.user / "save games" / name
    return None


def _p2(rig, ops, game, cap_s, poll_s, *_a, **_k):
    save = _start_save(rig)
    want = save_header(save).get("date") if save else None
    if want is None:
        return "ERROR", "the rig's continue_game.json does not name a readable save", {}
    boots = _wait(ops, min(cap_s, 300.0), poll_s, lambda: (game.adopt() or True) and _boot_lines(rig, game))
    evidence = {"save_date": ".".join(map(str, want[:3])), "boot_lines": len(boots or []),
                "boot_dates": sorted({".".join(map(str, b.game[:3])) for b in boots or []})}
    if not boots:
        return "FAIL", "no LLMB boot or state line within 300 s: the save did not load by itself", evidence
    # A boot line carries the save's day; a first state line (a load prints no boot line) the
    # save's day or the next.
    want_h = game_hours(*want[:3])
    if any(0 <= game_hours(*b.game[:3]) - want_h <= 24 for b in boots):
        return "PASS", "the first line after the load carries the save's date, with no input sent", evidence
    return "FAIL", "a game booted, but not at the save's date", evidence


def _p3(rig, ops, game, cap_s, poll_s, *_a, **_k):
    save = _start_save(rig)
    player = save_player_tag(save) if save else None       # compared, never printed

    def states():
        if not _rig_log_ready(rig, game):
            return []
        game.adopt()
        return [line for line in read_lines(rig.game_log)
                if line.body.startswith("LLMB|v5|state|") and line.field("tag") == player]

    found = _wait(ops, min(cap_s, 300.0), poll_s, states)
    ai = sorted({line.field("ai") for line in found or []})
    evidence = {"player_state_lines": len(found or []), "ai_values": ai}
    if not found:
        return ("INCONCLUSIVE", "no state line for the save's player country: either it went AI with no "
                "llmb_harness flag (the mod then stays silent for it) or the save did not load", evidence)
    if "1" in ai:
        return "PASS", "the save's player country reads ai=1", evidence
    return "FAIL", "the save's player country still reads ai=0", evidence


def after_load(lines: Sequence[LogLine], save_hours: int | None = None) -> list[LogLine]:
    """The lines from the loaded game on: from the first LLMB boot line, else from the first line
    at or after the save's date. The main menu writes history lines stamped 1936.01.01.12 before
    any save loads; measured from those, a paused 1941 game looks like five years of progress."""
    for i, line in enumerate(lines):
        if line.body.startswith("LLMB|v5|boot|"):
            return list(lines[i:])
    if save_hours is not None:
        for i, line in enumerate(lines):
            if line.game_hours >= save_hours:
                return list(lines[i:])
    return []


def _p4(rig, ops, game, cap_s, poll_s, *_a, **_k):
    seen: list[LogLine] = []
    tail = LogTail(rig.game_log)
    save = _start_save(rig)
    date = save_header(save).get("date") if save else None
    save_hours = game_hours(*date) if date else None

    def advanced():
        game.adopt()
        if _rig_log_ready(rig, game):
            seen.extend(tail.read())
        run = after_load(seen, save_hours)
        return len(run) >= 2 and run[-1].game_hours - run[0].game_hours >= 24 * 7

    _wait(ops, cap_s, poll_s, advanced)
    run = after_load(seen, save_hours)
    if len(run) < 2:
        return ("FAIL", "no stamped log lines after the save loaded: the clock was not seen to run",
                {"lines": len(seen), "lines_after_load": len(run)})
    hours = run[-1].game_hours - run[0].game_hours
    wall = (run[-1].wall - run[0].wall) % 86400
    rate = round(hours / wall, 3) if wall else None
    evidence = {"game_hours_advanced": hours, "wall_seconds": wall, "game_hours_per_second": rate,
                "from": ".".join(map(str, run[0].game)), "to": ".".join(map(str, run[-1].game)),
                "lines_before_load": len(seen) - len(run)}
    if hours >= 24 and wall > 0:
        return "PASS", f"the date advanced {hours} game hours in {wall} s after the load, no input", evidence
    return "FAIL", "the in-game date did not advance a day after the save loaded", evidence


def _p5(rig, ops, game, cap_s, poll_s, *_a, **_k):
    boots = _wait(ops, min(cap_s, 300.0), poll_s, lambda: (game.adopt() or True) and _boot_lines(rig, game))
    tags = sorted({b.field("tag") for b in boots or []})
    dates = sorted({".".join(map(str, b.game[:3])) for b in boots or []})
    evidence = {"boot_tags": tags, "boot_dates": dates}
    if any(b.field("tag") == "SOV" and b.game[:3] == (1936, 1, 1) for b in boots or []):
        return "PASS", "a new 1936 game booted as SOV", evidence
    if not boots:
        return "FAIL", "no boot line within 300 s: no game started by itself", evidence
    return "FAIL", "a game booted, but not as SOV on 1936.1.1", evidence


def _p6(rig, ops, game, cap_s, poll_s, *_a, **_k):
    booted = _wait(ops, min(cap_s, 300.0), poll_s, lambda: (game.adopt() or True) and _boot_lines(rig, game))
    ops.sleep(30.0)                    # past the main menu music, when a sound device would open
    sessions = ops.audio_sessions()
    pids = set(game.pids())
    mine = [s for s in sessions or [] if s["pid"] in pids]
    evidence = {"booted": bool(booted), "audio_sessions_total": None if sessions is None else len(sessions),
                "game_sessions": mine}
    if sessions is None:
        return "INCONCLUSIVE", "the Windows audio session API could not be read", evidence
    if not booted:
        return "INCONCLUSIVE", "the game did not boot, so silence proves nothing", evidence
    if not mine:
        return "PASS", "the game booted and holds no audio session", evidence
    return "FAIL", f"the game holds {len(mine)} audio session(s)", evidence


def _p7(rig, ops, game, cap_s, poll_s, *_a, p7_script=None, **_k):
    script = p7_script or REPO / "scripts" / "probe_gui_reload.py"
    booted = _wait(ops, min(cap_s, 300.0), poll_s, lambda: (game.adopt() or True) and _boot_lines(rig, game))
    if not booted:
        return "FAIL", "the game did not boot, so hot reload could not be probed", {}
    report = rig.evidence / "p7.json"
    rig.evidence.mkdir(parents=True, exist_ok=True)
    out = _quiet([sys.executable, str(script), "poke", "--mod-dir", str(rig.user / "mod" / "llm_bridge"),
                  "--log-dir", str(rig.user / "logs"), "--out", str(report),
                  "--shots", str(rig.evidence / "p7")], timeout=cap_s)
    evidence = {"exit": None if out is None else out.returncode,
                "stdout_tail": redact((out.stdout if out else "")[-2000:]), "report": str(report)}
    if out is None:
        return "ERROR", "the probe script did not finish", evidence
    return p7_verdict(_load(report), evidence)


def p7_verdict(record: dict, evidence: dict) -> tuple[str, str, dict]:
    """The probe script's per-route verdicts (``reload seen`` / ``no reload line`` / ``error``)
    as a probe result: a reload line for either route is a PASS; no line is INCONCLUSIVE (the
    screenshots decide); errors on both routes are a FAIL."""
    routes = {"B_gui": record.get("B_gui"), "C_loc": record.get("C_loc")}
    evidence["routes"] = routes
    if not record:
        return "ERROR", "the probe script wrote no report", evidence
    seen = [k for k, v in routes.items() if v == "reload seen"]
    if seen:
        return "PASS", f"a reload line after a poke for {', '.join(seen)}", evidence
    if all(v == "error" for v in routes.values()):
        return "FAIL", "the game logged an error on both probe files", evidence
    return "INCONCLUSIVE", "no reload line in the log: judge the screenshots in evidence/p7", evidence


_PROBE_CHECKS = {"p1": _p1, "p2": _p2, "p3": _p3, "p4": _p4, "p5": _p5, "p6": _p6, "p7": _p7}


def best_launch_args(options: dict) -> tuple[list[str] | None, str]:
    """The night's launch line from the probe verdicts, or (None, why) when the night cannot be
    unattended (P2 or P4 failed: stop, no clicking fallback)."""

    def passed(prefix):
        return [v for k, v in options.items() if k.startswith(prefix) and v.get("result") == "PASS"]

    if not passed("P2"):
        return None, "P2 (-continuelastsave) did not pass: the save cannot load with no input"
    speed = passed("P4")
    if not speed:
        return None, "P4 (-start_speed / -auto_run) did not pass: the clock cannot run with no input"
    args = ["-continuelastsave", speed[0]["args"][-1]]
    hands = passed("P3")
    if hands:
        args.append(hands[0]["args"][-1])
    sound = [v for v in passed("P6") if "-nosound" in v["args"]]
    if sound:
        args.append("-nosound")
    return args, "ok"


# --- measurements over the log and the chat --------------------------------------------------------


def baseline_metrics(lines: Sequence[LogLine], error_new: str = "") -> dict:
    """Phase 1: boot tags, the worst gap between daily state lines per tag, wall seconds per game
    day (measured from the boot line on, never from the main menu's 1936 lines), and new llmb
    errors."""
    boots = sorted({line.field("tag") for line in boot_marks(lines)})
    by_tag: dict[str, list[int]] = {}
    for line in lines:
        if line.body.startswith("LLMB|v5|state|"):
            by_tag.setdefault(line.field("tag") or "?", []).append(line.game_hours)
    gaps = {}
    for tag, hours in by_tag.items():
        hours = sorted(set(hours))
        steps = [(b - a) / 24 for a, b in zip(hours, hours[1:], strict=False)]
        gaps[tag] = max(steps) if steps else None
    seconds_per_day = None
    span = after_load(lines) or [line for line in lines if line.body.startswith("LLMB|v5|state|")]
    if len(span) > 1:
        game = span[-1].game_hours - span[0].game_hours
        wall = (span[-1].wall - span[0].wall) % 86400
        seconds_per_day = round(wall / (game / 24), 3) if game > 0 else None
    errors = sum(1 for row in error_new.splitlines() if re.search(r"llm_bridge|llmb", row, re.I))
    return {"boot_tags": boots, "state_gap_days": gaps, "seconds_per_game_day": seconds_per_day,
            "llmb_errors": errors, "lines": len(lines)}


def baseline_verdict(metrics: dict, tags: Sequence[str], max_errors: int = 20) -> tuple[bool, list[str]]:
    why = []
    for tag in tags:
        if tag not in metrics["boot_tags"]:
            why.append(f"no boot or state line for {tag}")
        gap = metrics["state_gap_days"].get(tag)
        if gap is None or gap > 1.0:
            why.append(f"{tag} state lines: worst gap {gap} days (need <= 1)")
    if metrics["llmb_errors"] >= max_errors:
        why.append(f"{metrics['llmb_errors']} new llmb error lines (need < {max_errors})")
    return not why, why


def responder_argv(rig: Rig, tag: str, player: str | None, *, llm_tags: Sequence[str],
                   game_dir: Path, live_channel: bool = False, send_map: bool = False,
                   chat_model: str = CHAT_MODEL, plan_model: str = PLAN_MODEL) -> list[str]:
    """``baked --chat`` for one LLM country, as the rig runs it (Track 3's responder): the chat,
    the plan jobs, the wakes, the world tree in the rig (HOI4_TREE_ROOT), and with
    ``live_channel`` the live memory channel, attached only to a game in the rig's pids.json."""
    tag = tag.upper()
    argv = [sys.executable, "-m", "hoi4_harness.cli", "baked", "--tag", tag]
    argv += ["--player", player.upper()] if player and player.lower() != "none" else ["--no-person"]
    argv += ["--llm-tags", ",".join(t.upper() for t in llm_tags) or tag,
             "--chat", "--game-dir", str(game_dir),
             "--run-dir", str(rig.root / "runs" / tag.lower()),
             "--mod-dir", str(rig.user / "mod" / "llm_bridge"),
             "--pid-file", str(rig.pids),
             "--chat-model", chat_model, "--plan-model", plan_model]
    if live_channel:
        argv.append("--live-channel")
    if send_map:
        argv.append("--send-map")
    return argv


def responder_out(rig: Rig, tag: str) -> Path:
    return rig.evidence / f"baked-{tag.upper()}.out"


def fresh_responder_out(path: Path, now: Callable[[], dt.datetime] = dt.datetime.now) -> int:
    """Make room for a new responder's output (#325): a previous run's file is moved aside to
    ``baked-<TAG>.<YYYYmmdd-HHMMSS>.out`` (kept for evidence), so readiness can never read an
    old "chat open:" line. Returns the offset the new process's output starts at: 0, or the old
    size when the file could not be moved (a previous responder still holds it open)."""
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    if size == 0:
        return 0
    stamp = now().strftime("%Y%m%d-%H%M%S")
    for n in range(100):
        target = path.with_name(f"{path.stem}.{stamp}{'' if n == 0 else f'-{n}'}{path.suffix}")
        if target.exists():
            continue
        try:
            path.rename(target)
            return 0
        except OSError:
            break
    return size


def start_responder(rig: Rig, ops, book: PidBook, tag: str, player: str | None, *,
                    llm_tags: Sequence[str], game_dir: Path, live_channel: bool = False,
                    send_map: bool = False, spend_cap_usd: float | None = None,
                    chat_model: str = CHAT_MODEL, plan_model: str = PLAN_MODEL,
                    offsets: dict[str, int] | None = None) -> int:
    """Start one responder in the rig's environment and book its PID (teardown kills it).
    ``offsets[TAG]`` gets the byte offset where this process's output starts in its file."""
    env = rig.env()
    if spend_cap_usd:
        env[SPEND_CAP_ENV] = f"{spend_cap_usd:g}"
    argv = responder_argv(rig, tag, player, llm_tags=llm_tags, game_dir=game_dir,
                          live_channel=live_channel, send_map=send_map, chat_model=chat_model,
                          plan_model=plan_model)
    rig.evidence.mkdir(parents=True, exist_ok=True)
    out = responder_out(rig, tag)
    start = fresh_responder_out(out)
    if offsets is not None:
        offsets[tag.upper()] = start
    pid = ops.start_child(argv, env, REPO, out)
    book.add(pid, "responder", Path(sys.executable).name)
    return pid


def start_overlay(rig: Rig, ops, book: PidBook, *, spectate: bool = False) -> int:
    """The chat overlay on the rig's chat, opened on Everyone (global)."""
    env = rig.env()
    if spectate:
        env["HOI4_CHAT_SPECTATE"] = "1"
    argv = [sys.executable, "-m", "hoi4_harness.cli", "chat-overlay", "--to", "global",
            "--chat", str(rig.chat)] + (["--spectate"] if spectate else [])
    rig.evidence.mkdir(parents=True, exist_ok=True)
    pid = ops.start_child(argv, env, REPO, rig.evidence / "overlay.out")
    book.add(pid, "overlay", Path(sys.executable).name)
    return pid


def _spent(rig: Rig) -> float:
    try:
        from hoi4_harness.spend import LEDGER_FILE, Ledger

        return Ledger(cap=0.0, path=rig.home / LEDGER_FILE).total()
    except Exception:  # noqa: BLE001 - the report must still be written
        return 0.0


def run_stack(rig: Rig, ops, args, *, real_user: Path, log: Callable[[str], None] = print) -> int:
    """``stack --tag SOV --vs GER``: one LLM country's whole stack in the rig, in one command:
    the free-disk check, the rig's mod present, the responder (chat, plan jobs, wakes, world
    tree, maps, live channel when asked) and optionally the overlay. Run it once per country
    (SOV, then GER); the night (``run``) or the person launches the game."""
    free = ops.disk_free_gb(rig.root if rig.root.exists() else rig.root.parent)
    if free < args.min_disk_gb:
        log(f"stack: {free:.1f} GB free, need {args.min_disk_gb:g} (--min-disk-gb)")
        return 2
    if not (rig.user / "mod" / "llm_bridge").is_dir():
        log(f"stack: no rig at {rig.root} (run `overnight.py build` first)")
        return 2
    if native._norm(rig.user) == native._norm(real_user):
        log("stack: the rig folder is the person's own folder")
        return 2
    book = PidBook(rig.pids)
    tags = [t.strip().upper() for t in (args.llm_tags or args.tag).split(",") if t.strip()]
    if args.tag.upper() not in tags:
        tags.insert(0, args.tag.upper())
    player = None if args.no_person else (args.vs or "").upper() or None
    pid = start_responder(rig, ops, book, args.tag, player, llm_tags=tags, game_dir=args.game_dir,
                          live_channel=args.live_channel, send_map=args.send_map,
                          spend_cap_usd=args.spend_cap_usd, chat_model=args.chat_model,
                          plan_model=args.plan_model)
    log(f"stack: responder {args.tag.upper()} (vs {player or 'no person'}) pid {pid}; log "
        f"{rig.evidence / ('baked-' + args.tag.upper() + '.out')}; tree {rig.world}")
    if args.overlay:
        log(f"stack: overlay pid {start_overlay(rig, ops, book, spectate=args.spectate)}")
    return 0


def hourly_cost_ok(base: dict, hourly: dict, *, slack: float = 0.15,
                   mem_gb_per_hour: float = 0.5) -> tuple[bool, str]:
    """Phase 1b: hourly rules may cost at most +15% seconds per game day and +0.5 GB/h."""
    a, b = base.get("seconds_per_game_day"), hourly.get("seconds_per_game_day")
    ma, mb = base.get("memory_gb_per_hour"), hourly.get("memory_gb_per_hour")
    if a is None or b is None:
        return False, "no speed measurement"
    ok = b <= a * (1 + slack)
    detail = f"{a} -> {b} s/game day"
    if ma is not None and mb is not None:
        ok = ok and (mb - ma) <= mem_gb_per_hour
        detail += f", {ma:.2f} -> {mb:.2f} GB/h"
    return ok, detail


def percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def chat_rows(path: Path) -> list[dict]:
    rows = []
    try:
        raw = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in raw:
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict) and "from" in row and "to" in row:
                rows.append(row)
    return rows


def reply_latencies(rows: Sequence[dict], *, asker: str, to: str, marker: str = "[rig]",
                    window_s: float = 600.0) -> dict:
    """S5 (and S6 for a DM): for each ``asker -> to`` line carrying ``marker``, the seconds until
    ``to``'s first non-empty reply to ``asker``; replies never seen within ``window_s`` are misses."""
    asks = [r for r in rows if r["from"] == asker and r["to"] == to and marker in str(r.get("text", ""))]
    latencies, misses, empties = [], 0, 0
    for ask in asks:
        replies = [r for r in rows if r["from"] == to and r["to"] == asker
                   and float(r.get("ts", 0)) > float(ask["ts"])
                   and float(r.get("ts", 0)) - float(ask["ts"]) <= window_s]
        if not replies:
            misses += 1
            continue
        first = min(replies, key=lambda r: float(r["ts"]))
        if not str(first.get("text", "")).strip():
            empties += 1
        latencies.append(float(first["ts"]) - float(ask["ts"]))
    return {"asks": len(asks), "replies": len(latencies), "misses": misses, "empty": empties,
            "median_s": statistics.median(latencies) if latencies else None,
            "p95_s": percentile(latencies, 0.95)}


def pair_exchange_max(rows: Sequence[dict], llm_tags: Iterable[str]) -> int:
    """S6: the longest run of LLM-to-LLM lines between one pair within one game date."""
    tags = set(llm_tags)
    best, runs = 0, {}
    for row in rows:
        frm, to = row["from"], row["to"]
        if frm in tags and to in tags:
            key = (frozenset((frm, to)), row.get("date"))
            runs[key] = runs.get(key, 0) + 1
            best = max(best, runs[key])
    return best


def global_wakes(rows: Sequence[dict], llm_tags: Iterable[str], *, window_s: float = 120.0) -> int:
    """S6: LLM lines sent within ``window_s`` after a [rig] global line, addressed to its sender
    or to global (a reply to a line that should wake no one). A line that follows a direct line
    to its sender, sent after the global one, answers that direct line and is not counted."""
    tags = set(llm_tags)
    count = 0
    for seed in [r for r in rows if r["to"] == "global" and "[rig]" in str(r.get("text", ""))]:
        t = float(seed["ts"])
        for r in rows:
            ts = float(r.get("ts", 0))
            if r["from"] not in tags or r["from"] == seed["from"] or not t < ts <= t + window_s:
                continue
            if r["to"] not in ("global", seed["from"]):
                continue
            if any(d["to"] == r["from"] and t < float(d.get("ts", 0)) < ts for d in rows):
                continue
            count += 1
    return count


def reflex_lags(lines: Sequence[LogLine], *, rule: str, tag: str,
                trigger: Callable[[LogLine], bool]) -> list[int]:
    """S7: for each trigger line, game hours until the next ``plan|tag=<tag>|rule=<rule>`` line."""
    lags = []
    pending: int | None = None
    for line in lines:
        if pending is None and trigger(line):
            pending = line.game_hours
        elif pending is not None and line.body.startswith("LLMB|v5|plan|") and \
                line.field("tag") == tag and line.field("rule") == rule:
            lags.append(line.game_hours - pending)
            pending = None
    return lags


def memory_slope(samples: Sequence[tuple[float, float]]) -> float | None:
    from hoi4_harness.memory_probe import slope_gb_per_hour

    fitted = slope_gb_per_hour(list(samples))
    return None if fitted is None else round(fitted[0], 3)


# --- the live night: phases 1-3 -----------------------------------------------------------------------


@dataclass
class Scenario:
    sid: str
    result: str = "NOT RUN"
    numbers: dict = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)
    note: str = ""


#: Scenarios the night does not score yet: the code they test is in, but the rig's scoring of
#: them is not (S8 is scored from deliver.jsonl, score_live). Read their evidence by hand.
SCENARIO_NEEDS = {
    "S1": "a scorer for the tree INDEX date and front-view stamp: read <rig>/world/*/INDEX.md by hand",
    "S2": "a scorer for WorldFile.on_new_save against the world_full sampler",
    "S3": "a scorer for fog.py's sentinel leak scan",
    "S4": "a scorer for mapmodes.render_set: look at <rig>/world/*/maps/*.png by hand",
    "S10": "a scorer for say rules: grep game.log for LLMB|v5|say lines by hand",
}


class Night:
    """Phases 1-3 under one supervisor. Everything it starts goes into pids.json."""

    def __init__(self, rig: Rig, ops, args, launch_args: list[str], *, log: Callable[[str], None] = print,
                 real: bool = False):
        self.rig, self.ops, self.args, self.launch_args, self.log = rig, ops, args, launch_args, log
        self.book = PidBook(rig.pids)
        self.real = real
        self.game: _GameRun | None = None
        self.scenarios: dict[str, Scenario] = {f"S{i}": Scenario(f"S{i}") for i in range(1, 11)}
        for sid, need in SCENARIO_NEEDS.items():
            self.scenarios[sid].result, self.scenarios[sid].note = "SKIP", f"not scored tonight: {need}"
        self.crashes = 0
        self.memory: list[tuple[float, float]] = []
        self.paused_since: float | None = None
        self.metrics: dict = {}
        self.volume_ok: bool | None = None
        self.relaunches: list[dict] = []
        self.watchdog_failures: list[str] = []
        self.shot_failures: list[str] = []
        #: Each responder's PID by tag (start_responders), so a wait can tell a dead one.
        self.responder_pids: dict[str, int] = {}
        #: Where each started responder's output begins in evidence/baked-<TAG>.out (#325).
        self.responder_offsets: dict[str, int] = {}
        #: No launch after this time: every launch (relaunches included) first waits for
        #: IDLE_NEEDED_S of no input, and gives up when the night ends.
        self.until: dt.datetime | None = (_clock_time(ops.now(), args.until)
                                          if getattr(args, "until", None) else None)

    # -- the game ---------------------------------------------------------------------------------

    def _silent(self) -> bool:
        return (volume_is_zero(_read_text(self.rig.user / "settings.txt"))
                or "-nosound" in self.launch_args)

    def launch(self) -> None:
        """Start the game, only after IDLE_NEEDED_S of no input (a new window takes focus) and only
        muted: master_volume 0 in the settings it reads, or -nosound from a P6 PASS."""
        from hoi4_harness.campaign.watch import CrashWatch

        ok, idle = wait_for_idle(self.ops, IDLE_NEEDED_S, self.until, poll_s=WATCH_EVERY_S, log=self.log)
        if not ok:
            raise RuntimeError(f"the person was not idle {IDLE_NEEDED_S:.0f} s (last {idle} s) before "
                               "the night ended: not launching")
        if not self._silent():
            self.volume_ok = False
            raise RuntimeError("master_volume is not 0 and -nosound is not on: not launching")
        problem = None if self.real else swap_problem(self.rig)
        if problem:
            raise RuntimeError(f"not launching: {problem}")
        self.crash_watch = CrashWatch(self.rig.user)
        self.game = _GameRun(self.rig, self.ops, self.book, self.launch_args, real=self.real)
        self.rig.write_state(launched_since_snapshot=True)
        if not self.game.start():
            raise RuntimeError("Windows did not start hoi4.exe")
        self.log_grew_at = self.ops.clock()
        self.log_size = _size(self.rig.game_log)
        self.volume_ok = volume_is_zero(_read_text(self.rig.user / "settings.txt"))
        if not self._silent():
            self.game.close()
            raise RuntimeError("master_volume read non-zero after the launch and -nosound is not on: "
                               "the game was killed by PID")

    def watchdog(self, *, stall: bool = True) -> str | None:
        """One watchdog pass: None when healthy, else why the game is lost. ``stall=False`` while
        the person is active: a paused game writes nothing, and nothing is killed for that; only a
        dead process, a crash or the memory cap count then (12-17 review)."""
        self.game.adopt()
        if not self.game.alive():
            return "the game process is gone"
        new = self.crash_watch.new()
        if new:
            return f"new crash folder {new[-1].name}"
        size = _size(self.rig.game_log)
        if size != self.log_size or not stall:
            self.log_size, self.log_grew_at = size, self.ops.clock()
        elif self.ops.clock() - self.log_grew_at >= LOG_STALL_S:
            return f"game.log has not grown in {LOG_STALL_S / 60:.0f} minutes"
        for pid in self.game.pids():
            used = self.ops.private_gb(pid)
            if used is not None:
                self.memory.append((self.ops.clock() / 3600.0, used))
                if used >= MEMORY_CAP_GB:
                    return f"{used:.1f} GB private memory, over the {MEMORY_CAP_GB:.0f} GB cap"
        return None

    def on_lost(self, why: str) -> bool:
        """Copy the evidence and relaunch, at most 3 times. False: give up."""
        self.crashes += 1
        self.watchdog_failures.append(why)
        folder = self.rig.evidence / f"lost-{self.crashes}"
        folder.mkdir(parents=True, exist_ok=True)
        for crash in self.crash_watch.new():
            with contextlib.suppress(OSError):
                shutil.copytree(crash, folder / crash.name, dirs_exist_ok=True)
        for source in (self.rig.game_log, self.rig.error_log):
            text = _read_text(source) or ""
            (folder / source.name).write_text(redact("\n".join(text.splitlines()[-500:])), encoding="utf-8")
        self.game.close()
        if self.crashes > 3:
            return False
        self.log(f"rig: game lost ({why}); relaunch {self.crashes} of 3")
        self.launch()
        return True

    # -- the person -------------------------------------------------------------------------------

    def _person_active(self) -> bool:
        idle = self.ops.idle_seconds()
        return idle is not None and idle < 60

    def person_gate(self) -> bool:
        """True when the schedule may act. Active person: pause (no kill, no input) until 10 idle
        minutes."""
        idle = self.ops.idle_seconds()
        if self.paused_since is None:
            if idle is not None and idle < 60:
                self.paused_since = self.ops.clock()
                self.log("rig: the person is active; schedule paused (nothing killed, nothing sent)")
                return False
            return True
        if idle is not None and idle >= RESUME_IDLE_S:
            self.log(f"rig: idle again; schedule resumes after {self.ops.clock() - self.paused_since:.0f} s")
            self.paused_since = None
            return True
        return False

    # -- the responders (Track 3's baked --chat) ---------------------------------------------------

    def responder_tags(self) -> list[str]:
        return [s.partition(":")[0].upper() for s in self.args.responder or []]

    def start_responders(self) -> None:
        specs = self.args.responder or []
        llm_tags = self.responder_tags()
        if specs:
            # A new run talks in a new chat file; the last run's stays for evidence (#350).
            try:
                kept = self.rig.fresh_chat()
            except OSError as e:
                kept = None
                self.log(f"rig: could not move the last run's chat aside ({e}); "
                         "this run goes on in the same chat")
            if kept is not None:
                self.log(f"rig: the last run's chat kept as {kept.name}; this run starts a new one")
        for spec in specs:
            tag, _, player = spec.partition(":")
            pid = start_responder(self.rig, self.ops, self.book, tag, player, llm_tags=llm_tags,
                                  game_dir=self.args.game_dir,
                                  live_channel=getattr(self.args, "live_channel", False),
                                  spend_cap_usd=getattr(self.args, "spend_cap_usd", None),
                                  chat_model=getattr(self.args, "chat_model", CHAT_MODEL),
                                  plan_model=getattr(self.args, "plan_model", PLAN_MODEL),
                                  offsets=self.responder_offsets)
            self.responder_pids[tag.upper()] = pid
            self.log(f"rig: responder {tag} (vs {player}) pid {pid}")

    def responder_output(self, tag: str) -> str:
        """What the current responder process of ``tag`` has written: its file from the offset
        recorded when it started (#325; an older run's output is never counted)."""
        path = responder_out(self.rig, tag)
        start = self.responder_offsets.get(tag.upper(), 0)
        try:
            with open(path, "rb") as fh:
                fh.seek(0, 2)
                if fh.tell() < start:              # the file was replaced: all of it is new
                    start = 0
                fh.seek(start)
                return fh.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def responders_ready(self) -> list[str]:
        """The responders that have installed their plan (and live tables) and opened their chat:
        ``baked --chat`` prints its "chat open:" line after both (cli._baked_chat). Only the
        current process's output counts (#325)."""
        return [tag for tag in self.responder_tags() if "chat open:" in self.responder_output(tag)]

    def responders_gone(self) -> list[str]:
        """The started responders whose process has certainly exited. A process list that
        could not be read counts as still running: a responder booked 'exited' by mistake would
        be skipped by teardown's kill_all and keep its claude sessions spending (#321)."""
        return [tag for tag, pid in self.responder_pids.items() if self.ops.exited(pid) is True]

    def wait_responders(self, cap_s: float = RESPONDER_READY_S) -> list[str]:
        """Wait (at most ``cap_s``) until every responder is ready; the tags that are not.
        A responder that exited before it was ready never will be: once every responder is
        either ready or gone, the wait ends and each dead one's output tail is logged (#321);
        ``tails_shown`` then holds the tags whose tail was logged."""
        want = set(self.responder_tags())

        def settled() -> bool:
            ready = set(self.responders_ready())
            if want <= ready:
                return True
            return bool(self.responder_pids) and want - ready <= set(self.responders_gone())

        _wait(self.ops, cap_s, WATCH_EVERY_S, settled)
        not_ready = sorted(want - set(self.responders_ready()))
        gone = set(self.responders_gone())
        self.tails_shown = set()
        for tag in not_ready:
            if tag not in gone:
                continue
            pid = self.responder_pids[tag]
            self.book.mark(pid, "exited")
            self.tails_shown.add(tag)
            out = responder_out(self.rig, tag)
            lines = [line for line in self.responder_output(tag).splitlines() if line.strip()]
            tail = "\n".join(lines[-15:]) or "(no output)"
            self.log(f"rig: responder {tag} (pid {pid}) exited before its chat opened; "
                     f"last lines of {out}:\n{tail}")
        return not_ready

    def install_problems(self) -> list[str]:
        """What the game would miss at launch: each responder's plan file and, with
        ``--live-channel``, its op table and the mailbox switch on (the mod is read at launch)."""
        from hoi4_harness import baked, modgen

        mod = self.rig.user / "mod" / "llm_bridge"
        live = bool(getattr(self.args, "live_channel", False))
        why = []
        for tag in self.responder_tags():
            if not (mod / baked.effects_file(tag)).is_file():
                why.append(f"{tag}: no plan file {baked.effects_file(tag)}")
            if live and not (mod / "common" / "scripted_effects" / f"llm_bridge_mb_ops_{tag}.txt").is_file():
                why.append(f"{tag}: no live op table")
        if live and self.responder_tags():
            config = _read_text(mod / modgen.MAILBOX_CONFIG_PATH) or ""
            if "llmb_mb_on = 1" not in config:
                why.append("the mailbox switch is off in the rig's mod (llmb_mb_on = 0)")
        return why

    # -- scenarios the rig drives itself --------------------------------------------------------------

    def post(self, frm: str, to: str, text: str) -> None:
        from hoi4_harness.chat import ChatLog

        ChatLog(self.rig.chat).post(frm, to, f"[rig] {text}")

    def screenshot(self) -> Path | None:
        if (self.ops.idle_seconds() or 0) < IDLE_NEEDED_S:
            return None
        pids = self.game.pids()
        for pid in pids:
            for hwnd in self.ops.windows_of(pid):
                try:
                    png = self.ops.capture(hwnd, pids)
                except Exception as exc:  # noqa: BLE001 - a missed screenshot is not a failure, but is reported
                    why = f"{time.strftime('%H:%M:%S')} window {hwnd:#x}: {type(exc).__name__}: {exc}"
                    self.shot_failures.append(why)
                    self.log(f"rig: screenshot failed ({why})")
                    continue
                path = self.rig.evidence / "shots" / time.strftime("%H%M%S.png")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(png)
                return path
        return None

    def score_chat(self) -> None:
        rows = chat_rows(self.rig.chat)
        tags = [spec.partition(":")[0] for spec in self.args.responder or []]
        if not tags:
            for sid in ("S5", "S6"):
                self.scenarios[sid].result, self.scenarios[sid].note = "SKIP", "no --responder given"
            return
        s5 = reply_latencies(rows, asker="person", to=tags[0])
        ok5 = (s5["asks"] > 0 and s5["misses"] == 0 and s5["empty"] == 0 and s5["median_s"] is not None
               and s5["median_s"] < 20 and (s5["p95_s"] or 0) < 45)
        self.scenarios["S5"].result, self.scenarios["S5"].numbers = ("PASS" if ok5 else "FAIL"), s5
        if len(tags) >= 2:
            dm = reply_latencies(rows, asker=tags[0], to=tags[1], window_s=60.0)
            pair = pair_exchange_max(rows, tags)
            wakes = global_wakes(rows, tags)
            ok6 = dm["asks"] > 0 and dm["misses"] == 0 and pair <= 3 and wakes == 0
            self.scenarios["S6"].result = "PASS" if ok6 else "FAIL"
            self.scenarios["S6"].numbers = {"dm": dm, "pair_max": pair, "global_wakes": wakes}
            self.scenarios["S6"].note = "spectate/overlay checks need Track 4"

    def score_live(self) -> None:
        """S8 from the responders' deliver.jsonl: with --live-channel, PASS when at least one order
        was delivered live and acknowledged; FAIL when orders were sent and none went live."""
        s8 = self.scenarios["S8"]
        if not getattr(self.args, "live_channel", False):
            s8.result, s8.note = "SKIP", "no --live-channel"
            return
        rows = []
        for tag in self.responder_tags():
            log = self.rig.root / "runs" / tag.lower() / "deliver.jsonl"
            for line in (_read_text(log) or "").splitlines():
                with contextlib.suppress(ValueError):
                    rows.append(json.loads(line))
        live = [r for r in rows if r.get("channel") == "live" and r.get("ok") and not r.get("pending")]
        pending = [r for r in rows if r.get("pending")]
        falls = [r for r in rows if r.get("channel") == "plan"]
        s8.numbers = {"orders": len(rows), "live_acked": len(live), "pending": len(pending),
                      "fallbacks": len(falls),
                      "fallback_reasons": sorted({str(r.get("why"))[:80] for r in falls})[:5]}
        if not rows:
            s8.result, s8.note = "SKIP", "no order was delivered tonight (deliver.jsonl empty)"
        else:
            s8.result = "PASS" if live else "FAIL"
            s8.note = f"{len(live)} of {len(rows)} orders acked live"

    def score_reflex(self) -> None:
        rule, state = self.args.reflex_rule, self.args.reflex_state
        if not rule or not state:
            self.scenarios["S7"].result, self.scenarios["S7"].note = "SKIP", "no --reflex-rule/--reflex-state"
            return
        tag = (self.args.responder or ["SOV:GER"])[0].partition(":")[0]
        lags = reflex_lags(read_lines(self.rig.game_log), rule=rule, tag=tag,
                           trigger=lambda line: line.body.startswith("LLMB|v5|ctl|")
                           and line.field("state") == str(state))
        ok = len(lags) >= 10 and max(lags) <= 1
        self.scenarios["S7"].result = "PASS" if ok else "FAIL"
        self.scenarios["S7"].numbers = {"samples": len(lags), "max_lag_h": max(lags) if lags else None}

    def relaunch_fallback(self) -> None:
        """S9: wait for an autosave and for its write to finish, kill by PID, relaunch with
        -continuelastsave, and time it."""
        save = self.rig.user / "save games" / "autosave.hoi4"
        before = _mtime(save)
        stamp = _wait(self.ops, 3 * 3600, 15.0, lambda: _mtime(save) != before and _mtime(save))
        if not stamp:
            self.scenarios["S9"].result, self.scenarios["S9"].note = "FAIL", "no autosave within 3 h"
            return
        # The mtime moves when the write starts; an 88 MB text save takes a while. A kill before
        # it settles would leave -continuelastsave a truncated save.
        if not settled(self.ops, save):
            self.scenarios["S9"].result = "FAIL"
            self.scenarios["S9"].note = f"the autosave never stopped changing for {SAVE_SETTLE_S:.0f} s"
            return
        ok, _ = wait_for_idle(self.ops, IDLE_NEEDED_S, self.until, poll_s=WATCH_EVERY_S, log=self.log)
        if not ok:
            self.scenarios["S9"].note = "not run: the person was active until the night ended"
            return
        write_continue(self.rig.user, "autosave.hoi4")
        last = (read_lines(self.rig.game_log) or [None])[-1]
        t0 = self.ops.clock()
        self.game.close()
        self.launch()
        boots = _wait(self.ops, 600, 5.0, lambda: _boot_lines(self.rig, self.game))
        wall = round(self.ops.clock() - t0, 1)
        lost = None
        if boots and last is not None:
            lost = last.game_hours - boots[-1].game_hours
        numbers = {"relaunch_wall_s": wall, "game_hours_lost": lost}
        rule = self.args.s9_rule
        if boots and rule:
            tag = (self.args.responder or ["SOV:GER"])[0].partition(":")[0]
            start_h = boots[-1].game_hours
            seen = _wait(self.ops, 3600, 15.0, lambda: [
                line for line in read_lines(self.rig.game_log)
                if line.body.startswith("LLMB|v5|plan|") and line.field("rule") == rule
                and line.field("tag") == tag and line.game_hours >= start_h])
            numbers["plan_line_game_days"] = (seen[0].game_hours - start_h) / 24 if seen else None
            ok = bool(seen) and numbers["plan_line_game_days"] <= 14
        else:
            ok = bool(boots)
            self.scenarios["S9"].note = "relaunch only: no --s9-rule (the forced plan revision is Track 3)"
        self.scenarios["S9"].result = "PASS" if ok else "FAIL"
        self.scenarios["S9"].numbers = numbers
        self.relaunches.append(numbers)

    # -- phases -----------------------------------------------------------------------------------

    def phase1(self, minutes: float) -> dict:
        tail = LogTail(self.rig.game_log)
        error_from = _size(self.rig.error_log)
        lines: list[LogLine] = []
        end = self.ops.clock() + minutes * 60
        while self.ops.clock() < end:
            why = self.watchdog(stall=not self._person_active())
            if why and not self.on_lost(why):
                raise RuntimeError(f"phase 1: {why}")
            lines.extend(tail.read())
            self.ops.sleep(WATCH_EVERY_S)
        lines.extend(tail.read())
        error_new = (_read_text(self.rig.error_log) or "")[error_from or 0:]
        metrics = baseline_metrics(lines, error_new)
        metrics["memory_gb_per_hour"] = memory_slope(self.memory)
        sessions = self.ops.audio_sessions()
        pids = set(self.game.pids())
        metrics["game_audio_sessions"] = (None if sessions is None
                                          else [x for x in sessions if x["pid"] in pids])
        loud = loud_sessions(metrics["game_audio_sessions"])
        if loud:
            self.volume_ok = False
            self.game.close()
            raise RuntimeError(f"the game holds {len(loud)} audio session(s) not muted and above "
                               "volume 0: killed by PID, the night stops")
        return metrics

    def loop(self, until: dt.datetime) -> None:
        self.until = until
        next_ask = next_seed = next_shot = self.ops.clock()
        while self.ops.now() < until:
            free = self.person_gate()
            why = self.watchdog(stall=free)
            if why and not self.on_lost(why):
                raise RuntimeError(f"gave up after 3 relaunches: {why}")
            if free:
                now = self.ops.clock()
                tags = [s.partition(":")[0] for s in self.args.responder or []]
                if tags and set(t.upper() for t in tags) - set(self.responders_ready()):
                    # A line posted before a responder opens its chat is old news to it: it
                    # starts after what is already there (chat.ChatChannel._load_seen).
                    tags = []
                if tags and now >= next_ask:
                    self.post("person", tags[0], "status?")
                    next_ask = now + 15 * 60
                if len(tags) >= 2 and now >= next_seed:
                    self.post(tags[0], "global", "Quiet night on our side.")
                    self.post(tags[0], tags[1], "Where do you stand on the border?")
                    next_seed = now + 60 * 60
                if now >= next_shot:
                    self.screenshot()
                    next_shot = now + 30 * 60
            if free and self.args.relaunch_at and self.scenarios["S9"].result == "NOT RUN" and \
                    (self.ops.idle_seconds() or 0) >= IDLE_NEEDED_S and \
                    self.ops.now().strftime("%H:%M") >= self.args.relaunch_at:
                self.relaunch_fallback()
            self.ops.sleep(WATCH_EVERY_S)


def settled(ops, path: Path, *, quiet_s: float | None = None, poll_s: float = 5.0,
            cap_s: float = 1800.0) -> bool:
    """True once ``path`` exists and its size and mtime have not changed for ``quiet_s``."""
    quiet_s = SAVE_SETTLE_S if quiet_s is None else quiet_s
    start = ops.clock()
    last, since = (_mtime(path), _size(path)), start
    while ops.clock() - start < cap_s:
        ops.sleep(poll_s)
        now = (_mtime(path), _size(path))
        if now != last:
            last, since = now, ops.clock()
        elif now[0] is not None and ops.clock() - since >= quiet_s:
            return True
    return False


def _size(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None


# --- teardown and report ------------------------------------------------------------------------------


def teardown(rig: Rig, ops, *, real_user: Path, tags: Sequence[str] = (), log: Callable[[str], None] = print,
             live_setup_restore: Callable[[str], int] | None = None) -> dict:
    """Always safe to run, any number of times. Kills only pids.json entries, re-hashes and puts
    back the real files, undoes the live_setup fallback with its RECORDED backup, ends the
    registry rows, clears typing.json. Leaves the rig folder."""
    out: dict = {}
    book = PidBook(rig.pids)
    out["kill"] = kill_in_order(book, ops)
    out["hoi4_closed"] = not any(ops.image_of(r["pid"]) for r in book.entries()
                                 if r["role"] == "game" and r["status"] in ("live", "still-running"))
    # install-json: the install's launcher-settings.json goes back as soon as no rig game runs.
    try:
        out["install_settings"] = restore_install(rig, ops, book=book, log=log)
    except Exception as exc:  # noqa: BLE001 - reported loudly; the rest of the teardown still runs
        out["install_settings"] = {"swapped": True, "restored": False, "ok": False, "equals_original": False,
                                   "detail": f"{type(exc).__name__}: {exc}",
                                   "orig": str(rig.phase0 / (LAUNCHER_SETTINGS + ".orig"))}
    state = rig.read_state()
    fallback = state.get("fallback_backup")
    if fallback:
        restore = live_setup_restore or (lambda name: _live_setup().main(
            ["restore", "--apply", "--backup", name, "--user-dir", str(real_user)]))
        code = restore(fallback)
        out["fallback_restore"] = {"backup": fallback, "exit": code}
        log(f"rig: live_setup restore --backup {fallback} exited {code}")
    guard = RealFilesGuard(real_user, rig)
    if guard.record.is_file() and not state.get("launched_since_snapshot") and not fallback:
        # Nothing of the rig's has run since the snapshot: any change is the person's own.
        changed = guard.changed()
        out["real_files"] = {"unchanged": not changed, "changed": changed, "restored": [], "failed": [],
                             "hashes": {k: (v or "absent")[:12] for k, v in guard.hashes().items()},
                             "note": "no rig launch since the snapshot: changes are the person's, left alone"
                             if changed else ""}
    elif guard.record.is_file():
        out["real_files"] = guard.verify_and_restore()
    else:
        out["real_files"] = {"unchanged": None, "note": "no Phase 0 snapshot"}
    if fallback:
        extra = RealFilesGuard(real_user, rig, FALLBACK_TRACKED)
        extra.copies, extra.record = rig.phase0 / "fallback-copies", rig.phase0 / "fallback-guard.json"
        if extra.record.is_file():
            out["fallback_files"] = extra.verify_and_restore()
    with contextlib.suppress(Exception):
        from hoi4_harness.players import PlayersRegistry

        registry = PlayersRegistry(rig.home / "players.json")
        for tag in tags:
            registry.mark(tag, "ended")
    typing = rig.home / "typing.json"
    if typing.exists():
        typing.write_text("{}\n", encoding="utf-8")
    out["typing_cleared"] = True
    real = out["real_files"]
    clean = (real.get("unchanged") is not None and not real.get("failed")
             and not out["kill"]["still_running"] and out["hoi4_closed"] and out["install_settings"]["ok"])
    rig.write_state(teardown=dt.datetime.now().isoformat(timespec="seconds"), clean_teardown=clean,
                    **({"launched_since_snapshot": False} if clean else {}))
    return out


def _live_setup():
    spec = importlib.util.spec_from_file_location("live_setup", REPO / "scripts" / "live_setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_report(rig: Rig, *, checks: Sequence[Check] = (), probes: dict | None = None,
                 night: Night | None = None, down: dict | None = None, stopped: str | None = None) -> Path:
    lines = [f"# Overnight rig report, {rig.root.name}", ""]
    install = (down or {}).get("install_settings") or {}
    if install and not install.get("ok"):
        lines += [f"**THE GAME INSTALL'S {LAUNCHER_SETTINGS} WAS NOT PUT BACK:** {install.get('detail')}. "
                  f"Until it is, every HOI4 start uses the rig's folder. By hand, with HOI4 closed: copy "
                  f"`{install.get('orig')}` over `{install.get('path', LAUNCHER_SETTINGS)}`.", ""]
    if stopped:
        lines += [f"**Stopped:** {stopped}", ""]
    if checks:
        lines += ["## Phase 0", "", "| check | result | detail |", "|---|---|---|"]
        lines += [f"| {c.name} | {'PASS' if c.ok else 'FAIL'} | {c.detail} |" for c in checks]
        lines.append("")
    probes = probes if probes is not None else _load(rig.options)
    if probes:
        lines += ["## Phase P (launch options)", "", "| probe | result | reason | s |", "|---|---|---|---|"]
        lines += [f"| {k} | {v['result']} | {v['reason']} | {v.get('seconds', '')} |"
                  for k, v in probes.items()]
        lines.append("")
    if night is not None:
        if night.metrics:
            lines += ["## Phase 1", "", "```", json.dumps(night.metrics, indent=2, default=str), "```", ""]
        lines += ["## Scenarios", "", "| scenario | result | numbers | note |", "|---|---|---|---|"]
        for s in night.scenarios.values():
            lines.append(f"| {s.sid} | {s.result} | {json.dumps(s.numbers, default=str)} | {s.note} |")
        lines += ["", "## Latency", "", "| path | numbers |", "|---|---|",
                  f"| chat (S5) | {json.dumps(night.scenarios['S5'].numbers, default=str)} |",
                  f"| reflex (S7) | {json.dumps(night.scenarios['S7'].numbers, default=str)} |",
                  f"| live-channel ack (S8) | {night.scenarios['S8'].note} |",
                  f"| relaunch (S9) | {json.dumps(night.relaunches, default=str)} |", "",
                  "## Fog", "", f"{night.scenarios['S3'].note}", "",
                  f"Watchdog: {len(night.watchdog_failures)} lost "
                  f"({'; '.join(night.watchdog_failures) or 'none'})", "",
                  f"Spend cap: {getattr(night.args, 'spend_cap_usd', None)} USD passed to the responders as "
                  f"{SPEND_CAP_ENV}; enforced by the harness's claude clients, spent so far "
                  f"{_spent(night.rig):.2f} USD (spend.jsonl).", "",
                  f"Screenshots failed: {len(night.shot_failures)}"
                  + (f" (last: {night.shot_failures[-1]})" if night.shot_failures else ""),
                  ""]
    if down is not None:
        real = down.get("real_files", {})
        hashes = ", ".join(f"{k} {v}" for k, v in (real.get("hashes") or {}).items())
        if real.get("unchanged"):
            playset = f"playset untouched (hash {hashes})"
        elif real.get("unchanged") is None:
            playset = "playset: no Phase 0 snapshot to compare"
        else:
            playset = (f"playset CHANGED {real.get('changed')}, restored {real.get('restored')} "
                       f"(hash {hashes})")
        lines += ["## Teardown", "", f"- {playset}",
                  f"- HOI4 {'closed' if down.get('hoi4_closed') else 'NOT closed'}"
                  f" (killed {down['kill']['killed']}, still running {down['kill']['still_running']})",
                  f"- volume 0 {'verified' if night is not None and night.volume_ok else 'not verified'}"]
        if install.get("swapped"):
            lines.append(f"- install {LAUNCHER_SETTINGS}: "
                         f"{'put back' if install.get('ok') else 'NOT PUT BACK'} ({install.get('detail')})")
        elif install.get("equals_original") is False:
            lines.append(f"- install {LAUNCHER_SETTINGS}: {install.get('detail')}")
        if down.get("fallback_restore"):
            lines.append(f"- live_setup restore --backup {down['fallback_restore']['backup']}: "
                         f"exit {down['fallback_restore']['exit']}")
        lines.append("")
    path = rig.root / "report.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(redact("\n".join(lines)), encoding="utf-8")
    return path


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# --- the whole night ---------------------------------------------------------------------------------


def _stop_on_signals() -> dict:
    """SIGTERM (and SIGBREAK, Ctrl+Break on Windows) end the run the way Ctrl+C does, so the
    ``finally`` teardown runs. Returns the previous handlers for ``_restore_signals``."""

    def stop(signum, _frame):
        raise KeyboardInterrupt(f"signal {signum}")

    previous = {}
    for name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            with contextlib.suppress(ValueError, OSError):        # not the main thread: no handlers
                previous[sig] = signal.signal(sig, stop)
    return previous


def _restore_signals(previous: dict) -> None:
    for sig, handler in previous.items():
        with contextlib.suppress(ValueError, OSError, TypeError):
            signal.signal(sig, handler)


def _last_chance_restore(rig: Rig, ops) -> None:
    """atexit: an interpreter leaving with the install still swapped puts it back on the way out."""
    if not InstallSwap(Path("."), rig).active():
        return
    out = restore_install(rig, ops, log=lambda m: print(m, file=sys.stderr))
    if not out["ok"]:
        print(f"overnight: THE GAME INSTALL'S {LAUNCHER_SETTINGS} WAS NOT PUT BACK: {out['detail']}; "
              f"copy {out.get('orig')} over {out.get('path')}", file=sys.stderr)


def _install_dir(ops) -> Path | None:
    """The game install to swap: the one the machine's ops launch (SystemOps.game_dir). A fake
    machine without one has no install, so tests can never reach the real one by default."""
    found = getattr(ops, "game_dir", None)
    return Path(found) if found is not None else None


def run_night(rig: Rig, ops, args, *, real_user: Path, log: Callable[[str], None] = print) -> int:
    """Phase 0, P, 1, 2-3; teardown in ``finally`` whatever happens (Ctrl+C, SIGTERM included).
    Exit EXIT_INSTALL_NOT_RESTORED when the install's launcher-settings.json could not be put back."""
    box: dict = {}
    previous = _stop_on_signals()
    atexit.register(_last_chance_restore, rig, ops)
    try:
        code = _run_night(rig, ops, args, real_user=real_user, log=log, box=box)
    finally:
        _restore_signals(previous)
    install = (box.get("down") or {}).get("install_settings") or {}
    if install.get("ok", True):
        atexit.unregister(_last_chance_restore)
        return code
    log(f"rig: THE GAME INSTALL'S {LAUNCHER_SETTINGS} WAS NOT PUT BACK: {install.get('detail')}")
    return EXIT_INSTALL_NOT_RESTORED


def _run_night(rig: Rig, ops, args, *, real_user: Path, log: Callable[[str], None], box: dict) -> int:
    from hoi4_harness.keepawake import KeepAwake

    checks: list[Check] = []
    night: Night | None = None
    stopped: str | None = None
    tags = [s.partition(":")[0] for s in args.responder or []]
    try:
        with KeepAwake(log=log):
            rig.root.mkdir(parents=True, exist_ok=True)
            idle_until = _clock_time(ops.now(), args.idle_until) if args.idle_until else None
            isolation = getattr(args, "isolation", DEFAULT_ISOLATION)
            rig.isolation = isolation
            install = _install_dir(ops)
            checks = preflight(rig, ops, real_user=real_user, idle_until=idle_until,
                               check_claude=not args.no_claude_check,
                               spend_cap_usd=args.spend_cap_usd, min_disk_gb=args.min_disk_gb,
                               game_dir=install, isolation=isolation, log=log)
            if not all(c.ok for c in checks):
                stopped = "Phase 0: " + "; ".join(f"{c.name}: {c.detail}" for c in checks if not c.ok)
                return 2
            build_rig(rig, real_user=real_user, repo_mod=REPO / "mod",
                      saves=args.save or _default_saves(real_user), autosave=args.autosave)
            if mod_matches(REPO / "mod", rig.user / "mod" / "llm_bridge"):
                stopped = "the rig's mod copy differs from the repo"
                return 2
            if isolation == "install-json":
                # Before the first launch (P1 included); undone by the teardown in ``finally``.
                InstallSwap(install, rig).swap(ops, log=log)
            if not args.skip_probes:
                for probe in args.probes:
                    result = run_probe(probe, rig, ops, real_user=real_user, log=log)
                    log(json.dumps(result.to_json(), default=str))
                    if result.probe == "P1" and result.result != "PASS":
                        log("rig: P1 did not pass, so no further probe launches in the rig")
                        break
            options = _load(rig.options)
            game_rig = rig
            p1 = (options.get("P1") or {}).get("result")
            if p1 != "PASS":
                stopped = fallback_refusal(p1, allowed=args.allow_fallback)
                if stopped:
                    return 2
                # The fallback runs in the person's folder: a swapped install would send it to the rig.
                undone = restore_install(rig, ops, log=log)
                if not undone["ok"]:
                    stopped = f"the install's {LAUNCHER_SETTINGS} could not be put back before the fallback"
                    return 2
                backup = fallback_prepare(rig, real_user, log=log)
                rig.write_state(fallback_backup=backup)
                game_rig = Rig(rig.root, user_override=real_user)
                for probe in ("p2", "p4", "p3", "p6"):
                    result = run_probe(probe, game_rig, ops, real_user=real_user, log=log)
                    log(json.dumps(result.to_json(), default=str))
                options = _load(game_rig.options)
                if not any(k.startswith("P6") and v.get("result") == "PASS" for k, v in options.items()):
                    stopped = ("the fallback runs on the person's own settings.txt, which the rig never "
                               "mutes: it needs a P6 (-nosound) PASS, and has none")
                    return 2
            launch_args, why = best_launch_args(options)
            if launch_args is None:
                stopped = why
                return 2
            if not game_rig.fallback and any(k.startswith("P6") and v["result"] == "PASS"
                                             and "-nosound" not in v["args"] for k, v in options.items()):
                _set_rig_setting(rig, "nosound", "yes")
            if not game_rig.fallback:
                restored = restore_start_save(rig)
                log(f"rig: start save {restored or '(no pristine copy)'} put back after the probes")
            night = Night(game_rig, ops, args, launch_args, log=log, real=game_rig.fallback)
            # The responders install the plans, the op tables and the mailbox switch into the
            # mod BEFORE the launch: the game reads its mod at launch only (12-17 review).
            night.start_responders()
            not_ready = night.wait_responders()
            problems = night.install_problems()
            night.metrics["responders_not_ready"] = not_ready
            night.metrics["install_problems"] = problems
            if not_ready or problems:
                log(f"rig: launching without everything installed: not ready {not_ready}; {problems}")
            night.launch()
            night.metrics.update(night.phase1(args.baseline_minutes))
            ok, why_not = baseline_verdict(night.metrics, args.baseline_tag or tags)
            night.metrics["verdict"] = "PASS" if ok else "FAIL: " + "; ".join(why_not)
            night.loop(_clock_time(ops.now(), args.until))
            night.score_chat()
            night.score_reflex()
            night.score_live()
            return 0
    except KeyboardInterrupt as exc:
        stopped = str(exc.args[0]) if exc.args else "Ctrl+C"
        return 130
    except Exception as exc:  # noqa: BLE001 - reported, and the teardown below still runs
        stopped = f"{type(exc).__name__}: {exc}"
        return 1
    finally:
        down = teardown(rig, ops, real_user=real_user, tags=tags, log=log)
        box["down"] = down
        report = write_report(rig, checks=checks, night=night, down=down, stopped=stopped)
        log(f"rig: report at {report}")


def fallback_refusal(p1: str | None, *, allowed: bool) -> str | None:
    """Why the night must stop instead of using the person's own folder, or None to go on. Only a
    recorded P1 FAIL (``-userdir`` seen not to isolate) may enter the fallback, and only with the
    owner's ``--allow-fallback``. A P1 that was refused (person active, a game running), ERROR,
    INCONCLUSIVE, or missing (``--skip-probes`` on another day's rig folder) proves nothing about
    ``-userdir`` and stops the night."""
    if p1 != "FAIL":
        return (f"P1 (-userdir) has no PASS and no FAIL in this rig folder (recorded: {p1 or 'nothing'}); "
                "the night stops rather than use the person's folder")
    if not allowed:
        return "P1 (-userdir) failed and the live_setup fallback needs --allow-fallback (owner confirmation)"
    return None


def fallback_prepare(rig: Rig, real_user: Path, *, log: Callable[[str], None] = print) -> str:
    """P1 failed: the owner's fallback. Copy the extra files the game will rewrite in the real
    folder, run ``live_setup prepare --apply --record``, and return the backup's NAME (the
    teardown restores exactly that one)."""
    extra = RealFilesGuard(real_user, rig, FALLBACK_TRACKED)
    extra.copies, extra.record = rig.phase0 / "fallback-copies", rig.phase0 / "fallback-guard.json"
    extra.snapshot()
    record = rig.phase0 / "live_setup.json"
    code = _live_setup().main(["prepare", "--apply", "--record", str(record), "--user-dir", str(real_user)])
    if code != 0 or not record.is_file():
        raise RuntimeError(f"live_setup prepare failed (exit {code}); the night stops")
    name = json.loads(record.read_text(encoding="utf-8"))["backup"]
    log(f"rig: P1 failed; live_setup fallback applied, backup {name} recorded")
    return name


def _default_saves(real_user: Path) -> list[Path]:
    save = Path(real_user) / "save games" / "autosave.hoi4"
    return [save] if save.is_file() else []


def _clock_time(now: dt.datetime, hhmm: str) -> dt.datetime:
    hour, minute = (int(x) for x in hhmm.split(":"))
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target if target > now else target + dt.timedelta(days=1)


# --- command line -------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rig", type=Path, help="rig folder (default: the one the last build/run/stack "
                                                 "used, named in C:/dev/hoi4-overnight/current; else "
                                                 "C:/dev/hoi4-overnight/<today>)")
    parser.add_argument("--real-user-dir", type=Path,
                        help="the person's HOI4 folder (default: found like the harness finds it, "
                             "ignoring HOI4_USER_DIR)")
    parser.add_argument("--game-dir", type=Path, default=DEFAULT_GAME_DIR)
    sub = parser.add_subparsers(dest="command", required=True)
    isolation = argparse.ArgumentParser(add_help=False)
    isolation.add_argument("--isolation", choices=ISOLATIONS, default=DEFAULT_ISOLATION,
                           help="hook (default): the game is spawned under a Frida hook that answers "
                                "SHGetFolderPathW(CSIDL_PERSONAL) with <rig>/docs, whose Paradox folder is "
                                "a junction to the rig's user folder (docs_hook.py; nothing written to "
                                "the install). install-json: the install's launcher-settings.json names "
                                "the rig's user folder for the night (12-17; measured not to work). "
                                "userdir: -userdir alone. -userdir is passed either way")

    pre = sub.add_parser("preflight", help="Phase 0 checks; JSON out; exit 0 only if all pass",
                         parents=[isolation])
    pre.add_argument("--min-idle", type=float, default=IDLE_NEEDED_S)
    pre.add_argument("--idle-until", metavar="HH:MM", help="wait for idle until this time, then fail")
    pre.add_argument("--no-claude-check", action="store_true")
    pre.add_argument("--spend-cap-usd", type=float)
    pre.add_argument("--min-disk-gb", type=float, default=DISK_NEEDED_GB)

    build = sub.add_parser("build", help="make the rig folder")
    build.add_argument("--save", type=Path, action="append", help="start save(s); the first is loaded")
    build.add_argument("--autosave", choices=AUTOSAVE_CHOICES, default="MONTHLY",
                       help="MONTHLY (default): a daily 88 MB save at speed 5 never settles for S9, "
                            "and each one is a full read for every responder")

    probe = sub.add_parser("probe", help="one launch-option probe (p1-p7); PASS/FAIL JSON; with "
                                         "install-json the swap is made and put back around it",
                           parents=[isolation])
    probe.add_argument("name", choices=sorted(PROBES))
    probe.add_argument("--variant", help="p3: hands_off|human_ai; p4: start_speed|auto_run; "
                                         "p5: hands_off; p6: setting|arg")
    probe.add_argument("--cap", type=float, default=PROBE_CAP_S, help="seconds before the kill")
    probe.add_argument("--min-idle", type=float, default=IDLE_NEEDED_S)

    sub.add_parser("hashes", help="SHA-256 of the real playset files, read-only")
    sub.add_parser("teardown", help="kill the rig's PIDs, re-hash and restore, write report.md")

    run = sub.add_parser("run", help="the whole night", parents=[isolation])
    run.add_argument("--save", type=Path, action="append")
    run.add_argument("--autosave", choices=AUTOSAVE_CHOICES, default="MONTHLY")
    run.add_argument("--probes", nargs="*", default=["p1", "p2", "p3", "p4", "p5", "p6"])
    run.add_argument("--skip-probes", action="store_true", help="use the existing launch-options.json")
    run.add_argument("--allow-fallback", action="store_true",
                     help="the owner's confirmation: if P1 FAILS, run in the person's folder after "
                          "live_setup prepare (default: stop)")
    run.add_argument("--idle-until", default="01:00")
    run.add_argument("--until", default="06:30")
    run.add_argument("--baseline-minutes", type=float, default=30.0)
    run.add_argument("--baseline-tag", action="append", metavar="TAG",
                     help="countries Phase 1 wants boot and daily state lines for (default: responders)")
    run.add_argument("--responder", action="append", metavar="TAG:PLAYER",
                     help="start `baked --tag TAG --player PLAYER --chat` (repeat for each LLM)")
    run.add_argument("--relaunch-at", metavar="HH:MM", default="03:00")
    run.add_argument("--s9-rule", help="the plan rule id S9 waits for after the relaunch")
    run.add_argument("--reflex-rule")
    run.add_argument("--reflex-state")
    run.add_argument("--no-claude-check", action="store_true")
    run.add_argument("--spend-cap-usd", type=float,
                     help=f"passed to the claude check and to responders as {SPEND_CAP_ENV}, "
                          "which the harness enforces (spend.py)")
    run.add_argument("--min-disk-gb", type=float, default=DISK_NEEDED_GB)
    run.add_argument("--live-channel", action="store_true",
                     help="the responders deliver through the live memory channel (Track 5)")
    _model_args(run)

    stack = sub.add_parser("stack", help="start one LLM country's whole stack in the rig "
                                         "(responder + world tree + live channel; docs/overnight.md)")
    stack.add_argument("--tag", required=True, help="the LLM's country, e.g. SOV")
    stack.add_argument("--vs", help="the person's country, e.g. GER (the rig posts as the person)")
    stack.add_argument("--no-person", action="store_true", help="LLM countries only")
    stack.add_argument("--llm-tags", help="every LLM country of the night, e.g. SOV,GER")
    stack.add_argument("--live-channel", action="store_true")
    stack.add_argument("--send-map", action="store_true")
    stack.add_argument("--overlay", action="store_true", help="also open the chat overlay (Everyone)")
    stack.add_argument("--spectate", action="store_true", help="the overlay shows LLM-LLM lines")
    stack.add_argument("--spend-cap-usd", type=float)
    stack.add_argument("--min-disk-gb", type=float, default=DISK_NEEDED_GB)
    _model_args(stack)
    return parser


def _model_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--chat-model", default=CHAT_MODEL,
                   help="every responder's chat model (the same for each country)")
    p.add_argument("--plan-model", default=PLAN_MODEL,
                   help="every responder's plan-job model (the same for each country)")


def real_user_dir(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit
    for candidate in paths.default_game_dirs():
        if candidate.is_dir():
            return candidate
    raise SystemExit("overnight: the person's HOI4 user folder was not found; pass --real-user-dir")


def _cli_probe(rig: Rig, ops, args, *, real_user: Path, out: Callable[[str], None]) -> int:
    """One probe. With install-json the install's file is swapped first and put back after it,
    whatever happens (the rig's game is killed by PID first)."""
    swapped = args.isolation == "install-json"
    previous = _stop_on_signals() if swapped else {}
    if swapped:
        atexit.register(_last_chance_restore, rig, ops)
    undone: dict = {"ok": True}
    code = 2
    try:
        refused = None
        if swapped:
            install = _install_dir(ops)
            if install is None:
                refused = "no game folder known: install-json isolation has nothing to swap"
            elif not _load(InstallSwap(install, rig).record).get("sha"):
                refused = "no Phase 0 hash of launcher-settings.json: run `overnight.py preflight` first"
            else:
                try:
                    InstallSwap(install, rig).swap(ops, log=out)
                except (OSError, InstallSwapRefused) as exc:
                    refused = f"install-json swap refused: {exc}"
        if refused:
            out(f"probe: {refused}")
        else:
            result = run_probe(args.name, rig, ops, real_user=real_user, cap_s=args.cap,
                               need_idle_s=args.min_idle, variant=args.variant, log=out)
            out(json.dumps(result.to_json(), indent=2, default=str))
            code = 0 if result.result == "PASS" else 1
    finally:
        if swapped:
            undone = restore_install(rig, ops, log=out)
        _restore_signals(previous)
    if not undone["ok"]:
        out(f"probe: THE GAME INSTALL'S {LAUNCHER_SETTINGS} WAS NOT PUT BACK: {undone['detail']}")
        return EXIT_INSTALL_NOT_RESTORED
    atexit.unregister(_last_chance_restore)
    return code


def main(argv: list[str] | None = None, *, ops=None, out: Callable[[str], None] = print) -> int:
    args = build_parser().parse_args(argv)
    rig = Rig(args.rig) if args.rig else default_rig()
    rig.isolation = getattr(args, "isolation", DEFAULT_ISOLATION)
    real_user = real_user_dir(args.real_user_dir)
    if native._norm(rig.user) == native._norm(real_user):
        raise SystemExit("overnight: the rig folder is the person's own folder")
    if args.command == "hashes":
        out(json.dumps({name: sha256(real_user / name) for name in REAL_TRACKED}, indent=2))
        return 0
    ops = ops or SystemOps(args.game_dir)
    if args.command == "preflight":
        rig.root.mkdir(parents=True, exist_ok=True)
        until = _clock_time(ops.now(), args.idle_until) if args.idle_until else None
        checks = preflight(rig, ops, real_user=real_user, need_idle_s=args.min_idle, idle_until=until,
                           check_claude=not args.no_claude_check, spend_cap_usd=args.spend_cap_usd,
                           min_disk_gb=args.min_disk_gb, game_dir=_install_dir(ops),
                           isolation=args.isolation, log=out)
        out(json.dumps([asdict(c) for c in checks], indent=2))
        return 0 if all(c.ok for c in checks) else 2
    if args.command in ("build", "run", "stack"):
        remember_rig(rig)
    if args.command == "build":
        manifest = build_rig(rig, real_user=real_user, repo_mod=REPO / "mod",
                             saves=args.save or _default_saves(real_user), autosave=args.autosave)
        out(json.dumps(manifest, indent=2, default=str))
        return 0
    if args.command == "probe":
        return _cli_probe(rig, ops, args, real_user=real_user, out=out)
    if args.command == "teardown":
        if (not rig.pids.is_file() and not RealFilesGuard(real_user, rig).record.is_file()
                and not InstallSwap(Path("."), rig).active()):
            # Nothing of a night here: a teardown that killed nothing must not read as clean
            # (after midnight the dated default named an empty folder, 12-17 review).
            out(f"teardown: {rig.root} has no pids.json and no Phase 0 snapshot: not the night's "
                "rig. Pass --rig <the night's folder>")
            return 2
        down = teardown(rig, ops, real_user=real_user, log=out)
        write_report(rig, down=down)
        out(json.dumps(down, indent=2, default=str))
        if not down["install_settings"]["ok"]:
            return EXIT_INSTALL_NOT_RESTORED
        return 0 if down["real_files"].get("unchanged") is not False and down["hoi4_closed"] else 1
    if args.command == "stack":
        return run_stack(rig, ops, args, real_user=real_user, log=out)
    return run_night(rig, ops, args, real_user=real_user, log=out)


if __name__ == "__main__":
    sys.exit(main())
