"""#680: the gate before a memory write or a DLL injection identifies the game it guards. A
process the session did not launch is adopted only when its command line names the session's
user folder; the ironman gate is checked again when the game's save changes, by the command
channel's Link and by the live channel's LiveLink."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import cmdchannel, memchannel, session_pids
from hoi4_harness.responder import LiveLink
from hoi4_harness.session_pids import GamePids

TEXT = b"HOI4txt\ndate=\"1936.1.1.12\"\nironman=no\n"
IRONMAN = b"HOI4bin" + b"\0" * 64


class Games:
    def __init__(self):
        self.running: dict[int, float] = {}

    def __call__(self):
        return list(self.running.items())


def test_680_a_second_game_process_on_the_persons_own_folder_is_refused(tmp_path):
    games, lines = Games(), {}
    session_folder = tmp_path / "session user"
    book = GamePids(tmp_path / "pids.json", since=2000.0, find=games, user_dir=session_folder,
                    cmdline=lambda pid: lines.get(pid))
    book.reset()
    games.running[50] = 2001.0
    book.record(50)                                   # the game the session launched
    assert book.refresh() == [50]
    del games.running[50]                             # it crashes
    assert book.refresh() == []
    games.running[60] = 2100.0                        # the person starts HOI4 from Steam
    lines[60] = r'"C:\Program Files (x86)\Steam\steamapps\common\Hearts of Iron IV\hoi4.exe"'
    assert book.refresh() == []
    assert memchannel.allowed_pids([book.path]) == set()
    games.running[70] = 2200.0                        # started on the session's folder
    lines[70] = f'hoi4.exe -userdir={str(session_folder).upper()}\\'
    assert book.refresh() == [70]


def test_680_without_a_folder_or_owner_nothing_is_adopted(tmp_path):
    games = Games()
    book = GamePids(tmp_path / "pids.json", since=0.0, find=games)
    games.running[5] = 10.0
    assert book.refresh() == []


def test_680_the_folder_match_ignores_case_and_slashes():
    assert session_pids.names_folder("x -userdir=c:/a/b/", Path("C:\\A\\B"))
    assert not session_pids.names_folder("x -userdir=c:/a/bc", Path("C:\\A\\X"))
    assert not session_pids.names_folder(None, Path("C:\\A"))


def _save(folder: Path, name: str, body: bytes, mtime: float) -> Path:
    import os

    path = folder / name
    path.write_bytes(body)
    os.utime(path, (mtime, mtime))
    return path


def test_680_the_command_link_lets_go_when_the_game_loads_an_ironman_save(tmp_path):
    saves = tmp_path / "save games"
    saves.mkdir()
    _save(saves, "autosave.hoi4", TEXT, 1000)

    def newest():
        return max(saves.glob("*.hoi4"), key=lambda p: p.stat().st_mtime)

    said: list[str] = []
    connected = []
    link = cmdchannel.Link([tmp_path / "pids.json"], newest, tmp_path / "x.dll", log=said.append,
                           pids_fn=lambda: [42], retry_s=0.0,
                           connect_fn=lambda pid, **kw: connected.append(kw["save"]) or SimpleNamespace())
    first = link.channel()
    assert first is not None and link.channel() is first
    _save(saves, "autosave_1936_2.hoi4", TEXT, 2000)  # another text save: still fine
    assert link.channel() is first
    _save(saves, "ironman.hoi4", IRONMAN, 3000)       # the person loaded an ironman game
    assert link.channel() is None
    assert "ironman" in link.error and any("let go of PID 42" in line for line in said)


def test_680_the_live_link_detaches_when_the_save_changes_to_ironman(tmp_path):
    saves = tmp_path / "save games"
    saves.mkdir()
    _save(saves, "autosave.hoi4", TEXT, 1000)
    link = LiveLink("GER", pid_files=[tmp_path / "pids.json"], save_dir=saves,
                    game_log=tmp_path / "game.log", mod_dir=tmp_path, run_dir=tmp_path)
    link.session, link._pid, link._checked = SimpleNamespace(), 42, -10.0
    link._gate_save = link._save()
    import hoi4_harness.responder as R

    alive = R._session_alive
    R._session_alive = lambda session: True
    try:
        (tmp_path / "pids.json").write_text(
            '[{"pid": 42, "role": "game", "image": "hoi4.exe", "status": "live"}]', encoding="utf-8")
        import sys

        if sys.platform != "win32":
            from hoi4_harness import plat

            image = sorted(plat.game_images())[0]
            (tmp_path / "pids.json").write_text(
                f'[{{"pid": 42, "role": "game", "image": "{image}", "status": "live"}}]',
                encoding="utf-8")
        assert link._game_gone() is None
        _save(saves, "ironman.hoi4", IRONMAN, 3000)
        link._checked = -10.0
        assert "ironman" in (link._game_gone() or "")
    finally:
        R._session_alive = alive
