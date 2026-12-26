"""#722 item 2: a player-typed name with an escaped quote does not swallow the fields after it.

The public-world tokenizer ended a quoted string at the first quote, so ``name="a \\"b{\\" c"``
left a stray ``{`` that opened a block and the state's ``controller`` and the next state's
``owner`` were lost. The engine reads ``\\"`` inside quotes (the install's
common/decisions/AFG.txt), so a save writes a quote in a name that way."""

from __future__ import annotations

from hoi4_harness import world_public

SAVE = b'''date="1940.5.10.12"
states={
\t1={
\t\towner="SWE"
\t\tname="a \\"b{\\" c"
\t\tcontroller="GER"
\t}
\t2={
\t\towner="NOR"
\t\tcontroller="NOR"
\t}
}
'''


def test_722_escaped_quote_in_a_name_keeps_the_fields_after_it():
    world = world_public.parse(SAVE)
    assert world.owners == {1: "SWE", 2: "NOR"}
    assert world.controllers == {1: "GER", 2: "NOR"}


def test_722_escaped_quote_is_unescaped_in_text():
    assert world_public._text(b'"a \\"b\\" c"') == 'a "b" c'
    assert world_public._text(b'"SWE"') == "SWE"
    assert world_public._text(b"1.5") == "1.5"
