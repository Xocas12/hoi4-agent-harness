"""#406 (parity audit X2, wave 0c): a new game's plan sees the world of the bookmark's start day
(a text save of that day), never the newest save, which may be another game's (#384)."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from hoi4_harness import baked
from test_384_new_game_stale_plan import channel, recording, rehearsal3, session

FIXTURE = Path(__file__).parent / "fixtures" / "ger_1936_01_01.hoi4"


def start_day_save(user: Path, name: str = "GER_1936_01_01_12.hoi4", *, age: float = 3600) -> Path:
    path = user / "save games" / name
    shutil.copyfile(FIXTURE, path)
    old = time.time() - age                 # older than the 1940 autosave: newest is not it
    os.utime(path, (old, old))
    return path


def test_406_bookmark_save_takes_only_the_start_day_and_keeps_a_copy(tmp_path):
    saves = tmp_path / "save games"
    saves.mkdir()
    (saves / "autosave.hoi4").write_text('HOI4txt\ndate="1936.1.2.1"\n', encoding="utf-8")
    (saves / "bin.hoi4").write_bytes(b"HOI4bin\x00\x01")
    assert baked.bookmark_save(saves, "1936") is None
    shutil.copyfile(FIXTURE, saves / "GER_1936_01_01_12.hoi4")
    keep = tmp_path / "ger"
    got = baked.bookmark_save(saves, "1936", keep)
    assert got == keep / "start_1936" / "save games" / "start.hoi4"
    assert got.read_bytes() == FIXTURE.read_bytes()
    assert baked.bookmark_save(saves, "1939", keep) is None        # 1939-08-14 only
    (saves / "GER_1936_01_01_12.hoi4").unlink()
    assert baked.bookmark_save(saves, "1936", keep) == got          # the kept copy is used
    assert not list(got.parent.glob("*.part"))


def test_406_review_the_start_read_leaves_no_tree_thread_and_no_ledger(tmp_path, monkeypatch):
    from hoi4_harness import fog
    from hoi4_harness import world_file_view as V

    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True)
    start_day_save(user)
    fog.withdraw("SOV")
    calls = []
    monkeypatch.setattr(fog, "publish", lambda *a: calls.append(a) or fog._published.__setitem__(
        a[0].upper(), (dict(a[1]), a[2])))
    text, lookup, _save = baked.start_context(user, tmp_path, None, "SOV", "GER", "1936",
                                              keep_dir=tmp_path / "sov")
    assert fog.published("SOV") is None                 # taken back after the read
    key = ("SOV", "GER", str(tmp_path / "sov" / "start_1936" / "save games"))
    assert isinstance(V._BUILDERS.get(key), baked._NoStartTree)
    assert "error" in lookup("world", None)
    assert "(view world" not in text
    # an unreadable kept copy is dropped, so a good save is found next time
    (user / "save games" / "GER_1936_01_01_12.hoi4").unlink()
    kept = tmp_path / "sov" / "start_1936" / "save games" / "start.hoi4"
    kept.write_text('HOI4txt\ndate="1936.1.1.12"\n', encoding="utf-8")
    monkeypatch.setattr(baked, "game_context", lambda *a, **k: (None, None))
    assert baked.start_context(user, tmp_path, None, "SOV", "GER", "1936",
                               keep_dir=tmp_path / "sov") == (None, None, None)
    assert not kept.exists()


def test_406_start_context_reads_the_start_day_world_not_the_newest_save(tmp_path):
    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True)
    (user / "save games" / "autosave.hoi4").write_text('HOI4txt\ndate="1940.6.1.2"\n',
                                                     encoding="utf-8")
    assert baked.start_context(user, tmp_path, None, "SOV", "GER", "1936",
                               keep_dir=tmp_path / "sov") == (None, None, None)
    start_day_save(user)
    text, lookup, save = baked.start_context(user, tmp_path, None, "SOV", "GER", "1936",
                                             keep_dir=tmp_path / "sov")
    assert save is not None and callable(lookup)
    assert text.startswith("The game has not started yet.")
    assert "1936-01-01" in text and "1940" not in text
    # read from its own folder: the save folder is untouched, the private one holds one file
    assert sorted(p.name for p in (tmp_path / "sov" / "start_1936" / "save games").iterdir()) == [
        "start.hoi4"]
    # a later session reads the kept copy, though the save folder no longer has the save
    for path in (user / "save games").glob("GER_*"):
        path.unlink()
    again = baked.start_context(user, tmp_path, None, "SOV", "GER", "1936", keep_dir=tmp_path / "sov")
    assert again[0] and again[2] == save


def test_1408_the_start_save_is_read_when_file_times_lag_the_session_start(tmp_path, monkeypatch):
    """Linux stamps a file with a coarse clock, up to a tick behind time.time(): in a warm process
    the kept copy was older than the session ``baked`` had just begun, and was not read."""
    from hoi4_harness import world as W

    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True)
    start_day_save(user)
    real = os.utime

    def coarse(path, times=None, **kw):
        if times is None:
            times = (time.time() - 0.05,) * 2
        real(path, times, **kw)

    monkeypatch.setattr(os, "utime", coarse)
    monkeypatch.setattr(W, "CAMPAIGN", None)
    W.begin_campaign(None)
    text, _lookup, save = baked.start_context(user, tmp_path, None, "SOV", "GER", "1936",
                                              keep_dir=tmp_path / "sov")
    assert save is not None and text.startswith("The game has not started yet.")

def test_406_play_session_plans_from_the_start_day_world(tmp_path, monkeypatch):
    user, _ = rehearsal3(tmp_path, played=False)
    start_day_save(user, "GER_1939_08_14_12.hoi4")
    text = (user / "save games" / "GER_1939_08_14_12.hoi4").read_text(encoding="utf-8")
    (user / "save games" / "GER_1939_08_14_12.hoi4").write_text(
        text.replace('date="1936.1.1.12"', 'date="1939.8.14.12"', 1), encoding="utf-8")
    real = baked.game_context
    prompts, reads = recording(monkeypatch, tmp_path)
    monkeypatch.setattr(baked, "game_context", real)    # the recorder's fake is the 1940 save
    s, said = session(user, new=True)
    s.plans()
    joined = "\n".join(prompts)
    assert "The game has not started yet." in joined and "1939-08-14" in joined
    assert "1940" not in joined and "France" not in joined       # never the newest save
    assert any("plans from the 1939 start's world" in line for line in said)


def test_406_without_a_start_day_save_it_plans_from_the_bookmark_and_says_so(tmp_path, monkeypatch):
    user, _ = rehearsal3(tmp_path, played=False)
    prompts, reads = recording(monkeypatch, tmp_path)
    s, said = session(user, new=True)
    s.plans()
    assert prompts and "The game has not started yet." not in "\n".join(prompts)
    assert any("plans from the bookmark alone" in line for line in said)
    assert reads == []


def test_406_cli_baked_new_passes_the_start_day_world(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from hoi4_harness import cli, paths
    from hoi4_harness.agent.llm import claude_cli

    user, matchup = rehearsal3(tmp_path)
    start_day_save(user, "GER_1939_08_14_12.hoi4")
    path = user / "save games" / "GER_1939_08_14_12.hoi4"
    path.write_text(path.read_text(encoding="utf-8").replace('date="1936.1.1.12"',
                                                             'date="1939.8.14.12"', 1),
                    encoding="utf-8")
    asked = {}
    monkeypatch.setattr(paths, "find_game_dir", lambda *a, **k: user)
    monkeypatch.setattr(claude_cli, "ClaudeCliClient", lambda **kw: object())
    monkeypatch.setattr(baked, "offline_channel", lambda *a: channel())

    def make_plan(client, channel_, tag, player, **kw):
        asked.update(kw)
        return {"rules": []}, SimpleNamespace(rules=[], refused=[], waiting=[])

    monkeypatch.setattr(baked, "make_plan", make_plan)
    monkeypatch.setattr(baked, "install", lambda *a: [])
    monkeypatch.setattr(baked, "save", lambda *a: tmp_path / "plan.json")
    monkeypatch.setenv("HOI4_TREE_ROOT", str(tmp_path / "world"))
    code = cli.main(["baked", "--tag", "GER", "--player", "HAI", "--game-dir", str(tmp_path / "game"),
                     "--mod-dir", str(user / "mod" / "llm_bridge"), "--run-dir", str(matchup / "ger"),
                     "--start", "1939", "--new"])
    assert code == 0
    assert asked["world"] and asked["world"].startswith("The game has not started yet.")
    assert "1940" not in asked["world"] and callable(asked["lookup"])
