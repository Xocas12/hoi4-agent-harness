"""The post-game debrief (debrief.py, play-ai's last step, ``hoi4-harness debrief``).

The fixture is rehearsal 3 (HAI vs GER, 12-18) trimmed to dates, texts and rule names: the
session's chat, GER's plan (summary, rule id/when/why), its timeline rows that matter here,
its delivered orders and the lines the chat limits held back. No save and no player field.
"""

import _thread
import json
import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, debrief, play_session

FIXTURE = Path(__file__).parent / "fixtures" / "debrief_r3"


@pytest.fixture
def run_dir(tmp_path):
    target = tmp_path / "runs" / "play-hai-vs-ger"
    shutil.copytree(FIXTURE, target)
    return target


class FakeFactory:
    """The responders' factory shape: ``factory(role, system_file, cwd, schema, mcp)`` -> session."""

    def __init__(self, answer="gg. honestly i was never going to send you rifles.", *, raises=None,
                 block=None, reply=None):
        self.answer, self.raises, self.block, self.reply = answer, raises, block, reply
        self.calls, self.prompts, self.systems, self.killed, self.closed = [], [], [], 0, 0

    def __call__(self, role, system_file, cwd, schema, mcp_config):
        self.calls.append(role)
        self.systems.append(Path(system_file).read_text(encoding="utf-8"))
        return self

    def ask(self, text, deadline_s=25.0, **kw):
        self.prompts.append(text)
        if self.block is not None:
            self.block.wait(10)
        if self.raises:
            raise self.raises
        if self.reply is not None:
            return self.reply
        return SimpleNamespace(text=self.answer, timed_out=False, is_error=False)

    def close(self):
        self.closed += 1

    def kill(self):
        self.killed += 1


def test_debrief_prompt_carries_plan_rules_replans_deliveries_chat_and_held_lines(run_dir):
    notes = debrief.collect(run_dir, "GER")
    text = debrief.prompt(notes, "HAI")
    # the plan summary
    assert "Poland's done and puppeted" in text
    # the rule timeline: the rule, why, and the dates it was seen running
    assert "posture_france_offensive: when {\"capitulated\": \"POL\"}" in text
    offensive = next(line for line in text.splitlines() if line.startswith("- posture_france_offensive:"))
    assert offensive.endswith("; ran 1939-11-23")         # fired live once; 02-18 only re-armed it
    # plan_start reasons, with their dates
    assert "- 1940-06-14: something happened in the game: war: GER declared war on HOL" in text
    # deliveries that reached the game, dated from the timeline and tied to their rule
    assert ("- 1939-11-23: set_ai_posture(posture offensive, theater FRA) "
            "(for posture_france_offensive)") in text
    # orders that were refused (once each), the chat, and the lines the limits held back
    assert text.count("peace_aims refused") == 1
    assert "1940-02-09 person -> GER: can you send me some rifles or cash?" in text
    assert "1940-06-14 person -> global: shut up" in text
    assert "to SOV: scooping up norway and luxembourg right now" in text
    assert notes["dates"] == ("1939-08-15", "1940-06-14")


def test_debrief_ran_only_counts_orders_that_reached_the_game(run_dir):
    """An ``applied`` line that armed, queued, dropped or switched off a rule is not a run: the
    debrief would tell the person about an order that never reached the game."""
    rules = {r["id"]: r for r in debrief.collect(run_dir, "GER")["rules"]}
    # fired live on 11-23; re-armed as a conditional rule on 02-18 (not a run)
    assert (rules["posture_france_offensive"]["first"], rules["posture_france_offensive"]["last"]) \
        == ("1939-11-23", "1939-11-23")
    # armed only (conditional), dropped, switched off or queued: no dated record of running
    for rid in ("posture_norway", "posture_luxembourg", "posture_france_hold", "posture_france",
                "production_targets_v2", "supply_weser_ems"):
        assert rules.get(rid, {}).get("first") is None, rid
    # its orders reached the game on 04-01; on 06-14 it was only switched off and re-queued
    assert (rules["production_targets"]["first"], rules["production_targets"]["last"]) \
        == ("1940-04-01", "1940-04-01")
    # delivered live, dated by its delivery row (the 06-14 report came later)
    assert (rules["production_aa_boost"]["first"], rules["production_aa_boost"]["last"]) \
        == ("1940-04-01", "1940-04-01")


def test_debrief_a_delivered_live_report_counts_when_no_delivery_row_names_the_rule(run_dir):
    (run_dir / "ger" / "deliver.jsonl").write_text("", encoding="utf-8")
    rules = {r["id"]: r for r in debrief.collect(run_dir, "GER")["rules"]}
    assert rules["production_aa_boost"]["first"] == "1940-06-14"
    assert rules.get("posture_norway", {}).get("first") is None


def _interrupt_main_once(fake, delay=0.3):
    """A real Ctrl+C as Windows delivers it: the flag is set, and the main thread only sees the
    KeyboardInterrupt once it gets back to Python code (a blocking join does not return early)."""
    def fire():
        deadline = time.monotonic() + 5
        while not fake.prompts and time.monotonic() < deadline:      # the call is under way
            time.sleep(0.01)
        time.sleep(delay)
        _thread.interrupt_main()

    threading.Thread(target=fire, daemon=True).start()


def test_debrief_ctrl_c_gets_through_while_the_call_runs(run_dir):
    gate = threading.Event()
    fake = FakeFactory(block=gate)              # the call would answer after 10 s
    _interrupt_main_once(fake)
    started = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            debrief.run(run_dir, factory=fake, out=lambda s: None, cap_s=30)
        assert time.monotonic() - started < 3   # not when the call answers, nor at the cap
        assert fake.killed == 1
    finally:
        gate.set()


def test_debrief_a_cancel_before_the_session_exists_still_kills_it(run_dir):
    holder = debrief._holder()
    debrief._kill(holder)                       # Ctrl+C while the factory was still making it
    fake = FakeFactory()
    notes = debrief.collect(run_dir, "GER")
    with pytest.raises(RuntimeError, match="cancelled"):
        debrief._ask_one(fake, run_dir, notes, "HAI", 5.0, holder)
    assert fake.killed == 1 and fake.prompts == []      # no call was made


def test_debrief_session_never_starts_after_a_kill(tmp_path):
    from hoi4_harness.agent.llm.claude_session import SessionError

    started = []
    session = debrief._session_class()("sonnet", None, tmp_path, tools=(), max_turns=1,
                                       popen=lambda *a, **k: started.append(a))
    session.kill()                              # killed before ask() started the CLI
    with pytest.raises(SessionError):
        session.start()
    assert started == []


def test_debrief_fog_only_what_the_country_saw(run_dir):
    chat = run_dir / "chat.jsonl"
    extra = [("ITA", "ENG", "secret italian offer"), ("person", "ITA", "psst italy"),
             ("ITA", "faction:comintern", "red"), ("ITA", "faction:axis", "axis ping")]
    with chat.open("a", encoding="utf-8") as handle:
        for n, (sender, to, line) in enumerate(extra):
            handle.write(json.dumps({"id": 90 + n, "date": f"1940-01-0{n + 2}", "from": sender,
                                     "to": to, "text": line}) + "\n")
    text = debrief.prompt(debrief.collect(run_dir, "GER"), "HAI")
    # GER never saw another pair's private lines, nor a faction's it is not in
    assert "secret italian offer" not in text and "psst italy" not in text and "red" not in text.split()
    # its own faction (it wrote to faction:axis) it did see
    assert "axis ping" in text
    system = debrief.system_prompt("GER", "HAI")
    assert "Use only what the notes below show" in system
    assert "not proof of what happened" in system
    assert "person playing HAI" in system


def test_debrief_writes_debrief_md_and_prints_it(run_dir):
    fake, said = FakeFactory(), []
    path = debrief.run(run_dir, factory=fake, out=said.append)
    assert path == run_dir / "debrief.md"
    body = path.read_text(encoding="utf-8")
    assert body.startswith("# Debrief: HAI vs GER") and "never going to send you rifles" in body
    assert fake.calls == ["debrief"]                        # one plan-model call
    assert "Use only what the notes below show" in fake.systems[0]
    assert "Poland's done and puppeted" in fake.prompts[0]
    assert any("never going to send you rifles" in s for s in said)
    assert said[-1] == f"Debrief written to {path}"


@pytest.mark.parametrize("fake", [
    FakeFactory(raises=RuntimeError("claude exited 1")),
    FakeFactory(reply=SimpleNamespace(text="", timed_out=True, is_error=False)),
    FakeFactory(reply=SimpleNamespace(text="", timed_out=False, is_error=True, error="spend cap")),
], ids=["raises", "timed_out", "is_error"])
def test_debrief_failure_writes_nothing_and_says_one_line(run_dir, fake):
    said = []
    assert debrief.run(run_dir, factory=fake, out=said.append) is None
    assert not (run_dir / "debrief.md").exists()
    assert len(said) == 1 and said[0].startswith("No debrief from GER: ")


def test_debrief_a_hung_call_is_cut_at_the_cap_and_killed(run_dir):
    gate = threading.Event()
    fake, said = FakeFactory(block=gate), []
    started = time.monotonic()
    try:
        assert debrief.run(run_dir, factory=fake, out=said.append, cap_s=0.2) is None
        assert time.monotonic() - started < 8
        assert fake.killed == 1
        assert said == ["No debrief from GER: no answer within 0 s"]
        assert not (run_dir / "debrief.md").exists()
    finally:
        gate.set()


def test_debrief_nothing_played_makes_no_call(tmp_path):
    (tmp_path / "session.json").write_text('{"me": "POL", "ais": ["GER"]}', encoding="utf-8")
    fake, said = FakeFactory(), []
    assert debrief.run(tmp_path, factory=fake, out=said.append) is None
    assert fake.calls == [] and said == ["No debrief: nothing was played in this session."]


def _session(tmp_path, monkeypatch, run_dir, **kw):
    said, restored = [], []
    monkeypatch.setattr(play_session, "_live_setup", lambda: SimpleNamespace(
        restore=lambda *a, **k: restored.append(k["backup_name"]), list_processes=lambda: [],
        SetupError=RuntimeError))
    session = play_session.Session("HAI", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=run_dir.parent, out=said.append, running=lambda: False,
                                   start="1939", **kw)
    assert session.dir == run_dir
    session.backup, session.played = "b1", True
    return session, said, restored


@pytest.mark.parametrize("ctrl_c", [False, True], ids=["fails", "ctrl-c"])
def test_finish_restores_settings_first_and_a_failed_debrief_does_not_break_it(tmp_path, monkeypatch,
                                                                                run_dir, ctrl_c):
    gate = threading.Event()
    if ctrl_c:                    # Ctrl+C lands in the main thread, while it waits for the call
        fake = FakeFactory(block=gate)
        _interrupt_main_once(fake)
    else:
        fake = FakeFactory(raises=RuntimeError("claude exited 1"))
    session, said, restored = _session(tmp_path, monkeypatch, run_dir, debrief_factory=fake,
                                       debrief_cap_s=30)
    started = time.monotonic()
    try:
        session.finish()                                   # returns: nothing raised out of it
    finally:
        gate.set()
    assert time.monotonic() - started < 3                  # Ctrl+C did not wait for the call
    assert fake.killed == (1 if ctrl_c else 0)             # no model process left behind
    assert restored == ["b1"] and fake.calls == ["debrief"]
    back = said.index("Your game settings and mods are back as they were.")
    asked = next(i for i, s in enumerate(said) if s.startswith("Asking the AI for its debrief"))
    assert back < asked                                    # the settings were back before the call
    assert any(s.startswith(("No debrief", "Debrief skipped")) for s in said[asked:])
    assert not (run_dir / "debrief.md").exists()


def test_finish_a_hung_debrief_ends_at_the_cap(tmp_path, monkeypatch, run_dir):
    gate = threading.Event()
    fake = FakeFactory(block=gate)
    session, said, restored = _session(tmp_path, monkeypatch, run_dir, debrief_factory=fake,
                                       debrief_cap_s=0.2)
    started = time.monotonic()
    try:
        session.finish()
        assert time.monotonic() - started < 8 and restored == ["b1"] and fake.killed == 1
    finally:
        gate.set()


def test_finish_writes_the_debrief_after_a_game(tmp_path, monkeypatch, run_dir):
    fake = FakeFactory()
    session, said, _ = _session(tmp_path, monkeypatch, run_dir, debrief_factory=fake)
    session.finish()
    assert (run_dir / "debrief.md").exists() and said[-1].startswith("Debrief written to ")


@pytest.mark.parametrize("change", [{"debrief": False}, {"played": False}], ids=["no-debrief", "no-game"])
def test_finish_skips_the_debrief_when_off_or_no_game_ran(tmp_path, monkeypatch, run_dir, change):
    fake = FakeFactory()
    session, said, restored = _session(tmp_path, monkeypatch, run_dir, debrief_factory=fake)
    for key, value in change.items():
        setattr(session, key, value)
    session.finish()
    assert restored == ["b1"] and fake.calls == [] and not (run_dir / "debrief.md").exists()


def test_play_ai_no_debrief_flag(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    monkeypatch.setattr("hoi4_harness.setup_model.find_install", lambda: game)
    monkeypatch.setattr("hoi4_harness.paths.find_game_dir", lambda explicit=None: tmp_path)
    seen = {}

    class FakeSession:
        def __init__(self, me, ais, **kw):
            seen.update(kw)

        def run(self):
            return 0

    monkeypatch.setattr(play_session, "Session", FakeSession)
    assert cli.main(["play-ai", "--me", "POL", "--ai", "GER"]) == 0
    assert seen["debrief"] is True
    assert cli.main(["play-ai", "--me", "POL", "--ai", "GER", "--no-debrief"]) == 0
    assert seen["debrief"] is False


def test_debrief_command_writes_the_file(run_dir, monkeypatch, capsys):
    fake = FakeFactory()
    monkeypatch.setattr(debrief, "default_factory", lambda model="sonnet": fake)
    assert cli.main(["debrief", "--run", str(run_dir)]) == 0
    assert (run_dir / "debrief.md").exists()
    assert f"Debrief written to {run_dir / 'debrief.md'}" in capsys.readouterr().out
    assert cli.main(["debrief", "--run", str(run_dir / "nope")]) == 1
