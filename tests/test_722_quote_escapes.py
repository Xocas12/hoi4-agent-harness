"""#722 item 2, the same gap in three more tokenizers: a quoted value with an escaped quote
(`"a \\"b{\\" c"`, a player-typed name) ended the string at the escape, and the rest of the
line was read as structure, losing the keys after it."""

from __future__ import annotations

from hoi4_harness import diplomacy_claims, focus_bypass, uilayout

NAME = 'name = "a \\"b{\\" c"'


def test_722_diplomacy_claims_keeps_the_key_after_an_escaped_quote():
    text = "{ " + NAME + " controller = GER }"
    block, _end = diplomacy_claims._block(text, 0)
    assert ("controller", "GER") in block


def test_722_uilayout_keeps_the_key_after_an_escaped_quote():
    node = uilayout.parse_gui("guiTypes = { windowType = { " + NAME + " size = 7 } }")
    window = node.get("guiTypes").get("windowType")
    assert window.get("size") == "7"
    assert [k for k, _v in window.body] == ["name", "size"]


def test_722_focus_bypass_reads_one_token_for_an_escaped_string():
    tokens = focus_bypass._TOKEN.findall("has_country_flag = " + NAME.split(" = ", 1)[1] + " tag = GER")
    assert tokens[-3:] == ["tag", "=", "GER"] and len(tokens) == 6
