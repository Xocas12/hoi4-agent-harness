"""The country numbers of a playset with its own country tags (#1198).

The command DLL names a country by the engine's index: its 1-based place in the list the game built
from ``common/country_tags`` when it started. In vanilla the install's files give it
(``prodcmd.tag_indexes``). A conversion mod has its own list, so the number is taken from two
sources that must agree:

* the running game's own text save, whose ``countries={ TAG={ .. } .. }`` lists every country in
  index order, the ones not in play and the unused civil war tags included;
* the playset's merged ``common/country_tags`` files, in the order the game loads them.

A wrong number would act for another country, so nothing is posted (``prodcmd.NotNow``) when they
differ, when no save was written since the game started, and while the switch is off. After a launch
the session asks for that save itself, once per game process (:meth:`CountryIndexes.tick`, #1206),
and an order that comes first waits for it.

The order is fixed when the game starts: a civil war or a released country takes a tag that is on
the list already (D01 and up, or its own). Nothing here relies on that: the newest save is read
again whenever it changes.

That a place in this list is the DLL's number is proven live in vanilla only. In such a mod the
orders are therefore off until a live check has passed (``scripts/country_index_probe.py``) and
somebody turns them on:

    python -m hoi4_harness.country_index status|on|off [--user-dir DIR] [--game-dir DIR]

``on`` is remembered per country list, in ``country_index.json`` in the harness home. A mod update
that changes the list is off again. A running session sees the switch at its next order.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import cmdchannel, home, playset_names, prodcmd, save_guard
from .prodcmd import NotNow
from .shared_read import read_shared

SWITCH = "country_index.json"
#: Seconds between two looks at whether the first save is still missing, and the longest wait for it.
LOOK_S, FIRST_WAIT_S = 15.0, 90.0
#: How every country's block begins in a 1.20 text save. The save breaks lines oddly inside some
#: blocks, so the place in the line proves nothing; a format this does not match gives a list that
#: differs from the files, and nothing is posted.
_COUNTRY = re.compile(rb"\n\s*([A-Z][A-Z0-9]{2})=\{\s*instances_counter=")


def save_order(data: bytes) -> list[str]:
    """The country tags of a text save, in its order; [] when it has none (a binary save)."""
    start = data.find(b"\ncountries={") if data.startswith(b"HOI4txt") else -1
    return [] if start < 0 else [t.decode() for t in _COUNTRY.findall(data, start)]


def file_order(playset) -> list[str]:
    """The playset's country tags in the order the game loads them (replace_path honoured)."""
    out: dict[str, None] = {}
    for path in playset.layered("common/country_tags"):
        for row in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            m = prodcmd._TAG.match(row.split("#")[0])                      # noqa: SLF001
            if m:
                out.setdefault(m.group(1))
    return list(out)


def digest(order: list[str]) -> str:
    return hashlib.sha256(" ".join(order).encode()).hexdigest()[:16]


def own_tags(mods) -> bool:
    """A mod of the playset has country tags of its own, so the install's files are not the list."""
    return any(any((Path(m) / "common" / "country_tags").glob("*.txt")) for m in mods)


# --- the switch -------------------------------------------------------------------------------

def _switched() -> list[str]:
    try:
        on = json.loads((home.home_dir() / SWITCH).read_text(encoding="utf-8"))["on"]
        return [x for x in on if isinstance(x, str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def switched_on(order: list[str]) -> bool:
    return digest(order) in _switched()


def switch(order: list[str], on: bool) -> Path:
    path = home.home_dir() / SWITCH
    keep = [x for x in _switched() if x != digest(order)]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"on": keep + [digest(order)] * on}, indent=1), encoding="utf-8")
    return path


# --- the numbers ------------------------------------------------------------------------------

def difference(saved: list[str], files: list[str]) -> str:
    """Where the two lists part, in words; "" when they are the same."""
    if saved == files:
        return ""
    for n, (a, b) in enumerate(zip(saved, files, strict=False), 1):
        if a != b:
            return f"country {n} is {a} in the running game and {b} in the playset's files"
    return f"the running game has {len(saved)} countries and the playset's files {len(files)}"


class CountryIndexes:
    """``indexes() -> {tag: index}`` for the command routes, or NotNow with the reason.

    ``mods()`` is the playset's mod folders in load order. ``started()`` is when the running game's
    process began (epoch seconds, None when not known): an older save may be another game's."""

    def __init__(self, game_dir: Path, mods: Callable[[], list[Path]], autosave: Path,
                 started: Callable[[], float | None], *, log=None,
                 clock=time.monotonic, sleep=time.sleep):
        self.game_dir, self.mods, self.started = Path(game_dir), mods, started
        #: whether the command channel is in the game (for_session: the link's)
        self.ready: Callable[[], bool] = lambda: True
        self.saves = (Path(autosave), Path(autosave).with_name(save_guard.KEEP_NAME))
        self._log = log or (lambda message: None)
        self._lock = threading.Lock()                   # the desk, the chat and the holds ask
        self._read: tuple | None = None
        self._order: list[str] = []
        self._told = False
        #: fresh_save.FreshSave, set by the runner: what the first save is asked through. None: an
        #: order before the game's first save is refused.
        self.fresh = None
        self._clock, self._sleep = clock, sleep
        self._look_at = float("-inf")
        self._looking: threading.Thread | None = None
        #: the game process (its start) whose first save was waited for in full and did not come
        self._gave_up: float | None = None

    def __call__(self) -> dict[str, int]:
        mods = self.mods()
        if not own_tags(mods):
            return prodcmd.tag_indexes(self.game_dir, mods)
        playset = playset_names.playset_of(self.game_dir, mods)
        files = file_order(playset) if playset is not None else []
        if not files:
            raise NotNow("the playset's country tags could not be read")
        if not switched_on(files):
            if not self._told:
                self._told = True
                self._log("direct orders that name a country are off: this playset has its own "
                          "country tags and their numbers are not confirmed in a running game. "
                          "Check with scripts/country_index_probe.py, then turn them on: "
                          "python -m hoi4_harness.country_index on")
            raise NotNow("the country numbers of this mod are not confirmed in a running game yet")
        why = difference(self._saved(), files)
        if why:
            raise NotNow(f"the running game's country list is not the playset's: {why}")
        return {tag: n for n, tag in enumerate(files, 1)}

    def _written(self, started: float | None) -> list[tuple]:
        """The saves on disk that the game process begun at ``started`` wrote."""
        found = []
        for path in self.saves:
            try:
                st = path.stat()
            except OSError:
                continue
            if started is not None and st.st_mtime >= started:
                found.append((st.st_mtime_ns, st.st_size, path))
        return found

    def _first(self, started: float | None) -> None:
        """Get this game process its first save, by asking or by waiting for the one another
        responder asked for. Waits at most ``FIRST_WAIT_S``, and in full once per process."""
        if self.fresh is None or started is None or self._gave_up == started:
            return
        end = self._clock() + FIRST_WAIT_S
        if self.fresh.first(started) or not self.fresh.first_asked(started):
            return                                # written, or the game takes none now
        while not self._written(started):
            if self._clock() >= end:
                self._gave_up = started
                return
            self._sleep(0.5)

    def tick(self) -> None:
        """From the responder's tick: have the game's first save made as soon as its command channel
        is ready, so the opening orders find it. Never waits and never raises."""
        now = self._clock()
        if self.fresh is None or now < self._look_at or (self._looking and self._looking.is_alive()):
            return
        self._look_at = now + LOOK_S
        self._looking = threading.Thread(target=self._look, name="first-save", daemon=True)
        self._looking.start()

    def _look(self) -> None:
        try:
            mods = self.mods()
            if not own_tags(mods) or not self.ready():
                return
            playset = playset_names.playset_of(self.game_dir, mods)
            started = self.started()
            if playset is not None and switched_on(file_order(playset)) and not self._written(started):
                self._first(started)
        except Exception as exc:  # noqa: BLE001 - the order itself says what is wrong
            self._log(f"country numbers: {type(exc).__name__}: {exc}")

    def _saved(self) -> list[str]:
        """The country order of the newest save this game wrote."""
        started = self.started()
        found = self._written(started)
        if not found:
            self._first(started)
            found = self._written(started)
        if not found:
            raise NotNow("the running game has written no save yet to read its country list from",
                         later=True)
        newest = max(found)
        with self._lock:
            if newest != self._read:
                try:
                    data = read_shared(newest[2])           # never in the game's way (#1467)
                except OSError as exc:
                    raise NotNow(f"the save could not be read ({exc})", later=True) from exc
                order = save_order(data)
                if not order:
                    raise NotNow("the save lists no countries (still being written, or not text)",
                                 later=True)
                self._read, self._order = newest, order
            return list(self._order)


def for_session(game_dir: Path, user: Path, link, *, log=None) -> CountryIndexes:
    """The numbers for a session's command routes: the user folder's playset, read at each order,
    and the saves of the game ``link`` (cmdchannel.Link) is in."""
    def mods() -> list[Path]:
        # Refused when the playset cannot be read: the engine takes an order for whatever country
        # the index names.
        from .playset_files import enabled_mod_dirs

        try:
            return [f for f in enabled_mod_dirs(user)[1] if f.is_dir()]
        except Exception as exc:  # noqa: BLE001
            raise NotNow(f"the playset could not be read ({type(exc).__name__}: {exc})") from exc

    def started() -> float | None:
        pid = getattr(link, "pid", None)
        return cmdchannel.process_started(pid) if pid else None

    out = CountryIndexes(game_dir, mods, Path(user) / "save games" / "autosave.hoi4", started, log=log)
    out.ready = lambda: link.channel() is not None
    return out


def main(argv: list[str] | None = None) -> int:
    from .play_session import use_user_dir
    from .playset_files import enabled_mod_dirs
    from .setup_model import find_install

    ap = argparse.ArgumentParser(prog="python -m hoi4_harness.country_index",
                                 description="Direct orders by country number in a mod with its "
                                             "own country tags: show, turn on, turn off.")
    ap.add_argument("what", choices=("status", "on", "off"))
    ap.add_argument("--user-dir", type=Path, help="as given to play-ai --user-dir")
    ap.add_argument("--game-dir", type=Path)
    a = ap.parse_args(argv)
    if a.user_dir:
        user = a.user_dir.resolve()
        use_user_dir(user, user / "harness-runs", os.environ)       # play-ai's rule for the home
    else:
        from .paths import find_game_dir

        user = find_game_dir()
    game = a.game_dir or find_install()
    if user is None or game is None:
        print("Hearts of Iron IV was not found (pass --user-dir and --game-dir)", file=sys.stderr)
        return 1
    mods = [f for f in enabled_mod_dirs(Path(user))[1] if f.is_dir()]
    if not own_tags(mods):
        print("This playset uses the base game's country tags: these orders are always on.")
        return 0
    order = file_order(playset_names.playset_of(game, mods))
    if a.what != "status":
        print(f"written: {switch(order, a.what == 'on')}")
    print(f"{len(order)} countries, list {digest(order)}: direct orders that name a country are "
          f"{'on' if switched_on(order) else 'off'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
