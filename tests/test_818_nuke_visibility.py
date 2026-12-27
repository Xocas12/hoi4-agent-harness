"""#818: every LLM country learns where a nuclear bomb fell, who dropped it, whose state it was and
what it does; a bomb on its own country or an ally is urgent; its own bomb count is shown."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import nuclear
from hoi4_harness import perception as P
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.alerts import URGENT, WAKE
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


def test_818_a_bomb_elsewhere_still_wakes_every_llm_country():
    p = P.Perception(None, "GER")
    p.feed([DROP])
    got = p.take()
    assert [a.severity for a in got] == [WAKE]
    assert "USA dropped a nuclear bomb on Hiroshima (state 545), JAP's" in got[0].text


def test_818_a_bomb_on_an_ally_is_urgent():
    drop = nuclear.from_fields({"tag": "USA", "other": "JAP", "owner": "MAN", "kind": "36",
                                "state": "600", "detail": "Mukden"})
    assert nuclear.lane(drop, "GER", {"GER"}, lambda t: t in ("GER", "JAP")) == "urgent"
    assert nuclear.lane(drop, "GER", {"GER"}, lambda t: t == "GER") == "wake"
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
    assert [a.severity for a in p.take()] == [WAKE]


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
