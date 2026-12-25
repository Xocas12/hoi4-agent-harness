"""#371: the chat stated world events it was never shown.

Rehearsal 2 (12-18): GER said "britain hasn't jumped in yet" and "mopping up poland" a week after
Poland capitulated. No prompt carried a summary of the war, every log reader dropped the mod's
capitulation line (it has no ``other=``), the INDEX cut the war lines after the first, and no rule
stopped the model filling the gaps from history.

The fixture is verbatim lines of the rehearsal's game.log (GER's state, army, war and divend lines
of four days, the 08-31 declaration and entries, and POL's capitulation on 10-19).
"""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import baked
from hoi4_harness import perception as P
from hoi4_harness import world_file as WF
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.agent.llm.claude_session import Reply

FIXTURE = Path(__file__).parent / "fixtures" / "r2_war" / "game_1939_11_10.txt"
#: The mod's capitulation line exactly as the 12-18 log has it: no ``other=``.
POL_FALLS = "[08:28:56][1939.10.19.01]: LLMB|v5|evt|tag=POL|kind=2|detail=0"


def _lines(upto: str | None = None) -> list[str]:
    out = FIXTURE.read_text(encoding="utf-8").splitlines()
    return [ln for ln in out if upto is None or ln.split("][")[1][:10].replace(".", "-") <= upto]


def _tick(day: str, enemies: dict[str, int], hour: int = 24) -> list[str]:
    stamp = f"[09:00:00][{day}.{hour}]: LLMB|v5|"
    return ([stamp + "state|date=x|tag=GER|pp=50|stab=90|ws=90"]
            + [stamp + f"war|tag=GER|enemy={e}|divs=9|border={b}|surr=0" for e, b in enemies.items()]
            + [stamp + "divend|tag=GER|n=0"])


# --- (1) the three readers keep a capitulation logged with no other= -----------------------------


def test_371_logtail_keeps_an_enemy_capitulation_logged_without_other(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("\n".join(_tick("1939.10.18", {"POL": 1}) + [POL_FALLS]) + "\n", encoding="utf-8")
    state = LogTailAdapter(log, country="GER").read_state()
    assert [e.text for e in state.events if e.kind == "capitulation"] == ["capitulation: POL"]
    assert state.capitulations == {"POL": "1939-10-19"}


def test_371_perception_files_an_enemy_capitulation_logged_without_other():
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    p.feed(_tick("1939.10.18", {"POL": 1, "FRA": 1}))
    alerts = p.feed([POL_FALLS])
    assert [a.text for a in alerts] == ["war: POL capitulated (at war with you)"]
    assert "POL capitulated" in p.situation_text("chat")


def test_371_game_news_reads_a_capitulation_without_other(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("[1][1939.10.18.01]: old line\n", encoding="utf-8")
    news = baked.GameNews(log, "GER", "HAI")
    assert news.read() == []
    with log.open("a", encoding="utf-8") as fh:
        fh.write(POL_FALLS + "\n" + "[2][1939.10.20.03]: LLMB|v5|evt|tag=DEN|kind=38|detail=ruling_party\n")
    # The ruling-party line was dropped until rehearsal 5's audit (item 6): now it is news too.
    assert news.read() == ["war: POL capitulated", "DEN changed its ruling party (a new government)"]


# --- (2) the INDEX names every war and the capitulation --------------------------------------------


def test_371_index_names_every_war_fronts_and_majors_first_and_the_capitulation(tmp_path):
    saves = tmp_path / "saves"
    saves.mkdir()
    world = WF.WorldFile(tmp_path / "world", "GER", "HAI", save_dir=saves, log_path=FIXTURE)
    world.refresh()
    now = (tmp_path / "world" / "you" / "now.md").read_text(encoding="utf-8")
    assert "ENG" in now                       # control: the data was always there, the INDEX lost it
    index = world.index_text("chat")
    war = index.split("## State of the war (log 1939-11-10)", 1)[1].split("\n## ", 1)[0]
    assert "- front: FRA (" in war
    assert "- no front: ENG, AST, BRM, CAN" in war
    assert "POL 1939-10-19" in war
    assert "Anyone not named here is not at war with you" in war


# --- (3) the live block in every prompt, off the tick, as a tier A section ----------------------------


def _world(tmp_path, monkeypatch, chat=None):
    from test_baked_chat import News, World, quiet

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    p = P.Perception(None, "GER")
    r = w.responder("GER", chat or quiet, news=News(), perception=p)
    p.set_interest(r.interest)
    return w, r, p


def test_371_chat_and_quick_prompts_carry_the_live_war_block_with_no_world_tree(tmp_path, monkeypatch):
    def slow(text, session, **_):
        if session.role == "quick":
            return {"messages": [{"to": "person", "text": "busy, ask me later"}], "wants_plan_change": False}
        return Reply(timed_out=True)

    w, r, p = _world(tmp_path, monkeypatch, slow)
    assert r.sight is None or getattr(r.sight, "tree", None) is None
    p.feed(_lines("1939-11-01"))
    w.log.post("person", "GER", "has britain jumped in yet?")
    r.chat_turn()
    for prompt in (r.chat_session.prompts[-1], r.quick_session.prompts[-1]):
        war = prompt.split("## State of the war (live from the game log)", 1)[1]
        assert "ENG, AST, BRM" in war and "POL 1939-10-19" in war and "FRA (since 1939-08-31, " in war


def test_371_speak_and_plan_prompts_carry_the_live_war_block(tmp_path, monkeypatch):
    _w, r, p = _world(tmp_path, monkeypatch)
    p.feed(_lines("1939-11-01"))
    r.speak_turn(["a regular look"])
    r.queue_plan("first look")
    r.run_pending_job()
    for prompt in (r.speak_session.prompts[-1], r.plan_session.prompts[-1]):
        assert "## State of the war (live from the game log)" in prompt and "POL 1939-10-19" in prompt


def test_371_the_block_follows_new_log_lines_while_the_tick_never_runs(tmp_path, monkeypatch):
    def answer(text, session, **_):
        said = ["poland is going fine", "should be over soon there"][len(session.prompts) > 1]
        return {"messages": [{"to": "person", "text": said}], "wants_plan_change": False}

    w, r, p = _world(tmp_path, monkeypatch, answer)
    r.tick = None                                        # the 12-18 stall: the tick never runs
    p.feed(_lines("1939-10-18"))
    w.log.post("person", "GER", "how is poland going?")
    r.chat_turn()
    assert "POL" in r.chat_session.prompts[-1] and "Capitulated" not in r.chat_session.prompts[-1]
    p.feed([POL_FALLS])
    w.log.post("person", "GER", "and now?")
    r.chat_turn()
    beaten = "Capitulated to your side (beaten, no longer fighting): POL 1939-10-19"
    assert beaten in r.chat_session.prompts[-1]


def test_371_the_block_is_resent_only_when_it_changes(tmp_path, monkeypatch):
    _w, r, p = _world(tmp_path, monkeypatch)
    r.plan_session.alive, r.plan_session.starts = True, 1
    p.feed(_lines("1939-10-18"))
    r.queue_plan("first look")
    r.run_pending_job()
    assert "## State of the war" in r.plan_session.prompts[-1]
    # A day passes and nothing in the war changes: the 10-18 lines again, a day later.
    p.feed([ln.replace("1939.10.18.24", "1939.10.19.00") for ln in _lines() if "1939.10.18.24" in ln])
    r.queue_plan("second look")
    r.run_pending_job()
    assert "## State of the war" not in r.plan_session.prompts[-1]
    assert "Tier A: nothing changed" in r.plan_session.prompts[-1]
    p.feed([POL_FALLS])
    r.queue_plan("third look")
    r.run_pending_job()
    assert "POL 1939-10-19" in r.plan_session.prompts[-1]


def test_371_a_harness_started_mid_game_backfills_the_ledger(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("\n".join(_lines()) + "\n", encoding="utf-8")
    p = P.Perception(log, "GER")                        # reads from the end, like the live run
    assert p.war_text() == ""
    p.backfill()
    text = p.war_text()
    assert "ENG" in text and "POL 1939-10-19" in text and "FRA (since 1939-08-31, " in text


# --- (4) the rule -----------------------------------------------------------------------------------


def test_371_system_prompts_carry_the_unseen_facts_rule(tmp_path, monkeypatch):
    _w, r, _p = _world(tmp_path, monkeypatch)
    for role in ("chat", "quick", "speak", "plan"):
        text = r.system_text(role)
        assert "What you know from history is not this game" in text, role
        assert "If it is not shown, say you don't know or you'd have to check" in text, role
        assert "may be out of date: check it against the State of the war" in text, role


# --- (5) a handover is not a loss -------------------------------------------------------------------


def test_371_a_state_taken_by_a_country_we_are_not_at_war_with_reads_as_handed_over():
    p = P.Perception(None, "GER")
    p.feed(_tick("1939.10.28", {"POL": 1}))
    stamp = "[09:00:01][1939.10.29.03]: LLMB|v5|"
    alerts = p.feed([stamp + "ctl|state=95|to=SOV|from=GER|owner=POL",
                     stamp + "ctl|state=96|to=POL|from=GER|owner=POL"])
    texts = sorted(a.text for a in alerts)
    assert texts[1].startswith("handed 1 state to SOV: 95 (you are not at war with them")
    # POL's own state, retaken: not GER's to lose (rehearsal 6, tests/test_r6_world_news.py).
    assert texts[0] == "POL got back a state of its own you held: 96 (theirs, not yours)"


# --- a save loaded from an earlier day ---------------------------------------------------------------


def test_371_a_save_loaded_from_before_a_capitulation_forgets_it():
    p = P.Perception(None, "GER")
    p.feed(_tick("1939.10.18", {"POL": 1, "FRA": 1}))
    p.feed([POL_FALLS])
    p.feed(_tick("1939.10.25", {"FRA": 1}))
    assert "POL 1939-10-19" in p.war_text()
    # The person loads the 10-10 autosave: Poland has not fallen in this timeline.
    p.feed(_tick("1939.10.10", {"POL": 1, "FRA": 1}))
    text = p.war_text()
    assert "Capitulated" not in text and "POL" in text
    assert p.ledger.at_war_with("POL") is True


def test_371_a_save_loaded_from_an_earlier_day_drops_later_facts_but_keeps_earlier_ones():
    from hoi4_harness.war_ledger import WarLedger

    led = WarLedger("GER")
    led.line("evt", {"tag": "GER", "other": "POL", "kind": "1"}, "1939-09-01")
    led.line("evt", {"tag": "ENG", "other": "GER", "kind": "21"}, "1939-09-03")
    led.line("evt", {"tag": "HOL", "kind": "2"}, "1940-05-15")
    led.line("evt", {"tag": "ITA", "other": "ENG", "kind": "21"}, "1940-06-10")
    led.line("evt", {"tag": "GER", "other": "DEN", "kind": "23"}, "1940-04-20")
    led.line("state", {"tag": "GER"}, "1940-01-01")        # loaded the new-year save
    assert led.capitulated == {} and "ITA" not in led.allies and not led.world
    assert led.since == {"POL": "1939-09-01", "ENG": "1939-09-03"}
    assert led.at_war_with("SOV") is None                  # not trusted until a complete tick


def test_371_the_log_jitter_of_a_day_is_not_a_reload():
    from hoi4_harness.war_ledger import WarLedger

    led = WarLedger("GER")
    led.line("evt", {"tag": "POL", "kind": "2"}, "1939-10-19")
    led.line("state", {"tag": "GER"}, "1939-10-18")
    assert led.capitulated == {"POL": "1939-10-19"}


def test_371_logtail_forgets_a_capitulation_after_an_earlier_save_is_loaded(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("\n".join(_tick("1939.10.18", {"POL": 1}) + [POL_FALLS]
                             + _tick("1939.10.25", {"FRA": 1}) + _tick("1939.10.10", {"POL": 1})) + "\n",
                   encoding="utf-8")
    state = LogTailAdapter(log, country="GER").read_state()
    assert state.capitulations == {}


def test_371_no_side_listed_once_we_are_at_peace():
    from hoi4_harness.war_ledger import block

    lines = block("GER", enemies={}, since={}, capitulated={}, allies={"ITA": "1940-06-10"})
    assert not any("Also fighting" in ln for ln in lines)
    lines = block("GER", enemies={"ENG": True}, since={}, capitulated={}, allies={"ITA": "1940-06-10"})
    assert any("Also fighting your enemies: ITA" in ln for ln in lines)
