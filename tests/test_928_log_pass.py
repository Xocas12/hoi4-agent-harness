"""#928: what a log pass of the world tree still cost after #882, and the picture ten looks built.

A responder's tick runs the tree's log pass in its main thread. Live (12-27, three LLM countries
at speed 5) that pass took minutes; #882 took out the largest part (the tension page). What was
left, measured on a replay of that session's own log and autosave:

* ``you/surfaces.md`` asked every chunk's entry list for every probed item, so each item was
  compared with every other one (54 of the 93 samples left in the live pass);
* ``you/training.md`` scanned the save's equipment list for names on every pass (126 ms);
* every page a pass rewrote was read back first to see whether it held the new text already,
  although the build had just found it different (133 ms for 13.6 files);
* ``dlc/peace.md`` read the defines files three times and searched every rule for tags twice;
* the wars section asked for a country's name 550 times and whether it lives 400 times;
* the tree was listed with ``Path.rglob`` on every pass.

And the looks: the own picture is kept per save, but the looks that wait for a save's read are
let go together, and each built its own (ten threads of one responder, 4 to 15 s each).

The pages are byte-identical before and after, pass by pass, on the replay (the PR has the
commands); these tests hold each change to its count. Synthetic save and game folder
(test_world_file's)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import fog, peace, savescan, surrender, training_view
from hoi4_harness import surface_page as SP
from hoi4_harness import surface_probe as P
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness import world_public as WP
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.identifiers import Playset
from hoi4_harness.types import GameState
from test_world_file import build, log_lines, read
from test_world_file import game as world_game
from test_world_full import full_save

game = world_game  # the fixture, under its own name


# --- you/surfaces.md --------------------------------------------------------------------------------


def probed(chunks: int, per: int) -> tuple[P.Layout, P.SurfaceState]:
    """A layout of ``chunks`` x ``per`` decisions in eight categories, every one drawn and
    pressable in the probe's last run."""
    found = [P.Chunk(c, f"category:cat_{c % 8}",
                     [P.Entry(f"decision:d_{c}_{i}", c * per + i + 1, "decision") for i in range(per)])
             for c in range(chunks)]
    groups = {f"category:cat_{g}": {"screen": "decisions", "label": f"Category {g}", "when_empty": True}
              for g in range(8)}
    full = (1 << per) - 1
    state = P.SurfaceState("GER", chunks={c: {"g": 1, "vis": full, "av": full, "co": full, "na": full,
                                              "date": "1941.1.1"} for c in range(chunks)})
    return P.Layout("GER", "hash", chunks=found, groups=groups), state


def listed(data: dict) -> dict[str, list[str]]:
    """group -> the ids the page lists under it."""
    return {group["group"]: [item["id"] for item in group["items"]]
            for screen in data["screens"].values() for group in screen}


def test_928_the_surfaces_page_compares_an_item_with_the_entries_of_its_own_key_only(monkeypatch):
    layout, state = probed(24, 20)
    compared = []
    equal = P.Entry.__eq__
    monkeypatch.setattr(P.Entry, "__eq__", lambda a, b: (compared.append(1), equal(a, b))[1])
    data = SP.build("GER", layout, state, {})
    found = listed(data)
    assert sum(len(ids) for ids in found.values()) == 480
    assert found["category:cat_3"][:2] == ["d_3_0", "d_3_1"] and len(found) == 8
    # before: every item against the entries of every chunk up to its own, 115,000 comparisons
    assert len(compared) <= 480


def test_928_an_item_whose_key_is_in_two_chunks_is_listed_where_it_was_before():
    """The group of an item is the group of the first chunk that holds an entry equal to the
    key's last one: the rule the search of every chunk applied."""
    twin = P.Entry("decision:twin", 1, "decision")
    same = P.Entry("decision:twin", 1, "decision")            # equal, another object, a later chunk
    late = P.Entry("decision:late", 2, "decision")
    other = P.Entry("decision:late", 7, "decision")           # the same key, another row: not equal
    groups = {g: {"screen": "decisions", "label": g, "when_empty": True}
              for g in ("category:first", "category:second", "category:third")}
    layout = P.Layout("GER", "hash", groups=groups, chunks=[
        P.Chunk(0, "category:first", [twin, late]), P.Chunk(1, "category:second", [same]),
        P.Chunk(2, "category:third", [other])])
    state = P.SurfaceState("GER", chunks={c: {"g": 1, "vis": 3, "av": 3, "co": 3, "na": 3,
                                              "date": "1941.1.1"} for c in range(3)})
    found = listed(SP.build("GER", layout, state, {}))
    by_search = {}
    entries = {e.key: e for ch in layout.chunks for e in ch.entries}
    for key, entry in entries.items():
        group = next(ch.group for ch in layout.chunks if entry in ch.entries)
        by_search.setdefault(group, []).append(key.split(":", 1)[1])
    assert found == by_search == {"category:first": ["twin"], "category:third": ["late"]}


# --- the own picture ----------------------------------------------------------------------------------


@pytest.fixture
def no_ledger(monkeypatch):
    monkeypatch.setattr(fog, "_published", {})


def test_928_looks_that_ask_together_build_the_picture_once(monkeypatch, no_ledger):
    observer = W.WorldObserver("GER", None)
    world = SimpleNamespace(date="1941.5.3.12")
    observer.world, observer._key = world, ("autosave.hoi4", 1.0)
    monkeypatch.setattr(observer, "refresh", lambda state: world)      # the save is read already
    built = []

    def slow(of, me, intel, layer):
        built.append(threading.get_ident())
        time.sleep(0.25)                                     # ten looks arrive while one builds
        return SimpleNamespace(industry_source="", industry={}, world=of)

    monkeypatch.setattr(W, "picture", slow)
    asked = GameState(country="GER", unknown_fields=["date"])
    gate = threading.Barrier(10)
    got = []

    def look():
        gate.wait()
        got.append(observer.picture(asked))

    threads = [threading.Thread(target=look) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(built) == 1                                   # before: ten builds
    assert len(got) == 10 and len({id(pic) for pic in got}) == 1
    observer._key = ("autosave.hoi4", 2.0)                   # the next save: its own picture
    assert observer.picture(asked) is not got[0] and len(built) == 2
    assert observer.picture(asked) is observer.picture(asked) and len(built) == 2


def test_928_an_observer_made_without_its_lock_still_builds(monkeypatch, no_ledger):
    """A copy or a stand-in that never ran __init__ (baked.held_observer copies one that did)."""
    bare = W.WorldObserver.__new__(W.WorldObserver)
    world = SimpleNamespace(date="1941.5.3.12")
    bare.me, bare.layer, bare._key = "GER", None, ("autosave.hoi4", 1.0)
    bare.refresh = lambda state: world
    monkeypatch.setattr(W, "picture", lambda of, me, intel, layer: SimpleNamespace(
        industry_source="", industry={}, world=of))
    asked = GameState(country="GER", unknown_fields=["date"])
    assert bare.picture(asked) is bare.picture(asked)


# --- you/training.md ----------------------------------------------------------------------------------


def test_928_the_training_page_reads_the_equipment_names_once_per_save(monkeypatch):
    scans = []
    real = sg._equipment_names_fast
    monkeypatch.setattr(sg, "_equipment_names_fast", lambda text, typed=False: (
        scans.append(len(text)), real(text, typed))[1])
    scan = savescan.SaveScan(full_save())
    first = training_view.queue(scan, "SWE")
    assert training_view.queue(scan, "SWE") == first and training_view.queue(scan, "GER") is not None
    assert len(scans) == 1                                   # before: one scan of the list per call
    assert training_view._equipment_names(scan) == (real(scan.text) or {})
    training_view.queue(savescan.SaveScan(full_save(date="1936.4.1.12")), "SWE")
    assert len(scans) == 2                                   # another save: its own names


# --- dlc/peace.md -------------------------------------------------------------------------------------

DEFINES = """NDefines = {
	NDiplomacy = {
		BASE_CONDITIONAL_PEACE_WARESCORE_RATIO = 0.7,
		BASE_CONDITIONAL_PEACE_MONTHS = 5,
		PEACE_SCORE_SCALE_FACTOR = 0.25, -- how much the score counts
	},
}
"""
DESIRES = """peace_ai_desires = {
	ger_takes_the_east = {
		peace_action_type = take_states
		enable = { ROOT = { tag = GER } FROM = { tag = SOV } }
		ai_desire = 50
	}
	take_our_cores = {
		peace_action_type = take_states
		enable = { is_core_of = ROOT }
		ai_desire = 100
	}
}
"""


@pytest.fixture
def rules_game(tmp_path):
    root = tmp_path / "rules game"
    (root / "common" / "defines").mkdir(parents=True)
    (root / "common" / "defines" / "00_defines.lua").write_text(DEFINES, encoding="utf-8")
    (root / peace.FOLDER).mkdir(parents=True)
    (root / peace.FOLDER / "desires.txt").write_text(DESIRES, encoding="utf-8")
    return root


def test_928_the_peace_page_reads_the_defines_once_per_index(rules_game, monkeypatch):
    index = SimpleNamespace(playset=Playset.from_paths(rules_game), tags=["GER", "SOV"])
    opened = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (
        opened.append(self.name) if self.suffix == ".lua" else None, real(self, *a, **k))[1])
    assert surrender.rules(index) == (0.7, 5) and surrender.rules(index) == (0.7, 5)
    assert opened == ["00_defines.lua"]                      # before: one read per answer
    first = peace.defines(index)
    assert first == {"PEACE_SCORE_SCALE_FACTOR": "0.25 (how much the score counts)"}
    first["PEACE_SCORE_SCALE_FACTOR"] = "changed by the caller"
    assert peace.defines(index) == {"PEACE_SCORE_SCALE_FACTOR": "0.25 (how much the score counts)"}
    assert opened == ["00_defines.lua"] * 2
    other = SimpleNamespace(playset=Playset.from_paths(rules_game))        # another index: its own read
    assert surrender.rules(other) == (0.7, 5) and len(opened) == 3
    assert surrender.rules(None) == (surrender.RATIO, surrender.MONTHS) and len(opened) == 3


def test_928_the_peace_page_searches_the_rules_for_tags_once_per_country(rules_game, monkeypatch):
    index = SimpleNamespace(playset=Playset.from_paths(rules_game), tags=["GER", "SOV"])
    searched = []
    real = peace._tags_in
    monkeypatch.setattr(peace, "_tags_in", lambda rule, known: (searched.append(rule.name),
                                                                real(rule, known))[1])
    first = peace.rules_summary(index, "GER")
    assert len(first["rules_naming_you"]) == 1 and "ger_takes_the_east" in first["rules_naming_you"][0]
    assert first["generic_desires"].startswith("1 desires that name no country")
    asked = len(searched)
    assert asked >= 2
    again = peace.rules_summary(index, "GER")
    assert again == first and again["rules_naming_you"] is not first["rules_naming_you"]
    assert len(searched) == asked                            # before: every rule searched again
    assert peace.rules_summary(index, "ENG")["rules_naming_you"] == [] and len(searched) > asked


# --- the wars section ---------------------------------------------------------------------------------


def at_war() -> tuple[WP.PublicWorld, dict[str, str]]:
    world = WP.PublicWorld(date="1941.5.3.12", owners={1: "GER", 2: "FRA", 3: "ENG", 4: "ITA"})
    for tag in ("GER", "FRA", "ENG", "ITA", "POL"):
        world.countries[tag] = WP.Country(tag)
    for first, second in (("GER", "FRA"), ("GER", "ENG"), ("ITA", "FRA"), ("ITA", "ENG"), ("GER", "POL")):
        world.relations[("war_relation", first, second)] = "1939.9.1.12"
    return world, {"GER": "Germany", "FRA": "France", "ENG": "United Kingdom", "ITA": "Italy",
                   "POL": "Poland"}


def test_928_a_build_asks_for_a_countrys_name_once(monkeypatch):
    world, names = at_war()
    src = WF.Sources("GER", "ENG", names=names, public=world)
    asked = []
    real = WP.name
    monkeypatch.setattr(WP, "name", lambda of, known, tag: (asked.append(tag), real(of, known, tag))[1])
    assert [src.name("FRA") for _ in range(3)] == ["France (FRA)"] * 3
    assert src.name("ITA") == "Italy (ITA)" and asked == ["FRA", "ITA"]       # before: four asks
    later, _ = at_war()
    later.countries["FRA"].cosmetic_tag = "VIC"
    src.public = later                                       # another public world: asked again
    assert src.name("FRA") == real(later, names, "FRA") and asked == ["FRA", "ITA", "FRA"]
    assert WF.Sources("GER", "ENG", names=names).name("FRA") == "France (FRA)"   # no save: the names


def test_928_a_build_asks_whether_a_country_lives_once(monkeypatch):
    world, names = at_war()
    src = WF.Sources("GER", "ENG", names=names, public=world)
    asked = []
    real = WP.PublicWorld.alive
    monkeypatch.setattr(WP.PublicWorld, "alive", lambda self, tag: (asked.append(tag), real(self, tag))[1])
    pairs = WF._war_pairs(src)
    # Poland owns nothing: its war is not listed
    assert sorted(pairs) == [("ENG", "GER"), ("ENG", "ITA"), ("FRA", "GER"), ("FRA", "ITA")]
    assert sorted(asked) == ["ENG", "FRA", "GER", "ITA", "POL"]            # before: ten asks
    assert src.alive() == ["ENG", "FRA", "GER", "ITA"] and len(asked) == 5
    assert WF.war_groups(pairs) == WF.war_groups(WF._war_pairs(src)) and len(asked) == 5


# --- the writes ---------------------------------------------------------------------------------------


def tree_reads(game, monkeypatch) -> list[str]:
    """The names of the tree's files as they are read back from now on."""
    seen: list[str] = []
    real = Path.read_bytes

    def counting(self):
        if game["out"] in self.parents:
            seen.append(self.name)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", counting)
    return seen


def test_928_a_log_pass_does_not_read_back_the_pages_it_rewrites(game, monkeypatch):
    world, _ = build(game)
    world.refresh()
    with game["log"].open("a", encoding="utf-8") as handle:
        handle.write(log_lines("1936.04.03", focus="SWE_build_the_fleet"))
    seen = tree_reads(game, monkeypatch)
    report = world.refresh()
    assert report.written >= 3 and "SWE_build_the_fleet" in read(game, "you/now.md")
    assert seen == []                                        # before: every rewritten page, read first
    stamp = (game["out"] / "world/treaties.md").stat().st_mtime_ns
    world.refresh()                                          # nothing new: nothing written or read
    assert seen == [] and (game["out"] / "world/treaties.md").stat().st_mtime_ns == stamp


def test_928_a_file_the_tree_does_not_know_is_read_back_and_left_alone_if_equal(game, monkeypatch):
    build(game)
    text = read(game, "you/now.md")
    stamp = (game["out"] / "you/now.md").stat().st_mtime_ns
    other = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                         game_dir=game["root"], layer=game["layer"])       # the same folder, a new object
    seen = tree_reads(game, monkeypatch)
    assert other._put("you/now.md", text) is False and seen == ["now.md"]
    assert (game["out"] / "you/now.md").stat().st_mtime_ns == stamp
    assert other._put("you/now.md", text) is False and seen == ["now.md"]       # known now: left alone
    assert other._put("you/now.md", text + "more\n") is True and seen == ["now.md"]        # another: written
    assert read(game, "you/now.md") == text + "more\n"
    (game["out"] / "you/now.md").unlink()                    # taken away behind its back
    assert other._put("you/now.md", text + "more\n") is True and read(game, "you/now.md") == text + "more\n"
    assert WF.write_atomic(game["out"] / "you/now.md", text + "more\n") is False       # as before
    assert WF.write_atomic(game["out"] / "you/now.md", text + "more\n", differs=True) is True


def test_928_the_left_over_parts_are_the_ones_a_walk_of_the_folder_finds(tmp_path):
    out = tmp_path / "world"
    for rel in ("you/now.md", "dlc/mio.md", "dlc/mio-2.md", "dlc/mio-3.md", "dlc/deep/x.md",
                "dlc/deep/x-2.md", "you/brief-2.md", "notes-2.txt", "odd-2.md/inner.md", "odd.md"):
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text("x", encoding="utf-8")
    texts = dict.fromkeys(("you/now.md", "dlc/mio.md", "dlc/mio-2.md", "dlc/deep/x.md", "odd.md"), "x")

    def by_rglob(folder, known):                             # the listing before
        gone = []
        for p in Path(folder).rglob("*.md"):
            rel = str(p.relative_to(folder)).replace("\\", "/")
            m = WF._PART.match(rel)
            if m and rel not in known and f"{m.group('stem')}.md" in known:
                gone.append(rel)
        return gone

    assert sorted(WF._orphan_parts(out, texts)) == sorted(by_rglob(out, texts)) == [
        "dlc/deep/x-2.md", "dlc/mio-3.md", "odd-2.md"]
    assert WF._orphan_parts(str(out) + "/", texts) == WF._orphan_parts(out, texts)
    assert WF._orphan_parts(tmp_path / "no such folder", texts) == []
