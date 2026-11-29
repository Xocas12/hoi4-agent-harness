"""The player switching country mid-campaign (a civil war side, a mod's tag switch): a human
state line under another tag is only a hint, the save header's player= decides, and on a switch
the run re-marks, re-targets the readers and plays the new tag from the same turn."""

from __future__ import annotations

from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.campaign import switch as SW
from hoi4_harness.campaign.progress import ProgressTracker
from hoi4_harness.campaign.runner import CampaignLog, CampaignSupervisor, load_state
from hoi4_harness.config import HarnessConfig
from hoi4_harness.types import GameState


def test_save_player_reads_the_header(tmp_path):
    save = tmp_path / "a.hoi4"
    save.write_bytes(b'HOI4txt\ndate="1937.3.1.12"\nplayer="SPA"\nideology=fascism\n')
    assert SW.save_player(save) == "SPA"
    (tmp_path / "b.hoi4").write_bytes(b"HOI4bin\x00\x01")
    assert SW.save_player(tmp_path / "b.hoi4") is None
    assert SW.save_player(tmp_path / "missing.hoi4") is None


def test_hints_skip_ours_old_and_already_asked():
    human = {"SPR": "1937-03-01", "SPA": "1937-03-01", "FRA": "1936-01-01", "ITA": "1937-02-25"}
    assert SW.hints(human, "SPR", "1937-03-02", {"ITA"}) == ["SPA"]


def test_mark_lines_move_the_mark():
    assert SW.mark_lines("SPR", "SPA") == ["effect SPA llm_bridge_mark_harness",
                                           "effect SPR llm_bridge_unmark_harness"]


def test_logtail_records_other_human_tags(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(
        "[x] LLMB|v5|state|date=1937.3.1|tag=SPR|pp=10|ai=1\n"
        "[x] LLMB|v5|state|date=1937.3.1|tag=SPA|pp=50|ai=0\n"
        "[x] LLMB|v5|state|date=1937.3.1|tag=ITA|pp=50|ai=1\n", encoding="utf-8")
    reader = LogTailAdapter(log, country="SPR")
    reader.poll()
    assert reader.human_tags == {"SPA": "1937-03-01"}
    assert SW.readers(reader) == [reader]
    assert SW.retarget(reader, "SPA") == 1 and reader.country == "SPA"


class _Console:
    def __init__(self):
        self.sent = []

    def send_lines(self, lines):
        self.sent.extend(lines)


class _Adapter:
    def __init__(self, reader, console):
        self.reader = reader
        self.writer = type("W", (), {"router": type("R", (), {"console": console})()})()


class _Env:
    def __init__(self, adapter, fresh):
        self.adapter, self._fresh, self.chat = adapter, fresh, None

    def read_state(self):
        return self._fresh


class _Saves:
    def __init__(self, save_dir, name):
        self.save_dir, self.name = save_dir, name

    def collect(self):
        pass

    def latest(self):
        return {"name": self.name}


def _sup(tmp_path, player: str, human: dict | None = None):
    (tmp_path / "s.hoi4").write_bytes(f'HOI4txt\nplayer="{player}"\n'.encode())
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    reader = LogTailAdapter(log, country="SPR")
    reader.human_tags = dict(human or {})
    console = _Console()
    fresh = GameState(country="SPA", date="1937-03-02", political_power=80.0)
    config = HarnessConfig(country="SPR", dry_run=False)
    sup = CampaignSupervisor(config, env=_Env(_Adapter(reader, console), fresh),
                             tracker=ProgressTracker(), log=CampaignLog(None), run_dir=tmp_path)
    sup.saves = _Saves(tmp_path, "s.hoi4")
    resumed, asked = [], []
    sup.resume_game = lambda: resumed.append(config.country)
    sup._recovery_save = lambda state: asked.append(state.date)
    return sup, reader, console, resumed, asked


def test_a_save_naming_another_player_switches_this_turn(tmp_path):
    sup, reader, console, resumed, _ = _sup(tmp_path, "SPA")
    state = GameState(country="SPR", date="1937-03-01")
    assert sup._country_switch(state) is None
    assert console.sent == ["effect SPA llm_bridge_mark_harness",
                            "effect SPR llm_bridge_unmark_harness"]
    assert sup.config.country == "SPA" and reader.country == "SPA"
    assert resumed == ["SPA"]
    assert state.country == "SPA" and state.political_power == 80.0
    assert state.events[0].kind == "country_switch" and state.events[0].severity == "critical"
    assert "YOU NOW PLAY SPA (was SPR)" in state.events[0].text
    kept = load_state(tmp_path)
    assert kept["country"] == "SPA"
    assert kept["country_switches"] == [{"date": "1937-03-01", "from": "SPR", "to": "SPA"}]
    # The same save is not read twice: the next turn, as SPA, switches nothing.
    assert sup._country_switch(GameState(country="SPA", date="1937-03-09")) is None
    assert len(console.sent) == 2


def test_a_save_naming_us_switches_nothing(tmp_path):
    sup, reader, console, resumed, _ = _sup(tmp_path, "SPR")
    state = GameState(country="SPR", date="1937-03-01")
    assert sup._country_switch(state) is None
    assert console.sent == [] and resumed == [] and sup.config.country == "SPR"


def test_a_human_line_alone_only_asks_for_a_save_once(tmp_path):
    # Co-op: a friend's country reads ai=0 too. It asks for a save; the header (still SPR) decides.
    sup, reader, console, resumed, asked = _sup(tmp_path, "SPR", {"FRA": "1937-03-01"})
    for day in ("1937-03-01", "1937-03-08"):
        assert sup._country_switch(GameState(country="SPR", date=day)) is None
    assert asked == ["1937-03-01"]
    assert resumed == [] and sup.config.country == "SPR"
