"""War goals, claims, cores, pending requests and justification news (diplomacy_claims)."""

from __future__ import annotations

import pytest

from hoi4_harness import diplomacy_claims as dc
from hoi4_harness import hooks

# The shape of a 1.20 text save (autosave 1939.12.1, 12-16): one tab per level, a stray "}" at
# column 0 inside a country's lists, and the next top-level key after the countries.
SAVE = """HOI4txt
date="1939.12.1.2"
countries={
\tGER={
\t\tcores={ 5 42 64 }
\t\tclaims={ 85 9 }
\t\tgiven_resource_rights={
\t\t\t{ aluminium "GER"
}
\t\t}
\t\tdiplomacy={
\t\t\tactive_relations={
\t\t\t\tPOL={
\t\t\t\t\topinion={ value=-10 }
\t\t\t\t}
\t\t\t}
\t\t\twargoals={
\t\t\t\ttake_state={
\t\t\t\t\tid={ id=101 type=4713 }
\t\t\t\t\twargoaldata_actor="GER"
\t\t\t\t\twargoaldata_recipient="POL"
\t\t\t\t\tstates={ 85 }
\t\t\t\t\ttype=take_state
\t\t\t\t\texpire="1940.11.18.15"
\t\t\t\t}
\t\t\t\tannex_everything={
\t\t\t\t\tid={ id=102 type=4713 }
\t\t\t\t\twargoaldata_actor="GER"
\t\t\t\t\twargoaldata_recipient="SOV"
\t\t\t\t\ttype=annex_everything
\t\t\t\t}
\t\t\t}
\t\t\tavailable_wargoals={
\t\t\t\twargoal={ id=101 type=4713 }
\t\t\t}
\t\t}
\t\tincoming_diplomatic_action={
\t\t}
\t}
\tPOL={
\t\tcores={ 85 9 10 }
\t\tdiplomacy={
\t\t}
\t\tincoming_diplomatic_action={
\t\t}
\t}
\tSOV={
\t\tcores={ 219 }
\t\tdiplomacy={
\t\t\twargoals={
\t\t\t}
\t\t}
\t\tincoming_diplomatic_action={
\t\t\t0={
\t\t\t\tid={ id=7 type=4713 }
\t\t\t\tmarket_access_rights={
\t\t\t\t\tactor="GER"
\t\t\t\t\trecipient="SOV"
\t\t\t\t\tdate="1939.8.1.1"
\t\t\t\t}
\t\t\t}
\t\t\t1={
\t\t\t\tid={ id=8 type=4713 }
\t\t\t\tmarket_access_rights={
\t\t\t\t\tactor="GER"
\t\t\t\t\trecipient="SOV"
\t\t\t\t\tdate="1939.10.9.1"
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
faction={
\tname="Axis"
}
"""


@pytest.fixture(autouse=True)
def fresh_log_state(monkeypatch):
    monkeypatch.setattr(dc, "JUSTIFYING", {})
    monkeypatch.setattr(dc, "LOG_DATE", {})
    monkeypatch.setattr(dc, "_DECLARED", {})
    monkeypatch.setattr(dc, "_CACHE", {})


@pytest.fixture
def ctx(tmp_path):
    save = tmp_path / "autosave.hoi4"
    save.write_text(SAVE, encoding="utf-8")

    def make(tag="SOV", world=None):
        return hooks.ViewContext(None, tag, "GER", save, world)
    return make


def test_parse_reads_goals_cores_claims_and_requests():
    diplo = dc.parse(SAVE)
    assert diplo.date == "1939.12.1.2"
    assert diplo.cores == {"GER": ["5", "42", "64"], "POL": ["85", "9", "10"], "SOV": ["219"]}
    assert diplo.claims == {"GER": ["85", "9"]}
    first, second = diplo.goals
    assert (first.actor, first.target, first.type, first.states) == ("GER", "POL", "take_state", ["85"])
    assert first.expire == "1940.11.18.15" and first.available
    assert (second.target, second.available, second.expire) == ("SOV", False, "")
    assert [(r.action, r.actor, r.recipient) for r in diplo.requests] == \
        [("market_access_rights", "GER", "SOV")] * 2


def test_claims_view_for_you_a_country_and_a_state(ctx):
    out = hooks.VIEWS["claims"].fn(ctx(), None)
    assert out["on_you"] == ["GER -> you: annex_everything"]
    assert out["yours"] == "none"
    assert out["world"] == ["GER -> POL: take_state (states 85; justified, expires 1940.11.18; usable now)"]
    pol = hooks.VIEWS["claims"].fn(ctx(), "pol")
    assert pol["claims_on_its_cores"] == {"GER": "85, 9"}
    assert pol["war_goals_against"][0].startswith("GER -> POL")
    state = hooks.VIEWS["claims"].fn(ctx(), "85")
    assert state["cores"] == ["POL"] and state["claims"] == ["GER"]
    assert "error" in hooks.VIEWS["claims"].fn(ctx(), "XXX")


def test_proposals_view_groups_repeats_and_sides(ctx):
    sov = hooks.VIEWS["proposals"].fn(ctx("SOV"), None)
    assert sov["waiting_for_your_answer"] == [
        "market_access_rights from GER (asked 2 times, latest 1939.10.9)"]
    assert sov["you_are_waiting_for"] == "none"
    ger = hooks.VIEWS["proposals"].fn(ctx("GER"), "sov")
    assert ger["you_are_waiting_for"] == ["market_access_rights to SOV (asked 2 times, latest 1939.10.9)"]


def test_no_save_is_an_error():
    assert "error" in hooks.VIEWS["claims"].fn(hooks.ViewContext(tag="SOV"), None)
    assert "error" in hooks.VIEWS["proposals"].fn(hooks.ViewContext(tag="SOV"), None)


def test_justification_news_starts_once_and_ends_after_silence():
    line = "[19:15:11][1939.10.06.01]: LLMB|v5|justify|for=SOV|tag=GER|target=SOV"
    note = dc.news(line, "SOV")
    assert note.startswith("WARNING: GER is justifying a war goal on you (first seen 1939.10.6)")
    assert dc.news(line.replace("10.06", "10.13"), "SOV") is None        # the weekly pulse
    assert [j.first for j in dc.justifying("SOV")] == ["1939.10.6"]
    ended = dc.news("[19:20:00][1939.10.30.01]: LLMB|v5|div|tag=SOV|n=3", "SOV")
    assert "GER stopped justifying a war goal on you (last seen 1939.10.13)" in ended
    assert dc.justifying("SOV") == []


def test_own_justification_and_other_countries_lines():
    assert dc.news("[a][1939.1.2.1]: LLMB|v5|justify|for=SOV|tag=SOV|target=FIN", "SOV") == \
        "you are justifying a war goal on FIN (first seen 1939.1.2)"
    # Another AI player's file logs for that player only.
    assert dc.news("[a][1939.1.2.1]: LLMB|v5|justify|for=GER|tag=GER|target=POL", "SOV") is None


def test_declarations_elsewhere_once_and_never_your_own():
    line = "[a][1939.9.1.1]: LLMB|v5|declare|for=SOV|tag=GER|target=POL"
    assert dc.news(line, "SOV") == "world news: GER declared war on POL"
    assert dc.news(line, "SOV") is None
    assert dc.news(line.replace("target=POL", "target=SOV"), "SOV") is None
    assert dc.news(line.replace("for=SOV", "for=ITA"), "SOV") is None


def test_header_lines_war_goals_on_you_and_justification(ctx):
    assert dc.header(ctx()) == ["- WAR GOALS ON YOU (a war can start from one): GER -> you: annex_everything"]
    from hoi4_harness.world_public import PublicWorld

    at_war = PublicWorld(relations={("war_relation", "GER", "SOV"): "1939.9.1"})
    assert dc.header(ctx(world=at_war)) == []
    dc.news("[a][1939.10.6.1]: LLMB|v5|justify|for=SOV|tag=FIN|target=SOV", "SOV")
    assert dc.header(ctx(world=at_war)) == ["- BEING JUSTIFIED ON YOU: FIN since 1939.10.6 (claims view)"]


def test_mod_file_names_the_country_and_uses_the_games_keys():
    text = dc.files(None, "sov", {}, [])["common/on_actions/llmb_SOV_claims.txt"]
    for key in ("on_justifying_wargoal_pulse", "on_declare_war", "OR = { tag = SOV FROM = { tag = SOV } }",
                "has_country_flag = llmb_SOV_justifying@FROM",
                "set_country_flag = { flag = llmb_SOV_justifying@FROM value = 1 days = 7 }",
                'log = "LLMB|v5|justify|for=SOV|tag=[ROOT.GetTag]|target=[FROM.GetTag]"',
                'log = "LLMB|v5|declare|for=SOV|tag=[ROOT.GetTag]|target=[FROM.GetTag]"'):
        assert key in text
    assert text.count("{") == text.count("}")
    assert dc.files(None, "bad tag", {}, []) == {}


def test_registered_through_hooks_and_game_news(tmp_path):
    hooks.load()
    assert "diplomacy_claims" in hooks.PLUGINS
    assert {"claims", "proposals"} <= set(hooks.VIEWS)
    from hoi4_harness.baked import GameNews

    log = tmp_path / "game.log"
    log.write_text("")
    news = GameNews(log, "SOV", "GER")
    assert news.read() == []
    log.write_text("[19:15:11][1939.10.06.01]: LLMB|v5|justify|for=SOV|tag=GER|target=SOV\n"
                   "[19:15:12][1939.10.07.01]: LLMB|v5|declare|for=SOV|tag=ITA|target=ETH\n")
    notes = news.read()
    assert any(n.startswith("WARNING: GER is justifying") for n in notes)
    assert "world news: ITA declared war on ETH" in notes


def test_owned_files_find_the_on_actions_file(tmp_path):
    rel = "common/on_actions/llmb_SOV_claims.txt"
    path = tmp_path / rel
    path.parent.mkdir(parents=True)
    path.write_text(dc.on_actions("SOV"))
    assert hooks.owned_files(tmp_path, "SOV") == [path]


def test_a_binary_save_is_an_error_not_an_empty_world(tmp_path):
    with pytest.raises(ValueError):
        dc.parse("HOI4bin5" + SAVE[7:])
    save = tmp_path / "autosave.hoi4"
    save.write_bytes(b"HOI4bin5\x00\x01")
    ctx = hooks.ViewContext(None, "SOV", "GER", save, None)
    assert dc.header(ctx) == []
    with pytest.raises(ValueError):
        hooks.VIEWS["claims"].fn(ctx, None)


def test_a_later_war_on_the_same_country_is_news_again():
    line = "[a][1939.9.1.1]: LLMB|v5|declare|for=SOV|tag=GER|target=POL"
    assert dc.news(line, "SOV") == "world news: GER declared war on POL"
    assert dc.news(line.replace("1939.9.1", "1941.3.2"), "SOV") == "world news: GER declared war on POL"


def test_long_lists_are_capped(ctx, monkeypatch):
    many = [dc.WarGoal("GER", "SOV", "annex_everything") for _ in range(dc.MAX_LIST + 5)]
    monkeypatch.setattr(dc, "read", lambda _ctx: dc.Diplomacy(date="1940.1.1", goals=many))
    out = hooks.VIEWS["claims"].fn(ctx(), None)
    assert len(out["on_you"]) == dc.MAX_LIST + 1 and out["on_you"][-1].startswith("... 5 more")
    assert len(hooks.VIEWS["claims"].fn(ctx(), "GER")["war_goals_held"]) == dc.MAX_LIST + 1


def test_install_writes_and_uninstall_removes_the_claims_file(tmp_path):
    from hoi4_harness import baked
    from test_baked_plan import ALLY_FIN, FakeChannel

    hooks.load()
    compiled = baked.compile_plan({"rules": [{"id": "a", "do": [ALLY_FIN]}]}, "SOV", FakeChannel())
    rel = "common/on_actions/llmb_SOV_claims.txt"
    assert rel in compiled.files
    written = {p.relative_to(tmp_path).as_posix() for p in baked.install(compiled, tmp_path)}
    assert rel in written and (tmp_path / rel).exists()
    gone = {p.relative_to(tmp_path).as_posix() for p in baked.uninstall(tmp_path, "SOV")}
    assert rel in gone and not (tmp_path / rel).exists()
