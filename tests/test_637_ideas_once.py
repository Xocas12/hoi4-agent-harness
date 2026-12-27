"""#637: the ideas catalogue (every national spirit, law and dynamic modifier of the playset) is
read once per version of its files.

A world tree build asked for it on every pass, a log-only pass included, and each time read
and parsed every file under common/ideas and common/dynamic_modifiers: 3.5 s of CPU offline,
and most of a live responder's main thread while a log pass ran (sampled in a three-country
session).

#1005: when the catalogue is read again (a file changed, or the playset has another), each file
that is as it was comes from the generated-files cache, so only the others are opened."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import gencache
from hoi4_harness import spirits as SP
from hoi4_harness import world_public as WP

IDEAS = """ideas = {
\tcountry = {
\t\tGER_mefo_bills = {
\t\t\tmodifier = {
\t\t\t\tconsumer_goods_factor = 0.05
\t\t\t\tgenerate_wargoal_tension = -0.25
\t\t\t}
\t\t}
\t}
\teconomy = {
\t\tlaw = yes
\t\tcivilian_economy = { modifier = { consumer_goods_factor = 0.35 } }
\t}
}
"""

DYNAMIC = """GER_plan_dynamic_modifier = {
\tenable = { always = yes }
\tproduction_factory_efficiency_gain_factor = GER_a
}
"""


class _Counted(type(Path())):
    """A file that counts how often its text is read."""
    reads: list = []

    def read_text(self, *args, **kwargs):
        type(self).reads.append(self.name)
        return super().read_text(*args, **kwargs)


@pytest.fixture
def catalogue(tmp_path, monkeypatch):
    ideas, dynamic = _Counted(tmp_path / "ideas.txt"), _Counted(tmp_path / "dyn.txt")
    ideas.write_text(IDEAS, encoding="utf-8")
    dynamic.write_text(DYNAMIC, encoding="utf-8")
    files = {"common/ideas": [ideas], "common/dynamic_modifiers": [dynamic]}
    index = SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, *a: files.get(folder, [])))
    monkeypatch.setattr(_Counted, "reads", [])
    monkeypatch.setattr(SP, "_IDEAS_HELD", None, raising=False)
    monkeypatch.delenv(gencache.ENV_OFF, raising=False)      # the cache on, with a folder of its own
    monkeypatch.setenv(gencache.ENV_DIR, str(tmp_path / "cache"))
    return SimpleNamespace(index=index, reads=_Counted.reads, ideas=ideas, dynamic=dynamic, files=files)


def test_637_the_ideas_files_are_read_once_however_many_passes_ask_for_them(catalogue):
    first = SP._ideas(catalogue.index)
    assert sorted(first) == ["GER_mefo_bills", "GER_plan_dynamic_modifier", "civilian_economy"]
    for _ in range(4):                                   # four more passes of the tree
        assert SP._ideas(catalogue.index) == first
        assert SP.Spirits(catalogue.index).ideas == first
        assert WP.idea_tension(catalogue.index, ["GER_mefo_bills"]) == {
            "generate_wargoal_tension": [("GER_mefo_bills", -0.25)]}
    assert catalogue.reads == ["ideas.txt", "dyn.txt"]


def test_637_an_ideas_file_that_changed_is_read_again(catalogue):
    before = SP._ideas(catalogue.index)
    assert "GER_new_spirit" not in before
    stat = catalogue.ideas.stat()
    catalogue.ideas.write_text(IDEAS.replace("GER_mefo_bills", "GER_new_spirit"), encoding="utf-8")
    os.utime(catalogue.ideas, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    after = SP._ideas(catalogue.index)
    assert "GER_new_spirit" in after and "GER_mefo_bills" not in after
    assert catalogue.reads == ["ideas.txt", "dyn.txt", "ideas.txt"]     # #1005: and no other file
    assert SP._ideas(catalogue.index) == after and len(catalogue.reads) == 3


def test_637_with_the_generated_files_cache_off_a_changed_catalogue_is_read_whole(catalogue, monkeypatch):
    monkeypatch.setenv(gencache.ENV_OFF, "0")
    SP._ideas(catalogue.index)
    stat = catalogue.ideas.stat()
    catalogue.ideas.write_text(IDEAS.replace("GER_mefo_bills", "GER_new_spirit"), encoding="utf-8")
    os.utime(catalogue.ideas, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    assert "GER_new_spirit" in SP._ideas(catalogue.index)
    assert catalogue.reads == ["ideas.txt", "dyn.txt", "ideas.txt", "dyn.txt"]
    assert "GER_new_spirit" in SP._ideas(catalogue.index) and len(catalogue.reads) == 4


def test_637_a_playset_with_another_file_is_another_catalogue(catalogue, tmp_path):
    SP._ideas(catalogue.index)
    more = _Counted(tmp_path / "more.txt")
    more.write_text("ideas = {\n\tcountry = {\n\t\tGER_more = { modifier = { x = 1 } }\n\t}\n}\n",
                    encoding="utf-8")
    catalogue.files["common/ideas"] = [catalogue.ideas, more]
    assert "GER_more" in SP._ideas(catalogue.index)
    assert catalogue.reads == ["ideas.txt", "dyn.txt", "more.txt"]      # #1005: the new file only
    catalogue.files["common/ideas"] = [catalogue.ideas]
    assert "GER_more" not in SP._ideas(catalogue.index)


def test_637_what_one_caller_does_to_its_catalogue_stays_out_of_the_next_ones(catalogue):
    mine = SP._ideas(catalogue.index)
    mine.clear()
    mine["made_up"] = SP.Idea("made_up", "country", False, "")
    again = SP._ideas(catalogue.index)
    assert sorted(again) == ["GER_mefo_bills", "GER_plan_dynamic_modifier", "civilian_economy"]
    assert catalogue.reads == ["ideas.txt", "dyn.txt"]


def test_637_a_file_that_cannot_be_read_is_asked_for_again_once_it_can(catalogue):
    catalogue.dynamic.unlink()
    assert "GER_plan_dynamic_modifier" not in SP._ideas(catalogue.index)
    catalogue.dynamic.write_text(DYNAMIC, encoding="utf-8")
    assert "GER_plan_dynamic_modifier" in SP._ideas(catalogue.index)
    # the file that could not be read is tried twice; #1005: the other one is read once
    assert catalogue.reads == ["ideas.txt", "dyn.txt", "dyn.txt"]
    assert "GER_plan_dynamic_modifier" in SP._ideas(catalogue.index) and len(catalogue.reads) == 3
