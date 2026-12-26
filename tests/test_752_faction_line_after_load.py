"""#752 (rehearsal 10, leg 2): GER's line to faction:axis asking ROM, HUN and ITA to keep pressure
on the Soviets was refused, "faction:axis: no faction by that id". The factions file was the
earlier session's, so it was not read, and the save watch had not finished a pass. While no save
of the session has been read, the factions come from the save the session was loaded from."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

from hoi4_harness import world as W
from hoi4_harness.chat import ChatChannel, ChatLog, Factions, save_factions
from hoi4_harness.responder import Responder

SAVE = """HOI4txt
date="1941.9.14.20"
player="HAI"
faction={
\tid={ id=1 type=88 }
\ticon="GFX_faction_logo_axis"
\tideology=fascism
\tmembers={
\t\t"GER"
\t\t"ITA"
\t\t"HUN"
\t\t"ROM"
\t}
\ttemplate="faction_template_axis"
\trule_status={
\t\trules={
\t\t}
\t}
}
faction={
\tid={ id=8 type=88 }
\tname="Northern Defense Front"
\tideology=neutrality
\tmembers={
\t\t"SWE"
\t\t"FIN"
\t}
}
faction={
\tid={ id=9 type=88 }
\tmembers={
\t}
\ttemplate="faction_template_empty"
}
countries={
}
"""

LINE = ("Germany is holding the eastern line. Romania, Hungary and Italy: please keep pressure on "
        "the Soviets where you can.")


def test_752_a_text_saves_factions_are_scanned_with_the_ids_the_tree_writes():
    got = save_factions(SAVE.encode())
    assert got == {"axis": {"name": "axis", "members": ["GER", "ITA", "HUN", "ROM"]},
                   "northern_defense_front": {"name": "Northern Defense Front",
                                              "members": ["SWE", "FIN"]}}


class _Campaign:
    def __init__(self, day):
        self.day = day

    def loaded(self):
        return self.day

    def start_slack(self):
        return 2


def responder(tmp_path, home_file):
    saves = tmp_path / "save games"
    saves.mkdir(exist_ok=True)
    (saves / "R10_S4d_1941.hoi4").write_bytes(SAVE.encode())
    logged = []
    fake = SimpleNamespace(tag="GER", factions=Factions(home_file, since=time.time() + 5),
                           sight=SimpleNamespace(watch=SimpleNamespace(save_dir=saves)),
                           _log=logged.append)
    fake._start_factions = lambda: Responder._start_factions(fake)
    return fake, logged


def test_752_without_this_sessions_factions_file_the_start_saves_are_used(tmp_path, monkeypatch):
    home = tmp_path / "factions.json"
    Factions(home).write({"axis": {"name": "axis", "members": ["GER", "ITA"]}})
    os.utime(home, (time.time() - 3600, time.time() - 3600))      # the earlier session's
    fake, logged = responder(tmp_path, home)
    monkeypatch.setattr(W, "CAMPAIGN", _Campaign("1941-09-15"))
    members = Responder._faction_members(fake)
    assert members["faction:axis"] == ["GER", "ITA", "HUN", "ROM"]
    assert any("R10_S4d_1941.hoi4" in line for line in logged)


def test_752_the_line_to_the_axis_is_sent(tmp_path, monkeypatch):
    fake, _ = responder(tmp_path, tmp_path / "missing.json")
    monkeypatch.setattr(W, "CAMPAIGN", _Campaign("1941-09-15"))
    members = Responder._faction_members(fake)
    chat = ChatChannel(ChatLog(tmp_path / "chat.jsonl"), "GER")
    (result,) = chat.send_many("GER", [{"to": "faction:axis", "text": LINE}], None, "1942-06-10",
                               members)
    assert result.ok, getattr(result, "reason", "")


def test_752_a_save_of_another_day_is_not_the_start_save(tmp_path, monkeypatch):
    fake, _ = responder(tmp_path, tmp_path / "missing.json")
    monkeypatch.setattr(W, "CAMPAIGN", _Campaign("1942-07-19"))     # loaded from a later save
    assert Responder._faction_members(fake) == {}


def test_752_this_sessions_factions_file_is_used_once_written(tmp_path, monkeypatch):
    home = tmp_path / "factions.json"
    fake, _ = responder(tmp_path, home)
    fake.factions = Factions(home, since=time.time() - 60)
    Factions(home).write({"axis": {"name": "axis", "members": ["GER", "BUL"]}})
    monkeypatch.setattr(W, "CAMPAIGN", _Campaign("1941-09-15"))
    assert Responder._faction_members(fake) == {"faction:axis": ["BUL", "GER"]}
