"""#629: a game loaded with a focus in progress. The desk reads the running focus and its progress
from the save and keeps the slot busy until it ends; and a pick whose order still waits in the
live queue is not judged "not started" (nor cooled, #615).

Rehearsal 10 (GER, save of 1941-01-10, GER_innovative_warfare at 68 of 70 days): the focus ended
on 01-12, the picks sat in the live queue until 01-24..27, and five of them were recorded as
refused by the game. The fixture is that save's GER focus block, cut down.
"""

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import decisions
from hoi4_harness.identifiers import Focus
from hoi4_harness.world_public import Country, PublicWorld, WorldWatch

START = Path(__file__).parent / "fixtures" / "r10_start" / "ger_focus_1941_1_10.hoi4"
RUNNING, USSR, SPEER = "GER_innovative_warfare", "GER_war_with_the_ussr", "GER_ascension_of_speer"


def tree() -> dict:
    return {RUNNING: Focus(RUNNING, cost=10), USSR: Focus(USSR, cost=10), SPEER: Focus(SPEER, cost=2)}


def line(date: str, body: str = "state|tag=GER") -> str:
    y, m, d = date.split("-")
    return f"[10:00:00][{int(y)}.{int(m)}.{int(d)}.24]: LLMB|v5|{body}"


def desk_for(tmp_path, answers, focus_state, channel="live"):
    asked = []
    sent = []

    def ask(prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else None

    def deliver(order):
        sent.append(order)
        queued = channel == "queued" and order["arguments"].get("focus")
        return SimpleNamespace(channel="queued" if queued else "live", ok=True, text="ok",
                               item=f"item{len(sent)}" if queued else None)

    desk = decisions.Desk("GER", decisions.parse("all=game_ai,focus=llm"), ask=ask, deliver=deliver,
                          index=SimpleNamespace(focuses_for=lambda tag: tree()), run_dir=tmp_path,
                          focus_state=focus_state)
    return desk, asked, sent


def whats(tmp_path) -> list[str]:
    path = tmp_path / decisions.LOG_FILE
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def said(tmp_path, text: str) -> bool:
    return any(text in row for row in whats(tmp_path))


def picture(progress=68.0):
    return decisions.FocusPicture(["GER_army_indoctrination"], RUNNING, progress, "1941-01-10")


def test_629_the_save_gives_the_running_focus_its_progress_and_date():
    got = decisions.save_focus(START, "GER")
    assert got[1] == RUNNING and got.progress == 68 and got.saved == "1941-01-10"


def test_629_after_a_load_the_saves_current_focus_is_read(tmp_path):
    desk, asked, _ = desk_for(tmp_path, [{"focus": USSR}], lambda: decisions.save_focus(START, "GER"))
    desk.feed([line("1941-03-01")])
    desk.feed([line("1941-01-10")])           # the date went back: a save was loaded
    assert desk.current == RUNNING
    desk.step()
    assert f"when {RUNNING} completes" in asked[-1] and f"- {RUNNING}" not in asked[-1]


def test_629_no_completion_and_no_not_started_while_the_save_says_it_runs(tmp_path):
    desk, _, _ = desk_for(tmp_path, [{"focus": USSR}], lambda: picture(progress=50.0))  # ends 01-30
    desk.feed([line("1941-01-10")])
    desk.begin()
    desk.step()
    for day in range(11, 30):                 # no focus line at all
        desk.feed([line(f"1941-01-{day}")])
    assert desk.current == RUNNING and desk.pick == USSR and desk.refused == {}
    assert not said(tmp_path, "completed") and not said(tmp_path, "pick not started")


def test_629_a_pick_not_started_once_the_slot_is_free_is_still_judged(tmp_path):
    desk, _, _ = desk_for(tmp_path, [{"focus": USSR}], picture)      # ends 01-12
    desk.feed([line("1941-01-10")])
    desk.begin()
    desk.step()
    for day in range(11, 14):
        desk.feed([line(f"1941-01-{day}")])
    assert desk.current is None and desk.refused == {}
    desk.feed([line("1941-01-15")])
    assert said(tmp_path, "pick not started") and USSR in desk.refused


def test_629_a_pick_still_queued_is_neither_not_started_nor_cooled(tmp_path):
    desk, _, sent = desk_for(tmp_path, [{"focus": USSR}], picture, channel="queued")
    desk.feed([line("1941-01-10", f"focus|tag=GER|id={RUNNING}")])
    desk.begin()
    desk.step()
    item = desk.pick_item
    assert item
    for day in range(11, 25):
        desk.feed([line(f"1941-01-{day}")])
    assert desk.pick == USSR and desk.refused == {} and not said(tmp_path, "pick not started")
    # it reaches the game on 01-24: judged from that day on
    desk.settled(item, SimpleNamespace(channel="live", ok=True, text="ok"))
    desk.feed([line("1941-01-26")])
    assert desk.pick == USSR and desk.refused == {}
    desk.feed([line("1941-01-27")])
    assert said(tmp_path, "pick not started") and USSR in desk.refused


def test_629_a_queued_pick_that_fell_to_the_plan_is_dropped_not_cooled(tmp_path):
    desk, _, _ = desk_for(tmp_path, [{"focus": USSR}], picture, channel="queued")
    desk.feed([line("1941-01-10")])
    desk.begin()
    desk.step()
    desk.settled(desk.pick_item, SimpleNamespace(channel="plan", ok=False, text="no live route"))
    assert desk.pick is None and desk.pick_item is None and desk.refused == {}
    assert said(tmp_path, "not delivered")


def test_629_an_ack_before_the_desk_noted_the_item_still_counts(tmp_path):
    desk, _, _ = desk_for(tmp_path, [{"focus": USSR}], picture, channel="queued")
    desk.feed([line("1941-01-10")])
    desk.begin()
    desk.settled("item2", SimpleNamespace(channel="live", ok=True, text="ok"))   # item1: the hold
    desk.step()
    assert desk.pick == USSR and desk.pick_item is None


def test_629_an_older_queued_pick_settling_does_not_start_the_newer_ones_clock(tmp_path):
    desk, _, _ = desk_for(tmp_path, [{"focus": USSR}], picture, channel="queued")
    desk.feed([line("1941-01-10")])
    desk.begin()
    desk.step()
    newer = desk.pick_item
    desk._queued_order("older", "focus", SPEER)
    desk.settled("older", SimpleNamespace(channel="live", ok=True, text="ok"))
    assert desk.pick_item == newer


def test_629_the_watchs_picture_carries_the_progress_of_its_save():
    watch = WorldWatch.__new__(WorldWatch)
    world = PublicWorld(date="1941.1.10.21", owners={})
    world.countries = {"GER": Country("GER", focus=RUNNING, focus_progress=68.0)}
    watch.me, watch._world, watch._seen = "GER", world, ("x", 1.0, 2)
    watch._completed, watch._current = [], RUNNING
    import threading

    watch._lock = threading.Lock()
    got = watch.focus_state()
    assert got == ([], RUNNING) and got.progress == 68.0 and got.saved == "1941-01-10"
    state = decisions.GameFocus("GER", watch.focus_state, None, lambda: None)
    assert state().progress == 68.0
