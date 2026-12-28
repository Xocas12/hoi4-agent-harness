"""#1206: in a mod with its own country tags the country numbers come from a save the running game
wrote, and after a launch there is none. The session has one made, once per game process, whatever
--fresh-save says; and the LLM is told when op 99 dropped a save's old spy steers."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, country_index, playset_files, prodcmd, save_guard
from hoi4_harness.mb_ops import check_leaf, dropped_notes
from test_1198_country_index import FILES, text


class Session:
    """A playset with its own tags, a game started 100 s ago that writes a save when asked, and the
    routes and askers of its responders, wired as the runner does."""

    def __init__(self, root: Path, monkeypatch, *, person=None, mods=True, on=True):
        monkeypatch.setenv("HOI4_HARNESS_HOME", str(root / "home"))
        for name in ("game", "mod"):
            folder = root / name / "common" / "country_tags"
            folder.mkdir(parents=True)
            (folder / "00.txt").write_text("".join(f'{t} = "x"\n' for t in FILES), encoding="utf-8")
        self.saves = root / "save games"
        self.saves.mkdir()
        (root / "dll").write_bytes(b"MZ")
        self.root, self.person, self.said, self.posts = root, person, [], []
        self.at_menu, self.slow = False, 0.0
        self.attached = True
        self.started = time.time() - 100
        monkeypatch.setattr(playset_files, "enabled_mod_dirs",
                            lambda user: ([], [root / "mod"] if mods else []))
        monkeypatch.setattr(country_index.cmdchannel, "process_started", lambda pid: self.started)
        link = SimpleNamespace(channel=lambda: self if self.attached else None, pid=7,
                               pid_files=[root / "pids.json"])
        monkeypatch.setattr(cli, "_command_link", lambda *a, **k: link)
        save_guard.configure(self.saves / "autosave.hoi4", person=person is not None)
        if on:
            country_index.switch(FILES, True)

    def post_wait(self, recipe, timeout):
        if self.at_menu:
            return SimpleNamespace(posted=False, refused="no game yet")
        self.posts.append(recipe.name)
        time.sleep(self.slow)
        (self.saves / "autosave.hoi4").write_bytes(text(FILES).encode())
        return SimpleNamespace(posted=True, refused=None)

    def numbers(self, tag="GER"):
        args = SimpleNamespace(command_route="diplomacy", command_dll=None, pid_files=[], live_save=None,
                               game_dir=str(self.root / "game"), fresh_save=None, tag=tag)
        delivery = SimpleNamespace(deliver=lambda order: None, command_routes={})
        cli._command_routes(args, tag, delivery, None, self.root, self.root, self.said.append)
        out = delivery.country_numbers
        out.fresh = cli._fresh_save(args, self.person, self.root, self.root, None, self.said.append)
        assert out.fresh.effective == "off"
        return out


def settle(numbers):
    numbers.tick()
    if numbers._looking:
        numbers._looking.join(20)


def test_1206_the_session_asks_once_when_the_channel_is_ready_with_fresh_save_off(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    ger, rus = s.numbers("GER"), s.numbers("RUS")
    s.attached = False
    settle(ger)
    assert s.posts == []                                      # the game is not up yet
    assert not any("first save" in line for line in s.said)   # and it is not even tried
    s.attached, ger._look_at, s.slow = True, 0, 1.0           # both look before the save is there
    threads = [threading.Thread(target=settle, args=(n,)) for n in (ger, rus)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert s.posts == ["CAutosave"]
    assert ger()["RUS"] == rus()["RUS"] == 2 and s.posts == ["CAutosave"]


def test_1206_an_order_that_comes_first_waits_for_the_save(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    old = s.saves / "autosave.hoi4"
    old.write_bytes(text(list(reversed(FILES))).encode())     # another game's, from before the launch
    os.utime(old, (s.started - 50, s.started - 50))
    assert s.numbers()()["RUS"] == 2 and s.posts == ["CAutosave"]


def test_1206_an_order_waits_for_the_save_another_country_asked_for(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    (tmp_path / "first_save.started").write_text(f"{s.started:.3f}", encoding="utf-8")
    later = threading.Timer(1.0, lambda: (s.saves / "autosave.hoi4").write_bytes(text(FILES).encode()))
    later.start()
    assert s.numbers()()["RUS"] == 2 and s.posts == []


def test_1206_a_save_that_never_comes_is_waited_for_once(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    (tmp_path / "first_save.started").write_text(f"{s.started:.3f}", encoding="utf-8")
    numbers, waited = s.numbers(), []
    clock = SimpleNamespace(t=0.0)
    numbers._clock = lambda: clock.t
    numbers._sleep = lambda dt: (waited.append(dt), setattr(clock, "t", clock.t + 30))
    for _ in range(2):
        with pytest.raises(prodcmd.NotNow, match="no save yet"):
            numbers()
    assert len(waited) == 3


def test_1206_a_game_at_the_menu_is_asked_again_and_a_new_launch_too(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    s.at_menu = True
    numbers = s.numbers()
    with pytest.raises(prodcmd.NotNow, match="no save yet"):
        numbers()
    s.at_menu = False
    assert numbers()["RUS"] == 2 and len(s.posts) == 1
    s.started = time.time() + 1                               # the game was started again
    time.sleep(1.1)
    assert numbers()["RUS"] == 2 and len(s.posts) == 2


def test_1206_nothing_is_asked_when_no_number_needs_it(tmp_path, monkeypatch):
    for name, kw in (("off", {"on": False}), ("vanilla", {"mods": False})):
        (tmp_path / name).mkdir()
        s = Session(tmp_path / name, monkeypatch, **kw)
        settle(s.numbers())
        assert s.posts == []
    (tmp_path / "saved").mkdir()
    s = Session(tmp_path / "saved", monkeypatch)
    (s.saves / "autosave.hoi4").write_bytes(text(FILES).encode())
    settle(s.numbers())
    assert s.posts == []


def test_1206_a_persons_autosave_is_put_back(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch, person="FRA")
    own = s.saves / "autosave.hoi4"
    own.write_bytes(b"HOI4txt\nthe person's own\n")
    os.utime(own, (s.started - 50, s.started - 50))
    settle(numbers := s.numbers())
    assert own.read_bytes() == b"HOI4txt\nthe person's own\n"
    assert numbers()["RUS"] == 2 and s.posts == ["CAutosave"]


def test_1206_the_responder_asks_from_its_tick_and_tells_of_dropped_steers(tmp_path, monkeypatch):
    from test_baked_chat import World

    line = check_leaf("GER", 5, 6).split('log = "')[1].split('"')[0]     # as the installed file logs it
    assert dropped_notes([line], "GER") and not dropped_notes([line], "RUS")
    r = World(tmp_path, monkeypatch, person=None, llm=("GER",)).responder("GER", news=SimpleNamespace(
        date="1940-08-01", path=tmp_path / "game.log", month=None, lines=[line], read=lambda: []))
    ticks = []
    r.country_numbers = SimpleNamespace(tick=lambda: ticks.append(1))
    r.tick()
    assert ticks == [1]
    assert any("made with another list of countries" in text for _date, text in r.notes)
