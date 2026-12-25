"""#350, from the 12-18 04:17 person-vs-LLM test (GER the LLM, POL the person):

1. a refrain ("your side of the deal still stands") came back in almost every reply: a reply may
   not repeat a phrase of 5+ words from the sender's last 5 lines, checked in code: the line goes
   back to the model once to say it another way, and what still repeats is dropped;
2. GER's lines were stamped with the date of the tick before a 30-60 s chat turn, and the model
   had no dates to count from ("been going for weeks" about a war days old): each line carries
   the game date at sending, and the chat prompt gives today's date and each answered line's date;
3. the rig's chat.jsonl was shared across runs: a new rig run (live_check install / launch)
   starts a fresh chat file and keeps the previous one for evidence."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

import test_overnight
from hoi4_harness.chat import ChatLog, log_date
from test_1217_live_check import LiveOps, args_for, put_save
from test_baked_chat import World
from test_overnight import ov, ready_rig

real_user = test_overnight.real_user

#: GER's refrains in the 12-18 chat (lines 54-67).
REFRAINS = [
    "just so we're clear - the vilnius and baltic stuff is stalin cashing in. your side still stands, "
    "mine stands. we're good?",
    "yeah a buffer would make sense in that world. your side of the deal still holds.",
    "depends on you, doesn't it. that deal still holds if you hold it.",
    "denmark's not your problem. your side of the deal still stands, i'm not crossing your border.",
]


@pytest.fixture(scope="module")
def lc():
    spec = importlib.util.spec_from_file_location(
        "live_check_350", Path(__file__).resolve().parents[1] / "scripts" / "live_check.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- 1. refrains -------------------------------------------------------------------------------


def _ger_after(w, tag="GER"):
    return [m.text for m in w.log.messages() if m.frm == tag]


def _game_log(path: Path, *dates: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for d in dates:
            y, m, day = d.split("-")
            fh.write(f"[12:00:00][{y}.{int(m)}.{int(day)}.12][effect.cpp:1]: LLMB|v1|tick|tag=GER\n")
    return path


class LogNews:
    """The responder's news as of its last tick: a date that stands still during a turn."""

    def __init__(self, path: Path, date: str):
        self.path, self.date, self.lines = path, date, []
        self.month = tuple(int(x) for x in date.split("-")[:2])

    def read(self):
        return []


def test_350_log_date_reads_the_newest_stamp(tmp_path):
    log = _game_log(tmp_path / "game.log", "1939-09-17", "1939-09-18", "1939-09-20")
    assert log_date(log) == "1939-09-20"
    assert log_date(tmp_path / "missing.log") is None


def test_350_lines_carry_the_date_at_sending_and_the_prompt_the_dates(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    game = _game_log(tmp_path / "game.log", "1939-09-17")
    prompts = []

    def chat(text, session, **_):
        if session.role != "chat":
            # #362: the diplomacy check now counts from the log's date (three days on, so due):
            # the speak turn it offers says nothing here.
            return {"messages": [], "wants_plan_change": False}
        prompts.append(text)
        # The game runs on while the model drafts: three days, and the person writes again.
        _game_log(game, "1939-09-18", "1939-09-19", "1939-09-20")
        w.log.post("person", "GER", "hello?")
        return {"messages": [{"to": "person", "text": "War, yes. Since the first."}],
                "wants_plan_change": False}

    ger = w.responder("GER", chat, news=LogNews(game, "1939-09-17"))
    ger.tick()                                       # writes game_date.json with its log
    w.log.post("person", "GER", "so is it war or not?")
    ger.tick()
    rows = w.log.messages()
    assert [(m.frm, m.date) for m in rows] == [("person", "1939-09-17"), ("person", "1939-09-20"),
                                               ("GER", "1939-09-20")]
    assert "Today in the game is 1939-09-17" in prompts[0]
    asked = [line for line in prompts[0].splitlines() if line.endswith("wrote to you: so is it war or not?")]
    assert asked and asked[0].startswith("- [1939-09-17] "), asked


# --- 3. the rig's chat -------------------------------------------------------------------------


def test_350_a_new_rig_run_starts_a_fresh_chat_and_keeps_the_last(lc, tmp_path, real_user):
    rig = ready_rig(tmp_path, real_user, p1=None)
    put_save(rig)
    lc.use_save(rig, "ger_pol_1939", log=lambda _: None)
    ChatLog(rig.chat).post("person", "GER", "a line from the last run")
    (rig.home / "game_date.json").write_text('{"date": "1940-05-01"}', encoding="utf-8")
    lines: list[str] = []
    args = args_for(lc, "--rig", str(rig.root), "install")
    assert lc.install(rig, LiveOps(real_user), args, real_user=real_user, log=lines.append) == 0
    assert not rig.chat.exists() or ChatLog(rig.chat).messages() == []
    kept = list(rig.home.glob("chat-*.jsonl"))
    assert len(kept) == 1 and [m.text for m in ChatLog(kept[0]).messages()] == ["a line from the last run"]
    assert not (rig.home / "game_date.json").exists()
    assert any(kept[0].name in line for line in lines)
    # The next run keeps this one too, under another name.
    ChatLog(rig.chat).post("person", "GER", "a line from the second run")
    assert ov.Rig(rig.root).fresh_chat() not in kept
    assert len(list(rig.home.glob("chat-*.jsonl"))) == 2
