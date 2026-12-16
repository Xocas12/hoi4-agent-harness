"""What the baked chat's model sees, and when (visibility audit 12-16: #1, #7, #8, #14, #15)."""

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import baked
from hoi4_harness import world as W
from hoi4_harness.chat import ChatChannel, ChatLog
from hoi4_harness.types import GameState


class Client:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def complete(self, system, messages, tools=None, max_tokens=None):
        self.asked.append(messages[-1].text)
        return SimpleNamespace(text=json.dumps(self.answers.pop(0)))


class Channel:
    config = SimpleNamespace(effect_command="eval_effect")
    index = SimpleNamespace(tags={"SOV", "GER"})


def state(stamp: str, pp: float, tag: str = "SOV") -> str:
    return f"[19:40:00][{stamp}]: LLMB|v5|state|date=x|tag={tag}|pp={pp}|stab=50|ws=50\n"


def war(stamp: str, by: str) -> str:
    return f"[19:40:00][{stamp}]: LLMB|v5|evt|tag={by}|other=SOV|kind=1|detail=0\n"


# --- #8: a reload resets the live lines -------------------------------------------------------


def test_8_a_reload_in_the_log_resets_the_live_state(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(state("1940.01.09.22", 98) + state("1940.01.10.22", 100)
                   + war("1940.01.10.23", "GER")
                   # 12-16: the log went back to 1940-01-01 after a reload
                   + "[19:42:06][1940.01.01.01]: LLMB|v5|evt|tag=GER|other=SLV|kind=23|detail=0\n"
                   + state("1940.01.01.22", 94.6), encoding="utf-8")
    live = baked.LiveView(log, "SOV")
    now = live.state()
    assert now.date == "1940-01-01" and now.political_power == 94.6
    assert not now.wars and live.reloads == 1          # the war was in the abandoned timeline
    # A reload while the view is open: the next read starts from it.
    with log.open("a", encoding="utf-8") as handle:
        handle.write(state("1940.01.08.22", 120) + war("1940.01.08.23", "GER")
                     + state("1940.01.03.22", 95.0))
    now = live.state()
    assert now.date == "1940-01-03" and now.political_power == 95.0 and not now.wars
    assert live.reloads == 2


def test_8_reload_point_ignores_time_moving_on():
    lines = (state("1940.01.01.22", 1) + state("1940.01.10.24", 1) + state("1940.01.11.01", 1)).encode()
    assert baked.reload_point(lines, None) == (None, (1940, 1, 11, 1))
    back = lines + state("1940.01.02.22", 1).encode()
    assert baked.reload_point(back, None) == (len(lines), (1940, 1, 2, 22))


# --- #7: "Since last turn" ----------------------------------------------------------------------


def test_7_since_last_turn_is_newest_first_and_shown_once(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(state("1937.10.01.01", 112) + war("1937.10.02.01", "HUN")
                   + state("1937.10.08.01", 113), encoding="utf-8")
    live = baked.LiveView(log, "SOV")
    first = live.text()
    assert "HUN on SOV" not in first                 # the backlog before the view opened
    with log.open("a", encoding="utf-8") as handle:
        handle.write(war("1937.10.09.01", "GER") + war("1937.10.10.01", "ITA")
                     + state("1937.10.15.01", 114))
    text = live.text()
    assert text.index("ITA on SOV") < text.index("GER on SOV")     # newest first
    again = live.text()
    assert "GER on SOV" not in again and "ITA on SOV" not in again  # shown once



def test_7_newest_first_is_rendered_from_a_copy_of_the_readers_state(tmp_path):
    # The watch thread reads the same LiveView (OwnView): reversing the reader's own event list
    # let its read put the oldest first again between the reverse and the render.
    log = tmp_path / "game.log"
    log.write_text(state("1937.10.01.01", 112), encoding="utf-8")
    live = baked.LiveView(log, "SOV")
    with log.open("a", encoding="utf-8") as handle:
        handle.write(war("1937.10.09.01", "GER") + war("1937.10.10.01", "ITA")
                     + state("1937.10.15.01", 114))
    held = live.adapter._state
    before = [e.text for e in live.adapter.read_state().events]
    live.text()
    assert [e.text for e in held.events] == before

# --- #1 and #8: one read of the save, waited for, dated per prompt ------------------------------


class FakeWatch:
    """WorldWatch's surface: the first check takes a while, like the 2-minute parse."""

    def __init__(self, save_dir: Path, delay: float = 0.3):
        self.save_dir, self.delay = save_dir, delay
        self.text = None
        self.error = None
        self._world = self._path = None
        self.checks = self.started = 0

    def check(self, settle_seconds=5.0):
        self.checks += 1
        time.sleep(self.delay)
        self.text = "Your own country:\n  Army: 185 divisions"
        self._world, self._path = SimpleNamespace(date="1940.2.1.12"), self.save_dir / "autosave.hoi4"
        return True

    def start(self):
        self.started += 1
        return self

    def query(self, view, ident):
        return {"view": view, "facts": ["read"]}

    def news(self):
        return []


def save_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "save games"
    folder.mkdir()
    (folder / "autosave.hoi4").write_bytes(b'HOI4txt\nplayer="GER"\ndate="1940.2.1.12"\n')
    return folder


def test_1_the_first_answer_after_a_restart_waits_for_the_save(tmp_path, monkeypatch):
    # The rollback switch restores the old push, and with it the wait for the save; with tier A
    # (the default) the answer does not wait: test_tiers.py covers that.
    monkeypatch.setattr(baked, "PUSH_TIER_B_IN_CHAT", True)
    watch = FakeWatch(save_dir(tmp_path))
    log = tmp_path / "game.log"
    log.write_text(state("1940.02.11.22", 94.6), encoding="utf-8")
    sight = baked.GameSight(watch, baked.LiveView(log, "SOV")).start()
    # While the first read runs, the views say so instead of "no save" (12-16 the model then
    # told the person the game had no save).
    assert "autosave.hoi4, 1940-02-01) is being read" in sight.lookup("divisions", None)["error"]
    assert "is being read" in sight.world()
    chat = ChatChannel(ChatLog(tmp_path / "chat.jsonl"), "SOV", seen_path=tmp_path / "seen.json")
    chat.log.post("person", "SOV", "what do you see?")
    client = Client({"reply": "185 divisions."})
    baked.chat_once(client, Channel(), chat, "SOV", "GER", {"rules": []}, None, sight=sight)
    prompt = client.asked[0]
    assert "Army: 185 divisions" in prompt and "being read" not in prompt
    assert ("Sections below are from the save of 1940-02-01 (autosave.hoi4), 10 days before the "
            "live date 1940-02-11.") in prompt
    time.sleep(0.05)
    assert watch.checks == 1 and watch.started == 1    # one parse; the watch thread came after


def test_1_the_plan_read_is_kept_for_the_chat(tmp_path):
    watch = FakeWatch(save_dir(tmp_path), delay=0)
    sight = baked.GameSight(watch)
    text, lookup = baked.game_context(tmp_path, tmp_path, None, "SOV", "GER", None, sight)
    assert "Sections below are from the save of 1940-02-01" in text and "Army: 185" in text
    assert lookup("divisions", None)["facts"] == ["read"]
    sight.start()
    time.sleep(0.1)
    assert watch.checks == 1 and watch.started == 1


def test_8_a_save_newer_than_the_live_date_says_so(tmp_path):
    watch = FakeWatch(save_dir(tmp_path), delay=0)
    log = tmp_path / "game.log"
    log.write_text(state("1940.01.10.22", 1) + state("1940.01.01.22", 94.6), encoding="utf-8")
    sight = baked.GameSight(watch, baked.LiveView(log, "SOV"))
    sight.read_now()
    sight.live_text()
    assert "31 days after the live date 1940-01-01: the game was loaded from an earlier save" \
        in sight.world()


def test_8_the_save_age_frozen_at_read_time_is_dropped(tmp_path):
    own = baked.OwnView(None, "SOV", "GER")
    own.observer = SimpleNamespace(error=None, brief_lines=lambda s: [
        "Forces and map (save of 1940-01-01, 12 days old, so older than the live lines above; own "
        "army in full)"])
    text = own.brief(tmp_path / "autosave.hoi4")
    assert "days old" not in text and "(save of 1940-01-01; own army in full)" in text


# --- #14: news in the chat, final-round looks, look log and caps --------------------------------


def test_14_news_reaches_the_chat_newest_first_wars_first(tmp_path):
    notes = [f"old {i}" for i in range(40)] + ["war: GER declared war on POL", "new note"]
    line = baked.since_you_looked(notes)
    assert line.startswith("Since you last looked (wars first, newest first): war: GER declared "
                           "war on POL; new note; old 39")
    assert "old 11;" not in line and "and 12 older" in line
    chat = ChatChannel(ChatLog(tmp_path / "chat.jsonl"), "SOV", seen_path=tmp_path / "seen.json")
    chat.log.post("person", "SOV", "hello")
    client = Client({"reply": "hi"})
    baked.chat_once(client, Channel(), chat, "SOV", "GER", {"rules": []}, None, notes=notes)
    assert "war: GER declared war on POL" in client.asked[0]


def test_14_a_look_in_the_last_round_is_opened_and_answered(tmp_path, capsys):
    chat = ChatChannel(ChatLog(tmp_path / "chat.jsonl"), "SOV", seen_path=tmp_path / "seen.json")
    chat.log.post("person", "SOV", "how big is your army?")
    looks = [{"look": [{"view": "divisions"}]}] * baked.CHAT_LOOK_ROUNDS
    client = Client(*looks, {"look": [{"view": "state", "id": "12"}]}, {"reply": "Big enough."})

    def lookup(view, ident):
        return {"error": "boom"} if ident else {"divisions": 185}

    _, reply = baked.chat_once(client, Channel(), chat, "SOV", "GER", {"rules": []}, None,
                               lookup=lookup)
    assert reply == "Big enough."
    assert '"divisions": 185' in client.asked[-1] and "last call" in client.asked[-1]
    assert "boom" in client.asked[-1]                  # the last-round look was opened
    out = capsys.readouterr().out
    assert "look: divisions: 18 chars" in out and "look: state 12: error: boom" in out


def test_14_each_look_is_cut_on_its_own_and_named():
    seen = [{"view": "small", "id": None, "result": "x" * 100},
            {"view": "state", "id": "12", "result": "y" * 50000},
            {"view": "divisions", "id": None, "result": "z" * 50000}]
    out = baked.shown_looks(seen, budget=10000)
    small, state_, divisions = out.split("\n")[:3]
    assert "x" * 100 in small and "(cut)" not in small
    assert state_.count("y") > 4000 and divisions.count("z") > 4000   # neither pushed out
    assert "Cut to fit: state 12, divisions;" in out
    assert len(out) < 10300


# --- #15: one read of the save at a time ---------------------------------------------------------


def test_15_world_observer_reads_a_save_once_when_two_threads_ask(tmp_path, monkeypatch):
    save = tmp_path / "autosave.hoi4"
    save.write_text("x", encoding="utf-8")
    reads = []

    def read_world(path, me, **kwargs):
        reads.append(path)
        time.sleep(0.2)
        return W.World(date="1940-02-01", path=path, player=None)

    monkeypatch.setattr(W, "newest_save", lambda *a, **k: save)
    monkeypatch.setattr(W, "read_world", read_world)
    monkeypatch.setattr(W.WorldObserver, "_record_fronts", lambda self, world: None)
    observer = W.WorldObserver("SOV", tmp_path)
    threads = [threading.Thread(target=observer.refresh, args=(GameState(country="SOV"),))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(reads) == 1
