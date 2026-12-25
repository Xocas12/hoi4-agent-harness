"""#391: the AI missed most of what a human player's pop-ups say about the rest of the world.

Rehearsal 5 (12-18, GER AI against a person as HAI, 1939-1942). Every game.log line below is
copied word for word from that run's log (C:/dev/hoi4-rehearse/user/logs/game.log); the event
titles are the game's own English localisation (1.20), as the event catalogue reads them.
"""

from __future__ import annotations

from hoi4_harness import baked, chat_facts, event_steer, initiative, spy_page, war_ledger, world_news
from hoi4_harness import perception as P

# --- rehearsal 5's lines --------------------------------------------------------------------------

SOV_FIN = "[14:52:55][1940.03.17.02]: LLMB|v5|declare|for=GER|tag=SOV|target=FIN"
ITA_GRE = "[14:57:17][1940.10.07.02]: LLMB|v5|declare|for=GER|tag=ITA|target=GRE"
GRE_FALLS = "[15:00:27][1941.02.28.01]: LLMB|v5|evt|tag=GRE|kind=2|detail=0"
FIN_SOV = "[15:02:18][1941.05.26.02]: LLMB|v5|declare|for=GER|tag=FIN|target=SOV"
GER_SOV = "[15:02:18][1941.05.26.02]: LLMB|v5|declare|for=GER|tag=GER|target=SOV"
JAP_INS = "[15:12:04][1942.05.25.02]: LLMB|v5|declare|for=GER|tag=JAP|target=INS"
JAP_USA = "[15:12:22][1942.06.03.13]: LLMB|v5|declare|for=GER|tag=JAP|target=USA"

NEWS_33 = "[14:50:11][1939.10.29.10]: LLMB|v5|event|id=news.33|opt=2|tag=SOV"
NEWS_12 = "[14:52:56][1940.03.17.17]: LLMB|v5|event|id=news.12|opt=4|tag=SOV"
NEWS_15 = "[14:55:43][1940.07.23.07]: LLMB|v5|event|id=news.15|opt=2|tag=HUN"
NEWS_5 = "[15:09:33][1942.02.20.04]: LLMB|v5|event|id=news.5|opt=1|tag=JAP"
GXC_WINDOW = "[14:56:05][1940.08.08.01]: LLMB|v5|event|id=country_capitulated.0|opt=3|tag=GXC"
CHI_WINDOW = "[15:09:21][1942.02.14.01]: LLMB|v5|event|id=country_capitulated.0|opt=3|tag=CHI"
JOIN_AT_WAR_WITH_SOV = "[15:02:42][1941.06.09.17]: LLMB|v5|event|id=news.289|opt=3|tag=SOV"
JOIN_OURS = "[15:03:35][1941.07.14.18]: LLMB|v5|event|id=news.289|opt=1|tag=GER"
HUN_JOINS = "[14:57:55][1940.11.03.08]: LLMB|v5|event|id=wuw_HUN_news_events.2|opt=3|tag=HUN"
OWN_EVENT = "[14:49:08][1939.09.07.15]: LLMB|v5|event|id=ace_promoted.1|opt=1|tag=GER"
OWN_EVENT_AGAIN = "[14:49:17][1939.09.16.15]: LLMB|v5|event|id=ace_promoted.1|opt=1|tag=GER"
DEN_GOVERNMENT = [
    "[14:51:55][1940.01.28.21]: LLMB|v5|evt|tag=DEN|kind=38|detail=ruling_party",
    "[14:51:55][1940.01.28.21]: LLMB|v5|evt|tag=DEN|kind=38|detail=ruling_party",
    "[14:51:55][1940.01.28.22]: LLMB|v5|evt|tag=DEN|kind=38|detail=ruling_party",
]
OWN_CAUGHT = ("[14:53:00][1940.03.21.01]: LLMB|v5|spy|date= 1:00, 21 March, 1940|tag=GER|k=own_caught"
              "|other=NOR")
JAP_ANNEXES = [f"[15:09:19][1942.02.14.01]: LLMB|v5|evt|tag=JAP|other={t}|kind=23|detail=0"
               for t in ("YUN", "GXC", "PRC", "XSM", "GSM", "NXM")]
SOV_ANNEXES = ["[14:50:45][1939.11.28.20]: LLMB|v5|evt|tag=SOV|other=EST|kind=23|detail=0",
               "[14:51:06][1939.12.15.19]: LLMB|v5|evt|tag=SOV|other=LAT|kind=23|detail=0",
               "[14:51:57][1940.01.29.21]: LLMB|v5|evt|tag=SOV|other=LIT|kind=23|detail=0"]

#: The titles (localisation/english, 1.20) of the events above, raw, scripted names and all.
TITLES = {
    "news.33": ("news_event", "news.33.t", "USSR Occupies Eastern Poland"),
    "news.12": ("news_event", "news.12.t", "[FIN.GetNameDefCap] Rejects Soviet Demands"),
    "news.15": ("news_event", "news.15.t", "Second Vienna Award"),
    "news.5": ("news_event", "news.5.t", "[JAP.GetNameDefCap] Demands French Indochina"),
    "news.289": ("news_event", "news.289.t",
                 "[alliance_applicant.GetNameDefCap] joins the [alliance_inviter.GetFactionName]"),
    "country_capitulated.0": ("news_event", "country_capitulated.0.t", "[Root.GetName] has capitulated"),
    "wuw_HUN_news_events.2": ("news_event", "wuw_HUN_news_events.2.t",
                              "[HUN.GetNameDefCap] Joins the [GER.GetAdjective]s"),
    "ace_promoted.1": ("country_event", "ace_promoted.1.t", "Ace Promoted"),
    "germany.4": ("country_event", "germany.4.t", "Secret Event"),
}


def _events(tag: str = "GER") -> event_steer.Events:
    """event_steer.Events with the catalogue and texts above (no game install needed)."""
    ev = event_steer.Events(None, tag)
    ev._catalog = {
        ident: event_steer.Event(ident, kind, "x.txt", key, None, ident == "germany.4", True, "",
                                 [event_steer.Option(1, None, "")])
        for ident, (kind, key, _text) in TITLES.items()}
    ev._loc = {key: text for _kind, key, text in TITLES.values()}
    return ev


def _titles(owner, tag: str = "GER", attr: str = "world") -> None:
    """Give the world feed the catalogue (getattr: the pre-fix code has no feed, and its tests
    should then fail on what the prompt says, not on this line)."""
    feed = getattr(owner, attr, None)
    if feed is not None:
        feed.events = _events(tag)


def _shown(p: P.Perception) -> str:
    """The World news section the perception thread renders ('' where there is none)."""
    render = getattr(p, "world_text", None)
    return render() if render is not None else ""


def _feed(lines, tag="GER") -> P.Perception:
    p = P.Perception(None, tag, interest=lambda: {tag, "HAI"})
    _titles(p, tag)
    p.feed(lines)
    return p


def _news(tmp_path, lines, events=None) -> list[tuple]:
    log = tmp_path / "game.log"
    log.write_text("[1][1939.08.01.01]: old line\n", encoding="utf-8")
    news = baked.GameNews(log, "GER", "HAI")
    news.events = events
    news.read()
    with log.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return news.read_dated()


def _world(tmp_path, monkeypatch, chat=None):
    from test_baked_chat import News, World, quiet

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    p = P.Perception(None, "GER")
    r = w.responder("GER", chat or quiet, news=News(), perception=p)
    p.set_interest(r.interest)
    _titles(p)
    return w, r, p


# --- 1: a war between two other countries ----------------------------------------------------------


def test_391_a_war_between_others_is_a_key_event_as_soon_as_it_is_read(tmp_path):
    notes = _news(tmp_path, [SOV_FIN, JAP_USA])
    assert notes == [("1940-03-17", "war: SOV declared war on FIN"),
                     ("1942-06-03", "war: JAP declared war on USA")]
    keys = initiative.key_events_dated((), notes)
    assert [t for _d, t in keys] == ["war: SOV declared war on FIN", "war: JAP declared war on USA"]


def test_391_the_state_of_the_war_lists_wars_between_other_countries():
    p = _feed([SOV_FIN, ITA_GRE, GRE_FALLS, JAP_INS, JAP_USA])
    text = p.war_text()
    line = next(ln for ln in text.splitlines() if ln.startswith("- Wars between other countries: "))
    assert line.startswith("- Wars between other countries: JAP declared war on USA (began 1942-06-03, ")
    assert "ITA declared war on GRE (began 1940-10-07, 20 months ago, GRE has since capitulated)" in line
    assert "SOV declared war on FIN (began 1940-03-17, 2 years ago)" in line


def test_391_a_declaration_again_long_after_is_a_new_war_dated_by_it():
    p = _feed([SOV_FIN, GER_SOV, FIN_SOV])
    line = next(ln for ln in p.war_text().splitlines() if ln.startswith("- Wars between"))
    assert "FIN declared war on SOV (began 1941-05-26, today)" in line
    assert "SOV declared war on FIN" not in line
    assert "FIN" in next(ln for ln in p.war_text().splitlines() if ln.startswith("- Also fighting"))


def test_391_every_prompt_kind_carries_the_wars_elsewhere_and_the_world_news(tmp_path, monkeypatch):
    def answer(text, session, **_):
        if session.role == "quick":
            return {"messages": [{"to": "person", "text": "one sec"}], "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False} if session.role in ("chat", "speak") \
            else {"rules": [], "summary": ""}

    w, r, p = _world(tmp_path, monkeypatch, answer)
    p.feed([SOV_FIN, ITA_GRE, HUN_JOINS])
    w.log.post("person", "GER", "is greece in the war?")
    r.chat_turn()
    r.speak_turn(["a regular look"])
    r.queue_plan("first look")
    r.run_pending_job()
    prompts = {s.role: s.prompts[-1] for s in (r.chat_session, r.speak_session, r.plan_session)
               if s.prompts}
    if r.quick_session.prompts:
        prompts["quick"] = r.quick_session.prompts[-1]
    assert {"chat", "speak", "plan"} <= set(prompts)
    for role, prompt in prompts.items():
        assert "ITA declared war on GRE (began 1940-10-07, 4 weeks ago)" in prompt, role
        assert "SOV declared war on FIN (began 1940-03-17" in prompt, role
        assert "## World news" in prompt, role
        assert "HUN joined your faction (wuw_HUN_news_events.2)" in prompt, role


# --- 2: other countries' news windows ----------------------------------------------------------------


def test_391_other_countries_news_windows_are_news_with_their_titles(tmp_path):
    notes = [t for _d, t in _news(tmp_path, [NEWS_33, NEWS_12, NEWS_15, NEWS_5], _events())]
    assert notes == ["news: 'USSR Occupies Eastern Poland' (news.33)",
                     "news: 'FIN Rejects Soviet Demands' (news.12)",
                     "news: 'Second Vienna Award' (news.15)",
                     "news: 'JAP Demands French Indochina' (news.5)"]


def test_391_a_capitulation_window_of_any_country_reaches_the_state_of_the_war(tmp_path):
    notes = [t for _d, t in _news(tmp_path, [GXC_WINDOW, CHI_WINDOW], _events())]
    assert notes == ["war: GXC capitulated", "war: CHI capitulated"]
    assert [t for _d, t in initiative.key_events_dated((), [(None, n) for n in notes])] == notes
    text = _feed([GXC_WINDOW, CHI_WINDOW]).war_text()
    assert "- Capitulated elsewhere: GXC 1940-08-08, 18 months ago, CHI 1942-02-14, today" in text


def test_391_hidden_events_stay_out_and_own_events_keep_their_wording(tmp_path):
    hidden = OWN_EVENT.replace("ace_promoted.1", "germany.4")
    notes = [t for _d, t in _news(tmp_path, [OWN_EVENT, hidden], _events())]
    assert notes == ["event 'Ace Promoted' (ace_promoted.1): you took option 1"]
    p = _feed([OWN_EVENT, OWN_EVENT_AGAIN, hidden])
    assert "event 'Ace Promoted' (ace_promoted.1): you took option 1 (x2)" in _shown(p)
    assert "germany.4" not in _shown(p)


# --- 3: faction joins from news windows (the harness half) ---------------------------------------------


def test_391_faction_joins_are_read_from_news_windows_and_are_key_events(tmp_path):
    notes = [t for _d, t in _news(tmp_path, [HUN_JOINS, JOIN_AT_WAR_WITH_SOV, JOIN_OURS], _events())]
    assert notes == [
        "HUN joined your faction (wuw_HUN_news_events.2)",
        "a country joined a faction at war with SOV (news.289: '... joins the ...')",
        "a country joined your faction, or you joined one (news.289: '... joins the ...')",
    ]
    assert len(initiative.key_events_dated((), [(None, n) for n in notes])) == 3


# --- 6: ruling-party changes ------------------------------------------------------------------------------


def test_391_a_ruling_party_change_is_news_once_per_country_and_day(tmp_path):
    notes = _news(tmp_path, DEN_GOVERNMENT)
    assert notes == [("1940-01-28", "DEN changed its ruling party (a new government)")]
    p = _feed(DEN_GOVERNMENT)
    assert _shown(p).count("DEN changed its ruling party") == 1


# --- 7, 8: the diplo lines (docs/llmb-diplo.md) ------------------------------------------------------------


DIPLO = [
    ("[15:12:23][1942.06.04.03]: LLMB|v5|diplo|k=faction_join|tag=HUN|other=GER|on=1",
     "HUN joined your faction"),
    ("[15:12:23][1942.06.05.03]: LLMB|v5|diplo|k=faction_leave|tag=ROM|other=GER|on=1",
     "ROM left your faction"),
    ("[14:55:10][1940.07.30.01]: LLMB|v5|diplo|k=guarantee|tag=ENG|other=ROM|on=0",
     "ENG's guarantee of ROM ended"),
    ("[15:03:00][1941.07.01.12]: LLMB|v5|diplo|k=lendlease|tag=GER|other=FIN|on=1",
     "you are sending lend-lease to FIN"),
    ("[14:55:10][1940.06.30.01]: LLMB|v5|diplo|k=guarantee|tag=ENG|other=ROM|on=1",
     "ENG guaranteed ROM's independence"),
    ("[14:58:00][1940.11.20.02]: LLMB|v5|diplo|k=access|tag=GER|other=HUN|on=1",
     "you got military access through HUN"),
    ("[15:03:00][1941.07.01.12]: LLMB|v5|diplo|k=lendlease|tag=USA|other=ENG|on=1",
     "USA is sending lend-lease to ENG"),
    ("[15:03:00][1941.07.02.12]: LLMB|v5|diplo|k=lendlease|tag=USA|other=ENG|on=0",
     "USA stopped lend-lease to ENG"),
    ("[14:50:04][1939.10.25.01]: LLMB|v5|diplo|k=peace|tag=GER|other=POL|on=1",
     "peace conference began: you (a winner) and POL (a loser)"),
    ("[15:05:00][1941.09.30.06]: LLMB|v5|diplo|k=encircled|tag=GER|other=SOV|on=1",
     "you have units encircled"),
    ("[15:05:00][1941.09.30.06]: LLMB|v5|diplo|k=nap|tag=SOV|other=JAP|on=1",
     "SOV and JAP signed a non-aggression pact"),
    ("[15:05:00][1941.09.30.06]: LLMB|v5|diplo|k=supply_low|tag=ITA|on=1", "ITA's army is short of supply"),
    ("[15:05:00][1941.09.30.06]: LLMB|v5|diplo|k=faction_create|tag=JAP|on=1", "JAP created a faction"),
]


def test_391_diplo_lines_read_as_started_or_ended():
    for line, text in DIPLO:
        assert [it.text for it in world_news.parse(line, "GER")] == [text], line
    # Another harness country's line (for=SOV) is SOV's to read.
    assert world_news.parse(DIPLO[1][0].replace("diplo|", "diplo|for=SOV|"), "GER") == []
    assert world_news.parse("[1][1941.01.01.01]: LLMB|v5|diplo|k=bribe|tag=GER|other=HUN|on=1", "GER") == []
    p = _feed(sorted(line for line, _t in DIPLO if "1941.0" in line))       # one stretch, in order
    shown = _shown(p)
    # Ours ranks with the faction changes; another country's low supply comes last. A relation of
    # ours in force is in the standing block, before the news (rehearsal 6, test_r6_world_news.py).
    assert shown.index("you are sending lend-lease to FIN") < shown.index(world_news.RECENT) \
        < shown.index("you have units encircled") < shown.index("ITA's army is short of supply")
    # A lend-lease change elsewhere is churn, kept 60 game days (rehearsal 6: 8 of the 14 lines at
    # 1939-09-20): the 07-02 stop is gone on 09-30, and the start it replaced never comes back.
    assert "USA stopped lend-lease to ENG" not in shown and "USA is sending" not in shown
    assert "USA stopped lend-lease to ENG" in _shown(_feed(sorted(line for line, _t in DIPLO
                                                                  if "1941.07" in line)))
    assert initiative.important("HUN joined your faction")
    assert initiative.important("ENG guaranteed ROM's independence")


def test_391_game_news_reads_the_diplo_lines(tmp_path):
    notes = [t for _d, t in _news(tmp_path, [DIPLO[0][0], DIPLO[4][0]])]
    assert notes == ["HUN joined your faction", "ENG guaranteed ROM's independence"]


# --- 4: volume, the cap and the rule ---------------------------------------------------------------------


def test_391_a_full_feed_shows_the_most_important_first_and_counts_the_rest():
    lines = [NEWS_33.replace("1939.10.29", f"1939.10.{d:02d}").replace("news.33", f"news.{900 + d}")
             for d in range(1, 29)]
    p = _feed([HUN_JOINS.replace("1940.11.03", "1939.10.01")] + lines)
    text = p.world_text("1939-10-29")
    body = [ln for ln in text.splitlines() if ln.startswith("- ")]
    assert len(body) == world_news.SHOWN + 1
    assert body[0].endswith("HUN joined your faction (wuw_HUN_news_events.2)")
    assert body[1].startswith("- [1939-10-28, 1 day ago] news: news.928")
    more = 29 - world_news.SHOWN
    assert body[-1] == f"- +{more} more, older or less important ({more} news windows)"


def test_391_important_news_does_not_age_out_unread(tmp_path, monkeypatch):
    from test_baked_chat import News, World

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    news = News()
    r = w.responder("GER", news=news)
    news.date = "1940-06-01"
    r.initiative.set_quiet("1940-06-01", 60)            # no speak turn takes the notes
    r.notes = [("1940-03-17", "war: SOV declared war on FIN"),
               ("1940-03-17", "your country moved on to the focus GER_rhineland")]
    monkeypatch.setattr(r, "_now_date", lambda: "1940-06-01")
    r.tick()
    assert ("1940-03-17", "war: SOV declared war on FIN") in r.notes
    assert all("focus" not in t for _d, t in r.notes)


def test_391_the_fact_guard_accepts_true_world_claims_and_still_blocks_false_ones(tmp_path, monkeypatch):
    w, r, p = _world(tmp_path, monkeypatch)
    p.feed([SOV_FIN, ITA_GRE, HUN_JOINS])
    w.log.post("person", "GER", "anything new?")
    r.chat_turn()
    facts = r._facts["chat"]
    assert chat_facts.unsupported("yeah italy declared war on greece", facts, "GER") == []
    assert chat_facts.unsupported("hungary joined the axis last week", facts, "GER") == []
    assert chat_facts.unsupported("the soviets declared war on finland", facts, "GER") == []
    assert chat_facts.unsupported("turkey joined the axis", facts, "GER") == [("turkey", "war")]
    assert chat_facts.unsupported("sweden declared war on norway", facts, "GER") != []


def test_391_the_system_prompts_name_the_world_news_section(tmp_path, monkeypatch):
    _w, r, _p = _world(tmp_path, monkeypatch)
    for role in ("chat", "plan", "speak", "quick"):
        assert "World news section, which every prompt carries" in r.system_text(role), role
    assert "the World news" in war_ledger.RULE


def test_391_a_harness_started_mid_game_backfills_the_world_news(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("\n".join([SOV_FIN, NEWS_12]) + "\n", encoding="utf-8")
    p = P.Perception(log, "GER")
    _titles(p)
    assert _shown(p) == ""
    p.backfill()
    assert "SOV declared war on FIN" in p.war_text()
    assert "news: 'FIN Rejects Soviet Demands' (news.12)" in _shown(p)


def test_391_a_save_loaded_from_before_the_news_forgets_it():
    p = _feed([NEWS_12, NEWS_15.replace("1940.07.23", "1940.04.20")])
    assert "Second Vienna Award" in _shown(p)
    p.feed([NEWS_33.replace("1939.10.29", "1940.04.01").replace("news.33", "news.901")])
    assert "Second Vienna Award" not in _shown(p) and "Rejects Soviet Demands" in _shown(p)


def test_391_without_a_fast_path_the_tick_feeds_the_world_news(tmp_path, monkeypatch):
    from test_baked_chat import News, World

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    news = News()
    r = w.responder("GER", news=news)
    _titles(getattr(r, "perception", None) or r, attr="world_news")
    news.pending = [NEWS_5.replace("1942.02.20", "1940.10.20"), HUN_JOINS]
    r.tick()
    shown = r._tree_text("chat")
    assert "HUN joined your faction" in shown
    assert "news: 'JAP Demands French Indochina' (news.5)" in shown


# --- 9: Lately elsewhere ----------------------------------------------------------------------------------


def test_391_lately_elsewhere_keeps_more_than_five_and_names_majors_first():
    p = _feed(SOV_ANNEXES + JAP_ANNEXES + [
        f"[15:10:00][1942.03.0{d}.01]: LLMB|v5|evt|tag=RNG|other=X0{d}|kind=24|detail=0"
        for d in range(1, 6)])
    line = next(ln for ln in p.war_text().splitlines() if ln.startswith("- Lately elsewhere: "))
    assert "SOV annexed EST" in line and "SOV annexed LAT" in line and "JAP annexed YUN" in line
    more = 3 + 6 + 5 - war_ledger.WORLD_SHOWN
    assert line.endswith(f"; +{more} more map changes elsewhere, older or minor")
    assert "X05" in line and "X01" not in line          # the newest minor one, then counted


# --- 10: spy and dlc dates -------------------------------------------------------------------------------


def test_391_spy_dates_are_read_as_iso_dates():
    alert = spy_page.detect_lines([OWN_CAUGHT], "GER")[0]
    assert alert.game_date == "1940-03-21"
    assert baked.dated_text((alert.game_date, alert.text), "1940-10-09") == \
        "[1940-03-21, 7 months ago] NOR captured one of your operatives"
    # The raw [GetDateText] on its own reads right too, where it reached the reasons before.
    assert baked.dated_text((" 1:00, 21 March, 1940", alert.text)).startswith("[1940-03-21] ")
    assert world_news.iso_day(" 21:00, 19 August, 1941") == "1941-08-19"
    assert world_news.iso_day("1940.3.21.1") == "1940-03-21"
