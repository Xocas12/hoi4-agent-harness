"""#1154: in KaiserreduX no start answers reached the launch files. Two costs, both here.

The scan: a helper's desk ranks its start questions behind ``steer_patch._event_scan`` (which
countries each event's text names), and every process parsed every event file of the playset for
it: about 13 s of CPU for KaiserreduX's 301 files in each helper. The scan is now kept by file (and
by the playset's tags) in the generated-files cache. Its answer is what it was, id for id and in
the same order.

The wait: play-ai launched 6 s after the last helper was ready, and a KaiserreduX helper's first
answer comes about 20 s after its chat opens (P9). play-ai now waits up to
start_answers.WAIT_S for every country's first answer, still launching at 6 s when each has one,
says so when it waits longer, and never makes answers up for a country that has none.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import gencache, steer_patch
from hoi4_harness.event_steer import EDGES, _Doc
from hoi4_harness.identifiers import IdentifierIndex, Playset

HERE = Path(__file__).resolve().parent
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"

A_EVENTS = """add_namespace = aaa
country_event = {
	id = aaa.1
	trigger = { tag = SWE }
	option = { name = aaa.1.a FIN = { add_political_power = 1 } }
	option = { name = aaa.1.b }
}
country_event = {
	id = aaa.2
	option = { name = aaa.2.a GER = { country_event = aaa.1 } }
	option = { name = aaa.2.b }
}
news_event = {
	id = aaa.3
	option = { name = aaa.3.a XXX = { add_political_power = 1 } }
	option = { name = aaa.3.b }
}
country_event = {
	id = aaa.1
	option = { name = aaa.1.c GER = { add_political_power = 1 } }
	option = { name = aaa.1.d }
}
"""
B_EVENTS = """add_namespace = bbb
country_event = {
	id = aaa.2
	option = { name = bbb.0.a SWE = { add_political_power = 1 } }
	option = { name = bbb.0.b }
}
country_event = {
	id = bbb.1
	option = { name = bbb.1.a }
	option = { name = bbb.1.b }
}
"""


@pytest.fixture
def own_cache(tmp_path, monkeypatch):
    folder = tmp_path / "gencache"
    monkeypatch.setenv(gencache.ENV_DIR, str(folder))
    monkeypatch.delenv(gencache.ENV_OFF, raising=False)
    return folder


@pytest.fixture
def mod(tmp_path) -> Path:
    folder = tmp_path / "mod"
    shutil.copytree(FIXTURE_MOD, folder)
    (folder / "events").mkdir(exist_ok=True)
    (folder / "events" / "a_events.txt").write_text(A_EVENTS, encoding="utf-8")
    (folder / "events" / "b_events.txt").write_text(B_EVENTS, encoding="utf-8")
    return folder


def _index(mod: Path):
    return IdentifierIndex.build(Playset.from_paths(GAME, [mod]))


def _before_1154(index, catalog) -> dict[str, frozenset[str]]:
    """steer_patch._event_scan as it was (without its per-process memory)."""
    tags = {str(t).upper() for t in getattr(index, "tags", ()) or ()}
    files = steer_patch.source_files(index, "event")
    out: dict[str, frozenset[str]] = {}
    for rel in catalog.files("event"):
        try:
            text = steer_patch.read_text(files[rel])
        except (KeyError, OSError, UnicodeDecodeError):
            continue
        doc = _Doc(text, strict=EDGES)
        for key, a, b in steer_patch._children(doc, 0, len(text)):
            if key in steer_patch.EVENT_KINDS and (event := doc.value(a + 1, b, "id")):
                out[event] = frozenset(m.group(1) for m in steer_patch._TAG3.finditer(text, a, b)
                                       if m.group(1) in tags)
    return out


@pytest.fixture
def reads(monkeypatch):
    """The event files the scan opens (the catalog's own reads are done before it counts)."""
    opened: list[str] = []
    real = steer_patch.read_text

    def counting(path):
        opened.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(steer_patch, "read_text", counting)
    return opened


def _scan(mod: Path, reads: list[str] | None = None):
    """The scan as a new process finds it: a new index, a new catalog, no bundle in memory."""
    gencache.flush()
    gencache._BUNDLES.clear()
    index = _index(mod)
    catalog = steer_patch.build(index)
    if reads is not None:
        reads.clear()
    return index, catalog, steer_patch._event_scan(index, catalog)


def test_1154_the_scan_is_what_it_was_id_for_id_and_in_its_order(mod, own_cache, monkeypatch):
    index, catalog, cold = _scan(mod)
    old = _before_1154(index, catalog)
    assert {"aaa.1", "aaa.2", "aaa.3", "bbb.1"} <= set(old)
    assert old["aaa.1"] == {"GER"}                 # the id's later block stands
    assert old["aaa.2"] == {"SWE"}                 # the later file's stands
    assert old["aaa.3"] == frozenset()             # XXX is no country of the playset
    assert list(cold.items()) == list(old.items())
    _, _, warm = _scan(mod)
    assert list(warm.items()) == list(old.items())
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    _, _, off = _scan(mod)
    assert list(off.items()) == list(old.items())


def test_1154_a_second_process_opens_no_event_file_for_the_scan(mod, own_cache, reads):
    _, catalog, first = _scan(mod, reads)
    event_files = sorted(Path(rel).name for rel in catalog.files("event"))
    assert len(event_files) >= 2 and sorted(reads) == event_files      # each one once
    _, _, again = _scan(mod, reads)
    assert reads == [] and again == first


def test_1154_with_the_cache_off_every_process_reads_them_as_before(mod, own_cache, reads, monkeypatch):
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    _, catalog, _ = _scan(mod, reads)
    assert len(reads) == len(catalog.files("event"))
    _scan(mod, reads)
    assert len(reads) == len(catalog.files("event"))


def test_1154_a_changed_event_file_is_scanned_again_and_no_other(mod, own_cache, reads):
    _, _, before = _scan(mod, reads)
    assert before["bbb.1"] == frozenset()
    path = mod / "events" / "b_events.txt"
    path.write_text(B_EVENTS.replace("option = { name = bbb.1.a }",
                                     "option = { name = bbb.1.a FIN = { add_political_power = 1 } }"),
                    encoding="utf-8")
    _, _, after = _scan(mod, reads)
    assert reads == ["b_events.txt"]
    assert after["bbb.1"] == {"FIN"}
    assert {k: v for k, v in after.items() if k != "bbb.1"} == {k: v for k, v in before.items()
                                                                if k != "bbb.1"}


def test_1154_a_playset_with_other_countries_is_never_served_this_one_s_tags(mod, own_cache, reads):
    _, _, full = _scan(mod)
    assert full["aaa.1"] == {"GER"} and full["aaa.2"] == {"SWE"}
    gencache.flush()
    gencache._BUNDLES.clear()
    index = _index(mod)
    catalog = steer_patch.build(index)
    fewer = SimpleNamespace(tags=[t for t in index.tags if t != "GER"], playset=index.playset)
    reads.clear()
    catalog._tags.pop("#events", None)
    got = steer_patch._event_scan(fewer, catalog)
    assert got["aaa.1"] == frozenset() and got["aaa.2"] == {"SWE"}
    assert len(reads) == len(catalog.files("event"))      # read again: another set of tags


def test_1154_a_file_that_cannot_be_read_is_left_out_and_not_kept(mod, own_cache, monkeypatch):
    index = _index(mod)
    catalog = steer_patch.build(index)
    real = steer_patch.read_text

    def refusing(path):
        if Path(path).name == "a_events.txt":
            raise OSError("held by another program")
        return real(path)

    monkeypatch.setattr(steer_patch, "read_text", refusing)
    partial = steer_patch._event_scan(index, catalog)
    assert "bbb.1" in partial and "aaa.3" not in partial
    monkeypatch.setattr(steer_patch, "read_text", real)
    _, _, whole = _scan(mod)
    assert "aaa.3" in whole                        # the failure was not kept as the file's answer


# --- the wait before the launch (start_answers.collect) -------------------------------------------

from hoi4_harness import start_answers  # noqa: E402


def _ticking():
    now = [0.0]

    def clock():
        return now[0]

    def sleep(s):
        now[0] += s
    return now, clock, sleep


def test_1154_a_country_still_on_its_first_answer_is_waited_for_past_the_old_6_s(tmp_path):
    # KaiserreduX in P9: the last helper's first answer came about 20 s after its chat opened
    ger, rus = tmp_path / "ger", tmp_path / "rus"
    start_answers.record(ger, [(2, 101, 4)], {"ger.2": 1}, done=True, settled=True)
    start_answers.record(rus)                                        # asked, nothing back yet
    now, clock, sleep = _ticking()
    said: list[str] = []
    real_sleep = sleep

    def answering_sleep(s):
        real_sleep(s)
        if now[0] >= 14.0 and not start_answers._read(rus / start_answers.FILE).get("settled"):
            start_answers.record(rus, [(2, 205, 1)], {"rus.7": 0}, settled=True)

    bodies, waited = start_answers.collect({"GER": ger, "RUS": rus}, clock=clock,
                                           sleep=answering_sleep, say=said.append)
    assert 14.0 <= waited < 15.0                                    # its first answer, not the cap
    assert bodies["RUS"]["events"] == {"rus.7": 0}
    assert said == ["start answers: RUS still answering the start questions; the game starts in "
                    "at most 19 s, then the rest go live"]


def test_1154_every_country_with_an_answer_launches_at_the_old_6_s(tmp_path):
    ger, fra = tmp_path / "ger", tmp_path / "fra"
    start_answers.record(ger, [(2, 101, 4)], {"ger.2": 1}, settled=True)   # 1 of 3 back
    start_answers.record(fra, [(2, 301, 2)], {"fra.1": 1}, settled=True)
    now, clock, sleep = _ticking()
    said: list[str] = []
    _, waited = start_answers.collect({"GER": ger, "FRA": fra}, clock=clock, sleep=sleep,
                                      say=said.append)
    assert start_answers.SHORT_S <= waited < start_answers.SHORT_S + 0.5 and said == []


def test_1154_the_wait_is_bounded_and_the_launch_goes_ahead_without_canned_answers(tmp_path):
    mod, rus = tmp_path / "mod", tmp_path / "rus"
    start_answers.record(rus)                                         # never answers
    now, clock, sleep = _ticking()
    said: list[str] = []
    line = start_answers.compile_for_launch(mod, {"RUS": rus}, clock=clock, sleep=sleep,
                                            say=said.append)
    assert now[0] == start_answers.WAIT_S == 25.0
    assert "RUS 0 events (not done: the rest go live)" in line
    assert not (mod / start_answers.effect_file("RUS")).exists()     # nothing made up for it
    assert len(said) == 1 and "the rest go live" in said[0]


def test_1154_the_desk_counts_each_settled_start_question(tmp_path):
    run = tmp_path / "ger"
    start_answers.record(run)
    assert start_answers._read(run / start_answers.FILE)["settled"] == 0
    start_answers.record(run, [], {}, settled=True)                   # a question that failed
    start_answers.record(run, [(2, 1, 1)], {"e.1": 0}, done=True, settled=True)
    body = start_answers._read(run / start_answers.FILE)
    assert body["settled"] == 2 and body["done"] is True
