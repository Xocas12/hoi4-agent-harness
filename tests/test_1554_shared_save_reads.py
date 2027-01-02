"""#1554: the desk's read of a save for an order blocked the game's own save.

With nobody playing, the save a route asks for is the game's own ``autosave.hoi4``
(save_guard._unattended), and the desk, the production route, the projects route, the production
ledger and the focus picture read it with ``Path.read_text``: Python's own open, which on Windows
does not share delete. The game writes its next save to ``autosave_temp.hoi4``, removes
``autosave.hoi4`` and renames the temporary file over it; while one of those reads had the file
open the removal failed (errno 13), the fault of #1467 again, on the path every order takes. Six
readers of a save's head did the same for 8 bytes to 4 KB.

Each reader is run here at its own point of reading, and at every opening of a save for reading
the file is removed and the next one renamed over it while the handle is still open, which is what
the game does. Every opening must be the shared one (shared_read.open_shared) and every removal
and rename must go through. On Windows a plain open fails the rename itself; elsewhere nothing
blocks a rename, and the kind of the opening is what fails the test.
"""

from __future__ import annotations

import builtins
import contextlib
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    baked,
    bench,
    bench_live,
    decisions,
    deskcmd,
    effects,
    fresh_save,
    prod_ledger,
    projectcmd,
    rehearsal_grade,
    save_prep,
    shared_read,
    soak,
    soak_saves,
    world,
)
from hoi4_harness import save_guard as G
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.campaign import briefer, switch
from hoi4_harness.micro import own_units, probe805
from test_502_event_diplomacy_commands import Game as EventGame
from test_502_event_diplomacy_commands import events
from test_502_production_commands import Game as LinesGame
from test_502_production_commands import route as lines_route

SAVE = (b'HOI4txt\r\ndate="1945.7.10.12"\r\nplayer="GER"\r\ncountries={\r\n\tGER={\r\n\t\tfocus={\r\n'
        b'\t\t\tcompleted="a_focus"\r\n\t\t}\r\n\t}\r\n}\r\nchecksum="abc"')


class Watched:
    """Every opening of a save in ``folder`` for reading, and the game's next save at each."""

    def __init__(self, folder: Path):
        self.folder = Path(folder).resolve()
        self.opened: list[tuple[str, str]] = []             # (file name, "shared" or "plain")
        self.blocked: list[str] = []                        # the removals and renames that failed
        self.renamed = 0
        self._inside = threading.local()
        self._real_shared = shared_read.open_shared
        self._real_open = builtins.open
        self._real_path_open = Path.open

    def _ours(self, path) -> Path | None:
        try:
            path = Path(os.fspath(path)).resolve()
        except (TypeError, ValueError, OSError):
            return None
        return path if path.suffix == ".hoi4" and path.parent == self.folder else None

    def _next_save(self, path: Path) -> None:
        """What the game does when it writes a save: the next one is written beside it, the old
        one removed and the new one renamed over it. The same bytes and the same stamp, so the
        reader under test goes on as if nothing had happened, which is the point."""
        if getattr(self._inside, "game", False):
            return
        self._inside.game = True
        try:
            with self._real_shared(path) as held:
                data = held.read()
            stat = path.stat()
            temp = path.with_name(path.stem + "_temp.hoi4")
            with self._real_open(temp, "wb") as out:
                out.write(data)
            os.utime(temp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            try:
                os.remove(path)
                os.rename(temp, path)
                self.renamed += 1
            except OSError as exc:
                self.blocked.append(f"{path.name}: {type(exc).__name__} (errno {exc.errno})")
                with contextlib.suppress(OSError):
                    os.remove(temp)
        finally:
            self._inside.game = False

    def shared(self, path):
        ours = None if getattr(self._inside, "game", False) else self._ours(path)
        self._inside.quiet = getattr(self._inside, "quiet", 0) + 1
        try:
            handle = self._real_shared(path)
        finally:
            self._inside.quiet -= 1
        if ours is not None:
            self.opened.append((ours.name, "shared"))
            self._next_save(ours)
        return handle

    def _plain(self, path, mode, opened):
        reading = isinstance(mode, str) and not set(mode) & set("wax+")
        ours = self._ours(path) if reading and not getattr(self._inside, "quiet", 0) \
            and not getattr(self._inside, "game", False) else None
        handle = opened()
        if ours is not None:
            self.opened.append((ours.name, "plain"))
            self._next_save(ours)
        return handle

    def open(self, file, mode="r", *args, **kw):
        if isinstance(file, int):
            return self._real_open(file, mode, *args, **kw)
        return self._plain(file, mode, lambda: self._real_open(file, mode, *args, **kw))

    def path_open(self, path, mode="r", *args, **kw):
        real = self._real_path_open
        self._inside.quiet = getattr(self._inside, "quiet", 0) + 1     # counted once, here
        try:
            opened = real(path, mode, *args, **kw)
        finally:
            self._inside.quiet -= 1
        return self._plain(path, mode, lambda: opened)

    def plain(self) -> list[str]:
        return [name for name, kind in self.opened if kind == "plain"]


@pytest.fixture
def watched(tmp_path, monkeypatch):
    folder = tmp_path / "save games"
    folder.mkdir()
    watch = Watched(folder)
    monkeypatch.setattr(shared_read, "open_shared", watch.shared)
    # and the copies bound by name at import: off Windows the real one is a plain open, which the
    # watch would count as plain (CI's Linux and macOS jobs, 01-02)
    for module in (sg, G):
        monkeypatch.setattr(module, "open_shared", watch.shared)
    monkeypatch.setattr(builtins, "open", watch.open)
    monkeypatch.setattr(Path, "open", lambda self, mode="r", *a, **kw: watch.path_open(self, mode, *a, **kw))
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    return watch


def _never_in_the_games_way(watch: Watched, what: str, at_least: int = 1) -> None:
    assert len(watch.opened) >= at_least, f"{what}: no save was opened for reading ({watch.opened})"
    assert not watch.blocked, f"{what}: the game's removal and rename failed: {watch.blocked}"
    assert not watch.plain(), f"{what}: opened without sharing delete: {watch.plain()}"
    assert watch.renamed == len(watch.opened), what


def _save(folder: Path, name: str = "autosave.hoi4", data: bytes = SAVE) -> Path:
    path = folder / name
    with open(path, "wb") as out:
        out.write(data)
    return path


# --- the watcher itself ---------------------------------------------------------------------------


def test_1554_the_check_itself_tells_a_plain_open_from_a_shared_one(watched):
    """Without this the tests below could pass for never seeing an opening at all."""
    path = _save(watched.folder)
    assert path.read_text(encoding="utf-8", errors="replace").startswith("HOI4txt")
    with open(path, "rb") as handle:
        handle.read(8)
    assert watched.plain() == ["autosave.hoi4", "autosave.hoi4"]
    if os.name == "nt":
        assert len(watched.blocked) == 2 and "PermissionError" in watched.blocked[0], watched.blocked
    seen = len(watched.opened)
    assert shared_read.read_shared(path, 8) == b'HOI4txt\r'
    assert watched.opened[seen:] == [("autosave.hoi4", "shared")]
    assert watched.renamed == (1 if os.name == "nt" else 3) and path.read_bytes() == SAVE


# --- an order's read --------------------------------------------------------------------------------


@pytest.mark.parametrize("person", [False, True], ids=["nobody plays", "a person plays"])
def test_1554_the_desks_read_for_an_order_is_never_in_the_games_way(watched, monkeypatch, person):
    monkeypatch.setitem(G._CONFIG, "person", person)
    game = EventGame(watched.folder)
    route = events(game)
    text = route._save(game)
    assert text.startswith("HOI4txt") and game.saves == 1
    _never_in_the_games_way(watched, "the desk's read")
    if not person:                                          # the game's own file is what was read
        assert ("autosave.hoi4", "shared") in watched.opened


@pytest.mark.parametrize("person", [False, True], ids=["nobody plays", "a person plays"])
def test_1554_the_production_routes_read_is_never_in_the_games_way(watched, monkeypatch, tmp_path, person):
    monkeypatch.setitem(G._CONFIG, "person", person)
    game = LinesGame(watched.folder, lines=[{"id": 6001, "design": 222, "factories": 3}])
    route = lines_route(game, tmp_path)
    route._read(game, force=True)
    assert game.saves == 1 and route._read_at is not None   # read, whole and taken
    _never_in_the_games_way(watched, "the production route's read")
    if not person:
        assert ("autosave.hoi4", "shared") in watched.opened


# --- the reads of the newest save on disk -----------------------------------------------------------


def test_1554_the_projects_routes_look_at_the_newest_save_is_never_in_the_games_way(watched):
    path = _save(watched.folder)
    route = SimpleNamespace(autosave=path, _looked=None)
    assert projectcmd.ProjectRoute._newest(route).startswith("HOI4txt")
    _never_in_the_games_way(watched, "the projects route's look")


def test_1554_the_production_ledgers_read_is_never_in_the_games_way(watched):
    path = _save(watched.folder)
    ledger = prod_ledger.Ledger("GER", persist=False)
    ledger.observe_file(path)
    _never_in_the_games_way(watched, "the production ledger's read")


def test_1554_the_focus_pictures_read_is_never_in_the_games_way(watched):
    path = _save(watched.folder)
    picture = decisions.save_focus(path, "GER")
    assert picture is not None and picture[0] == ["a_focus"] and picture.saved == "1945-07-10"
    _never_in_the_games_way(watched, "the focus picture's read")


def test_1554_the_requests_outcome_read_is_never_in_the_games_way(watched):
    _save(watched.folder, "autosave_1945_07_10_12.hoi4")
    text = fresh_save.read_newer(watched.folder, "1945-07-01", "1945-07-20", 0.0)
    assert text.startswith("HOI4txt")
    _never_in_the_games_way(watched, "the requests' outcome read")


def test_1554_the_raid_warnings_read_is_never_in_the_games_way(watched):
    path = _save(watched.folder)
    route = deskcmd.RaidRoute("GER", lambda o, r=None: None, lambda: None, path, lambda: {"GER": 5}, None,
                              unproven=True)
    found, note = route.read_saves()
    assert found == [] and "incoming raids from the save autosave.hoi4 (1945" in note
    _never_in_the_games_way(watched, "the raid warning's read")


# --- the reads of a save's head ---------------------------------------------------------------------


HEADS = {
    "the historical focus setting": lambda path: sg.read_historical_ai(path),
    "a game rule": lambda path: sg.read_game_rule(path, "allow_release_nations"),
    "the day a save is of": lambda path: baked._save_day(path),                   # noqa: SLF001
    "the date at a save's head": lambda path: baked._save_head_date(path),        # noqa: SLF001
    "the micro's date of a save": lambda path: own_units.save_date(path),
    "the campaign's newest save by date": lambda path: briefer._newest_not_after(   # noqa: SLF001
        path.parent, "1945.7.11", None),
}


@pytest.mark.parametrize("name", list(HEADS))
def test_1554_a_read_of_a_saves_head_is_never_in_the_games_way(watched, name):
    path = _save(watched.folder)
    HEADS[name](path)
    _never_in_the_games_way(watched, name)


def test_1554_the_worlds_look_at_what_kind_of_save_it_is_is_never_in_the_games_way(watched):
    path = _save(watched.folder, data=b"HOI4bin" + bytes(64))
    with pytest.raises(ValueError, match="binary save"):
        world.read_world(path, "GER")
    _never_in_the_games_way(watched, "the world's look at the kind of save")


# --- the tools that read or copy a save beside a game ------------------------------------------------


def _snapshot(path: Path, out: Path) -> None:
    keeper = soak_saves.Snapshots(path, out, every_days=1)
    keeper._done = None                                     # the save standing there is this run's
    keeper.tick()                                           # seen
    keeper.tick()                                           # still the same: read and kept
    assert keeper.kept == 1 and not keeper.error, keeper.error


def _wars(path: Path, out: Path) -> None:
    tracker = bench_live.WarTracker("GER")
    tracker.baseline(path)
    tracker.update(path)


TOOLS = {
    "a tool's text of a save": lambda path, out: shared_read.text_shared(path),
    "the bench's digest of its start save": lambda path, out: bench._digest(path),         # noqa: SLF001
    "the bench's copy of its start save": lambda path, out: bench.prepare(
        SimpleNamespace(key="T"), path.parent, source=path),
    "the live bench's count of a war's losses": _wars,
    "the bookmark's copy of a save": lambda path, out: baked._copy_atomic(                  # noqa: SLF001
        path, out / "kept.hoi4"),
    "what the orders changed in a save": lambda path, out: effects.parse_save(path, ["GER"]),
    "the soak's look at whose seat a save is": lambda path, out: soak.save_seat(path),
    "the soak's snapshot of the autosave": _snapshot,
    "the save prep's read and copy": lambda path, out: save_prep.prepare(
        path, path.with_name("prepared.hoi4")),
    "the probe's look at a save's divisions": lambda path, out: probe805.compare(path, "GER", [], []),
    "the campaign's look at who plays": lambda path, out: switch.save_player(path),
    "the grader's date of a save": lambda path, out: rehearsal_grade.save_date(path),
    "the grader's text of a save": lambda path, out: rehearsal_grade.Run.text(
        SimpleNamespace(_cache={}), path),
}


@pytest.mark.parametrize("name", list(TOOLS))
def test_1554_a_tool_that_reads_or_copies_a_save_is_never_in_the_games_way(watched, tmp_path, name):
    path = _save(watched.folder)
    TOOLS[name](path, tmp_path)
    _never_in_the_games_way(watched, name)


def test_1554_a_tools_text_of_a_save_is_what_read_text_gave(tmp_path):
    kinds = (SAVE, b"HOI4txt\r\nname=\"a\rb\"\r\r\n\xf3\xe2\x84", b"", b"\xef\xbb\xbfHOI4txt\n")
    for n, data in enumerate(kinds):
        path = tmp_path / f"{n}.hoi4"
        path.write_bytes(data)
        assert shared_read.text_shared(path) == path.read_text(encoding="utf-8", errors="replace")
        with shared_read.open_text_shared(path) as shared, \
                open(path, encoding="utf-8", errors="replace") as own:
            assert shared.read(9) == own.read(9)


def test_1554_a_copy_onto_the_file_itself_is_refused_as_shutil_refuses_it(tmp_path):
    import shutil

    path = tmp_path / "autosave.hoi4"
    path.write_bytes(SAVE)
    with pytest.raises(shutil.SameFileError):
        shared_read.copy_shared(path, tmp_path / "AUTOSAVE.hoi4" if os.name == "nt" else path)
    assert path.read_bytes() == SAVE                        # and the save is not emptied
    shared_read.copy_shared(path, tmp_path / "copy.hoi4")
    assert (tmp_path / "copy.hoi4").read_bytes() == SAVE


#: The reads and copies of a save that are made with more of a tool around them than a test
#: here can stand in for: the line as it was, which must be gone from the file.
GONE = {
    "cli.py": ['Path(args.save).read_text(encoding="utf-8", errors="replace")'],
    "r10_scenarios.py": ['Path(save).read_text(encoding="utf-8", errors="replace")'],
    "sensing_audit.py": ['facts(path.read_text(encoding="utf-8", errors="replace"), me)'],
    "bench.py": ["shutil.copyfile(source, keep)", "shutil.copyfile(source, target)"],
    "bench_live.py": ['shutil.copyfile(start_save, run_dir / "start.hoi4")',
                      "shutil.copyfile(autosave, end)"],
    "soak.py": ["shutil.copyfile(autosave,"],
    "micro/probe805.py": ["shutil.copyfile(path,"],
    "campaign/runner.py": ['open(self.saves.save_dir / saves[0]["name"], "rb")'],
}


def test_1554_the_tools_plain_reads_and_copies_of_a_save_are_gone():
    src = Path(sg.__file__).resolve().parents[1]
    for name, lines in GONE.items():
        text = (src / name).read_text(encoding="utf-8")
        for line in lines:
            assert line not in text, f"{name}: {line}"


# --- the lock itself --------------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="the lock is Windows' own")
def test_1554_windows_the_desks_read_goes_on_while_the_game_writes_its_next_save(tmp_path, monkeypatch):
    """The fault as it was live, nobody playing: the game removes autosave.hoi4 and renames its
    next save over it while the desk's read of that file is under way on another thread. The
    read here is held open for as long as the game takes."""
    folder = tmp_path / "save games"
    folder.mkdir()
    monkeypatch.setitem(G._CONFIG, "person", False)
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    game = EventGame(folder)
    route = events(game)
    auto, temp = game.autosave, folder / "autosave_temp.hoi4"
    reading, go_on = threading.Event(), threading.Event()
    real = shared_read.open_shared

    def slow(path):
        handle = real(path)
        if Path(path) == auto:
            reading.set()
            go_on.wait(20)
        return handle

    monkeypatch.setattr(shared_read, "open_shared", slow)
    got: dict = {}
    desk = threading.Thread(target=lambda: got.update(text=route._save(game)), name="desk-read")
    desk.start()
    try:
        assert reading.wait(10), "the desk's read did not open the save through the shared opener"
        was = auto.stat().st_size
        with open(temp, "wb") as out:
            out.write(b"HOI4txt\nthe game's next save\n")
        os.remove(auto)                                     # errno 13 with a plain open
        os.rename(temp, auto)
    finally:
        go_on.set()
        desk.join(20)
    assert not desk.is_alive()
    assert got["text"].startswith("HOI4txt") and len(got["text"]) >= was - 64     # the save it opened
    assert auto.read_bytes() == b"HOI4txt\nthe game's next save\n"              # and the next is in place
