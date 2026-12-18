"""Track 3's responder (responder.py) with fake model sessions: who wakes, who is answered, the
loop guards, the quick answer to a slow turn, the plan job and its report, alert wakes, and a headless game
of two LLM countries and a person (docs/chat.md, docs/baked-plan.md)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import baked, memchannel
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.chat import AlertFeed, ChatChannel, ChatLog, Factions, Typing
from hoi4_harness.chat_policy import Policy
from hoi4_harness.responder import Responder
from test_baked_plan import FakeChannel

DIRECTIVE = {"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "FIN"}}


class FakeSession:
    """A ClaudeSession stand-in. ``script(prompt, session) -> Reply | dict``; a dict is the
    structured answer. ``session.host`` (set by the test) is the ToolHost the MCP tools reach."""

    def __init__(self, role, script):
        self.role, self.script = role, script
        self.prompts: list[str] = []
        self.host = None
        self.months: list[str] = []
        self.closed = False

    def ask(self, text, images=(), deadline_s=25.0, *, hold_s=None, on_hold=None):
        self.prompts.append(text)
        out = self.script(text, self, hold_s=hold_s, on_hold=on_hold)
        return out if isinstance(out, Reply) else Reply(structured=out, text="")

    def new_month(self, month):
        self.months.append(month)
        return True

    def close(self):
        self.closed = True


def quiet(text, session, **_):
    return {"messages": [], "wants_plan_change": False} if session.role == "chat" else \
        {"rules": [], "summary": ""}


class World:
    """One shared chat and harness home for every responder of a test."""

    def __init__(self, tmp_path, monkeypatch, person="GER", llm=("SOV",)):
        monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
        self.tmp = tmp_path
        self.log = ChatLog(tmp_path / "home" / "chat.jsonl")
        self.person, self.llm = person, list(llm)
        self.feed = AlertFeed(tmp_path / "home" / "alerts.jsonl")
        self.typing = Typing(tmp_path / "home" / "typing.json")
        self.factions = Factions(tmp_path / "home" / "factions.json")
        self.live: dict[str, object] = {}

    def responder(self, tag, chat=quiet, plan=quiet, *, mod=True, live=None, news=None, **kw):
        sessions = {}

        def factory(role, system_file, cwd, schema, mcp_config):
            # The speak-first session (#323) is a chat model: it gets the chat script.
            # ... and so is the quick session that answers a slow chat turn (#338).
            sessions[role] = FakeSession(role, chat if role in ("chat", "speak", "quick") else plan)
            sessions[role].system = system_file.read_text(encoding="utf-8")
            return sessions[role]

        run_dir = self.tmp / "runs" / tag.lower()
        delivery = baked.Delivery(tag, live, enabled=live is not None, run_dir=run_dir)
        r = Responder(tag, chat=ChatChannel(self.log, tag, seen_path=run_dir / "seen.json"),
                      policy=Policy(run_dir, self.log), run_dir=run_dir,
                      tree_dir=self.tmp / "world" / tag, plan={"rules": [], "summary": "hold"},
                      channel=FakeChannel(), mod_dir=self.tmp / "mod" if mod else None,
                      person=self.person, llm_tags=self.llm, news=news, delivery=delivery,
                      session_factory=factory, typing=self.typing, feed=self.feed,
                      factions=self.factions, mcp=False, threaded=False, **kw)
        r.chat_session.host, r.plan_session.host = r.chat_host, r.plan_host
        r.speak_session.host = None
        return r

    def lines(self):
        return [(m.frm, m.to, m.text) for m in self.log.messages()]


# --- routing ---------------------------------------------------------------------------------


def test_a_direct_line_from_another_llm_is_answered_to_it_and_names_it(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=("SOV", "GER"), person="ENG")

    def chat(text, session, **_):
        return {"messages": [{"to": "GER", "text": "We hold the line in Poland."}],
                "wants_plan_change": False}

    sov = w.responder("SOV", chat)
    w.log.post("GER", "SOV", "Where do you stand on Poland?")
    result = sov.tick()["chat"]
    assert [s.message.to for s in result.sent] == ["GER"]
    prompt = sov.chat_session.prompts[0]
    assert "GER (an LLM-played country) wrote to you: Where do you stand on Poland?" in prompt
    assert w.lines()[-1] == ("SOV", "GER", "We hold the line in Poland.")
    assert "a person plays ENG" in sov.chat_session.system and "GER" in sov.chat_session.system
    assert "never with a leading slash" in sov.chat_session.system
    assert sov.tick()["chat"] is None                  # answered: nothing wakes it again


def test_a_global_line_does_not_call_the_model(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=("SOV", "GER"))
    sov = w.responder("SOV")
    w.log.post("GER", "global", "Peace in our time.")
    w.log.post("GER", "SOV", "Agreed.")                # a bare acknowledgement wakes nobody either
    assert sov.tick()["chat"] is None
    assert sov.chat_session.prompts == []


def test_the_typing_indicator_is_up_while_the_model_drafts(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    seen = []

    def chat(text, session, **_):
        seen.append(w.typing.now())
        return {"messages": [{"to": "person", "text": "Hello."}], "wants_plan_change": False}

    sov = w.responder("SOV", chat)
    w.log.post("person", "SOV", "hi")
    sov.tick()
    assert seen[0] and seen[0][0]["tag"] == "SOV" and seen[0][0]["to"] == "person"
    assert w.typing.now() == []


# --- loop guards -------------------------------------------------------------------------------


def test_two_llms_that_always_answer_stop_at_the_pair_cap(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=("SOV", "GER"), person=None)

    def echo(text, session, **_):
        other = "GER" if "SOV" not in session.me else "SOV"
        return {"messages": [{"to": other, "text": f"{session.me} answer {len(session.prompts)} on "
                                                   f"the border question"}],
                "wants_plan_change": False}

    sov, ger = w.responder("SOV", echo), w.responder("GER", echo)
    sov.chat_session.me, ger.chat_session.me = "SOV", "GER"
    w.log.post("SOV", "GER", "Shall we talk about the border?")
    for _ in range(12):
        ger.tick()
        sov.tick()
    pair = [line for line in w.lines() if {line[0], line[1]} == {"SOV", "GER"}]
    assert len(pair) <= 3                              # chat_policy.PAIR_CAP, then nothing
    calls = len(sov.chat_session.prompts) + len(ger.chat_session.prompts)
    assert calls <= 4                                  # each refused line woke nobody


def test_a_refused_line_comes_back_to_the_model_in_the_same_turn(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)

    def chat(text, session, **_):
        if "were not sent" in text:
            assert "a country cannot write to itself" in text
            return {"messages": [{"to": "person", "text": "Sorry, that was for you."}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "SOV", "text": "Note to self."}], "wants_plan_change": False}

    sov = w.responder("SOV", chat)
    w.log.post("person", "SOV", "Anything to say?")
    result = sov.tick()["chat"]
    assert len(sov.chat_session.prompts) == 2
    assert [s.message.text for s in result.sent] == ["Sorry, that was for you."]
    assert result.refused == [] and sov.feedback == []


def test_a_slow_answer_is_given_by_the_quick_session_not_a_holding_line(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)

    def slow(text, session, **_):
        if session.role == "quick":
            return {"messages": [{"to": "person", "text": "finland? not today"}],
                    "wants_plan_change": False}
        return Reply(timed_out=True)

    sov = w.responder("SOV", slow)
    w.log.post("person", "SOV", "Will you attack Finland?")
    result = sov.tick()["chat"]
    assert result.timed_out and not result.queued_plan and sov._job is None
    assert [line for line in w.lines() if line[0] == "SOV"] == [("SOV", "person", "finland? not today")]


# --- the plan job -------------------------------------------------------------------------------


class AlwaysLive:
    def ready(self, tag):
        return True

    def deliver_order(self, tag, order, timeout_s=30.0):
        return memchannel.Ack(1, 101, (), 1, 0.3, 1)


def test_wants_plan_change_runs_a_plan_job_whose_report_goes_to_the_log_not_the_chat(tmp_path,
                                                                                       monkeypatch):
    w = World(tmp_path, monkeypatch)

    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "finland, hm. maybe."}],
                "wants_plan_change": True}

    def plan(text, session, **_):
        host = session.host
        assert not host.call("add_rule", {"id": "guard_fin", "do": [DIRECTIVE]}).is_error
        assert host.call("add_rule", {"id": "bad", "do": [{"name": "take_decision", "arguments": {
            "decision_id": "nope"}}]}).is_error
        host.call("add_rule", {"id": "later", "when": {"at_war": True}, "do": [DIRECTIVE]})
        return {"rules": [], "summary": "Guard Finland.", "messages": []}

    logged: list[str] = []
    sov = w.responder("SOV", chat, plan, live=AlwaysLive(), log=logged.append)
    w.log.post("person", "SOV", "Protect Finland for me?")
    assert sov.tick()["chat"].queued_plan
    result = sov.run_pending_job()
    assert [line for line in w.lines() if line[0] == "SOV"] == [("SOV", "person", "finland, hm. maybe.")]
    report = [line for line in logged if "plan job (asked by person)" in line][-1]
    assert "rule guard_fin: set_ai_directive delivered live" in report
    assert "rule later: goes into the plan; it takes effect at the next launch" in report
    assert "refused: rule bad" in report
    assert sov.plan["summary"] == "Guard Finland."
    rules = {r["id"]: r for r in sov.plan["rules"]}
    assert rules["guard_fin"]["delivered"] == "live" and "delivered" not in rules["later"]
    saved = baked.load(sov.run_dir)
    assert {r["id"] for r in saved["rules"]} == {"guard_fin", "later"}
    assert (tmp_path / "mod" / baked.effects_file("SOV")).exists()
    assert result.applied and sov.plan_host.staged == {}
    delivered = (sov.run_dir / "deliver.jsonl").read_text(encoding="utf-8")
    assert '"channel": "live"' in delivered and '"order"' in delivered
    assert "Your planning turn reported" in sov._feedback_text()


def test_structured_rules_are_staged_through_the_host_checks(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    unsafe = {"name": "dismantle_faction", "arguments": {}}

    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "Done thinking."}], "wants_plan_change": False,
                "rules": [{"id": "boom", "do": [unsafe]}]}

    sov = w.responder("SOV", chat)
    w.log.post("person", "SOV", "Leave the faction?")
    result = sov.tick()["chat"]
    assert any("rule boom" in line for line in result.applied)
    assert all(r["id"] != "boom" for r in sov.plan["rules"])


# --- wakes from the game ------------------------------------------------------------------------


class News:
    def __init__(self):
        self.month, self.date, self.lines, self.pending = (1939, 9), "1939-09-01", [], []

    def read(self):
        self.lines, self.pending = self.pending, []
        return []


def test_a_war_line_wakes_the_plan_job_and_a_speak_turn_once(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="GER", llm=("SOV",))
    news = News()
    sov = w.responder("SOV", news=news)
    news.pending = ["[10:00:00][1939.09.01.01] LLMB|v5|evt|tag=GER|other=SOV|kind=1|"]
    out = sov.tick()
    assert [a.kind for a in out["woke"]] == ["relations"] and out["woke"][0].severity == 3
    assert out["speak"] is not None and "GER declared war on SOV" in sov.speak_session.prompts[0]
    assert sov._job is not None and "GER declared war on SOV" in sov._job.reasons[0]
    news.pending = ["[10:00:05][1939.09.01.02] LLMB|v5|evt|tag=GER|other=SOV|kind=1|"]
    assert sov.tick()["woke"] == []                    # debounced
    assert any(a.kind == "relations" for a in AlertFeed(tmp_path / "home" / "alerts.jsonl").alerts())


def test_lines_about_strangers_wake_nobody(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="GER", llm=("SOV",))
    news = News()
    sov = w.responder("SOV", news=news)
    news.pending = ["[10:00:00][1939.09.01.01] LLMB|v5|evt|tag=ITA|other=ETH|kind=1|",
                    "[10:00:00][1939.09.01.01] LLMB|v5|ctl|state=5|to=ITA|from=ETH|owner=ETH"]
    out = sov.tick()
    assert out["woke"] == [] and sov._job is None and sov.chat_session.prompts == []


# --- a headless game: two LLM countries and a person ----------------------------------------------


def test_headless_session_two_llms_and_a_person(tmp_path, monkeypatch):
    """SOV and GER are LLMs, ENG the person. The person asks SOV for help; SOV answers and asks
    for a plan job, which delivers an order live; GER and SOV talk until the pair cap; a war line
    wakes both; nothing loops and every line reaches the right reader."""
    w = World(tmp_path, monkeypatch, person="ENG", llm=("SOV", "GER"))
    news = {"SOV": News(), "GER": News()}

    def chat_for(me):
        def chat(text, session, **_):
            if "Nobody wrote to you" in text:
                return {"messages": [{"to": "global", "text": f"{me} will defend itself."}],
                        "wants_plan_change": False}
            if "the person (playing ENG) wrote to you" in text:
                return {"messages": [{"to": "person", "text": f"{me} hears you, ENG."},
                                     {"to": "GER", "text": f"{me} to GER: keep out of Poland."}],
                        "wants_plan_change": True}
            other = "GER" if me == "SOV" else "SOV"
            return {"messages": [{"to": other, "text": f"{me} replies again, round "
                                                      f"{len(session.prompts)}, about Poland"}],
                    "wants_plan_change": False}
        return chat

    def plan(text, session, **_):
        session.host.call("add_rule", {"id": "help_eng", "do": [DIRECTIVE]})
        return {"rules": [], "summary": "Help ENG.", "messages": []}

    sov = w.responder("SOV", chat_for("SOV"), plan, live=AlwaysLive(), news=news["SOV"])
    ger = w.responder("GER", chat_for("GER"), quiet, news=news["GER"])
    w.log.post("person", "SOV", "Will you help me against Germany?")
    for _ in range(8):
        sov.tick()
        ger.tick()
        sov.run_pending_job()
        ger.run_pending_job()
    lines = w.lines()
    # the person was answered by SOV; what the plan job did is not chat (#338)
    to_person = [t for f, to, t in lines if f == "SOV" and to == "person"]
    assert to_person[0] == "SOV hears you, ENG."
    assert not any("help_eng" in t or "Update on my orders" in t for t in to_person)
    assert any(r["id"] == "help_eng" for r in sov.plan["rules"])
    # the LLM-LLM talk stopped at the pair cap (an act resets it once: the plan job)
    pair = [x for x in lines if {x[0], x[1]} == {"SOV", "GER"}]
    assert 1 <= len(pair) <= 6
    # the person never sees the LLM-LLM lines unless spectating
    shown = [(m.frm, m.to) for m in w.log.visible_to("person")]
    assert ("SOV", "GER") not in shown and ("GER", "SOV") not in shown
    assert ("SOV", "GER") in [(m.frm, m.to) for m in w.log.visible_to("person", spectate=True)]
    # a war line wakes both, once each
    def calls():
        return sum(len(r.chat_session.prompts) + len(r.speak_session.prompts) for r in (sov, ger))

    calls_before = calls()
    for n in news.values():
        n.pending = ["[11:00:00][1939.09.03.01] LLMB|v5|evt|tag=SOV|other=GER|kind=1|"]
    sov.tick()
    ger.tick()
    for n in news.values():
        n.pending = ["[11:00:01][1939.09.03.02] LLMB|v5|evt|tag=SOV|other=GER|kind=1|"]
    sov.tick()
    ger.tick()
    # once each (debounced); a country whose line allowance is spent is not asked (the call
    # would buy nothing) and keeps the war for its next turn to speak first (#323)
    for r in (sov, ger):
        offers = [p for p in r.speak_session.prompts if "declared war" in p]
        # pending_key holds (game date, text) pairs since #362
        assert len(offers) == 1 or (offers == [] and any("declared war" in k[1] for k in r.pending_key))
        if offers:
            assert (r.tag, "global", f"{r.tag} will defend itself.") in w.lines()
    assert any("declared war" in p for r in (sov, ger) for p in r.speak_session.prompts)
    assert calls() <= calls_before + 2
    assert sov._job is not None and ger._job is not None   # the war queued each one's plan job
    # nothing is still drafting, and nobody wrote to itself
    assert w.typing.now() == [] and all(f != t for f, t, _ in w.lines())


def test_a_spent_cap_stops_the_session_without_a_call(tmp_path, monkeypatch):
    from hoi4_harness.agent.llm.claude_session import ClaudeSession
    from hoi4_harness.spend import Ledger

    ledger = Ledger(cap=1.0, path=tmp_path / "spend.jsonl")
    ledger.add(1.5, "earlier")
    session = ClaudeSession("haiku", spend=ledger,
                            popen=lambda *a, **k: pytest.fail("no process may start"))
    reply = session.ask("hello")
    assert reply.is_error and "spend cap" in reply.error


def test_the_cli_client_passes_the_remaining_budget_and_records_the_cost(tmp_path):
    import json

    from hoi4_harness.agent.llm.claude_cli import ClaudeCliClient, ClaudeCliError
    from hoi4_harness.spend import Ledger

    ledger = Ledger(cap=2.0, path=tmp_path / "spend.jsonl")
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
            {"result": '{"text": "ok"}', "total_cost_usd": 1.25, "usage": {}}))

    client = ClaudeCliClient(cli="claude", run=run, workdir=tmp_path, spend=ledger)
    client._call(tmp_path / "s.md", "hi")
    assert seen[0][seen[0].index("--max-budget-usd") + 1] == "2.0000"
    client._usage({"total_cost_usd": 1.25})
    assert ledger.total() == 1.25
    client._usage({"total_cost_usd": 1.0})
    with pytest.raises(ClaudeCliError, match="spend cap"):
        client._call(tmp_path / "s.md", "again")


def test_a_standing_tree_alert_wakes_once_not_every_debounce(tmp_path, monkeypatch):
    from hoi4_harness.alerts import Alert

    w = World(tmp_path, monkeypatch)
    clock = [0.0]
    stale = Alert("stale_log", 2, "SOV", "your country has been silent for 3 days", "1939-09-01")
    sight = SimpleNamespace(on_log_lines=lambda lines: [stale], watch=SimpleNamespace(news=list),
                            tree=None, lookup=None)
    sov = w.responder("SOV", news=News(), sight=sight, clock=lambda: clock[0])
    assert [a.kind for a in sov.tick()["woke"]] == ["stale_log"]
    clock[0] += 3600                                  # long past the debounce: still standing
    assert sov.tick()["woke"] == []
    sight.on_log_lines = lambda lines: [Alert("stale_log", 3, "SOV", "silent 9 days", "1939-09-08")]
    assert [a.severity for a in sov.tick()["woke"]] == [3]    # it got worse: wakes again
