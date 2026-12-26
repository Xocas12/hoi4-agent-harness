"""Tier A (every prompt, about a day old, at most 6,000 characters) and the switch back to the
whole save picture in chat (PUSH_TIER_B_IN_CHAT)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, tiers
from hoi4_harness import world_public as P
from hoi4_harness.chat import ChatChannel, ChatLog
from live_front_feed import EnemyLine, FrontState, KeyNumbers
from live_front_feed import FedReader as LiveFrontReader

ME = "GER"
LABELS = {i: f"State{i}" for i in range(1, 1200)}


def public_world() -> P.PublicWorld:
    world = P.PublicWorld(date="1941.5.1.12")
    for tag in ("GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA", "CHI", "POL", "FIN"):
        world.countries[tag] = P.Country(tag)
    world.countries["FRA"].capitulated = True
    world.relations[("war_relation", "GER", "SOV")] = "1941.4.1"
    world.relations[("war_relation", "GER", "ENG")] = "1939.9.3"
    world.relations[("war_relation", "JAP", "CHI")] = "1937.7.7"
    owners = ["GER"] * 300 + ["SOV"] * 400 + ["CHI"] * 100 + ["JAP"] * 50 + ["ENG"] * 80 + ["FRA"] * 70
    world.owners = {i + 1: t for i, t in enumerate(owners)}
    return world


class Watch:
    """WorldWatch's surface that tier A reads."""

    def __init__(self, world=None, saved="1941-05-01"):
        self.world = world
        self._saved = saved if world is not None else None
        self.names = {"GER": "Germany", "SOV": "Soviet Union", "JAP": "Japan", "CHI": "China"}
        self.labels = LABELS
        self.other = "SOV"
        self.text = "the save's text" if world is not None else None
        self.sections = ({"government": "Your country, Germany", "own": "Your own country: 546 divisions"}
                         if world is not None else {})
        self.save_key = ("autosave.hoi4", 1.0, 1) if world is not None else None
        self._path = Path("autosave.hoi4") if world is not None else None

    def save_date(self):
        return self._saved

    def controllers(self):
        return dict(self.world.owners) if self.world else {}

    def owners(self):
        return dict(self.world.owners) if self.world else {}

    def query(self, view, ident):
        return {"view": view, "id": ident, "facts": ["read"]}

    def news(self):
        return []


def big_reader(tmp_path) -> LiveFrontReader:
    reader = LiveFrontReader(tmp_path / "game.log", ME)
    reader.seed(Watch(public_world()).controllers(), Watch(public_world()).owners(), "1941-05-01")
    numbers = KeyNumbers(date="1941-05-13", tag=ME, pp=152, stab=64, ws=88, civ=120, mil=210,
                         avail_civ=34, manpower_k=1204, fuel_k=21, max_fuel_k=48, convoys=310,
                         convoy_threat=0.12, casualties_k=410, command_power=120, divisions=546,
                         controlled_states=312, occupied_states=88)
    enemies = tuple(EnemyLine(f"E{n:02d}", 10 + n, n < 3, float(n)) for n in range(33))
    front = tuple(FrontState(300 + n, ME if n % 2 else "SOV", "SOV", n % 3 == 0, n % 4 == 0,
                       n % 7, 0, 84 - n, n % 2) for n in range(84))
    for n in range(200):     # 200 changes: Germany takes Soviet land, loses some, JAP takes CHI
        state = 301 + n
        if n < 120:
            reader.add(f"1941-05-{2 + n // 12:02d}", state, ME, "SOV", "SOV")
        elif n < 140:
            reader.add("1941-05-12", 100 + n, "SOV", ME, ME)
        else:
            reader.add("1941-05-12", 700 + n, "JAP", "CHI", "CHI")
    reader.tick("1941-05-13", numbers, enemies, front)
    return reader


def test_tier_a_stays_under_6000_with_a_world_war(tmp_path):
    reader = big_reader(tmp_path)
    notes = [f"war: E{n:02d} declared war on GER" for n in range(10)] + [f"note {n}" * 20 for n in range(40)]
    live = "## Germany (GER) -- 1941-05-13\nPP 152 (net +2.1/day over 7 days)\n" + "\n".join(
        f"Production: line {n} " + "x" * 80 for n in range(30))
    from hoi4_harness import fog
    from hoi4_harness.world import Intel

    # The ledger the save published (fog.intel_for), not an intel mapping passed in (F1).
    fog.publish(ME, {f"E{n:02d}": Intel(army=0.9) for n in range(33)}, "1941-05-01")
    text, cursor = tiers.build_tier_a(reader.poll(), live, Watch(public_world()), 0, notes,
                                      {"GER": "Germany"}, intel=None)
    assert len(text) <= tiers.TIER_A_CHARS
    assert cursor == reader.snapshot().seq and len(reader.snapshot().changes_since(0)) == 200
    assert text.startswith("NOW, live from the game (1941-05-13). The save is from 1941-05-01 "
                           "(12 days older; look \"everything\").")
    assert ("political power 152 | stability 64% | war support 88% | manpower pool 1,204k (the top bar "
            "shows what garrisons and training leave of it) | fuel 21k/48k | "
            "convoys 310 "
            "(threat 12%) | factories 120 civ (34 free) / 210 mil | 546 divisions | casualties 410k | "
            "command power 120 | controlled 312 states (88 occupied)") in text
    # Every section is there and each long one is cut with where to look.
    for title in ("Top bar:", "Your country (live):", "Wars:", "Front:", "Map since the save:",
                  "Neighbours and majors:", "News since you looked"):
        assert title in text
    assert "more: look everything own" in text and "+25 more: E27, E26" in text
    wars = text.split("Wars:\n", 1)[1].split("\nFront:", 1)[0].splitlines()
    assert wars[0].startswith("E02 (border): 2% to surrender; divisions 12")   # border first
    assert text.index("war: E09 declared war") < text.index("note 39")          # wars first


def test_the_map_is_grouped_own_first_largest_first_and_capped_at_five_names(tmp_path):
    text, _ = tiers.build_tier_a(big_reader(tmp_path).poll(), None, Watch(public_world()), 0, [], {})
    section = text.split("Map since the save:\n", 1)[1].split("\nNeighbours", 1)[0].splitlines()
    assert section[0] == ("You took 120 state(s) from SOV: State301(301), State302(302), State303(303), "
                          "State304(304), State305(305) (+115)")
    assert section[1].startswith("Lost 20 to SOV: State220(220)")
    assert section[2].startswith("Elsewhere: 60 state(s) went from CHI to JAP: State840(840)")


def test_the_cursor_moves_and_the_next_prompt_shows_only_what_is_new(tmp_path):
    reader = big_reader(tmp_path)
    _, cursor = tiers.build_tier_a(reader.poll(), None, Watch(public_world()), 0, [], {})
    reader.add("1941-05-14", 999, ME, "SOV", "SOV")
    text, again = tiers.build_tier_a(reader.poll(), None, Watch(public_world()), cursor, [], {})
    assert again == cursor + 1
    assert "Map since you last looked:\nYou took 1 state(s) from SOV: State999(999)" in text
    text, last = tiers.build_tier_a(reader.poll(), None, Watch(public_world()), again, [], {})
    assert last == again and "Map since you last looked" not in text


def test_a_change_the_save_already_has_is_not_news_on_the_first_look(tmp_path):
    reader = LiveFrontReader(tmp_path / "game.log", ME)
    reader.add("1941-04-20", 5, ME, "SOV")
    reader.add("1941-05-03", 6, ME, "SOV")
    reader.seed({5: ME, 6: "SOV"}, {}, "1941-05-01")
    text, _ = tiers.build_tier_a(reader.poll(), None, Watch(public_world()), 0, [], {})
    assert "State6(6)" in text and "State5(5)" not in text


def test_while_the_save_is_unread_tier_a_says_so_in_one_line(tmp_path):
    reader = LiveFrontReader(tmp_path / "game.log", ME)
    reader.tick("1941-05-13")
    text, _ = tiers.build_tier_a(reader.poll(), "## GER\nPP 152", Watch(None), 0, [], {})
    head = text.splitlines()[0]
    assert "still being read" in head and "PP 152" in text


def test_neighbours_count_live_control_and_name_wars_and_capitulations(tmp_path):
    text, _ = tiers.build_tier_a(big_reader(tmp_path).poll(), None, Watch(public_world()), 0, [], {})
    lines = text.split("Neighbours and majors:\n", 1)[1].split("\nNews", 1)[0].splitlines()
    assert lines[0] == "Soviet Union (SOV): 300 states (-100); at war with GER"     # the other player first
    assert "Japan (JAP): 99 states (+60); at war with CHI" in lines
    assert "FRA (FRA): 70 states; capitulated" in lines
    assert len(lines) <= tiers.NEIGHBOURS_SHOWN


# --- chat_once: tier A by default, the old push behind the switch --------------------------------


class Client:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def complete(self, system, messages, tools=None, max_tokens=None):
        self.asked.append(messages[-1].text)
        return SimpleNamespace(text=json.dumps(self.answers.pop(0)))


class Channel:
    config = SimpleNamespace(effect_command="eval_effect")
    index = SimpleNamespace(tags={"SOV", "GER"})


class SlowWatch(Watch):
    """The save is not read yet; reading it would take minutes."""

    def __init__(self):
        super().__init__(None)
        self.save_dir = Path(".")
        self.checks = 0

    def check(self, settle_seconds=5.0):
        self.checks += 1
        time.sleep(30)
        return True

    def start(self):
        return self


def _chat(tmp_path):
    chat = ChatChannel(ChatLog(tmp_path / "chat.jsonl"), ME, seen_path=tmp_path / "seen.json")
    chat.log.post("person", ME, "how is the front?")
    return chat


def test_chat_carries_tier_a_and_never_waits_for_the_save(tmp_path, monkeypatch):
    monkeypatch.setattr(baked, "PUSH_TIER_B_IN_CHAT", False)
    reader = big_reader(tmp_path)
    sight = baked.GameSight(SlowWatch(), front=reader)
    client = Client({"reply": "Holding."})
    started = time.time()
    baked.chat_once(client, Channel(), _chat(tmp_path), ME, "SOV", {"rules": []}, None,
                    notes=["war: JAP declared war on USA"], sight=sight)
    assert time.time() - started < 5
    prompt = client.asked[0]
    assert "NOW, live from the game (1941-05-13)" in prompt and "still being read" in prompt
    assert "war: JAP declared war on USA" in prompt
    assert "Since you last looked" not in prompt          # the news is in tier A, once
    assert "Everything else" in prompt and sight.cursors["chat"] == reader.snapshot().seq


def test_the_live_reader_is_waited_for_at_most_two_seconds(tmp_path, monkeypatch):
    reader = big_reader(tmp_path)
    reader.delay = 5.0
    sight = baked.GameSight(Watch(public_world()), front=reader)
    try:
        started = time.time()
        sight.tier_a("chat")
        assert time.time() - started < baked.LIVE_WAIT_SECONDS + 1.0
    finally:
        reader.release()                # the poll the answer did not wait for ends with the test
        sight._poller.join(5.0)
    assert not sight._poller.is_alive()


def test_the_switch_restores_the_whole_save_picture_in_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(baked, "PUSH_TIER_B_IN_CHAT", True)
    watch = Watch(public_world())
    sight = baked.GameSight(watch, front=big_reader(tmp_path))
    sight.ready.set()
    client = Client({"reply": "Holding."})
    baked.chat_once(client, Channel(), _chat(tmp_path), ME, "SOV", {"rules": []}, None,
                    notes=["war: JAP declared war on USA"], sight=sight)
    prompt = client.asked[0]
    assert "the save's text" in prompt and "NOW, live from the game" not in prompt
    assert "Since you last looked" in prompt


def test_the_plan_gets_tier_a_and_tier_b_government_and_own(tmp_path):
    reader = big_reader(tmp_path)
    sight = baked.GameSight(Watch(public_world()), front=reader)
    text = sight.plan_world()
    assert text.startswith("NOW, live from the game")
    assert "Your country, Germany" in text and "Your own country: 546 divisions" in text
    assert "Everything else is in the save of 1941-05-01" in text
    assert sight.cursors["plan"] == reader.snapshot().seq and "chat" not in sight.cursors


def test_each_new_save_seeds_the_live_reader_once(tmp_path):
    reader = LiveFrontReader(tmp_path / "game.log", ME)
    watch = Watch(public_world())
    sight = baked.GameSight(watch, front=reader)
    sight.tier_a()
    sight.tier_a()
    assert len(reader.seeds) == 1 and reader.seeds[0][2] == "1941-05-01"
    watch.save_key = ("autosave.hoi4", 2.0, 1)
    sight.tier_a()
    assert len(reader.seeds) == 2


@pytest.mark.parametrize("value, shown", [(0.64, "64%"), (64, "64%")])
def test_stability_reads_as_a_share_or_a_percent(value, shown):
    assert tiers._pct(value) == shown


def test_without_the_live_reader_the_live_brief_gives_the_date_and_the_wars():
    live = ("## Germany (GER) -- 1941-05-13\nPP 960 | stability 100%\n"
            "AT WAR with SOV since 1941-06-22 (enemy divisions 150-260 (by your intel), borders us)\n"
            "Research: aa_cannon_2")
    text, cursor = tiers.build_tier_a(None, live, Watch(public_world()), 0, [], {},
                                      live_date="1941-05-13")
    assert text.startswith("NOW, live from the game (1941-05-13). The save is from 1941-05-01 (12 days")
    assert "Wars:\nAT WAR with SOV since 1941-06-22 (enemy divisions 150-260" in text
    assert "Your country (live):\nPP 960 | stability 100%\nResearch: aa_cannon_2" in text
    assert cursor == 0


def test_map_changes_cut_from_tier_a_stay_reachable(tmp_path):
    """Review of f2831ab: the cursor moves past every change, so the ones the map budget cut were
    never shown again; tier A now points at map id=since:<cursor>, which lists them all."""
    reader = LiveFrontReader(tmp_path / "game.log", ME)
    sight = baked.GameSight(Watch(public_world(), saved="1941-05-01"), front=reader)
    takers = ["JAP", "CHI", "ENG", "FRA", "ITA", "USA"]
    pairs = [(a, b) for a in takers for b in takers if a != b][:30]
    for n, (a, b) in enumerate(pairs):
        reader.add("1941-05-10", 801 + n, a, b, b)
    reader.tick("1941-05-10")
    first = sight.tier_a("chat")
    shown = {s for s in range(801, 831) if f"({s})" in first}
    assert len(shown) < 30 and "look map id=since:0" in first
    full = sight.lookup("map", "since:0")
    listed = {s for s in range(801, 831) if f"({s})" in json.dumps(full)}
    assert listed == set(range(801, 831))
    # The next prompt starts after them, and the same look still lists them.
    reader.tick("1941-05-11")
    assert "(801)" not in sight.tier_a("chat")
    assert "(830)" in json.dumps(sight.lookup("map", "since:0"))


def test_news_cut_from_tier_a_stays_in_the_news_view(tmp_path):
    """Review of f2831ab: tier A keeps 800 characters of news and the notes are consumed, so the
    rest (wars and annexations too) was lost; the news view keeps every note."""
    reader = LiveFrontReader(tmp_path / "game.log", ME)
    sight = baked.GameSight(Watch(public_world(), saved="1941-05-01"), front=reader)
    reader.tick("1941-05-10")
    notes = [f"annexed: country {n:02d} annexed by a neighbour after a long war, a long note"
             for n in range(20)]
    notes.append("war: GER declared war on SOV")
    text = sight.tier_a("chat", notes)
    assert "look news" in text
    assert sum(note in text for note in notes) < len(notes)
    view = sight.lookup("news", None)
    assert view["lines"][0] == "war: GER declared war on SOV"
    assert set(view["lines"]) == set(notes)
    assert sight.lookup("news", "war")["lines"] == ["war: GER declared war on SOV"]
    assert "news (" in baked.LOOK_VIEWS


def test_tier_a_says_when_its_own_live_line_trails_the_log(tmp_path):
    """Review of f2831ab: SOV's last state line was 1941-05-02 in a game.log running to 05-14,
    and tier A still headed it "NOW, live from the game (1941-05-02)"."""
    reader = LiveFrontReader(tmp_path / "game.log", "SOV")
    sight = baked.GameSight(Watch(public_world(), saved="1941-05-01"), front=reader)
    reader.tick("1941-05-02")
    assert "STALE" not in sight.tier_a("chat")
    reader.write("1941-05-14", "evt|tag=GER|kind=26|detail=Kiev")    # another country's line
    text = sight.tier_a("chat")
    assert "STALE: SOV's last live line is 12 days older" in text and "(1941-05-14)" in text


def test_tier_a_war_lines_gate_by_the_ledger_not_the_mods_raw_intel_line(tmp_path):
    """Review of prog/t1-fog-tree: tier A read the mod's raw intel line, which carries one set
    of four numbers for every target. Only the published save ledger gates the divisions."""
    from hoi4_harness import fog
    from hoi4_harness.world import Intel

    raw = {f"E{n:02d}": {"army": 0.9} for n in range(33)}       # what the mod line would say
    text, _ = tiers.build_tier_a(big_reader(tmp_path).poll(), None, Watch(public_world()), 0, [],
                                 {}, intel=raw)
    wars = text.split("Wars:\n", 1)[1].split("\nFront:", 1)[0].splitlines()
    assert wars[0] == "E02 (border): 2% to surrender; divisions unknown"
    fog.publish(ME, {"E02": Intel(army=0.9)}, "1941-05-01")
    text, _ = tiers.build_tier_a(big_reader(tmp_path).poll(), None, Watch(public_world()), 0, [],
                                 {}, intel={})
    assert "E02 (border): 2% to surrender; divisions 12" in text


def test_the_live_view_hands_out_the_ledger_not_the_raw_intel_line(tmp_path):
    from hoi4_harness import fog
    from hoi4_harness.baked import LiveView
    from hoi4_harness.world import Intel

    log = tmp_path / "game.log"
    log.write_text("[10:00:00][1941.05.12.12]: LLMB|v5|intel|tag=GER|of=ROM|civ=37.4|army=21.6"
                   "|navy=18.75|air=24.3\n", encoding="utf-8")
    view = LiveView(log, "GER")
    view.state()
    assert view.intel == {}                                     # no save ledger: nothing known
    fog.publish("GER", {"SOV": Intel(army=0.59)}, "1941-05-01")
    assert view.intel == {"SOV": {"civilian": None, "army": 0.59, "navy": None, "air": None}}
