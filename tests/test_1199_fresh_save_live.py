"""#1199: the fresh save of #1082 never ran in a real session. ``Responder._fresh`` called
``self._save()``, a LiveLink method the Responder does not have; the AttributeError was swallowed
and logged 636 times in V1-B. These tests build real Responders (test_baked_chat's World, the
same constructor the runner calls) and give them their asker the way the runner does
(``cli._fresh_save``), with a fake game behind the command link: a post of ``CAutosave`` writes
``autosave.hoi4`` as the game would."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, fresh_save, save_guard
from hoi4_harness import responder as R
from test_baked_chat import World

SRC = Path(__file__).resolve().parents[1] / "src"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class FakeGame:
    """The game behind the command DLL: ``CAutosave`` writes autosave.hoi4 at the game's date."""

    def __init__(self, saves: Path, date: str):
        self.saves, self.date, self.posts = saves, date, []

    def channel(self):
        return self

    def post_wait(self, recipe, timeout):
        self.posts.append(recipe.name)
        y, m, d = (int(x) for x in self.date.split("-"))
        (self.saves / "autosave.hoi4").write_text(f'HOI4txt\ndate="{y}.{m}.{d}.12"\nfresh\n',
                                                  encoding="utf-8")
        return SimpleNamespace(posted=True, refused=None)


def _save(path: Path, date: str, age_s: float = 0.0) -> Path:
    y, m, d = (int(x) for x in date.split("-"))
    path.write_text(f'HOI4txt\ndate="{y}.{m}.{d}.1"\nold\n', encoding="utf-8")
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


class Session:
    """A session folder with a user folder, a fake game, and real responders wired as cli does."""

    def __init__(self, tmp_path, monkeypatch, *, game_date="1940-08-20", person=None,
                 setting="on_demand", llm=("GER", "SOV")):
        self.world = World(tmp_path, monkeypatch, person=person, llm=llm)
        self.user = tmp_path / "user"
        self.saves = self.user / "save games"
        self.saves.mkdir(parents=True)
        self.game = FakeGame(self.saves, game_date)
        self.pids = tmp_path / "session" / "pids.json"
        self.pids.parent.mkdir()
        self.log = tmp_path / "game.log"
        y, m, d = (int(x) for x in game_date.split("-"))
        self.log.write_text(f"[12:00:00][{y}.{m}.{d}.12][x] a line\n", encoding="utf-8")
        self.said: list[str] = []
        self.person, self.setting = person, setting
        link = SimpleNamespace(channel=self.game.channel, pid_files=[self.pids])
        monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
        save_guard.configure(self.saves / "autosave.hoi4", person=person is not None)

    def responder(self, tag):
        r = self.world.responder(tag, news=SimpleNamespace(date="1940-08-01", path=self.log),
                                 log=self.said.append)
        args = SimpleNamespace(fresh_save=self.setting, tag=tag)
        r.fresh_save = cli._fresh_save(args, self.person, r.run_dir, self.user, None, self.said.append)
        return r

    def wait_posts(self, n, timeout=10.0):
        deadline = time.monotonic() + timeout
        while len(self.game.posts) < n and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.2)                       # and nothing more after it
        return list(self.game.posts)


def _plan_turn(r):
    r.queue_plan("a test turn")
    return r.run_pending_job()


def test_1199_a_planning_turn_of_a_real_responder_asks_the_game_for_a_save(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    _save(s.saves / "autosave.hoi4", "1940-08-01", age_s=600)       # 19 game days old
    ger = s.responder("GER")
    _plan_turn(ger)
    assert s.wait_posts(1) == ["CAutosave"]
    assert not any("AttributeError" in line for line in s.said), s.said
    asked = [line for line in s.said if "fresh save: GER asked for a save on 1940-08-20" in line]
    assert asked and "the newest save is 19 game days old" in asked[0]
    deadline = time.monotonic() + 30                                # save_guard waits it whole
    while not any("fresh save: GER's save " in x for x in s.said) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert any("fresh save: GER's save written (autosave.hoi4)" in line for line in s.said), s.said
    assert fresh_save.file_date(s.saves / "autosave.hoi4") == "1940-08-20"


def test_1199_the_session_makes_one_save_a_week_whichever_country_plans(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    _save(s.saves / "autosave.hoi4", "1940-08-01", age_s=600)
    ger, sov = s.responder("GER"), s.responder("SOV")
    _plan_turn(ger)
    assert s.wait_posts(1) == ["CAutosave"]
    _save(s.saves / "autosave.hoi4", "1940-08-01", age_s=0)          # as if the save were old again
    _plan_turn(sov)                                                  # same week: SOV does not ask
    assert s.wait_posts(2, timeout=1.0) == ["CAutosave"]
    assert "a save was asked for 0 game days ago" in sov.fresh_save.due("1940-08-01", "1940-08-20",
                                                                         demand=True)


def test_1199_none_while_a_recent_save_is_on_disk_whatever_wrote_it(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    _save(s.saves / "autosave.hoi4", "1940-08-01", age_s=600)
    _save(s.saves / "llmb_fresh.hoi4", "1940-08-17", age_s=0)       # a desk save, 3 days old
    _plan_turn(s.responder("GER"))
    assert s.wait_posts(1, timeout=1.0) == []


def test_1199_off_by_default_in_every_game_all_llm_included(tmp_path, monkeypatch):
    for person in (None, "ENG"):
        root = tmp_path / (person or "nobody")
        root.mkdir()
        s = Session(root, monkeypatch, person=person, setting=None)
        _save(s.saves / "autosave.hoi4", "1940-01-01", age_s=600)
        r = s.responder("GER")
        assert r.fresh_save.effective == "off"
        _plan_turn(r)
        assert s.wait_posts(1, timeout=0.5) == []
    assert cli.build_parser().parse_args(["play-ai"]).fresh_save is None


def test_1199_with_a_person_and_the_setting_on_their_autosave_is_put_back(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch, person="ENG")
    own = _save(s.saves / "autosave.hoi4", "1940-08-01", age_s=600)
    before = own.read_bytes()
    _plan_turn(s.responder("GER"))
    assert s.wait_posts(1) == ["CAutosave"]
    deadline = time.monotonic() + 10
    while own.read_bytes() != before and time.monotonic() < deadline:
        time.sleep(0.05)
    assert own.read_bytes() == before                                # the person's, byte for byte
    assert fresh_save.file_date(s.saves / save_guard.KEEP_NAME) == "1940-08-20"


ASKER = r"""
import sys, time
from pathlib import Path
from hoi4_harness import fresh_save
saves, go, posts = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
def post():
    with open(posts, "a") as f:
        f.write(sys.argv[4] + "\n")
    time.sleep(0.3)
    return True
import inspect
real_shared = fresh_save.FreshSave._shared_date
def slow_shared(self):                   # a slow disk: the read and the write of the shared date
    out = real_shared(self)              # are further apart, so every waiter's look comes first
    time.sleep(0.2)
    return out
fresh_save.FreshSave._shared_date = slow_shared
kw = {"tag": sys.argv[4]} if "tag" in inspect.signature(fresh_save.FreshSave).parameters else {}
asker = fresh_save.FreshSave(saves / "autosave.hoi4", post=post, mode="on_demand",
                             shared=saves.parent / "fresh_save.date", sleep=lambda s: None, wait_s=0.5,
                             **kw)
while not go.exists():
    time.sleep(0.002)
asker.maybe("1940-08-01", "1940-08-20", demand=True, wait=True)
"""


def test_1199_four_responder_processes_at_once_make_one_save(tmp_path):
    saves = tmp_path / "save games"
    saves.mkdir()
    go, posts = tmp_path / "go", tmp_path / "posts.txt"
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    env.pop("ANTHROPIC_API_KEY", None)
    procs = [subprocess.Popen([sys.executable, "-c", ASKER, str(saves), str(go), str(posts), tag],
                              env=env, stderr=subprocess.PIPE, text=True)
             for tag in ("GER", "SOV", "ENG", "FRA")]
    time.sleep(1.5)
    go.write_text("")
    for p in procs:
        _out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err[-2000:]
    assert len(posts.read_text().split()) == 1


def test_1199_a_failure_repeating_is_warned_once_and_counted_for_runhealth(tmp_path, monkeypatch):
    s = Session(tmp_path, monkeypatch)
    ger = s.responder("GER")

    def broken():
        raise AttributeError("'Responder' object has no attribute '_save'")

    monkeypatch.setattr(ger.fresh_save, "newest_date", broken)
    for _ in range(7):
        assert ger._fresh(demand=True) is False
    plain = [x for x in s.said if "fresh save: AttributeError" in x and "WARNING" not in x]
    warned = [x for x in s.said if "WARNING" in x and "fresh save: AttributeError" in x]
    assert len(plain) == R.REPEAT_WARN - 1 and len(warned) == 1
    assert "failed 3 times the same way" in warned[0]
    rows = json.loads((ger.run_dir / R.FAILURES_FILE).read_text(encoding="utf-8"))
    assert rows[0]["count"] == 7 and rows[0]["where"] == "fresh save"

    sys.path.insert(0, str(SCRIPTS))
    import runhealth

    lines = runhealth.failure_lines(ger.run_dir, "")
    assert lines[0].startswith("REPEATED FAILURES: 1 kind")
    assert "7x fresh save: AttributeError" in lines[1]


def test_1199_runhealth_finds_repeats_in_an_older_runs_chat_out(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    import runhealth

    line = "responder GER: fresh save: AttributeError: 'Responder' object has no attribute '_save'"
    lines = runhealth.failure_lines(tmp_path, "\n".join([line] * 636 + ["something else"]))
    assert lines[0].startswith("REPEATED FAILURES: 1 kind")
    assert "636x" in lines[1] and "fresh save: AttributeError" in lines[1]


@pytest.mark.parametrize("cls", [R.Responder])
def test_1199_every_self_method_call_in_the_responder_resolves(cls):
    """A static check: every ``self.name(...)`` in the class names a method or class attribute, or
    an attribute the class sets (``self.name = ...``). ``self._save()`` was neither."""
    import ast
    import inspect
    import textwrap

    tree = ast.parse(textwrap.dedent(inspect.getsource(cls)))
    node = tree.body[0]
    defined = {n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    defined |= {t.id for n in node.body if isinstance(n, ast.Assign) for t in n.targets
                if isinstance(t, ast.Name)}
    assigned, called = set(), {}
    for n in ast.walk(node):
        targets = n.targets if isinstance(n, ast.Assign) else \
            [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign)) else []
        for t in targets:
            for e in ast.walk(t):
                if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and e.value.id == "self":
                    assigned.add(e.attr)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "self":
            called.setdefault(n.func.attr, n.lineno)
    missing = {name: line for name, line in called.items() if name not in defined | assigned}
    assert missing == {}, f"{cls.__name__} calls methods it does not have: {missing}"
