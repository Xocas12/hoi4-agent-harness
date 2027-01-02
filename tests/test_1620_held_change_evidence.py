"""#1620 (U1599A line 1): SOV's hold on 185, 1896 and 2591 reached the units and no save showed it;
the records could not say what undid it. When a standing order ends as not taken or undone by
the AI, the log now has one line per unit: its save fields, the DLL filter's counts at the post
and now, and whether the unit was on the list before the post or how long after it."""

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import deskcmd
from test_1084_airnavy_route import save

ACK = "LLMB|v5|dll|ack|seq=1|posted=1|guard=0|filter=2|staged=0|classes=28|armed=1|held={}|" \
      "blocked={}|mixed=0|split=0|direct=0|sites=4|check=wrapper|lax=1|us=0|paused=0|speed=1"


class _Chan:
    def __init__(self):
        self.n = 0

    def class_tests_on(self):
        return True

    def post_wait(self, recipe, s):
        self.n += 1
        return SimpleNamespace(posted=True, refused=None, paused=True,
                               line=ACK.format(3, 100 + self.n))


def _route(texts, clock):
    ch, logged = _Chan(), []
    r = deskcmd.AirNavyRoute("GER", lambda order, rule=None: SimpleNamespace(ok=True),
                             lambda: ch, Path("x"), lambda: {"GER": 5}, None,
                             unproven=("air", "navy"), filtered=("air", "navy"),
                             keep_every_s=0, log=logged.append)
    it = iter(texts)
    r._save = lambda channel: next(it)            # noqa: SLF001 - the save the game would write
    r._clock = lambda: clock[0]                   # noqa: SLF001
    return r, logged


def _hold_never_shown(list_first: bool):
    clock = [1000.0]
    # the order is placed by the first save; reserve (8) in every save after it: never shown
    texts = [save(tf_mission=8)] + [save(date=d, tf_mission=8) for d in
                                    ("1941.6.2.12", "1941.6.20.12")]
    r, logged = _route(texts, clock)
    if not list_first:
        # as before #1622, which lists an order's units before posting it: the case U1599A had
        r._hold_first = lambda plan: None         # noqa: SLF001
    if list_first:
        r.held_units = lambda: [("task_force", 7156)]   # as after an earlier order
        r.keep_filter()
    clock[0] += 1
    got = r({"name": "fleet_order", "arguments": {"action": "mission", "task_forces": [7156],
                                                   "mission": "hold"}})
    assert got.ok, got.text
    clock[0] += 3
    r.keep_filter()                               # the list's next beat, 3 s after the order
    clock[0] += 60
    r.keep()
    clock[0] += 60
    r.keep()
    return r, [x for x in logged if "held-change evidence" in x]


def test_1620_a_hold_never_shown_logs_the_unit_and_the_filter():
    r, lines = _hold_never_shown(list_first=False)
    assert r.book.ends["not_taken"] == 1, r.book.ends
    assert len(lines) == 1, lines
    line = lines[0]
    assert "task force 7156 (not taken)" in line
    assert "mission=8" in line and "navy_engagement_rule=2" in line, line
    assert "while paused" in line
    assert "filter at the post: none" in line          # no list yet when the order went in
    assert "now: armed=True, held=3" in line and "direct=0" in line, line
    assert "listed 3.0 s after the post" in line, line
    assert "lease" in line
    assert not any("held-change" in n for n in r.take_news())   # the log's, not the LLM's


def test_1620_a_unit_listed_before_its_order_says_so():
    r, lines = _hold_never_shown(list_first=True)
    assert len(lines) == 1, lines
    assert "on the list before the post" in lines[0], lines[0]
    assert "filter at the post: armed=True, held=3" in lines[0], lines[0]


def test_1620_the_save_fields_of_a_task_force_block():
    text = ("countries={ SOV={ navy={ fleet={ id={ id=9186 type=61 } task_force={\n"
            "\tid={ id=185 type=61 }\n\tlocation=3686\n\tmission={ mission=3 hours_in_mission=1"
            " navy_engagement_rule=1 }\n\tmove_priority=front_order\n} } } }")
    got = deskcmd.unit_save_fields(text, "task_force", 185)
    assert got == ("mission=3, hours_in_mission=1, navy_engagement_rule=1, "
                   "move_priority=front_order, location=3686"), got
    assert deskcmd.unit_save_fields(text, "task_force", 1896) == ""
