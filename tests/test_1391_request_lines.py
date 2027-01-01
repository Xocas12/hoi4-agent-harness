"""The DLL's request lines reach the LLM's country through the log file itself, not only through a
stand-in that hands them over (#1391, seen live 2027-01-01: the DLL held and reported a request, and the
responder never heard of it)."""

from pathlib import Path

import test_1294_requests as T
from hoi4_harness import cmdchannel, deskcmd

#: as llmb_cmd.log had it in the rig, a spy master asked for by ITA (16) of GER (1); here SOV is 2
LINE = "LLMB|v5|dll|request|to=2|from=16|kind=19141|type=4713|id=65386|answer=0\n"


class _Log:
    """The transport's log side: the file the DLL writes beside itself."""

    def __init__(self, path: Path):
        self._log = cmdchannel.DllLog(path)

    def acks(self):
        return self._log.acks()


def _channel(path):
    path.write_text("llmb_cmd ai filter requests (pid 5)\n", encoding="utf-8")
    return cmdchannel.CommandChannel(_Log(path), path.with_suffix(".dll"))


def test_1391_a_request_line_of_the_log_file_is_read_once(tmp_path):
    log = tmp_path / "llmb_cmd.log"
    channel = _channel(log)
    with log.open("a", encoding="utf-8") as f:
        f.write(LINE)
    assert channel.requests(1) == []                        # another country's responder
    assert [(r.sender, r.kind, r.id, r.answer) for r in channel.requests(2)] == [(16, 0x4AC5, 65386, 0)]
    assert channel.requests(2) == []


def test_1391_the_llm_hears_of_it_and_answers_it_by_its_id(tmp_path, monkeypatch):
    log = tmp_path / "llmb_cmd.log"
    channel = _channel(log)
    game = T.Game()
    game.requests = channel.requests                        # the read goes through the file
    r = T.route(tmp_path, game, person=None)
    monkeypatch.setattr(r, "indexes", lambda: {**T.INDEXES, "ITA": 16})
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    r.keep_filter()
    r.watch("1942-07-20")                                   # the watch ran when it was sent (#1413)
    with log.open("a", encoding="utf-8") as f:
        f.write(LINE)
    (news,) = r.watch("1942-07-23")
    assert news.wake and "answer_request country ITA id 65386" in news.text
    got = r({"name": "answer_request", "arguments": {"country": "ITA", "id": 65386, "answer": "refuse"}})
    assert got.ok and [a[2:] for a in game.answers] == [(65386, 1)]


def test_1391_a_save_still_loading_is_asked_again_within_a_minute(tmp_path, monkeypatch):
    game = T.Game()
    r = T.route(tmp_path, game)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    took = game.post_wait
    game.post_wait = lambda recipe, *a, **k: cmdchannel.Ack(1, posted=False, refused="no game yet")
    assert "no game yet" in r.keep_filter() and not r.exact
    game.post_wait = took
    game.now = 61.0
    assert "does not answer GER's requests" in r.keep_filter() and r.exact
