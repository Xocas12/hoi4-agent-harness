"""#1071: llm_bridge declares every enabled mod as a dependency, so the game loads it after a total
conversion's replace_path; a vanilla session declares none; and the person is told in plain words
when an LLM country has not connected.

Live 12-27 a KaiserreduX game ran 22 game days with no LLMB line in game.log: the bridge was last
in dlc_load.json and still lost its scripts, and nothing on screen said so.
"""

from __future__ import annotations

import importlib.util
import json
import os
import time
from pathlib import Path

import pytest

from hoi4_harness import connection

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ls_1071", REPO / "scripts" / "live_setup.py")
ls = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ls)

KX = 'name="KaiserreduX"\npath="C:/steam/workshop/content/394360/2076426030"\n'
TOOLPACK = 'name="Toolpack"\npath="C:/steam/workshop/content/394360/2913150560"\n'


def _user(tmp_path, mods: dict[str, str], expert=False) -> Path:
    user = tmp_path / "user"
    (user / "mod").mkdir(parents=True)
    for entry, text in mods.items():
        (user / entry).write_text(text, encoding="utf-8")
    if expert:
        (user / ls.EXPERT_AI_ENTRY).write_text('name="Expert AI"\n', encoding="utf-8")
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": list(mods), "disabled_dlcs": []}),
                                        encoding="utf-8")
    (user / "settings.txt").write_text("save_as_binary=yes\n", encoding="utf-8")
    return user


@pytest.fixture
def repo_mod(tmp_path):
    root = tmp_path / "repo" / "mod"
    (root / "llm_bridge" / "common").mkdir(parents=True)
    (root / "llm_bridge" / "common" / "a.txt").write_text("a\n", encoding="utf-8")
    shipped = REPO / "mod" / "llm_bridge.mod"
    (root / "llm_bridge" / "descriptor.mod").write_bytes(shipped.read_bytes())
    (root / "llm_bridge.mod").write_bytes(shipped.read_bytes())
    return root


def _prepare(user, repo_mod, **kw):
    lines = []
    code = ls.prepare(user, apply=True, expert_ai=kw.pop("expert_ai", False), repo_mod=repo_mod,
                      lister=lambda: [], out=lines.append, **kw)
    return code, lines


def _deps(path: Path) -> list[str] | None:
    text = path.read_text(encoding="utf-8")
    if "dependencies" not in text:
        return None
    block = text[text.index("dependencies"):]
    return [line.strip()[1:-1] for line in block.splitlines()[1:] if line.strip().startswith('"')]


def test_1071_the_installed_bridge_depends_on_every_enabled_mod(tmp_path, repo_mod, monkeypatch):
    monkeypatch.setattr(ls, "regenerate_playset", lambda *a: "playset files: stub")
    user = _user(tmp_path, {"mod/ugc_2076426030.mod": KX, "mod/ugc_2913150560.mod": TOOLPACK})
    code, lines = _prepare(user, repo_mod)
    assert code == 0, lines
    for descriptor in ls.bridge_descriptors(user):
        assert _deps(descriptor) == ["KaiserreduX", "Toolpack"]
        assert 'path="mod/llm_bridge"' in descriptor.read_text(encoding="utf-8")
    assert json.loads((user / "dlc_load.json").read_text())["enabled_mods"][-1] == ls.MOD_ENTRY
    assert any("loads after" in line and "KaiserreduX" in line for line in lines)


def test_1071_expert_ai_is_a_dependency_when_prepare_adds_it(tmp_path, repo_mod, monkeypatch):
    monkeypatch.setattr(ls, "regenerate_playset", lambda *a: "")
    user = _user(tmp_path, {"mod/ugc_2076426030.mod": KX}, expert=True)
    assert _prepare(user, repo_mod, expert_ai=True)[0] == 0
    assert _deps(ls.bridge_descriptors(user)[0]) == ["KaiserreduX", "Expert AI"]


def test_1071_a_vanilla_session_declares_no_dependency(tmp_path, repo_mod, monkeypatch):
    monkeypatch.setattr(ls, "regenerate_playset", lambda *a: "")
    user = _user(tmp_path, {"mod/ugc_2076426030.mod": KX})
    _prepare(user, repo_mod)
    assert _deps(ls.bridge_descriptors(user)[0]) == ["KaiserreduX"]
    # what play-ai --vanilla does after prepare: the bridge alone, then the order declared again
    from hoi4_harness.play_session import vanilla_dlc_load

    dlc = user / "dlc_load.json"
    dlc.write_text(vanilla_dlc_load(dlc.read_text(encoding="utf-8")), encoding="utf-8")
    assert ls.declare_load_order(user) == []
    for descriptor in ls.bridge_descriptors(user):
        assert "dependencies" not in descriptor.read_text(encoding="utf-8")
        assert ls._same_descriptor(descriptor.read_bytes(), (repo_mod / "llm_bridge.mod").read_bytes())
    # and a playset with no other mod at all gets none from prepare either
    other = tmp_path / "other"
    other.mkdir()
    user2 = _user(other, {})
    assert _prepare(user2, repo_mod)[0] == 0
    assert "dependencies" not in ls.bridge_descriptors(user2)[0].read_text(encoding="utf-8")


def test_1071_play_ai_vanilla_calls_it_after_writing_the_vanilla_list():
    source = (REPO / "src" / "hoi4_harness" / "play_session.py").read_text(encoding="utf-8")
    vanilla = source.index("dlc.write_text(vanilla_dlc_load(")
    declared = source.index("live.declare_load_order(self.user_dir)")
    rebuilt = source.index("live.regenerate_playset(self.user_dir, self.mod_dir", vanilla)
    assert vanilla < declared < rebuilt


def test_1071_names_with_quotes_and_odd_characters_round_trip(tmp_path):
    user = _user(tmp_path, {
        "mod/a.mod": 'name="Kaiser \\"Redux\\" {beta}"\n',
        "mod/b.mod": 'name="Rhein-Bund: Ä/Ö # 1.20"\n',
        "mod/c.mod": "name=Plain\n",
        "mod/d.mod": "path=\"no name\"\n",
        "mod/missing.mod": 'name="Gone"\n',
    })
    (user / "mod" / "missing.mod").unlink()        # an entry whose file is gone is left out
    names = ls.mod_names(user, json.loads((user / "dlc_load.json").read_text())["enabled_mods"])
    assert names == ['Kaiser \\"Redux\\" {beta}', "Rhein-Bund: Ä/Ö # 1.20", "Plain"]
    descriptor = user / "mod" / "llm_bridge.mod"
    descriptor.write_text('name="LLM Bridge"\npath="mod/llm_bridge"\n', encoding="utf-8")
    ls.load_after(descriptor, names)
    ls.load_after(descriptor, names)               # again: still one block
    text = descriptor.read_text(encoding="utf-8")
    assert text.count("dependencies") == 1
    assert '\t"Kaiser \\"Redux\\" {beta}"\n' in text and '\t"Rhein-Bund: Ä/Ö # 1.20"\n' in text
    assert ls.without_dependencies(text) == 'name="LLM Bridge"\npath="mod/llm_bridge"\n'


def test_1071_the_dependencies_are_not_a_change_from_the_repo(tmp_path, repo_mod, monkeypatch):
    monkeypatch.setattr(ls, "regenerate_playset", lambda *a: "")
    user = _user(tmp_path, {"mod/ugc_2076426030.mod": KX})
    _prepare(user, repo_mod)
    for descriptor in ls.bridge_descriptors(user):          # whatever prepare wrote, a block is there
        ls.load_after(descriptor, ["KaiserreduX"])
        assert _deps(descriptor) == ["KaiserreduX"]
    plan = ls.ModPlan(repo_mod, user / "mod" / "llm_bridge", user / "mod" / "llm_bridge.mod")
    assert plan.nothing_to_do, plan.render()
    # the preflight check reads the installed descriptor's path line, which the block leaves alone
    from hoi4_harness.campaign import preflight

    checks = preflight.check_mod(user, repo_mod / "llm_bridge")
    mine = [c for c in checks if c.name in ("mod descriptor", "mod files")]
    assert mine and all(c.status == preflight.PASS for c in mine), checks


# --- telling the person -----------------------------------------------------------------------

def _log(path: Path, lines: list[str]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(line + "\n")


def _day(d: int, text: str = "something") -> str:
    return f"[12:00:00][1936.01.{d:02d}.12][effect.cpp:1]: {text}"


def test_1071_paused_at_the_start_says_connects_when_the_clock_runs(tmp_path):
    log = tmp_path / "game.log"
    scan = connection.LogScan(log)
    assert connection.message(scan.poll(), ["GER", "FRA"]) == "GER and FRA: connects when the clock runs."
    _log(log, [_day(1)])
    assert connection.message(scan.poll(), ["GER"]) == "GER: connects when the clock runs."


def test_1071_two_game_days_without_a_line_tell_the_person(tmp_path):
    log = tmp_path / "game.log"
    scan = connection.LogScan(log)
    _log(log, [_day(1), _day(2)])
    assert "not connected yet" in connection.message(scan.poll(), ["GER"])
    _log(log, [_day(3)])
    text = connection.message(scan.poll(), ["GER"], name=lambda t: {"GER": "German Empire"}[t])
    assert text.startswith("German Empire has not connected after 2 game days")
    assert "start play-ai again" in text


def test_1071_a_line_from_the_country_clears_it_and_only_its_own(tmp_path):
    log = tmp_path / "game.log"
    scan = connection.LogScan(log)
    _log(log, [_day(1), _day(4)])
    assert "have not connected" in connection.message(scan.poll(), ["GER", "FRA"])
    _log(log, [_day(4, "LLMB|v5|state|date=1936.1.4|tag=GER|pp=50")])
    text = connection.message(scan.poll(), ["GER", "FRA"])
    assert text.startswith("FRA has not connected") and "GER" not in text
    _log(log, [_day(4, "LLMB|v5|research|tag=FRA|id=x")])
    assert connection.message(scan.poll(), ["GER", "FRA"]) is None


def test_1071_never_online_from_the_last_games_log(tmp_path):
    log = tmp_path / "game.log"
    _log(log, [_day(1, "LLMB|v5|state|tag=GER|pp=1"), _day(9)])
    old = time.time() - 3600
    os.utime(log, (old, old))
    scan = connection.LogScan(log, since=time.time() - 60)
    assert connection.state(scan.poll(), "GER") == connection.WAITING
    # the new game rewrites the log: read from its start
    log.write_text(_day(1) + "\n", encoding="utf-8")
    assert connection.state(scan.poll(), "GER") == connection.WAITING
    assert "GER" not in scan.seen


def test_1071_a_half_written_line_is_read_once_complete(tmp_path):
    log = tmp_path / "game.log"
    scan = connection.LogScan(log)
    log.write_bytes(_day(1).encode() + b"\n" + b"[12:00:00][1936.01.01.13][e.cpp:1]: LLMB|v5|sta")
    assert "GER" not in scan.poll().seen
    with log.open("ab") as handle:
        handle.write(b"te|tag=GER|pp=1\n")
    assert "GER" in scan.poll().seen


def _session(tmp_path, ais=("GER",)) -> tuple[Path, Path]:
    user = tmp_path / "user"
    (user / "logs").mkdir(parents=True)
    session = tmp_path / "session"
    session.mkdir()
    (session / "session.json").write_text(json.dumps(
        {"ais": list(ais), "user_dir": str(user), "started": time.time() - 5}), encoding="utf-8")
    return session, user / "logs" / "game.log"


def test_1071_the_panel_and_the_chat_window_say_it(tmp_path):
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.chat_gui import ChatModel
    from hoi4_harness.chat_overlay import _connection
    from hoi4_harness.players import PlayersRegistry

    session, log = _session(tmp_path)
    model = ChatModel(ChatLog(tmp_path / "chat.jsonl"), PlayersRegistry(tmp_path / "p.json"), ["FRA"],
                      {"GER": "German Empire"})
    model.connection = _connection(session / "pids.json")
    model.connection.every = 0
    assert model.connection_line() == "German Empire: connects when the clock runs."
    _log(log, [_day(1), _day(3)])
    assert model.connection_line().startswith("German Empire has not connected after 2 game days")
    _log(log, [_day(3, "LLMB|v5|state|tag=GER|pp=1")])
    assert model.connection_line() is None
    assert ChatModel(ChatLog(tmp_path / "c2.jsonl")).connection_line() is None   # not a session


def test_1071_the_play_ai_window_says_it_once_and_when_it_clears(tmp_path):
    from hoi4_harness import play_session

    session_dir, log = _session(tmp_path, ais=("GER", "FRA"))
    said = []
    session = object.__new__(play_session.Session)
    session.dir, session.out = session_dir, said.append
    session.check_connection()
    _log(log, [_day(1), _day(3)])
    session.check_connection()
    _log(log, [_day(4)])
    session.check_connection()                     # a day later: the same news, not said again
    _log(log, [_day(4, "LLMB|v5|state|tag=GER|pp=1"), _day(4, "LLMB|v5|state|tag=FRA|pp=1")])
    session.check_connection()
    session.check_connection()
    assert said[0] == "GER and FRA: connects when the clock runs."
    assert said[1].startswith("GER and FRA have not connected after 2 game days")
    assert said[2] == "The AI countries are connected: their orders reach the game."
    assert len(said) == 3
