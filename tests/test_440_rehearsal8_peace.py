"""#440, rehearsal 8: what the live peace_aims post did and how it is read back.

1. ``python -m hoi4_harness.memchannel order`` starts a Session with no playset index, and a
   peace_aims order failed there with "peace.aims: missing argument 'head'": normalise_order only
   turned the order into the op's cells when it had an index. The installed tables now stand in.
2. The post that went through (op 128, cells 0, 100219, 200064) did set the state variables: the
   1942 autosave has ``llmb_pa_ger=1`` on state 219 and ``llmb_pa_ger=2`` on state 64. 1.20 saves
   every variable name in lower case, so a search for ``llmb_pa_GER`` found nothing.
   ``peace.saved_aims`` reads them without case.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import mb_ops, memchannel, peace

TAGS = ("GER", "ITA", "LIT", "POL", "SOV")
R8_TABLES = Path("C:/dev/hoi4-rehearse/rehearsal8-copy/8a/llmb_mb_tables_GER.json")
R8_SAVE = Path("C:/dev/hoi4-rehearse/phaseb-r8/autosave-a.hoi4")
ORDER = {"name": "peace_aims", "arguments": {"take_states": ["219"], "leave_states": ["64"]}}


def _ops():
    return [op for op in mb_ops.all_ops(lambda t, o: ("", 0.0)) if op.name == peace.OP]


def _tables() -> mb_ops.Tables:
    return mb_ops.with_op_tables(mb_ops.Tables(tags=TAGS, states=(10, 64, 219)), _ops())


def _op_table():
    return mb_ops.op_table(_ops())


def test_440_a_peace_aims_order_is_encoded_without_a_playset_index():
    norm = mb_ops.normalise_order(ORDER, None, _tables())
    name, args = mb_ops.order_to_op(norm, _op_table())
    assert name == peace.OP
    _op, cells = mb_ops.encode_installed(name, args, _tables(), _op_table())
    assert cells == [0, peace.K_TAKE * peace.CELL + 219, peace.K_LEAVE * peace.CELL + 64, 0, 0, 0, 0, 0]


def test_440_the_installed_tables_number_countries_as_the_playset_index_does():
    index = SimpleNamespace(tags=set(TAGS), states={"10": None, "64": None, "219": None})
    order = {"name": "peace_aims", "arguments": {"puppet": ["POL"], "give_states": {"ITA": [10]}}}
    assert mb_ops.normalise_order(order, None, _tables()) == mb_ops.normalise_order(order, index)


def test_440_the_installed_tables_still_refuse_a_state_or_tag_outside_them():
    for args in ({"take_states": [999]}, {"puppet": ["XXX"]}):
        with pytest.raises(mb_ops.OpError, match="not live"):
            mb_ops.normalise_order({"name": "peace_aims", "arguments": args}, None, _tables())


class _Session(memchannel.Session):
    """deliver_order's own code, with the post recorded instead of written to a game."""

    def __init__(self):
        self.index = None
        self.posted = []

    def tables_for(self, tag):
        return _tables(), _op_table()

    def post(self, tag, op_name, args, timeout_s=30.0):
        self.posted.append((tag, op_name, args))
        return "posted"


def test_440_deliver_order_posts_peace_aims_with_no_index():
    """The memchannel order stage's route: before the fix NotReady("missing argument 'head'")."""
    session = _Session()
    assert session.deliver_order("GER", ORDER) == "posted"
    (_tag, op_name, args), = session.posted
    assert op_name == peace.OP and args["head"] == 0 and args["c1"] == peace.CELL + 219


@pytest.mark.skipif(not R8_TABLES.exists(), reason="rehearsal 8's installed tables (read only)")
def test_440_rehearsal_8s_installed_tables_give_the_cells_the_game_acked():
    tables, op_table = mb_ops.load_installed(R8_TABLES.parent, "GER")
    name, args = mb_ops.order_to_op(mb_ops.normalise_order(ORDER, None, tables), op_table)
    assert mb_ops.encode_installed(name, args, tables, op_table) == (
        128, [0, 100219, 200064, 0, 0, 0, 0, 0])


SAVE = """date="1942.5.1.12"
states={
\t64={
\t\towner="GER"
\t\tvariables={
\t\t\thre_states^num=1
\t\t\tllmb_pa_ger=2
\t\t}
\t}
\t219={
\t\tvariables={
\t\t\tllmb_pa_ger=1
\t\t}
\t}
\t220={
\t\tvariables={
\t\t\tllmb_pa_ita=1
\t\t}
\t}
}
countries={
\tGER={
\t\tvariables={
\t\t\tllmb_pa_c=0
\t\t\tllmb_pa_v=2
\t\t\tllmb_pa_ger_only=1
\t\t}
\t}
\tPOL={
\t\tvariables={
\t\t\tllmb_pa_ger_puppet=1
\t\t}
\t}
}
"""


def test_440_saved_aims_reads_the_lower_case_names_the_save_holds():
    got = peace.saved_aims(SAVE, "GER")
    assert got == {"states": {"64": 2.0, "219": 1.0}, "countries": {"POL": {"puppet": 1.0}},
                   "only": 1.0}
    assert peace.saved_aims(SAVE, "ITA")["states"] == {"220": 1.0}


def test_440_saved_aims_reads_crlf_lines():
    """1.20 saves mix CRLF and LF lines (rehearsal 8's aim lines are CRLF): read as bytes or with
    newline="", the line ends in a carriage return."""
    assert peace.saved_aims(SAVE.replace("\n", "\r\n"), "GER") == peace.saved_aims(SAVE, "GER")


@pytest.mark.skipif(not R8_SAVE.exists(), reason="rehearsal 8's autosave (read only)")
def test_440_rehearsal_8s_post_reached_the_save():
    text = R8_SAVE.read_text(encoding="utf-8", errors="replace")
    assert "llmb_pa_GER=" not in text                   # why the check found nothing
    assert peace.saved_aims(text, "GER")["states"] == {"64": 2.0, "219": 1.0}
