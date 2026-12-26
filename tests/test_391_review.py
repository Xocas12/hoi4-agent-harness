"""#391, review of #392: the World news feed and the State of the war, eight findings.

The game.log lines are copied word for word from rehearsal 5 (12-18, GER AI against a person as
HAI; C:/dev/hoi4-rehearse/user/logs/game.log). The ``diplo`` lines are #390's format
(docs/llmb-diplo.md): no game has printed one yet. The notes are the tick's wording
(baked.GameNews, the hooks' parsers) as the rehearsal-5 replay in the review saw them.
"""

from __future__ import annotations

from datetime import date

from hoi4_harness import chat_facts, event_steer, initiative, war_ledger, world_news
from hoi4_harness import perception as P

SOV_FIN = "[14:52:55][1940.03.17.02]: LLMB|v5|declare|for=GER|tag=SOV|target=FIN"
ITA_GRE = "[14:57:17][1940.10.07.02]: LLMB|v5|declare|for=GER|tag=ITA|target=GRE"
HUN_JOINS = "[14:57:55][1940.11.03.08]: LLMB|v5|event|id=wuw_HUN_news_events.2|opt=3|tag=HUN"
JOIN_OURS = "[15:03:35][1941.07.14.18]: LLMB|v5|event|id=news.289|opt=1|tag=GER"
JOIN_REQUEST = "[14:50:00][1939.10.22.01]: LLMB|v5|event|id=generic.2|opt=4|tag=GER"
HUN_REQUEST = "[14:57:39][1940.10.24.01]: LLMB|v5|event|id=WW_hungary.26|opt=1|tag=GER"
FALL_OF_WARSAW = "[14:50:04][1939.10.25.01]: LLMB|v5|event|id=news.100|opt=2|tag=ROM"
FALL_OF_PARIS = "[14:53:18][1940.04.02.01]: LLMB|v5|event|id=news.101|opt=2|tag=AFG"
MOLOTOV_BROKEN = "[15:02:20][1941.05.27.01]: LLMB|v5|event|id=news.153|opt=2|tag=LUX"
FALL_OF_KIEV = "[15:04:49][1941.08.28.01]: LLMB|v5|event|id=news.104|opt=2|tag=CHL"
FALL_OF_MOSCOW = "[15:11:06][1942.04.18.01]: LLMB|v5|event|id=news.106|opt=2|tag=BEL"
BULGARIA = "[15:12:09][1942.05.27.11]: LLMB|v5|event|id=bftb_news.5|opt=3|tag=BUL"

HUN_FACTION = "[15:12:23][1942.06.04.03]: LLMB|v5|diplo|k=faction_join|tag=HUN|other=GER|on=1"
ENG_TUR = "[15:12:40][1942.06.10.03]: LLMB|v5|diplo|k=guarantee|tag=ENG|other=TUR|on=1"

TITLES = {
    "news.100": ("news_event", "news.100.t", "The Fall of Warsaw"),
    "news.101": ("news_event", "news.101.t", "The Fall of Paris"),
    "news.104": ("news_event", "news.104.t", "The Fall of Kiev"),
    "news.106": ("news_event", "news.106.t", "The Fall of Moscow"),
    "news.153": ("news_event", "news.153.t", "Germany Breaks Molotov-Ribbentrop Pact"),
    "bftb_news.5": ("news_event", "bftb_news.5.t", "Bulgarian Reintegration Campaign in the Balkans"),
    "news.289": ("news_event", "news.289.t",
                 "[alliance_applicant.GetNameDefCap] joins the [alliance_inviter.GetFactionName]"),
    "wuw_HUN_news_events.2": ("news_event", "wuw_HUN_news_events.2.t",
                              "[HUN.GetNameDefCap] Joins the [GER.GetAdjective]s"),
    "generic.2": ("country_event", "generic.2.t",
                  "[From.GetNameDefCap] seeks to join the [Root.GetFactionName]"),
    "WW_hungary.26": ("country_event", "WW_hungary.26.t", "[From.GetNameDefCap] Wishes to Join Our Faction"),
}


def _events(tag: str = "GER") -> event_steer.Events:
    ev = event_steer.Events(None, tag)
    ev._catalog = {
        ident: event_steer.Event(ident, kind, "x.txt", key, None, False, True, "",
                                 [event_steer.Option(n, None, "") for n in range(1, 6)])
        for ident, (kind, key, _text) in TITLES.items()}
    ev._loc = {key: text for _kind, key, text in TITLES.values()}
    return ev


def _feed(lines, tag="GER") -> P.Perception:
    p = P.Perception(None, tag, interest=lambda: {tag, "HAI"})
    p.world.events = _events(tag)
    p.feed(lines)
    return p


def _wars_line(p: P.Perception) -> str:
    return next((ln for ln in p.war_text().splitlines() if ln.startswith("- Wars between")), "")


# --- 1: the tick's lagging notes are not a save loaded ---


def test_391_review_a_lagging_note_does_not_rewind_the_world_news():
    feed = world_news.WorldNews("GER")
    feed.line(HUN_FACTION)
    feed.line(ENG_TUR)
    feed.note("1942.06.05.12", "1 ship(s) lost within the hour (75 -> 74)")
    text = feed.text()
    assert "ENG guaranteed TUR's independence" in text
    assert "HUN joined your faction" in text
    assert feed.day == "1942-06-10"
    # A game.log line from before the newest day is still a save loaded.
    feed.line(HUN_FACTION.replace("1942.06.04", "1942.05.01"))
    assert "ENG guaranteed TUR's independence" not in feed.text()


def test_391_review_a_stalled_tick_keeps_the_perception_threads_news():
    """The fast path: the perception thread has read to 1942-06-10, the tick's date stands still
    weeks back (#362, 40-60 days on 12-18), and it feeds the same feed its notes."""
    p = _feed([BULGARIA, HUN_FACTION, ENG_TUR])
    p.world.note("1942.04.20.12", "20 planes lost within the hour (4096 -> 4076)")
    shown = p.world_text()
    assert "Bulgarian Reintegration Campaign in the Balkans" in shown
    assert "ENG guaranteed TUR's independence" in shown


# --- 2: "entered a war against" floods still age out (#362) ---


def test_391_review_entered_a_war_notes_are_not_kept_past_the_age_limit():
    assert not initiative.important("war: ITA entered a war against POL")
    assert not initiative.important("war: ITA entered wars against 22 countries (ENG, FRA, POL, CAN, ...)")
    assert initiative.important("war: SOV declared war on FIN")
    assert initiative.important("HUN joined your faction")


# --- 3: own notes do not crowd out the world ---


OWN_NOTES = [
    "your country moved on to the focus GER_army_innovations",
    "your country moved on to the focus GER_air_innovations",
    "your country moved on to the focus GER_naval_innovations",
    "20 planes lost within the hour (4096 -> 4076)",
    "21 fighter lost within the hour (900 -> 879)",
] + [f"volunteers: JAP no longer has volunteers with {t}" for t in ("CHI", "PRC", "GXC", "YUN", "SHX",
                                                                   "XSM", "NXM")]


def test_391_review_own_notes_rank_last_and_at_most_four_are_shown():
    p = _feed([BULGARIA, FALL_OF_MOSCOW.replace("1942.04.18", "1942.06.01")])
    for n, text in enumerate(OWN_NOTES):
        p.world.note(f"1942.06.{10 + n}.12", text)
    body = [ln for ln in p.world_text("1942-06-30").splitlines() if ln.startswith("- ")]
    shown = [ln for ln in body if not ln.startswith("- +")]
    assert "Bulgarian Reintegration Campaign in the Balkans" in shown[0] + shown[1]
    assert "The Fall of Moscow" in shown[0] + shown[1]
    own = [ln for ln in shown if any(n in ln for n in OWN_NOTES)]
    assert len(own) == world_news.OWN_SHOWN
    assert body[-1].startswith(f"- +{len(OWN_NOTES) - world_news.OWN_SHOWN} more")


# --- 4: a war between others ends ---


def test_391_review_a_peace_or_an_annexation_ends_a_war_between_others():
    p = _feed([SOV_FIN, ITA_GRE])
    assert "SOV declared war on FIN (began 1940-03-17" in _wars_line(p)
    p.feed(["[14:55:00][1940.10.12.01]: LLMB|v5|diplo|k=peace|tag=SOV|other=FIN|on=0"])
    assert "FIN" not in _wars_line(p) and "ITA declared war on GRE" in _wars_line(p)

    p = _feed([SOV_FIN, "[14:55:00][1940.10.12.01]: LLMB|v5|diplo|k=at_peace|tag=FIN|on=1"])
    assert _wars_line(p) == ""
    assert "FIN made peace: at war with nobody now" in p.world_text()

    p = _feed([ITA_GRE, "[15:00:30][1941.03.01.01]: LLMB|v5|evt|tag=ITA|other=GRE|kind=23|detail=0"])
    assert _wars_line(p) == ""


def test_391_review_the_rule_says_an_old_war_between_others_may_be_over():
    p = _feed([SOV_FIN, "[15:02:20][1941.05.25.01]: LLMB|v5|event|id=news.153|opt=2|tag=LUX"])
    assert "SOV declared war on FIN (began 1940-03-17, 14 months ago)" in _wars_line(p)
    assert "since 1940-03-17" not in _wars_line(p)
    assert "so one that began long ago may be over: hedge" in war_ledger.RULE


# --- 5: the fact guard checks who declared or joined ---


def test_391_review_the_fact_guard_checks_who_declared_and_who_joined():
    p = _feed([SOV_FIN, ITA_GRE, HUN_JOINS, JOIN_OURS])
    facts = p.war_text() + "\n" + p.world_text()
    for false in ("finland joined the allies", "the soviets joined the allies", "japan joined the allies",
                  "greece declared war on italy"):
        assert chat_facts.unsupported(false, facts, "GER") != [], false
    for true in ("italy declared war on greece", "the soviets declared war on finland",
                 "hungary joined the axis"):
        assert chat_facts.unsupported(true, facts, "GER") == [], true


# --- 6: a news window's tag is not its subject ---


def test_391_review_a_news_window_does_not_name_the_country_that_answered_it():
    ev = _events()
    texts = {line: world_news.parse(line, "GER", ev)[0] for line in
             (FALL_OF_WARSAW, FALL_OF_PARIS, FALL_OF_KIEV, FALL_OF_MOSCOW, MOLOTOV_BROKEN)}
    assert texts[FALL_OF_PARIS].text == "news: 'The Fall of Paris' (news.101)"
    assert texts[FALL_OF_MOSCOW].text == "news: 'The Fall of Moscow' (news.106)"
    for line, item in texts.items():
        tag = line.rsplit("tag=", 1)[1]
        assert tag not in item.text, item.text
    # Ranked by what the title says, not by who answered: BEL and LUX are no reason either way.
    assert texts[FALL_OF_MOSCOW].rank == texts[FALL_OF_PARIS].rank == world_news.R_NEWS
    assert texts[MOLOTOV_BROKEN].rank == world_news.R_GOVERNMENT


# --- 7: a relation is one item, its latest state ---


def test_391_review_repeated_diplo_lines_are_one_item_in_their_latest_state():
    feed = world_news.WorldNews("GER")
    feed.line(HUN_FACTION)
    feed.line(ENG_TUR)
    for week in range(20):
        d = date.fromordinal(date(1942, 6, 11).toordinal() + 7 * week)
        feed.line(f"[15:13:00][{d.year}.{d.month:02d}.{d.day:02d}.01]: "
                  "LLMB|v5|diplo|k=supply_low|tag=GER|on=1")
    text = feed.text()
    assert text.count("your army is short of supply") == 1
    assert "HUN joined your faction" in text and "ENG guaranteed TUR's independence" in text
    assert "+" not in "".join(ln for ln in text.splitlines() if ln.startswith("- +"))
    feed.line("[15:20:00][1942.10.30.01]: LLMB|v5|diplo|k=supply_low|tag=GER|on=0")
    text = feed.text()
    assert "your army is supplied again" in text and "short of supply" not in text


# --- 8: a join request GER answered is a faction item ---


def test_391_review_a_join_request_is_a_faction_change_and_a_key_event():
    ev = _events()
    for line in (JOIN_REQUEST, HUN_REQUEST):
        item = world_news.parse(line, "GER", ev)[0]
        assert item.kind == "faction" and item.rank == world_news.R_FACTION, item
        assert "a country asked to join your faction; the log does not say which" in item.text
        assert initiative.important(item.text)
    shown = _feed([HUN_REQUEST]).world_text()
    assert "Wishes to Join Our Faction' (WW_hungary.26): you took option 1" in shown
    assert "a country asked to join your faction" in shown
