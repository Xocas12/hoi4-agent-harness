"""#818: every LLM country learns where a nuclear bomb fell, who dropped it, whose state it was and
what it does; a bomb on its own country or an ally is urgent; its own bomb count is shown."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import nuclear
from hoi4_harness import perception as P
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.alerts import NOTE, URGENT, WAKE
from hoi4_harness.bridge_check import TELEMETRY_TRIGGERS
from hoi4_harness.world_news import parse

MOD = Path(__file__).parent.parent / "mod" / "llm_bridge" / "common"
ON_ACTIONS = MOD / "on_actions"
TELEMETRY = MOD / "scripted_effects" / "llm_bridge_telemetry.txt"

DROP = ("[x][1945.8.6.10]: LLMB|v5|evt|tag=USA|other=JAP|owner=JAP|kind=36|state=545"
        "|detail=Hiroshima|left=1")
OLD = "[x][1940.7.7.1]: LLMB|v5|evt|tag=HAI|kind=36|detail=nuke"


def _block(text: str, hook: str) -> str:
    return text.split(f"\t{hook} = {{")[1].split("\n\t}")[0]


def test_818_the_mod_line_names_dropper_state_owner_and_controller():
    text = (ON_ACTIONS / "llm_bridge_on_actions.txt").read_text(encoding="utf-8")
    block = _block(text, "on_nuke_drop")
    line = re.search(r'log = "(LLMB\|v5\|evt\|[^"]*)"', block).group(1)
    for part in ("tag=[ROOT.GetTag]", "other=[FROM.Controller.GetTag]", "owner=[FROM.Owner.GetTag]",
                 "kind=36", "state=[FROM.GetID]", "detail=[FROM.GetName]", "left=[?llmb_nk_left]"):
        assert part in line, part
    assert "llmb_nk_left = num_of_nukes" in block
    # extended, not duplicated: one kind=36 line in the whole mod
    every = "".join(p.read_text(encoding="utf-8") for p in ON_ACTIONS.glob("*.txt"))
    assert every.count("kind=36") == 1


def test_818_the_state_line_carries_the_own_bomb_count():
    text = TELEMETRY.read_text(encoding="utf-8")
    assert "set_variable = { llmb_nukes = num_of_nukes }" in text
    assert re.search(r'log = "LLMB\|v5\|state\|[^"]*\|nukes=\[\?llmb_nukes\]"', text)
    assert "num_of_nukes" in TELEMETRY_TRIGGERS


def test_818_a_bomb_on_the_country_itself_is_urgent_and_names_the_state():
    p = P.Perception(None, "JAP")
    p.feed([DROP])
    got = p.take()
    assert len(got) == 1
    alert = got[0]
    assert alert.severity == URGENT
    assert "USA dropped a nuclear bomb on Hiroshima (state 545), yours" in alert.text
    assert "war support" in alert.text
    assert "1 bomb" not in alert.text          # another country's stock is never shown


def test_818_a_bomb_elsewhere_still_reaches_every_llm_country():
    # #937: as a note (listed, not a wake) when it is between others; the text is the same.
    p = P.Perception(None, "GER")
    p.feed([DROP])
    assert p.take() == []                                    # no wake
    got = p.take(NOTE)
    assert [a.severity for a in got] == [NOTE]
    assert "USA dropped a nuclear bomb on Hiroshima (state 545), JAP's" in got[0].text


def test_818_a_bomb_on_an_ally_is_urgent():
    drop = nuclear.from_fields({"tag": "USA", "other": "JAP", "owner": "MAN", "kind": "36",
                                "state": "600", "detail": "Mukden"})
    assert nuclear.lane(drop, "GER", {"GER"}, lambda t: t in ("GER", "JAP")) == "urgent"
    assert nuclear.lane(drop, "GER", {"GER"}, lambda t: t == "GER") == "note"     # #937
    assert "owned by MAN, held by JAP" in nuclear.text(drop, "GER")


def test_818_the_dropper_reads_its_bombs_left():
    p = P.Perception(None, "USA")
    p.feed([DROP])
    text = p.take()[0].text
    assert text.startswith("you dropped a nuclear bomb on Hiroshima (state 545), JAP's")
    assert "you have 1 bomb left" in text


def test_818_every_country_gets_a_world_line_with_the_target():
    items = parse(DROP, "ITA")
    assert len(items) == 1
    assert items[0].text.startswith("USA dropped a nuclear bomb on Hiroshima (state 545), JAP's")
    assert set(items[0].tags) == {"USA", "JAP"}
    # two bombs on one day on two states are two items
    other = DROP.replace("state=545", "state=546").replace("Hiroshima", "Nagasaki")
    assert parse(other, "ITA")[0].key != items[0].key


def test_818_the_old_line_still_reads_as_a_drop_without_a_target():
    items = parse(OLD, "GER")
    assert items and items[0].text.startswith("HAI dropped a nuclear bomb")
    p = P.Perception(None, "GER")
    p.feed([OLD])
    assert [a.severity for a in p.take(NOTE)] == [NOTE]      # #937: HAI is neither ally nor enemy


def test_818_the_log_reader_feed_names_the_state(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("[x][1945.8.6.1]: LLMB|v5|state|date=1945.8.6|tag=ENG|pp=10|ai=1\n" + DROP + "\n",
                   encoding="utf-8")
    reader = LogTailAdapter(log, country="ENG")
    reader.poll()
    nukes = [e for e in reader.read_state().events if e.kind == "nuke_dropped"]
    assert nukes and "Hiroshima (state 545)" in nukes[0].text


def test_818_own_bombs_show_in_the_situation_once_there_are_any():
    p = P.Perception(None, "USA")
    p.feed(["[x][1945.8.1.1]: LLMB|v5|state|tag=USA|pp=100|nukes=0"])
    assert "nuclear bombs" not in p.situation_text("plan")
    p.feed(["[x][1945.8.2.1]: LLMB|v5|state|tag=USA|pp=100|nukes=2"])
    assert "nuclear bombs 2" in p.situation_text("plan")


def test_818_the_world_page_lists_who_has_dropped_and_own_stock():
    lines = ["[x][1945.8.5.1]: LLMB|v5|state|tag=SOV|nukes=3", DROP,
             DROP.replace("1945.8.6", "1945.8.9").replace("545", "546").replace("Hiroshima", "Nagasaki")]
    page = nuclear.page("SOV", lines)
    assert "3 nuclear bombs in stock" in page
    assert "- USA: 2 bombs dropped" in page
    assert "1945-08-09: USA dropped a nuclear bomb on Nagasaki (state 546), JAP's" in page
    assert "bomb left" not in page              # USA's stock stays fogged for SOV


# --- the running game: the old line, and the save's fallout -----------------------------------

SAVE = ('date="1940.7.10.12"\nstates={\n\t16={\n\t\tbuildings={\n\t\t}\n\t\towner="FRA"\n'
        '\t\tflags={\n\t\t}\n\t}\n'
        '\t42={\n\t\towner="GER"\n\t\tdynamic_modifier={\n\t\t\tmodifier="fallout_atomic"\n\t\t\tdays=360\n\t\t}\n'
        '\t\tflags={\n\t\t}\n\t}\n\t64={\n\t\towner="POL"\n\t\tcontroller="GER"\n\t\tdynamic_modifier={\n'
        '\t\t\tmodifier="fallout_atomic"\n\t\t}\n\t}\n}\nequipments={\n}\n')


def test_818_the_save_names_the_states_struck():
    assert nuclear.fallout_states(SAVE) == {42: ("GER", "GER"), 64: ("POL", "GER")}
    assert nuclear.fallout_states(SAVE.replace("fallout_atomic", "x")) == {}


class _Ctx:
    def __init__(self, tag, text, date="1940-07-10", path="a.hoi4", allies=()):
        self.tag, self.save_text, self.save_date, self.date = tag, text, date, date
        self.world = type("W", (), {"path": path})()
        self.picture = type("Pic", (), {"allies": set(allies)})()

    def state_name(self, sid):
        return {42: "Brandenburg", 64: "Lodz"}.get(sid, f"state {sid}")


def test_818_a_restarted_responder_is_told_of_a_bomb_on_it_from_the_save():
    from hoi4_harness import nuclear_page

    got = nuclear_page.detect(None, _Ctx("GER", SAVE))
    assert [a.severity for a in got] == [URGENT, URGENT]
    assert "a nuclear bomb hit Brandenburg (state 42), yours" in got[0].text
    # elsewhere: a wake; an ally's state: urgent
    other = nuclear_page.detect(None, _Ctx("ITA", SAVE, path="b.hoi4"))
    assert [a.severity for a in other] == [WAKE, WAKE]
    ally = nuclear_page.detect(None, _Ctx("ITA", SAVE, path="c.hoi4", allies=("POL",)))
    assert URGENT in [a.severity for a in ally]
    # the same save again: nothing new
    assert nuclear_page.detect(_Ctx("GER", SAVE), _Ctx("GER", SAVE)) == []


def test_818_the_old_line_from_an_enemy_is_urgent():
    p = P.Perception(None, "GER")
    p.feed(["[x][1940.7.1.1]: LLMB|v5|evt|tag=HAI|other=GER|kind=1", OLD.replace("HAI", "HAI")])
    nukes = [a for a in p.take() if a.kind == "nuke"]
    assert nukes and nukes[0].severity == URGENT
    assert "at war with you: it may have hit your land" in nukes[0].text
