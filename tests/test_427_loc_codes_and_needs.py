"""#427 (rehearsal 8): what the surfaces and world pages showed a person.

1. Colour codes reached the pages with the § lost: "YAlfred Rosenberg!" in a surfw getter and
   "Guaranteeing Independence of YYugoslavia!" in the tension log. The game writes § as the byte
   0x11 and £ as 0x13 in game.log and in saves; read as text, only the code letter was left.
2. The surfaces page flattened an ``if`` in a decision's conditions into separate needs
   ("needs communism > 0.1, tag SPR, not has_idea SPR_political_violence" for a decision whose
   available is ``communism > 0.1 if = { limit = { tag = SPR } NOT = { has_idea = ... } }``), and
   rendered NOT over several triggers as "not (a, b)".
"""

from __future__ import annotations

from hoi4_harness import loctext, world_public
from hoi4_harness import surface_probe as P
from hoi4_harness.modcontext import script as S

GAME_LOG = "LLMB|v5|surfw|tag=GER|h=52ac24d5d1109442|w=20|v=\x11YAlfred Rosenberg\x11!"


def test_427_codes_go_in_every_encoding_the_game_writes():
    assert loctext.strip_codes("\x11YAlfred Rosenberg\x11!") == "Alfred Rosenberg"
    assert loctext.strip_codes("of §YYugoslavia§!") == "of Yugoslavia"
    assert loctext.strip_codes("of Â§YYugoslavia Â§!") == "of Yugoslavia "
    assert loctext.strip_codes("\x13operative_mission_icons_small|1\x13Enemy Intel Network") \
        == "Enemy Intel Network"
    assert loctext.strip_codes("£pol_power 50 £GFX_x|2£ ok") == " 50  ok"
    assert loctext.strip_codes("costs £pol_power.") == "costs ."
    assert loctext.clean("[ROOT.GetName] gains $VALUE$ §G5%§!\\n now") == "gains 5% now"
    assert loctext.clean("[ROOT.GetName] gains", placeholder="...") == "... gains"


def test_427_a_surfw_getter_value_reads_without_its_codes():
    row = P.parse_line("[03:39:52][1939.08.20.01]: " + GAME_LOG)
    assert row["v"] == "Alfred Rosenberg"


def test_427_the_tension_log_label_reads_without_its_codes():
    save = (b'HOI4txt\nthreat={\n\tthreat={\n\t\tthreat=0.9\n\t\ttag="GER"\n\t\tlabel='
            b'"Guaranteeing Independence of \x11YYugoslavia\x11!"\n\t\tdate="1939.4.1"\n\t}\n}\n')
    world = world_public.parse(save)
    assert world.tension == [("GER", "Guaranteeing Independence of Yugoslavia", 0.9)]


def _needs(text: str) -> str:
    return S.readable(S.parse(text), width=400)


def test_427_an_if_in_the_conditions_stays_one_conditional_need():
    got = _needs("communism > 0.1 if = { limit = { tag = SPR } NOT = { has_idea = SPR_political_violence } }")
    assert got == "communism > 0.1, (if tag SPR: not has_idea SPR_political_violence)"
    assert _needs("if = { limit = { a = yes } b = yes } else_if = { limit = { c = yes } d = yes } "
                  "else = { e = yes } f = yes") == "(if a: b; else if c: d; else: e), f"


def test_427_or_and_not_keep_their_structure_compactly():
    assert _needs("OR = { AND = { a = yes b = yes } c = yes } x = yes") == "((a and b) or c), x"
    # NOT over several triggers holds when none of them does
    assert _needs("NOT = { d = yes e = yes }") == "none of (d, e)"
    assert _needs("NOT = { d = yes }") == "not d"
    assert _needs("OR = { SOV = { exists = no } has_completed_focus = F }") \
        == "(SOV{not exists} or has_completed_focus F)"
    assert _needs("count_triggers = { amount = 2 a = yes b = yes c = yes }") == "at least 2 of (a, b, c)"
    assert _needs("OR = { hidden_trigger = { a = yes b = yes } c = yes }") == "((a and b) or c)"
