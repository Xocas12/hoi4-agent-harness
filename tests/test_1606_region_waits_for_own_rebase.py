"""#1606 (U1599A): ENG's wing 323 was rebased to base 13, and the save its region order was placed
by did not show the transfer yet. The game took the region, the wing then arrived, and the arrival
cleared it; the harness posted the mission again (it waited for the arrival) but not the region,
which ended as not taken. A wing order given after the LLM's own rebase waits for that rebase,
whatever the save shows."""

from hoi4_harness import airnavy_cmd as anc
from test_1084_airnavy_route import save
from test_1568_wing_order_ends import REBASE, REGION, _moved

MARK = object()


def _rebased_book():
    w = anc.world(save(date="1941.6.1.12"), "GER")
    book = anc.Standing()
    book.claim(REBASE, w.hour, w, mark=MARK)            # to base 9; the save still has it at 4
    assert book.moves[28][0] == 9
    return w, book


def test_1606_a_region_given_before_the_save_shows_the_rebase_waits_for_the_arrival():
    w, book = _rebased_book()
    said = book.claim(REGION, w.hour, w, mark=object())
    c = book.claims["wing", 28, "region"]
    assert c.waiting == 9, c
    assert "posted again when it has arrived" in said
    # a save in which the move has not begun: the order still waits, it is not the AI's undo
    later = anc.world(save(date="1941.6.3.12"), "GER")
    assert book.review(later) == []
    assert ("wing", 28, "region") in book.claims and book.ends["undone_by_ai"] == 0
    # arrived at base 9, region cleared: the region is posted again
    there = anc.world(_moved(save(date="1941.6.4.12"), lost=False), "GER")
    due = book.review(there)
    assert [c.check for c in due] == [("region", 7)], due
    assert 28 not in book.moves                          # the save alone says where it is now


def test_1606_a_rebase_that_never_begins_ends_the_waiting_order_as_not_taken():
    w, book = _rebased_book()
    book.claim(REGION, w.hour, w, mark=object())
    gone = anc.world(save(date="1941.6.12.12", region=0), "GER")   # 11 days at base 4, no region
    assert book.review(gone) == []
    assert ("wing", 28, "region") not in book.claims
    assert book.ends["not_taken"] == 1 and book.ends["undone_by_ai"] == 0
    assert any("its rebase to base 9 never began" in n for n in book.take_notes())


def test_1606_after_the_arrival_a_new_order_does_not_wait():
    w, book = _rebased_book()
    there = anc.world(_moved(save(date="1941.6.4.12"), lost=False), "GER")
    book.review(there)
    book.claim(REGION, there.hour, there, mark=object())
    assert book.claims["wing", 28, "region"].waiting is None
