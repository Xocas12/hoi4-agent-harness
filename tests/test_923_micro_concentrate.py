"""#923: micro concentrates force in a sector. The #869 rig probes found the game's AI fights a
division that arrives near its front where it stands (7 of 10 marched divisions 1 to 3
provinces from the destination after 21 days, 1 of 10 in it), so ``conc=micro`` makes the hold
pass leave a division within SECTOR_STEPS provinces of the destination alone, outcomes counts
``within_2`` beside ``arrived``, and the bench scores ground won in the run's own sector. Fakes
only: the layer, transport and desk of test_530, the fake rig of test_734."""

from __future__ import annotations

import json

from hoi4_harness import bench_live as BL
from hoi4_harness import cli, control_profile, front_intent
from hoi4_harness.micro import tactical
from test_530_front_intent import Layer, Transport, div, route, rows
from test_733_micro_hold import given, hour_of
from test_734_bench_micro import run


def test_923_near_state_counts_province_borders():
    layer = Layer()                     # states 1..4 in a row; 12 borders 20, 22 borders 30
    assert tactical.near_state(layer, 20, 2, 0)                      # in the state
    assert tactical.near_state(layer, 12, 2, 1) and not tactical.near_state(layer, 11, 2, 1)
    assert tactical.near_state(layer, 11, 2, 2) and not tactical.near_state(layer, 10, 2, 2)
    assert tactical.near_state(layer, 30, 2, 2)
    assert not tactical.near_state(None, 20, 2, 2) and not tactical.near_state(layer, None, 2, 2)


def test_923_strays_in_the_sector_are_left_alone_only_with_conc():
    layer = Layer()
    intent = front_intent.Intent("i1", "move", 1, 2, 3, ordered=["1:51", "2:51", "3:51"],
                                 source=["1:51", "2:51", "3:51"])
    later = [div(1, 11), div(2, 10), div(3, 30)]        # 2, 3 and 1 provinces from state 2
    assert [d.key for d in tactical.strays(intent, later, layer)] == ["1:51", "2:51", "3:51"]
    assert [d.key for d in tactical.strays(intent, later, layer,
                                           sector_steps=tactical.SECTOR_STEPS)] == ["2:51"]
    # marching to a province in the sector counts too
    assert tactical.strays(intent, [div(2, 10)], layer, {"2:51": 12},
                           sector_steps=tactical.SECTOR_STEPS) == []


def test_923_outcomes_add_within_2_and_keep_arrived():
    layer = Layer()
    intent = front_intent.Intent("i1", "move", 1, 2, 3, ordered=["1:51", "2:51", "3:51"],
                                 source=["1:51", "2:51", "3:51"])
    got = tactical.outcomes(intent, [div(1, 20), div(2, 10), div(3, 30)], layer)
    assert (got["arrived"], got["within_2"]) == (1, 2)       # 30 is next to state 2; 10 is 3 away
    assert got["sent_back"] + got["on_the_way"] + got["arrived"] + got["gone"] == got["ordered"]


def test_923_the_hold_pass_with_conc_orders_back_only_what_left_the_sector(tmp_path):
    desk, clock, pic, t = given(tmp_path)
    desk.controller.sector_steps = tactical.SECTOR_STEPS   # what FrontDesk does for conc=micro
    pic.divisions, pic.date = [div(1, 11), div(2, 10), div(3, 30)], "1942.7.21.6"
    clock["hour"] = hour_of("1942.7.21.6")
    desk.tick()
    assert [r["division"] for r in rows(tmp_path, "re-ordered")] == ["2:51"]
    assert len(t.sent) == 4


def test_923_the_profile_option_gives_the_conc_route_word_and_the_desk_reads_it(tmp_path):
    p = control_profile.parse("general,strategy=ai,micro=command,conc=micro")
    assert p.conc and "fronts-conc" in p.route_words() and "fronts" not in p.route_words()
    assert control_profile.parse(p.text()).conc
    control_profile.save(tmp_path, p)
    assert control_profile.load_file(tmp_path / control_profile.FILE_NAME).conc
    folded = control_profile.resolve(control="general,strategy=ai", command_route="fronts-conc",
                                     environ={})
    assert folded.conc and folded.levels["micro"] == control_profile.COMMAND
    assert cli.FRONT_ROUTES["fronts-conc"] is True
    try:
        control_profile.parse("general,micro=command,conc=micro,nohold=micro")
    except control_profile.ControlError as exc:
        assert "name one" in str(exc)
    else:
        raise AssertionError("nohold and conc together were taken")
    command = route(Transport())
    command.sector = True
    desk = front_intent.FrontDesk("GER", tmp_path / "a", deliver=lambda order: None, command=command)
    assert desk.controller.sector_steps == tactical.SECTOR_STEPS
    other = front_intent.FrontDesk("GER", tmp_path / "b", deliver=lambda order: None,
                                   command=route(Transport()))
    assert other.controller.sector_steps == 0


def test_923_the_bench_reads_the_sector_and_scores_ground_in_it(tmp_path):
    layer = Layer()
    session = tmp_path / "session" / "play-hai-vs-ger" / "ger"
    session.mkdir(parents=True)
    session.joinpath("micro_decisions.jsonl").write_text("\n".join(json.dumps(r) for r in (
        {"what": "intent", "words": "move 4 division(s) from state 1 to state 2"},
        {"what": "posted", "words": "to state 4"},             # not an intent row
        {"what": "intent", "words": "hold state 3"})) + "\n", encoding="utf-8")
    assert BL.sector_of(tmp_path, "GER", layer) == [1, 2, 3]   # state 2 and its neighbours
    assert BL.sector_of(tmp_path / "none", "GER", layer) == []

    def row(arm, seed, s2, s4, sector):
        return {"key": "k", "arm": arm, "seed": seed, "status": "ok", "commit": "c",
                "run": f"k-{arm}-s{seed}", "sector": sector,
                "start": {"state_provinces": {"2": 1, "4": 3}},
                "end": {"state_provinces": {"2": s2, "4": s4}}}
    rows_ = [row("micro_conc", 1, 3, 0, [2]), row("plain", 1, 1, 3, []),
             row("micro_conc", 2, 2, 3, [2]), row("plain", 2, 0, 3, []),
             row("micro", 1, 2, 3, [2, 4]), row("micro", 2, 2, 3, [2, 4])]
    assert BL.metric(rows_[0], "sector_provinces") == 2.0     # state 4 is not in its sector
    assert BL.metric(rows_[1], "sector_provinces") is None    # plain: no sector of its own
    diffs, st = BL.paired(rows_, "micro_conc", "plain", "sector_provinces")
    assert diffs == [2.0, 2.0]                                # plain scored on micro_conc's sector
    assert "| micro_conc - micro | micro_conc - plain |" in BL.report(rows_)


def test_923_bench_live_has_the_micro_conc_arm(tmp_path):
    row, rig, _, _ = run(tmp_path, "micro_conc")
    assert row["status"] == "ok" and row["sector"] == []
    a = rig.argv
    assert a[a.index("--control") + 1] == "general,strategy=ai,micro=command,conc=micro"
    assert control_profile.parse(BL.ARM_CONTROL["micro_conc"][1]).conc
