"""#810: a strategic redeployment the game refuses marks its province, and the intent's later
redeployments and hold re-orders go to another quiet province of the state; after
tactical.RETARGETS refused provinces they go as marches (#660). Live (#734, #798): 405 of 489
redeployments were taken, 131 of 194 of the marches #660 sent instead. Fakes only: the layer,
transport and desk of test_530, the division source of test_733."""

from __future__ import annotations

from hoi4_harness import front_intent
from hoi4_harness.micro import tactical
from test_530_front_intent import MOVE_RVA, REDEPLOY_RVA, Layer, Transport, decode, div, rows
from test_733_micro_hold import Picture, desk_with, hour_of


class Refuses(Transport):
    """A command DLL whose game refuses a strategic redeployment into the provinces in ``bad``
    (a battle started there after the save) and every order of the unit ids in ``guard``."""

    def __init__(self, bad=()):
        super().__init__()
        self.bad = set(bad)

    def send(self, message):
        self.sent.append(message)
        got = decode(message)
        refused = (got["ctor"] == REDEPLOY_RVA and got["province"] in self.bad) \
            or got["unit_id"] in self.guard
        self._acks.append(f"LLMB|v5|dll|ack|seq={got['seq']}|ctor=0x{got['ctor']:x}|"
                          f"posted={0 if refused else 1}|guard={1 if refused else 0}|us=40")


def sent(t):
    return [(decode(m)["unit_id"], "move" if decode(m)["ctor"] == MOVE_RVA else "redeploy",
             decode(m)["province"]) for m in t.sent]


START = "1942.7.19.0"


def started(tmp_path, t, divisions, battles=()):
    pic = Picture(divisions, START, battles=battles)
    desk, clock = desk_with(tmp_path, pic, t)
    clock["hour"] = hour_of(START)
    return desk, clock, pic


def test_810_a_b_the_next_redeployment_goes_to_another_quiet_province_and_the_pass_stops_there(tmp_path):
    t = Refuses(bad={30})
    desk, clock, _ = started(tmp_path, t, [div(k, 10, org=60 + k) for k in (1, 2, 3)], battles={32})
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 3})   # 1 and 3 do not touch
    desk.tick()
    # (b) the strongest is refused at 30; the other two of the pass were aimed there too: not posted
    assert sent(t) == [(3, "redeploy", 30)]
    (away,) = rows(tmp_path, "aimed away")
    assert away["waiting"] == 2 and away["province"] == 30
    (refused,) = rows(tmp_path, "refused by the game")
    assert "CStrategicRedeploymentCommand to another province of state 3" in refused["then"]
    assert desk.book.at(1).refused_at == [30]
    clock["hour"] += 1
    desk.tick()
    # (a) the next hour: all three as redeployments, to 31 (30 refused, 32 has a battle in the save)
    assert sent(t)[1:] == [(2, "redeploy", 31), (1, "redeploy", 31), (3, "redeploy", 31)]
    posted = rows(tmp_path, "posted")
    assert len(posted) == 3 and all(r["command"] == "CStrategicRedeploymentCommand" for r in posted)
    assert all("refused a strategic redeployment to province 30" in r["reason"] for r in posted)
    assert desk.book.at(1).status == "done"


def test_810_c_after_the_retargets_the_intent_marches_and_max_tries_still_bounds_it():
    layer = Layer()
    divs = [div(1, 10)]
    assert tactical.aim(divs, 3, layer, tactical.REDEPLOY, refused=[30])[:2] == (31, tactical.REDEPLOY)
    assert tactical.aim(divs, 3, layer, tactical.REDEPLOY, battles={31}, refused=[30])[:2] == \
        (32, tactical.REDEPLOY)
    province, kind, note = tactical.aim(divs, 3, layer, tactical.REDEPLOY, refused=[30, 31])
    assert (province, kind) == (30, tactical.MOVE) and tactical.RETARGETS == 2
    assert "refused strategic redeployments to provinces 30, 31" in note
    # a march is not touched by refusals: its check does not test battles
    assert tactical.aim(divs, 2, layer, tactical.MOVE, refused=[20]) == (20, tactical.MOVE, "")


def test_810_c_on_the_desk_one_division_tries_two_provinces_then_marches_within_max_tries(tmp_path):
    t = Refuses(bad={30, 31, 32})
    t.guard = {1}                                    # and its march is refused as well
    desk, clock, _ = started(tmp_path, t, [div(1, 10)])
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    for _ in range(6):
        desk.tick()
        clock["hour"] += 1
    assert sent(t) == [(1, "redeploy", 30), (1, "redeploy", 31), (1, "move", 30)]
    assert len(t.sent) == tactical.MAX_TRIES
    (done,) = rows(tmp_path, "done")
    assert done["short"] == 1


def test_810_d_e_the_hold_avoids_a_refused_province_and_refused_at_survives_a_restart(tmp_path):
    t = Refuses(bad={32})
    desk, clock, pic = started(tmp_path, t, [div(1, 10, org=90), div(9, 30), div(8, 32)],
                               battles={30})
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    desk.tick()                                      # to 32 (30 has a battle): refused
    clock["hour"] += 1
    desk.tick()                                      # to 31: taken
    assert sent(t) == [(1, "redeploy", 32), (1, "redeploy", 31)]
    # (e) kept across a restart
    assert front_intent.Book(tmp_path).at(1).refused_at == [32]
    # (d) three days on the AI has taken it back to state 1: the hold sends it to 31, not 32
    pic.divisions, pic.date = [div(1, 11), div(9, 30), div(8, 32)], "1942.7.22.0"
    clock["hour"] = hour_of("1942.7.22.0")
    desk.tick()
    (back,) = rows(tmp_path, "re-ordered")
    assert back["command"] == "CStrategicRedeploymentCommand" and back["province"] == 31


def test_810_d_a_refused_hold_redeployment_marks_its_province(tmp_path):
    t = Transport()
    desk, clock, pic = started(tmp_path, t, [div(1, 10, org=90)])
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    desk.tick()
    assert sent(t) == [(1, "redeploy", 30)]
    t.__class__ = Refuses
    t.bad = {30}                                     # a battle there by the time of the hold
    pic.divisions, pic.date = [div(1, 11)], "1942.7.22.0"
    clock["hour"] = hour_of("1942.7.22.0")
    desk.tick()
    (refused,) = rows(tmp_path, "re-order refused")
    assert refused["province"] == 30 and desk.book.at(1).refused_at == [30]
    pic.date = "1942.7.24.1"
    clock["hour"] = hour_of("1942.7.24.1")
    desk.tick()
    (back,) = rows(tmp_path, "re-ordered")
    assert back["province"] == 31
