"""#1515: the declassified archive (archive.py, ``hoi4-harness archive``), on small invented sessions."""

import json
import re
from html.parser import HTMLParser

import pytest

from hoi4_harness import archive, cli, game_calendar

FRIENDLY = "Berlin, our non-aggression pact stands and Moscow has no quarrel with Germany."
HOSTILE = "<script>alert(1)</script><img src=x onerror=alert(2)> \u202e\"' & </blockquote>"


def jsonl(path, rows, tail=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + tail, encoding="utf-8")


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def say(date, frm, to, text, **more):
    return {"id": 1, "ts": 1.0, "date": date, "from": frm, "to": to, "text": text, **more}


def goal(date, goals, why="", before=()):
    return {"date": date, "decision": "change", "goals": goals, "before": list(before), "why": why}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def run(tmp_path, home):
    """Closed, and it could be continued: GER and SOV, nobody in a seat."""
    run = tmp_path / "runs" / "play-none-vs-ger-sov"
    put(run / "session.json", {"me": None, "ais": ["GER", "SOV"], "vanilla": True})
    put(run / "pids.json", [{"pid": 7, "role": "game", "status": "dead"}])
    put(run / "country_names.json", {"GER": "German Reich", "SOV": "Soviet Union", "POL": "Polish Republic"})
    jsonl(run / "chat.jsonl", [
        say("1939-05-20", "SOV", "GER", FRIENDLY),
        say("1939-06-01", "GER", "SOV", HOSTILE),
        say("1939-06-02", "GER", "global", "The weather in Warsaw is lovely."),
    ])
    put(run / "sov" / "goal_reviews.json", {"history": [
        goal("1939-05-06", ["Strike Germany when it is busy in the west", "Build tanks"],
             "The west is still at peace.", before=["Hold on"]),
        goal("1939-08-01", ["Build tanks"], "Nothing else matters.")]})
    put(run / "ger" / "goal_reviews.json", {"history": [
        goal("1939-01-01", ["Build <b>roads</b> to Russia"])]})
    jsonl(run / "sov" / "chat_refused.jsonl", [
        {"date": "1939-05-21", "from": "SOV", "to": "GER", "text": "A second thought", "reason":
         "daily limit: 1 lines per 1 game day"}])
    jsonl(run / "ger" / "timeline.jsonl", [
        {"date": "1939-08-20", "kind": "alerts", "idents": ["evt|1|GER|POL"]},
        {"date": "1939-09-01", "kind": "wake", "idents": ["evt|1|GER|POL", "evt|21|GER|POL"]},
        {"date": "1939-10-06", "kind": "plan_start", "reasons": [
            "something happened: war: POL capitulated (at war with you)",
            "something happened: took 1 state from POL: Warsaw (10)"]}])
    put(run / "ger" / "front_history.json", {"closed": [
        {"key": "1:2", "province": 2, "state": 10, "attacker": ["GER"], "defender": ["POL"], "att_div": 9,
         "def_div": 4, "first": "1939-09-20", "ended": "1939-09-27", "outcome": "attacker"}]})
    return run


def page(run):
    return archive.render(archive.load(run))


def top(run):
    game = archive.load(run)
    return archive.contrasts(game, archive.Names(game, ["GER", "SOV", "ENG", "FRA"]))


class Tags(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags, self.attrs = [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs += [k for k, _ in attrs]


def test_1515_a_line_stands_beside_the_note_of_its_day_and_the_contrast_leads(run):
    text = page(run)
    [best] = top(run)
    assert best.line.text == FRIENDLY and best.note.goals[0].startswith("Strike Germany")
    assert best.stood and best.gap == 14
    for said in (FRIENDLY, "Strike Germany when it is busy in the west", "The west is still at peace.",
                 "Written 6 May 1939. Replaced 1 August 1939.", "A second thought",
                 "Germany declared war on Poland.", "Poland capitulated.",
                 "Germany (9 divisions) attacked Poland (4 divisions) in Warsaw: the attackers won."):
        assert said in text, said
    assert "1 September 1939" in text and "20 August 1939" not in text   # the day heard, not the look before
    assert archive._e(archive.RULE) in text


def test_1515_an_entry_with_no_date_is_shown_as_such_and_never_ranked(run):
    put(run / "sov" / "goal_reviews.json", {"history": [
        goal("1939-08-01", ["Build tanks"], before=["Strike Germany soon"])]})
    assert top(run) == []
    text = page(run)
    assert "Strike Germany soon" in text
    assert "Held until 1 August 1939. When it was written is not recorded." in text


def test_1515_hostile_text_stays_text(run):
    jsonl(run / "sov" / "chat_refused.jsonl", [
        {"date": HOSTILE, "from": HOSTILE, "to": HOSTILE, "text": HOSTILE, "reason": HOSTILE}])
    names = json.loads((run / "country_names.json").read_text())
    put(run / "country_names.json", {**names, "POL": HOSTILE})
    put(run / "session.json", {"ais": ["GER", "SOV"], "vanilla": False, "mods": ["x"]})
    text = page(run)
    parsed = Tags(text)
    assert not {"script", "img"} & set(parsed.tags)
    assert not [a for a in parsed.attrs if a.startswith("on")]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text and "Build &lt;b&gt;roads" in text
    assert "\u202e" not in text


def test_1515_the_page_is_one_file_that_asks_for_nothing(run):
    text = page(run)
    assert "default-src 'none'" in text
    assert not re.search(r"(?:src|href)=\"(?!#)|url\(|@import", text)
    ids = re.findall(r"""goal_reviews|\.jsonl?\b|evt\||\bGER\b|\bSOV\b""", text)
    assert ids == []
    assert "\u2014" not in text


@pytest.mark.parametrize("note, counts", [
    ("Strike Germany in the spring", (2, False, False)),
    ("Knock Germany out quickly", (2, False, False)),
    ("The aim stays Germany, but later", (2, False, False)),
    ("If war comes, strike Germany", (1, False, False)),
    ("I told Germany on 3 March that I have no plans in the west", (0, True, False)),
    ("Move on Germany in May. Keep this out of chat", (0, True, False)),
    ("Keep the peace with Germany while it lasts", (0, False, True)),
    ("Do not attack Germany", (0, False, False)),
    ("Never strike first at Germany", (0, False, False)),
    ("We are at war with Germany", (0, False, False)),
    ("Help in France's war on Germany", (0, False, False)),
    ("Fight alongside Germany", (0, False, False)),
    ("Strike Poland, then rest. Germany is quiet", (0, False, False)),
    ("Strike France", (0, False, False)),
])
def test_1515_what_counts_as_a_plan_against_a_country(run, note, counts):
    names = archive.Names(archive.load(run), ["GER", "FRA"])
    assert archive.intent(names, "GER", archive.Note("SOV", 1, 1, None, (note,), "")) == counts


def test_1515_the_lines_after_a_war_began_are_not_contrasts(run):
    assert top(run)
    jsonl(run / "sov" / "timeline.jsonl", [
        {"date": "1939-05-10", "kind": "wake", "idents": ["evt|21|SOV|GER"]}])
    assert top(run) == []


def test_1515_no_more_than_three_from_one_country_to_another_and_the_rest_are_counted(run):
    day = game_calendar.day_number("1939-01-01")
    dates = [game_calendar.from_number(day + 10 * i) for i in range(6)]
    jsonl(run / "chat.jsonl", [say(d, "SOV", "GER", FRIENDLY) for d in dates])
    put(run / "sov" / "goal_reviews.json", {"history": [
        goal(d, [f"Strike Germany, draft {i}"]) for i, d in enumerate(dates)]})
    assert len(top(run)) == archive.PER_DIRECTION
    assert "3 from the Soviet Union to Germany" in page(run)


def test_1515_a_person_has_lines_and_no_notes(run):
    put(run / "session.json", {"me": "GER", "ais": ["SOV"], "vanilla": True})
    jsonl(run / "chat.jsonl", [say("1939-05-20", "SOV", "person", FRIENDLY),
                               say(None, "person", "SOV", "Glad to hear it")])
    text = page(run)
    assert "Glad to hear it" in text and "A person keeps no private notes" in text
    assert [c.line.text for c in top(run)] == [FRIENDLY]      # a line to the person is one to GER


def test_1515_one_rival_and_missing_or_cut_off_files(run):
    put(run / "session.json", {"me": "GER", "ais": ["SOV"]})
    (run / "sov" / "goal_reviews.json").write_text('{"history": [{"date": "19', encoding="utf-8")
    jsonl(run / "sov" / "decisions.jsonl", [
        {"kind": "goals", **goal("1939-05-06", ["Strike Germany soon"])}], tail='{"kind": "goals", "go')
    (run / "country_names.json").unlink()
    with (run / "chat.jsonl").open("ab") as handle:
        handle.write(b'{"id": 9, "text": "cut \xff')
    assert "Strike Germany soon" in page(run) and top(run)        # the second record of the same goals
    for name in ("goal_reviews.json", "decisions.jsonl", "chat_refused.jsonl"):
        (run / "sov" / name).unlink()
    (run / "chat.jsonl").unlink()
    text = page(run)
    assert "No chat could be read" in text
    assert "No private goals could be read for Soviet Union." in text


def test_1515_odd_values_in_the_files_do_not_stop_the_page(run):
    put(run / "sov" / "goal_reviews.json", {"history": [None, 3, {"date": 5, "goals": "x"},
                                                        {"date": "1939-02-30", "goals": [None, 4]}]})
    put(run / "ger" / "front_history.json", {"closed": [None, {"ended": "1939-09-27", "attacker": "GER",
                                                               "att_div": "many"}]})
    jsonl(run / "ger" / "timeline.jsonl", [{"date": None, "reasons": [None, "war: GER and"],
                                            "idents": [None, "evt|1", "evt|21|GER"]},
                                           {"idents": "evt|1|A|B"}])
    assert page(run).endswith("</html>\n")


def test_1515_a_mods_names_are_used_and_its_tags_are_not_taken_for_the_base_games(run):
    put(run / "session.json", {"me": None, "ais": ["SOV", "GER", "ABC"], "vanilla": False, "mods": ["x"]})
    put(run / "country_names.json", {"GER": "Kingdom of Gondor", "SOV": "Mordor", "ABC": "Rohan Mark"})
    jsonl(run / "chat.jsonl", [say("1939-05-20", "SOV", "GER", "Our pact with Gondor stands.")])
    put(run / "sov" / "goal_reviews.json", {"history": [goal("1939-05-06", ["Strike Gondor at dawn"])]})
    text = page(run)
    assert "Mordor to Kingdom of Gondor" in text and "Germany" not in text.split("</style>")[1]
    game = archive.load(run)
    names = archive.Names(game, ["SOV", "GER", "ABC"])
    assert names.named("GER", "the Gondorian coast") and not names.named("GER", "the German coast")
    assert len(archive.contrasts(game, names)) == 1


def test_1515_a_mod_that_keeps_a_country_keeps_its_everyday_names(run):
    put(run / "session.json", {"me": None, "ais": ["SOV", "ENG"], "vanilla": False, "mods": ["x"]})
    put(run / "country_names.json", {"SOV": "Soviet Union", "ENG": "United Kingdom"})
    names = archive.Names(archive.load(run), ["SOV", "ENG"])
    assert names.named("SOV", "a note from Moscow") and names.named("ENG", "the British fleet")


def test_1515_a_very_long_game(run):
    jsonl(run / "chat.jsonl", [say(f"{1936 + i // 400}-0{i % 9 + 1}-1{i % 9}", "SOV" if i % 2 else "GER",
                                   "GER" if i % 2 else "SOV", f"{FRIENDLY} {i}") for i in range(4000)])
    put(run / "sov" / "goal_reviews.json", {"history": [
        goal(f"{1936 + i // 90}-0{i % 9 + 1}-01", [f"Strike Germany, draft {i}"]) for i in range(900)]})
    assert page(run).count("<blockquote>") >= 4000


# --- spoilers and where the page goes ---------------------------------------------------------

def test_1515_a_game_that_can_be_continued_is_refused_until_it_is_set_aside(run, home, capsys):
    before = sorted(p.name for p in run.rglob("*"))
    assert archive.standing(run) == "open"
    assert cli.main(["archive", str(run)]) == 2
    err = capsys.readouterr().err
    assert "can still be continued" in err and "--spoilers" in err and "private goals" in err
    assert not home.exists()

    assert cli.main(["archive", str(run), "--spoilers"]) == 0
    [made] = (home / "archives").iterdir()
    assert made.name == "play-none-vs-ger-sov-to-1939-10-06.html" and str(made) in capsys.readouterr().out
    assert cli.main(["archive", str(run), "--spoilers"]) == 0          # the first page is kept
    assert len(list((home / "archives").iterdir())) == 2
    assert sorted(p.name for p in run.rglob("*")) == before            # nothing in the session folder

    from hoi4_harness.matchup_aside import set_aside_matchup

    aside = set_aside_matchup(run, "a new game").folder
    assert archive.standing(aside) == "over"
    assert cli.main(["archive", str(aside)]) == 0
    assert FRIENDLY in page(aside)


def test_1515_a_running_game_is_refused(run, monkeypatch, capsys):
    put(run / "pids.json", [{"pid": 7, "role": "game", "status": "live"}])
    assert archive.standing(run, processes=lambda: [(7, 1.0)]) == "running"
    assert archive.standing(run, processes=lambda: [(8, 1.0)]) == "open"      # it died unrecorded
    monkeypatch.setattr("hoi4_harness.session_pids.list_processes", lambda: [(7, 1.0)])
    assert cli.main(["archive", str(run)]) == 2
    assert "still seems to be running" in capsys.readouterr().err


def test_1515_with_no_record_of_the_game_fresh_files_mean_it_runs(run):
    (run / "pids.json").unlink()
    wrote = (run / "chat.jsonl").stat().st_mtime
    assert archive.standing(run, now=wrote + 60) == "running"
    assert archive.standing(run, now=wrote + 86400) == "open"


def test_1515_out_replaces_only_its_own_page(run, capsys):
    chat = run / "chat.jsonl"
    was = chat.read_bytes()
    assert cli.main(["archive", str(run), "--spoilers", "--out", str(chat)]) == 1
    assert chat.read_bytes() == was and "left alone" in capsys.readouterr().err
    out = run.parent / "page.html"
    for _ in range(2):
        assert cli.main(["archive", str(run), "--spoilers", "--out", str(out)]) == 0
    assert archive.ours(out)


def test_1515_a_folder_that_is_no_session(tmp_path, capsys):
    assert cli.main(["archive", str(tmp_path)]) == 1
    assert "not a play-ai session folder" in capsys.readouterr().err
