"""#798: an arm with the hold off. After 3 seeds of the #734 benchmark, micro did worse than
steering alone. One reading is a tug of war (the hold orders back divisions the game's AI keeps
taking), the other that the orders hurt by themselves; ``nohold=micro`` tells them apart. Fakes
only: the layer, transport and desk of test_530, the fake rig of test_572."""

from __future__ import annotations

from hoi4_harness import bench_live as BL
from hoi4_harness import cli, control_profile
from test_530_front_intent import div, rows
from test_733_micro_hold import given, hour_of
from test_734_bench_micro import run


def test_798_the_profile_option_gives_the_nohold_route_word_and_reads_back(tmp_path):
    p = control_profile.parse("general,strategy=ai,micro=command,nohold=micro")
    assert p.nohold and "fronts-nohold" in p.route_words() and "fronts" not in p.route_words()
    assert control_profile.parse(p.text()).nohold
    control_profile.save(tmp_path, p)
    assert control_profile.load_file(tmp_path / control_profile.FILE_NAME).nohold
    plain = control_profile.parse("general,strategy=ai,micro=command")
    assert not plain.nohold and "fronts" in plain.route_words()
    # the --command-route word folds into a profile the same way
    folded = control_profile.resolve(control="general,strategy=ai", command_route="fronts-nohold",
                                     environ={})
    assert folded.nohold and folded.levels["micro"] == control_profile.COMMAND
    assert cli.FRONT_ROUTES["fronts-nohold"] is True          # paired: the steering goes too


def test_798_a_desk_whose_route_has_no_hold_never_orders_a_division_back(tmp_path):
    desk, clock, pic, t = given(tmp_path)
    desk.controller.hold_hours = 0          # what FrontDesk does for a route with hold = False
    assert not desk.holding(clock["hour"])
    pic.divisions, pic.date = [div(1, 10), div(2, 10), div(3, 10)], "1942.7.21.6"
    clock["hour"] = hour_of("1942.7.21.6")
    desk.tick()
    assert not rows(tmp_path, "re-ordered") and len(t.sent) == 3


def test_798_the_front_desk_reads_hold_off_from_its_command_route(tmp_path):
    from hoi4_harness import front_intent
    from test_530_front_intent import Transport, route

    command = route(Transport())
    command.hold = False
    desk = front_intent.FrontDesk("GER", tmp_path, deliver=lambda order: None, command=command)
    assert desk.controller.hold_hours == 0
    other = front_intent.FrontDesk("GER", tmp_path / "b", deliver=lambda order: None,
                                   command=route(Transport()))
    assert other.controller.hold_hours > 0


def test_798_bench_live_has_the_micro_free_arm_and_pairs_it(tmp_path):
    row, rig, _, _ = run(tmp_path, "micro_free")
    assert row["status"] == "ok"
    a = rig.argv
    assert a[a.index("--control") + 1] == "general,strategy=ai,micro=command,nohold=micro"
    rows_ = [{"key": "k", "arm": arm, "seed": s, "status": "ok", "commit": "c", "run": f"k-{arm}-s{s}",
              "start": {"controlled_provinces": 100}, "end": {"controlled_provinces": 100 + d}}
             for s, arm, d in ((1, "micro", 1), (1, "micro_free", 5), (1, "steer", 3), (1, "plain", 0),
                               (2, "micro", 2), (2, "micro_free", 6), (2, "steer", 1), (2, "plain", 1))]
    text = BL.report(rows_)
    assert "| micro_free - micro | micro_free - steer | micro_free - plain |" in text
    line = [x for x in text.splitlines() if x.startswith("| controlled_provinces |")][-1]
    assert "+4.0 (n=2, 2/0/0)" in line
