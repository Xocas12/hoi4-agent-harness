"""#962: the responder's own part of a save pass.

Three readers of the save's text, each with the result it had:

* ``industry_save.read`` walks ``equipments``, ``states`` and ``provinces`` entry by entry
  (``entries``) where it parsed each block whole: a state that does not name the country is not
  parsed, nor a design or a province whose text it read in the save before;
* ``peace.read_save`` cuts its blocks by a count from brace to brace, and finds its wars,
  wargoals, cores and claims where ``str.find`` finds what each begins with;
* an index and its twin work out which lines begin with an indentation once between them.
"""

from __future__ import annotations

import dataclasses
import re

import pytest

from hoi4_harness import industry_save, peace
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; the index tests skip without it
    np = None

indexed = pytest.mark.skipif(np is None, reason="the save index needs numpy")


@pytest.fixture(autouse=True)
def own_save(monkeypatch):
    """What a read leaves behind is process-wide: a test's own. Every text gets an index,
    however small."""
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    monkeypatch.setattr(saveindex, "MIN_SIZE", 0)
    if hasattr(industry_save, "_SEEN"):
        monkeypatch.setattr(industry_save, "_SEEN", {"designs": {}, "buildings": {}})
    saveindex.forget()
    yield
    saveindex.forget()


def adopted(lines: list[str], *, newline: str = "\n") -> str:
    """The lines as a save's text with an index of its braces, as a reader holds it."""
    data = newline.join(lines).encode("utf-8")
    text = data.decode("utf-8")
    saveindex.adopt(text, data, crlf=False, multibyte=True)
    return text


def design(kind: str, ident: int, name: str = "", creator: str = "GER") -> list[str]:
    out = [f"\t{kind}={{", "\t\tid={", f"\t\t\tid={ident}", "\t\t\ttype=70", "\t\t}"]
    if name:
        out.append(f'\t\tname="{name}"')
    return [*out, f'\t\tcreator="{creator}"', "\t\tparent_version=0", "\t}"]


def state(ident: int, owner: str, controller: str = "", extra: tuple[str, ...] = ()) -> list[str]:
    out = [f"\t{ident}={{", f'\t\towner="{owner}"']
    if controller:
        out.append(f'\t\tcontroller="{controller}"')
    return [*out, "\t\tmanpower_pool={", "\t\t\tavailable=1000", "\t\t}", *extra, "\t}"]


def province(ident: int, buildings: dict[str, int] | None = None) -> list[str]:
    out = [f"\t{ident}={{", '\t\tcontroller="GER"']
    if buildings is not None:
        out.append("\t\tbuildings={")
        for name, level in buildings.items():
            out += [f"\t\t\t{name}={{", f"\t\t\t\tlevel={level}", "\t\t\t}"]
        out.append("\t\t}")
    return [*out, "\t}"]


HEAD = ["HOI4txt", 'date="1941.4.27.1"', "countries={", "\tGER={", "\t\tproduction={",
        "\t\t\tmilitary_lines={", "\t\t\t\tid=1", "\t\t\t}", "\t\t}", "\t\tresources={",
        "\t\t\tproduced={", "\t\t\t\tsteel=8", "\t\t\t}", "\t\t}", "\t}", "\tSOV={", "\t}", "}"]
DESIGNS = [*design("infantry_equipment_1", 5468, "Kar 98k"), *design("artillery_equipment_1", 71),
           *design("fighter_equipment_0", 900, "Як-1 «ястреб»", "SOV"),
           "\tempty_design={", "\t}"]
STATES = [*state(64, "GER"), *state(16, "FRA", "GER"), *state(219, "SOV"),
          *state(42, "POL", "SOV", ('\t\tclaimed_by="GER"',)), *state(7, "ger")]
PROVINCES = [*province(1, {"infrastructure": 3, "bunker": 2}), *province(2), *province(3, {}),
             *province(4, {"naval_base": 1})]
TAIL = ["owned_license={", '\tgiver="GER"', '\towner="ITA"', "\tequipment={", "\t\tid=71", "\t\ttype=70",
        "\t}", "}", "owned_license={", '\tgiver="SOV"', '\towner="CHI"', "}"]


def save(designs=DESIGNS, states=STATES, provinces=PROVINCES, *, newline: str = "\n") -> str:
    return adopted([*HEAD, "equipments={", *designs, "}", "states={", *states, "}",
                    "provinces={", *provinces, "}", *TAIL, ""], newline=newline)


def whole(text: str, tag: str) -> dict:
    """The three blocks as a parse of each whole gives them: what the read gave before."""
    out: dict = {"designs": {}, "states": {}, "province_buildings": {}}
    block = industry_save.find(text, "equipments", 0)
    for kind, body in industry_save.parse(text, block[0] + 1, block[1]):
        if isinstance(body, list):
            ident = industry_save.ref(industry_save.get(body, "id"))
            if ident:
                out["designs"][ident] = (kind or "", str(industry_save.get(body, "name", "") or ""),
                                         str(industry_save.get(body, "creator", "") or ""))
    block = industry_save.find(text, "states", 0)
    for ident, body in industry_save.parse(text, block[0] + 1, block[1]):
        if not isinstance(body, list):
            continue
        owner = str(industry_save.get(body, "owner", ""))
        controller = str(industry_save.get(body, "controller", "") or owner)
        if tag in (owner, controller):
            out["states"][str(ident)] = body
    block = industry_save.find(text, "provinces", 0)
    for ident, body in industry_save.parse(text, block[0] + 1, block[1]):
        buildings = industry_save.get(body, "buildings")
        if isinstance(buildings, list):
            levels = {k: int(industry_save.num(industry_save.get(v, "level")))
                      for k, v in buildings if isinstance(v, list)}
            if levels:
                out["province_buildings"][str(ident)] = levels
    return out


def blocks_of(industry) -> dict:
    return {"designs": industry.designs, "states": industry.states,
            "province_buildings": industry.province_buildings}


def same(got: dict, want: dict) -> bool:
    return got == want and all(list(got[name]) == list(want[name]) for name in want)


def parses(monkeypatch) -> list[tuple[int, int]]:
    """Every stretch of the text handed to ``parse`` from here on."""
    seen: list[tuple[int, int]] = []
    real = industry_save.parse

    def counted(text, start=0, end=None):
        seen.append((start, len(text) if end is None else end))
        return real(text, start, end)

    monkeypatch.setattr(industry_save, "parse", counted)
    return seen


def parsed(seen: list[tuple[int, int]], text: str, needle: str) -> bool:
    """Whether what follows ``needle`` (an entry's first line, a line of its body) was parsed."""
    at = text.index(needle) + len(needle)
    return any(start <= at < end for start, end in seen)


# --- the entries of a container -------------------------------------------------------------------


@indexed
def test_962_the_entries_of_a_block_are_what_a_parse_of_it_gives():
    text = save()
    for key in ("equipments", "states", "provinces"):
        block = industry_save.find(text, key, 0)
        spans = industry_save.entries(text, block)
        assert spans is not None, key
        assert all(text[brace] == "{" and text[end] == "}" for _, brace, end in spans)
        made = [(name, industry_save.parse(text, brace + 1, end)) for name, brace, end in spans]
        assert made == industry_save.parse(text, block[0] + 1, block[1]), key
    assert [name for name, _, _ in industry_save.entries(text, industry_save.find(text, "states", 0))] \
        == ["64", "16", "219", "42", "7"]


@indexed
def test_962_a_line_one_tab_in_inside_an_entry_is_not_an_entry():
    lines = ["states={", "\t1={", '\t\towner="GER"', "\tearly={", "\t\tx=1", "\t}", "\t}",
             "\t2={", "\t}", "}", ""]
    text = adopted(lines)
    block = industry_save.find(text, "states", 0)
    spans = industry_save.entries(text, block)
    assert [name for name, _, _ in spans] == ["1", "2"]
    made = [(name, industry_save.parse(text, brace + 1, end)) for name, brace, end in spans]
    assert made == industry_save.parse(text, block[0] + 1, block[1])


@indexed
@pytest.mark.parametrize("inside", [
    ["\t1={", "\t}", "\tloose", "\t2={", "\t}"],              # a bare value among the entries
    ["\t1={", "\t}", "\tcount=3"],                              # key=value
    ['\t"1"={', "\t}"],                                         # a key in quotes
    ["\t1={", "\t} 2={", "\t}"],                                # an entry that does not start its line
    ["x=1 1={", "\t}"],                                         # something before the first entry
    ["\t1={", "\t}", "{", "}"],                                 # a block without a key
])
def test_962_entries_that_cannot_be_named_for_certain_are_not_named(inside):
    text = adopted(["states={", *inside, "}", ""])
    assert industry_save.entries(text, industry_save.find(text, "states", 0)) is None


def test_962_without_an_index_of_the_braces_there_are_no_entries(monkeypatch):
    monkeypatch.setattr(saveindex, "ENABLED", False)
    text = save()
    assert saveindex.of(text) is None
    assert industry_save.entries(text, industry_save.find(text, "states", 0)) is None


# --- the read ---------------------------------------------------------------------------------


@indexed
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("tag", ["GER", "SOV", "FRA", "XXX"])
def test_962_the_read_gives_what_a_parse_of_the_three_blocks_whole_gives(tag, newline):
    text = save(newline=newline)
    want = whole(text, tag)
    first = industry_save.read(text, tag)
    assert same(blocks_of(first), want)
    again = industry_save.read(text, tag)                      # every design and province seen before
    assert same(blocks_of(again), want)
    assert dataclasses.asdict(first) == dataclasses.asdict(again)
    if tag == "GER":
        assert list(first.states) == ["64", "16"] and first.licences_given == [("ITA", ["71"])]
        assert first.designs["900"] == ("fighter_equipment_0", "Як-1 «ястреб»", "SOV")
        assert first.province_buildings == {"1": {"infrastructure": 3, "bunker": 2}, "4": {"naval_base": 1}}


@pytest.mark.parametrize("tag", ["GER", "SOV"])
def test_962_without_an_index_the_blocks_are_parsed_whole_and_read_the_same(monkeypatch, tag):
    monkeypatch.setattr(saveindex, "ENABLED", False)
    text = save()
    seen = parses(monkeypatch)
    got = industry_save.read(text, tag)
    for key in ("equipments", "states", "provinces"):
        block = industry_save.find(text, key, 0)
        assert (block[0] + 1, block[1]) in seen, key
    monkeypatch.undo()
    assert same(blocks_of(got), whole(text, tag))


@indexed
def test_962_a_block_with_more_than_entries_in_it_is_parsed_whole_and_read_the_same(monkeypatch):
    text = save(designs=[*DESIGNS, "\tversion=3"], states=[*STATES, "\tloose"],
                provinces=[*PROVINCES, "\tcount=4"])
    want = whole(text, "GER")
    seen = parses(monkeypatch)
    got = industry_save.read(text, "GER")
    for key in ("equipments", "states", "provinces"):
        block = industry_save.find(text, key, 0)
        assert industry_save.entries(text, block) is None
        assert (block[0] + 1, block[1]) in seen, key
    assert same(blocks_of(got), want)


@indexed
def test_962_a_state_that_does_not_name_the_country_is_not_parsed(monkeypatch):
    text = save()
    seen = parses(monkeypatch)
    got = industry_save.read(text, "GER")
    assert list(got.states) == ["64", "16"]
    assert parsed(seen, text, "\t64={") and parsed(seen, text, "\t16={")
    assert parsed(seen, text, "\t42={")              # names GER as a claimant: parsed, and not kept
    assert not parsed(seen, text, "\t219={")         # the Soviet Union's own
    assert not parsed(seen, text, "\t7={")           # "ger" is not GER


@indexed
def test_962_a_design_and_a_province_read_in_the_save_before_are_not_parsed_again(monkeypatch):
    before = save()
    industry_save.read(before, "GER")
    rest = PROVINCES[len(province(1, {"infrastructure": 3, "bunker": 2})):]
    text = save(designs=[*DESIGNS, *design("anti_tank_equipment_1", 7001, "Pak 36")],
                provinces=[*province(1, {"infrastructure": 4, "bunker": 2}), *rest,
                           *province(9, {"air_base": 1})])
    want = whole(text, "GER")
    seen = parses(monkeypatch)
    got = industry_save.read(text, "GER")
    assert same(blocks_of(got), want)
    assert got.designs["7001"] == ("anti_tank_equipment_1", "Pak 36", "GER")
    assert got.province_buildings["1"] == {"infrastructure": 4, "bunker": 2} and "9" in got.province_buildings
    assert parsed(seen, text, "\tanti_tank_equipment_1={")     # the new design
    assert parsed(seen, text, "level=4")                         # the province that changed
    assert parsed(seen, text, "\t9={")                           # the new province
    for old in ("\tinfantry_equipment_1={", "\tartillery_equipment_1={", "\tfighter_equipment_0={",
                "\t4={"):
        assert not parsed(seen, text, old), old
    assert not parsed(seen, text, "\t2={") and not parsed(seen, text, "\t3={")   # no buildings named


@indexed
def test_962_a_dict_the_read_gives_out_can_be_changed_without_changing_the_next_read():
    text = save()
    want = whole(text, "GER")
    first = industry_save.read(text, "GER")
    first.province_buildings["1"]["infrastructure"] = 99
    first.province_buildings["1"]["made_up"] = 1
    del first.province_buildings["4"]
    first.designs.clear()
    first.states["64"].append(("made_up", "1"))
    again = industry_save.read(text, "GER")
    assert same(blocks_of(again), want)


@indexed
def test_962_two_saves_read_in_turn_each_read_as_themselves():
    one = save()
    two = save(designs=DESIGNS[len(design("a", 1, "n")):],
               provinces=[*province(1, {"infrastructure": 5}), *province(2, {"bunker": 1})])
    for _ in range(2):
        for text in (one, two):
            assert same(blocks_of(industry_save.read(text, "GER")), whole(text, "GER"))


# --- the peace page's facts ------------------------------------------------------------------------


def stepped(text: str, start: int) -> str:
    """``peace._block`` as it was: a count from character to character."""
    open_at = text.find("{", start)
    depth, i = 0, open_at
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[open_at + 1:i]
        i += 1
    return text[open_at + 1:]


BLOCKS = [
    "a={ b=1 }",
    "a={ b={ c={ } d=2 } e=3 } f={ }",
    'a={ name="x{y" b=1 } c=2 }',               # a brace inside a string counts, as it did
    "a={ b={ c=1 }",                            # never closed
    "a=1 } b={ c=1 }",
    "}{ a=1 }",
    "no braces here",
    "",
    "a={" + " b={ c=1 }\n\td=2" * 500 + " }",
]


def outcome(cut, text: str, start: int):
    try:
        return cut(text, start)
    except IndexError as error:          # no brace in an empty text: it raised, and it raises
        return type(error)


@pytest.mark.parametrize("text", BLOCKS)
def test_962_a_block_is_cut_where_the_count_from_character_to_character_cut_it(text):
    for start in range(0, len(text) + 1, max(1, len(text) // 7)):
        assert outcome(peace._block, text, start) == outcome(stepped, text, start), (text[:20], start)


def test_962_a_block_is_cut_without_a_step_for_each_of_its_characters():
    class Counted(str):
        looked = 0

        def __getitem__(self, key):
            if isinstance(key, int):
                Counted.looked += 1
            return str.__getitem__(self, key)

    body = "war_relation={ first=\"GER\" " + "x=1 " * 5000 + "inner={ y=2 } }"
    text = Counted(body)
    assert peace._block(text, 0) == stepped(body, 0)
    assert Counted.looked <= 8, "one look for each brace, not for each of the block's 20,000 characters"


SEARCHED = "\n".join([
    "countries={", "\tGER={", "\t\tcores={ 64 65 }", "\t\tclaims={ 16 }", "\t}", "\tSOV={",
    "\t\tcores={", "195 219", "\t\t}", "\t\tcores={ }", "\t\t\tcores={ 1 }", "\t}", "}",
    'wargoaldata_actor="GER" wargoaldata_recipient="POL" states={ 85 86 } type=take_state',
    'wargoaldata_actor="GER" wargoaldata_recipient="pol" type=take_state',
    'wargoaldata_actor="SOV"\n\twargoaldata_recipient="FIN"\n\ttype=annex_everything',
    'wargoaldata_actor="GER"wargoaldata_actor="ITA" wargoaldata_recipient="GRE" type=puppet',
    "\t\tclaims={ 1 2", "\t\tcores={ 9",
])


def test_962_a_search_from_what_every_match_begins_with_finds_what_the_pattern_found():
    cases = [(pattern, begins) for begins, pattern in peace._COUNTRY_SETS]
    cases.append((peace._WARGOAL, 'wargoaldata_actor="'))
    cases.append((re.compile(r"\t\tcores=\{ (\d+)"), "\t\tcores={ "))
    for pattern, begins in cases:
        for start in (0, 1, 40, 75, len(SEARCHED) - 30, len(SEARCHED)):
            want = [(m.span(), m.groups()) for m in pattern.finditer(SEARCHED, start)]
            got = [(m.span(), m.groups()) for m in peace._from(pattern, begins, SEARCHED, start)]
            assert got == want, (pattern.pattern, start)
    assert len(list(peace._from(peace._WARGOAL, 'wargoaldata_actor="', SEARCHED))) == 3


WAR = ["war_relation={", '\tfirst="GER"', '\tsecond="POL"', '\tstart_date="1939.9.1.1"',
       "\tfirst_casualties=1200", "\tsecond_casualties=3400", "\twar_score_first_vs_second={",
       "\t\tbombing=1.5", "\t\tcaptured_provinces={ 1 2 3 }", "\t}", "\twar_score_second_vs_first={",
       "\t\tbombing=0.5", "\t}", "}"]


@pytest.mark.parametrize("with_index", [True, False])
def test_962_the_peace_facts_of_a_save_are_the_ones_it_read_before(monkeypatch, with_index):
    if with_index and np is None:
        pytest.skip("the save index needs numpy")
    monkeypatch.setattr(saveindex, "ENABLED", with_index)
    lines = ["HOI4txt", 'date="1941.4.27.1"', "peace_conference={", "\twinner={ GER }", "}",
             *WAR, *[line.replace("POL", "FRA") for line in WAR], *WAR,
             "states={", "\t64={", '\t\towner="GER"', '\t\tcontroller="GER"', "\t}", "\t16={",
             '\t\towner="FRA"', '\t\tcontroller="GER"', "\t}", "}",
             "countries={", "\tGER={", "\t\tcores={ 64 65 }", "\t\tclaims={ 16 }", "\t}", "\tFRA={",
             "\t\tcores={ 16 }", "\t}", "}",
             'wargoaldata_actor="GER" wargoaldata_recipient="POL" states={ 85 86 } type=take_state',
             'wargoaldata_actor="GER" wargoaldata_recipient="POL" states={ 85 86 } type=take_state', ""]
    facts = peace.read_save(adopted(lines))
    assert facts.date == "1941.4.27.1" and facts.conference == "winner={ GER }"
    assert [(war.first, war.second, war.start, war.casualties) for war in facts.wars] == [
        ("GER", "POL", "1939.9.1.1", (1200, 3400)), ("GER", "FRA", "1939.9.1.1", (1200, 3400))]
    assert facts.wars[0].score == {"GER": {"bombing": 1.5}, "POL": {"bombing": 0.5}}
    assert facts.wars[0].captured == {"GER": 3, "POL": 0}
    assert facts.states == {"64": ("GER", "GER"), "16": ("FRA", "GER")}
    assert facts.cores == {"GER": {"64", "65"}, "FRA": {"16"}} and facts.claims == {"GER": {"16"}}
    assert [(goal.actor, goal.recipient, goal.kind, goal.states) for goal in facts.wargoals] == [
        ("GER", "POL", "take_state", ("85", "86"))]


# --- the lines of an index and its twin -----------------------------------------------------------


def lines_by_pattern(text: str, indent: str) -> list[int]:
    return [m.start() for m in re.finditer("(?m)^" + re.escape(indent) + r"(?=[^\t ])", text)]


MIXED = (b'a={\r\n\tb="x{y}"\r\n\t\tc={ d=1 }\r\n}\nname="Divisi\xc3\xb3n"\n\t\n \tq=1\n'
         b"\te={\n\t\t\tf=2\n\t}\r\n") * 30 + b"last=1"


@indexed
def test_962_an_index_and_its_twin_give_the_lines_each_gave_before():
    plain = MIXED.decode("utf-8")                                  # CRLF kept, as the views read it
    made_lf = MIXED.replace(b"\r\n", b"\n").decode("utf-8")       # as the readers read it
    index = saveindex.build(MIXED, crlf=False, multibyte=True)
    twin = index.twin(True)
    for indent in ("", "\t", "\t\t", "\t\t\t", " "):
        assert index.lines(indent).tolist() == lines_by_pattern(plain, indent), repr(indent)
        assert twin.lines(indent).tolist() == lines_by_pattern(made_lf, indent), repr(indent)
    other = saveindex.build(MIXED, crlf=True, multibyte=True)     # made the other way round
    for indent in ("\t\t", "", "\t"):
        assert other.twin(False).lines(indent).tolist() == lines_by_pattern(plain, indent), repr(indent)
        assert other.lines(indent).tolist() == lines_by_pattern(made_lf, indent), repr(indent)


@indexed
def test_962_which_lines_begin_with_an_indentation_is_worked_out_once_for_the_two(monkeypatch):
    index = saveindex.build(MIXED, crlf=False, multibyte=True)
    twin = index.twin(True)
    passes = []
    real = np.ones

    def counted(*args, **kwargs):
        passes.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(saveindex.np, "ones", counted)
    first = index.lines("\t")
    second = twin.lines("\t")
    assert len(passes) == 1, "one pass over the lines for the two texts of a save"
    assert first.size == second.size and first.tolist() != second.tolist()
    assert twin.lines("\t\t").size and index.lines("\t\t").size and len(passes) == 2


@indexed
def test_962_an_index_taken_from_another_process_comes_with_the_lines_worked_out_there(monkeypatch):
    made = saveindex.build(MIXED, crlf=True, multibyte=True)
    want = {indent: made.lines(indent).tolist() for indent in ("", "\t")}
    parts = saveindex.export(made)
    assert sorted(parts["picked"]) == ["", "\t"]
    copy = bytes(bytearray(MIXED))                                # the same bytes, another object
    taken = saveindex.install(copy, parts)
    passes = []
    real = np.ones

    def counted(*args, **kwargs):
        passes.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(saveindex.np, "ones", counted)
    assert {indent: taken.lines(indent).tolist() for indent in want} == want
    assert {indent: taken.twin(False).lines(indent).tolist() for indent in want} \
        == {indent: lines_by_pattern(MIXED.decode("utf-8"), indent) for indent in want}
    assert passes == [], "no pass over the lines here for what the other process worked out"
    made_lf = MIXED.replace(b"\r\n", b"\n").decode("utf-8")
    assert taken.lines("\t\t").tolist() == lines_by_pattern(made_lf, "\t\t")   # not sent: worked out
    assert len(passes) == 1


@indexed
@pytest.mark.parametrize("bad", [
    "not a dict", {"\t": [1, 2, 3]}, {"\t": "rows"}, {7: None},
    {"\t": "float"}, {"\t": "beyond"}, {"\t": "negative"}, {"\t": "square"},
])
def test_962_lines_that_do_not_fit_the_index_are_left_out_and_worked_out_here(bad):
    made = saveindex.build(MIXED, crlf=True, multibyte=True)
    want = made.lines("\t").tolist()
    parts = saveindex.export(made)
    rows = parts["picked"]["\t"]
    if isinstance(bad, dict) and isinstance(bad.get("\t"), str):
        bad = {"\t": {"rows": "rows", "float": rows.astype(np.float64),
                      "beyond": np.append(rows, np.int32(made.line_raw.size)),
                      "negative": np.append(np.int32(-1), rows),
                      "square": rows[:4].reshape(2, 2)}[bad["\t"]]}
    parts["picked"] = bad
    taken = saveindex.install(bytes(bytearray(MIXED)), parts)
    assert taken is not None and "\t" not in taken._picked
    assert taken.lines("\t").tolist() == want
