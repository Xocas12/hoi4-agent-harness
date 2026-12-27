"""#637: the save's brace and line index, and the tokenizer without the regex, give the answers
the scans gave.

A tree build spent most of its save time finding where blocks end and which lines a pattern
could match on: regex scans from a block's start, one Python step per brace or per line.
saveindex makes one numpy pass over the save's bytes; the readers then look those answers up.
Every such reader keeps the scan it had (for a text without an index: no numpy, a backslash, a
comment, an unclosed string or block), so each is compared here with that scan, on the fixture
saves (with LF, CRLF and mixed line ends, as the game writes them) and on generated texts.
The real-save comparison with the code before the change is tests/test_637_real_saves.py.
"""

from __future__ import annotations

import dataclasses
import random
import re
from pathlib import Path

import pytest

from hoi4_harness import diplomacy_claims, industry_save, peace, savescan, world, world_full
from hoi4_harness import world_public as WP
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex

FIXTURES = Path(__file__).parent / "fixtures"
needs_numpy = pytest.mark.skipif(saveindex.np is None, reason="the index needs numpy")


@pytest.fixture(autouse=True)
def small_texts_are_indexed(monkeypatch):
    """The fixtures are a few hundred kB; a real save is 75 MB. Index them all the same."""
    monkeypatch.setattr(saveindex, "MIN_SIZE", 0)
    saveindex.forget()
    yield
    saveindex.forget()


def _mixed(data: bytes, seed: int) -> bytes:
    """Every sixth line or so ends in CRLF: a 1.20 save has both (858,027 of five million)."""
    rng = random.Random(seed)
    return b"".join(line + (b"\r\n" if rng.random() < 0.17 else b"\n")
                    for line in data.replace(b"\r\n", b"\n").split(b"\n"))


def _generated(seed: int, lines: int = 700) -> bytes:
    """A text laid out like a save: column-0 blocks, tab-indented entries, nested blocks that
    start a column early, strings with braces and non-ASCII names, number arrays, blank lines."""
    rng = random.Random(seed)
    names = ["Großdeutsches Reich", "São Tomé", "日本", "a}b", "{", "x=y", "", "Ærø", "plain", "😀 flag"]
    keys = ["capital", "politics", "units", "division", "flags", "diplomacy", "cores", "claims",
            "cosmetic_tag", "original_tag", "id", "name", "level", "owner", "controller"]
    out: list[str] = ['HOI4txt', 'player="GER"', 'date="1941.9.14.12"']
    depth = 0

    def entry() -> str:
        kind = rng.random()
        key = rng.choice(keys)
        if kind < 0.25:
            return f'{key}="{rng.choice(names)}"'
        if kind < 0.45:
            return f"{key}={rng.randint(-50, 5000)}"
        if kind < 0.6:
            return f"{key}={{ {' '.join(str(rng.randint(0, 99)) for _ in range(rng.randint(0, 9)))} }}"
        if kind < 0.7:
            return f'{key}={{ id={{ id={rng.randint(1, 999)} type=73 }} name="{rng.choice(names)}" }}'
        return f"{key} = {rng.random():.3f}"

    roots = ["states", "countries", "faction", "character_manager", "combat", "weather", "threat",
             "peace_conference", "equipments", "division_templates"]
    for root in roots:
        out.append(f"{root}={{")
        depth = 1
        for _ in range(lines // len(roots)):
            roll = rng.random()
            if roll < 0.14 and depth < 6:
                tag = rng.choice(["GER", "SOV", "ENG", "D01", "D02", "POL", "C1A", "64", "units", "ai"])
                early = rng.random() < 0.08               # a nested block one column early
                out.append("\t" * (depth - early) + f"{tag}={{")
                depth += 1
            elif roll < 0.26 and depth > 1:
                depth -= 1
                out.append("\t" * (depth - (rng.random() < 0.05)) + "}")
            elif roll < 0.3:
                out.append("" if rng.random() < 0.5 else "\t" * depth)
            elif roll < 0.34:
                out.append("\t" * depth + rng.choice(["cores", "claims"]) + "={ "
                           + " ".join(str(rng.randint(1, 900)) for _ in range(rng.randint(0, 6))) + " }")
            elif roll < 0.38:
                out.append("\t" * depth + f"id={{ id={rng.randint(1, 400)} type=73 }}"
                           + rng.choice(["", " ", "\t"]))
            elif roll < 0.42:
                out.append("\t" * depth + rng.choice(["corps_commander", "field_marshal"])
                           + f"={{ id={{ id={rng.randint(1, 400)} type=4713 }} attack_skill="
                           f"{rng.randint(1, 5)} defense_skill={rng.randint(1, 5)} }}")
            else:
                out.append("\t" * depth + " ".join(entry() for _ in range(rng.randint(1, 3))))
        while depth > 1:
            depth -= 1
            out.append("\t" * depth + "}")
        out.append("}")
    return "\n".join(out).encode("utf-8") + b"\n"


def _samples() -> list[tuple[str, bytes]]:
    out: list[tuple[str, bytes]] = []
    for path in sorted(FIXTURES.rglob("*.hoi4")):
        data = path.read_bytes()
        if data[:2] == b"PK":
            continue
        name = path.relative_to(FIXTURES).as_posix()
        out.append((name, data))
        out.append((name + " mixed", _mixed(data, len(data))))
    for seed in range(6):
        data = _generated(seed)
        out.append((f"generated {seed}", data))
        out.append((f"generated {seed} mixed", _mixed(data, seed)))
        out.append((f"generated {seed} crlf", data.replace(b"\n", b"\r\n")))
    return out


SAMPLES = _samples()


def _decoded(data: bytes) -> list[tuple[str, str, bool, bool]]:
    """The two texts the program makes of a save's bytes, and what each one's index is built
    with: read_text's (CRLF made LF) and the plugin views' (as written, WorldWatch.save_text)."""
    unix = data.replace(b"\r\n", b"\n")
    try:
        text, multibyte = unix.decode("utf-8"), True
    except UnicodeDecodeError:
        text, multibyte = unix.decode("cp1252", errors="replace"), False
    out = [("read_text", text, True, multibyte)]
    try:
        out.append(("as written", data.decode("utf-8"), False, True))
    except UnicodeDecodeError:
        pass                      # the lenient decode of such a save has no index
    return out


def _texts(data: bytes) -> list[tuple[str, str]]:
    out = []
    for kind, text, crlf, multibyte in _decoded(data):
        saveindex.adopt(text, data, crlf=crlf, multibyte=multibyte)
        out.append((kind, text))
    return out


def _each_text():
    """Every sample as each of its texts, adopted just before it is handed out (a test that
    switches the index off forgets them all)."""
    for name, data in SAMPLES:
        for kind, text, crlf, multibyte in _decoded(data):
            saveindex.adopt(text, data, crlf=crlf, multibyte=multibyte)
            yield f"{name} ({kind})", text


def _spans(match_list) -> list[tuple]:
    return [(m.start(), m.end(), m.groups()) for m in match_list]


# --- the index itself ---------------------------------------------------------------------------


@needs_numpy
def test_637_most_samples_have_an_index_so_the_comparisons_below_compare_something():
    indexed = [name for name, text in _each_text() if saveindex.of(text) is not None]
    assert len(indexed) >= 40, indexed
    assert any("ger_1936" in name for name in indexed) and any("generated" in name for name in indexed)


@needs_numpy
def test_637_the_entries_of_a_container_are_the_ones_the_scan_finds():
    answered = 0
    for name, text in _each_text():
        index = saveindex.of(text)
        if index is None:
            continue
        top = sg._entry_spans_indexed(index, text, 0, len(text), True)
        assert top is not None and top == sg._entry_spans_scan(text), name
        answered += 1
        opens = [int(p) for p, o in zip(index.pos.tolist(), index.opens.tolist(), strict=True) if o]
        rng = random.Random(len(text))
        for brace in rng.sample(opens, min(len(opens), 60)):
            end = sg._closing_brace_scan(text, brace)
            got = sg._entry_spans_indexed(index, text, brace + 1, end, False)
            assert got is not None, (name, brace)
            assert got == sg._entry_spans_scan(text, brace + 1, end, root=False), (name, brace)
            # the caller's own way in, through the memo and the fallback
            assert sg._entry_spans(text, brace + 1, end, root=False) == got
        for start in rng.sample(range(len(text)), 40):
            # any offset: inside a string the index says so and the scan answers
            assert sg._entry_spans(text, start, len(text), root=False) == \
                sg._entry_spans_scan(text, start, len(text), root=False), (name, start)
    assert answered >= 40


@needs_numpy
def test_637_a_block_ends_where_the_brace_count_says_it_does():
    looked_up = 0
    for name, text in _each_text():
        index = saveindex.of(text)
        if index is None:
            continue
        rng = random.Random(len(text) + 1)
        braces = index.pos.tolist()
        for at in rng.sample(braces, min(len(braces), 120)) + rng.sample(range(len(text)), 30):
            want = sg._closing_brace_scan(text, at)
            assert sg._closing_brace(text, at) == want, (name, at)
            assert sg.matching_brace(text, at) == (len(text) if want is None else want)
            known = index.closing(text, at)
            if known is not saveindex.UNSURE:
                looked_up += 1
                assert known == want, (name, at)
            if text[at] == "{":
                assert industry_save.close(text, at) == _industry_close_scan(text, at), (name, at)
                close = sg.brace_close(text, at)       # None for a brace inside a string
                assert close is None or (want is not None and close == want - 1), (name, at)
    assert looked_up > 3000


def _industry_close_scan(text: str, open_at: int) -> int:
    """industry_save.close as it was before the index."""
    depth = 0
    for m in industry_save._BRACE.finditer(text, open_at):
        tok = m.group()
        if tok == "{":
            depth += 1
        elif tok == "}":
            depth -= 1
            if depth == 0:
                return m.start()
    return len(text)


@needs_numpy
@pytest.mark.parametrize("indent", ["", "\t", "\t\t", "\t\t\t", " ", "\t ", "  "])
def test_637_the_lines_of_one_indentation_are_where_a_line_pattern_can_match(indent):
    pattern = re.compile("^" + re.escape(indent) + r"(?=[^ \t])", re.M)
    for name, text in _each_text():
        index = saveindex.of(text)
        if index is None:
            continue
        assert index.lines(indent).tolist() == [m.start() for m in pattern.finditer(text)], name
        a, b = sorted(random.Random(len(text)).sample(range(len(text) + 1), 2))
        assert index.lines_between(indent, a, b) == [m.start() for m in pattern.finditer(text)
                                                     if a <= m.start() < b], (name, a, b)


LINE_PATTERNS = [
    ("\t", r"\t([A-Z][A-Z0-9]{2})=\{"),
    ("\t", r"\t([A-Z][A-Z0-9]{2})=\{\n"),
    ("\t", r"\t(D\d\d)=\{\n"),
    ("", r"([a-z_]+)=\{"),
    ("", r"[a-z_]+="),
    ("", r"countries[ \t]*=[ \t]*\{"),
    ("\t\t", r"\t\t(cores|claims)=\{([^}]*)\}"),
    ("\t\t", r"\t\t[a-z_]+=\{\s*id=\{ id=(\d+)"),
    ("\t\t\t", r"\t\t\tid=\{ id=(\d+) type=73 \}[ \t]*$"),
]


@needs_numpy
@pytest.mark.parametrize("indent,body", LINE_PATTERNS)
def test_637_a_line_pattern_matches_the_same_lines_by_the_index_as_by_the_regex(indent, body):
    flags = re.M if body.endswith("$") else 0
    anchored = re.compile("^" + body, re.M)
    after_newline = re.compile("\n" + body, flags)
    compiled = re.compile(body, flags)
    matched = 0
    for name, text in _each_text():
        if saveindex.of(text) is None:
            assert sg.line_matches(text, compiled, indent) is None
            continue
        rng = random.Random(len(text))
        windows = [(0, None)] + [tuple(sorted(rng.sample(range(len(text) + 1), 2))) for _ in range(12)]
        for start, end in windows:
            stop = len(text) if end is None else end
            want = _spans(anchored.finditer(text, start, stop))
            got = sg.line_matches(text, compiled, indent, start, end)
            assert _spans(got) == want, (name, start, end)
            matched += len(want)
            # what follows a newline: each match one character short at its start
            want = [(a + 1, b, g) for a, b, g in _spans(after_newline.finditer(text, start, stop))]
            got = sg.line_matches(text, compiled, indent, start, end, lead=1)
            assert _spans(got) == want, (name, start, end)
            first = anchored.search(text, start, stop)
            found = sg.line_search(text, compiled, anchored, start, end, indent)
            assert (found is None) == (first is None), (name, start, end)
            if first is not None:
                assert _spans([found]) == _spans([first]), (name, start, end)
            assert _spans(sg.line_matches(text, compiled, indent, start, end, limit=2)) == \
                _spans(anchored.finditer(text, start, stop))[:2]
    assert matched > 50, "the pattern never matched: the comparison compared nothing"


@needs_numpy
def test_637_a_wrong_index_is_noticed_by_these_comparisons(monkeypatch):
    """The comparisons above can fail: an index one line or one brace off is told apart."""
    name, data = next(s for s in SAMPLES if s[0] == "generated 0")
    text = _texts(data)[0][1]
    index = saveindex.of(text)
    anchored = re.compile(r"^\t([A-Z][A-Z0-9]{2})=\{", re.M)
    body = re.compile(r"\t([A-Z][A-Z0-9]{2})=\{")
    assert _spans(sg.line_matches(text, body, "\t")) == _spans(anchored.finditer(text))
    real = saveindex.Index.lines
    monkeypatch.setattr(saveindex.Index, "lines", lambda self, indent="": real(self, indent)[::2])
    assert _spans(sg.line_matches(text, body, "\t")) != _spans(anchored.finditer(text))
    monkeypatch.setattr(saveindex.Index, "lines", real)
    brace = int(index.pos[0])
    assert sg._closing_brace(text, brace) == sg._closing_brace_scan(text, brace)
    index.mate[0] = index.mate[0] - 1
    assert sg._closing_brace(text, brace) != sg._closing_brace_scan(text, brace)


UNSURE_TEXTS = [
    'a={ b="x\\"y" c={ 1 } }\nd={ e=1 }\n',           # an escaped quote
    "a={ b=1 # } a comment with a brace\n}\nd={ e=1 }\n",
    'a={ b="never closed }\nd={ e=1 }\n',
    "a={ b={ c=1 }\nd={ e=1 }\n",                       # a block that never closes
    "a={ b=1 } }\nd={ e=1 }\n",                         # a closer too many
]


@pytest.mark.parametrize("text", UNSURE_TEXTS)
def test_637_a_text_the_index_cannot_be_sure_of_has_none_and_is_scanned(text):
    assert saveindex.of(text) is None
    assert sg._entry_spans(text) == sg._entry_spans_scan(text)
    for at in range(len(text)):
        assert sg._closing_brace(text, at) == sg._closing_brace_scan(text, at)
    assert sg.line_matches(text, re.compile(r"d=\{"), "") is None
    found = sg.line_search(text, re.compile(r"d=\{"), re.compile(r"^d=\{", re.M))
    assert found is not None and text[found.start():found.end()] == "d={"
    assert sg.brace_close(text, text.index("{")) is None
    assert sg.parse_clausewitz(text) == sg._parse_clausewitz_loop(text)


def test_637_without_numpy_every_reader_scans_as_before(monkeypatch):
    monkeypatch.setattr(saveindex, "np", None)
    saveindex.forget()
    name, data = next(s for s in SAMPLES if s[0] == "generated 1 mixed")
    for _kind, text in _texts(data):
        assert saveindex.of(text) is None and saveindex.of_bytes(data) is None
        assert sg._entry_spans(text) == sg._entry_spans_scan(text)
        assert sg.line_matches(text, re.compile(r"\t([A-Z][A-Z0-9]{2})=\{"), "\t") is None
        assert sg._find_root_blocks(text, "countries")
    assert WP.parse(data) == WP.parse(data, skip=False)


@needs_numpy
def test_637_one_pass_over_the_bytes_serves_the_text_and_the_public_parse():
    name, data = next(s for s in SAMPLES if s[0] == "generated 2 mixed")
    before = saveindex.BUILDS
    text = _texts(data)[0][1]
    assert saveindex.BUILDS == before                    # adopting a text builds nothing yet
    first = saveindex.of(text)
    assert first is not None and saveindex.BUILDS == before + 1
    assert saveindex.of_bytes(data) is first and saveindex.of(text) is first
    assert saveindex.BUILDS == before + 1
    # offsets: the text's and the bytes' name the same braces
    for k in range(0, first.count, 7):
        assert text[int(first.pos[k])] == chr(data[int(first.raw[k])]) == ("{" if first.opens[k] else "}")
    assert first.raw_close(int(first.raw[0])) == int(first.raw[int(first.mate[0])])
    assert first.raw_close(int(first.raw[0]) + 1) == -1


INDEX_ARRAYS = ("pos", "raw", "mate", "opens", "level", "quotes", "line_raw", "line_text")


def _same_index(a, b) -> bool:
    return all(saveindex.np.array_equal(getattr(a, name), getattr(b, name)) for name in INDEX_ARRAYS)


@needs_numpy
def test_637_the_second_text_of_the_same_bytes_gets_the_first_ones_twin_not_a_second_pass():
    """A live session holds two texts of each save: read_text's and the plugin views' (CRLF
    kept). The second one's index is worked out from the first one's, and is the index a pass
    of its own would have made."""
    twins = 0
    for name, data in SAMPLES:
        saveindex.forget()
        decoded = _decoded(data)
        if len(decoded) < 2:
            continue
        for order in (decoded, decoded[::-1]):
            saveindex.forget()
            for _kind, text, crlf, multibyte in order:
                saveindex.adopt(text, data, crlf=crlf, multibyte=multibyte)
            before = saveindex.BUILDS
            first = saveindex.of(order[0][1])
            if first is None:
                assert saveindex.of(order[1][1]) is None, name
                continue
            assert saveindex.BUILDS == before + 1
            second = saveindex.of(order[1][1])
            assert second is not None and saveindex.BUILDS == before + 1, name
            assert second is not first and second.raw is first.raw and second.mate is first.mate
            assert (second.crlf, second.multibyte) == (order[1][2], order[1][3])
            direct = saveindex.build(data, crlf=order[1][2], multibyte=order[1][3])
            assert _same_index(second, direct), (name, order[1][0])
            assert _same_index(first, saveindex.build(data, crlf=order[0][2], multibyte=order[0][3]))
            twins += 1
    assert twins >= 40


@needs_numpy
def test_637_only_a_text_a_save_reader_decoded_has_an_index():
    """A caller that read the file itself (the production ledger does) gets no index: one pass
    over the save for a single look would cost more than its scan, and push a kept one out."""
    name, data = next(s for s in SAMPLES if s[0] == "generated 3 mixed")
    (_, text), (_, written) = _texts(data)
    held = saveindex.of(text)
    before = saveindex.BUILDS
    stray = (text + " ")[:-1]                               # the same characters, another object
    assert stray == text and stray is not text
    assert saveindex.of(stray) is None and saveindex.BUILDS == before
    assert sg.line_matches(stray, re.compile(r"countries=\{"), "") is None
    assert sg._entry_spans(stray) == sg._entry_spans(text)
    assert industry_save.find(stray, "countries", 0) == industry_save.find(text, "countries", 0)
    assert saveindex.of(text) is held and saveindex.of(written) is not None    # still there


@needs_numpy
def test_637_a_reader_that_wants_lf_text_takes_the_shared_one_not_a_copy_of_the_save():
    name, data = next(s for s in SAMPLES if s[0] == "generated 4 crlf")
    (_, text), (_, written) = _texts(data)
    assert "\r\n" in written and "\r\n" not in text
    assert sg.unix_text(written) is text                   # read_text's own object
    assert sg.unix_text(text) is text
    scan = savescan.SaveScan(written)
    assert scan.text is text
    stray = (written + " ")[:-1]
    assert sg.unix_text(stray) == text and sg.unix_text(stray) is not text
    assert savescan.SaveScan(stray).text == text
    saveindex.forget()                                      # the shared text is gone: a copy
    assert sg.unix_text(written) == text and sg.unix_text(written) is not text


@needs_numpy
def test_637_the_watch_decodes_its_save_once_and_its_text_has_an_index(tmp_path):
    name, data = next(s for s in SAMPLES if s[0] == "generated 5 mixed")
    watch = WP.WorldWatch(tmp_path, None, "SOV")
    watch._data = (("autosave.hoi4", 1.0, len(data)), data)
    text = watch.save_text()
    assert text == data.decode("utf-8") and watch.save_text() is text
    index = saveindex.of(text)
    assert index is not None and (index.crlf, index.multibyte) == (False, True)
    assert _same_index(index, saveindex.build(data, crlf=False, multibyte=True))
    # a save that is not UTF-8 is decoded leniently, as it was, and scanned without an index
    broken = data.replace("Ærø".encode(), b"\xc6r\xf8")
    assert broken != data
    watch._data = (("autosave.hoi4", 2.0, len(broken)), broken)
    lenient = watch.save_text()
    assert lenient == broken.decode("utf-8", errors="replace") and "\ufffd" in lenient
    assert saveindex.of(lenient) is None


# --- the tokenizer and the parser ---------------------------------------------------------------


def _same_parse(text: str):
    try:
        want = sg._parse_clausewitz_loop(text)
    except Exception as exc:  # noqa: BLE001 - whatever the loop raises, the new reading raises too
        with pytest.raises(type(exc)):
            sg.parse_clausewitz(text)
        return None
    got = sg.parse_clausewitz(text)
    assert got == want and repr(got) == repr(want), text[:200]
    return got


def test_637_a_save_block_parses_as_it_did_one_token_at_a_time():
    plain = 0
    for _name, text in _each_text():
        spans = sg._entry_spans_scan(text)
        for found in spans.values():
            for start, end in found:
                block = text[start:end]
                plain += sg._plain_tokens(block) is not None
                _same_parse(block)
        _same_parse(text)
    assert plain > 300, "no block took the new path: the comparison compared nothing"


TOKENS = ['{', '}', '=', '"', '"a b"', '"{"', '"}"', '"="', '""', '"x=y"', 'key', 'k2', '_items', '1',
          '-2.5', 'yes', '"q', 'a"b"c', '#', '# c }', '\\', '"\\""', '\x00', 'é', '日本', ' ', '\t', '\n',
          '\r\n', '\x0b', '\x0c', '\x1c', '\x1f', '\x85', '\xa0', '\u2028', '\u3000', '\ufeff']


def test_637_any_token_soup_parses_as_it_did_one_token_at_a_time():
    rng = random.Random(637)
    plain = 0
    for _ in range(4000):
        text = "".join(rng.choice(TOKENS) + rng.choice(["", " ", " ", "\n"])
                       for _ in range(rng.randint(0, 40)))
        plain += sg._plain_tokens(text) is not None
        _same_parse(text)
    # well-formed entries, the common case: both paths must agree there above all
    for _ in range(2000):
        parts = []
        for _ in range(rng.randint(1, 25)):
            roll = rng.random()
            if roll < 0.3:
                parts.append(rng.choice(["a", "b", "c", "_items"]) + "=" + rng.choice(["1", "x", '"s t"']))
            elif roll < 0.5:
                parts.append(rng.choice(["a", "b", "list"]) + "={")
            elif roll < 0.7:
                parts.append("}")
            elif roll < 0.8:
                parts.append("{")
            elif roll < 0.85:
                parts.append(rng.choice(["a=", "=", "a = = b", "a=}"]))
            else:
                parts.append(" ".join(str(rng.randint(0, 9)) for _ in range(rng.randint(1, 30))))
        text = rng.choice([" ", "\n", "\t", ""]).join(parts)
        plain += sg._plain_tokens(text) is not None
        _same_parse(text)
    assert plain > 2000, plain


def test_637_white_space_is_the_same_to_the_split_as_to_the_token_pattern():
    """str.split and the pattern's \\s must agree on every character, or a name with an odd
    space in it would be one token to one reading and two to the other."""
    spaces = [chr(c) for c in range(0x110000) if chr(c).isspace() or re.match(r"\s", chr(c))]
    assert len(spaces) >= 25
    for ch in spaces + ["\x1b", "\x7f", "\u200b", "\u2060", "\u180e"]:
        text = f"a{ch}b=1{ch}c{ch}{ch}d"
        assert sg._plain_tokens(text) == sg.TOKEN.findall(text), hex(ord(ch))
        _same_parse(text)


# --- the public parse ---------------------------------------------------------------------------


def _public(world) -> dict:
    return dataclasses.asdict(world)


@needs_numpy
def test_637_the_public_parse_walks_the_index_to_the_same_world(monkeypatch):
    read = 0
    for name, data in SAMPLES:
        saveindex.forget()
        walked = WP.parse(data)
        indexed = saveindex.of_bytes(data) is not None
        monkeypatch.setattr(saveindex, "ENABLED", False)
        saveindex.forget()
        try:
            assert saveindex.of_bytes(data) is None
            scanned = WP.parse(data)
        finally:
            monkeypatch.setattr(saveindex, "ENABLED", True)
        full = WP.parse(data, skip=False)
        assert _public(walked) == _public(scanned) == _public(full), name
        assert repr(walked) == repr(scanned) == repr(full), name
        read += indexed and bool(walked.countries)
    assert read >= 6, "no sample with countries was walked by the index"


@needs_numpy
def test_637_the_public_walk_makes_the_same_reader_calls_as_the_token_loop(monkeypatch):
    """Not only the same world: the same calls in the same order, so a reader that keeps state
    between them (the block it is in, the key it last saw) cannot tell the two apart."""
    calls: list[tuple] = []
    for name_ in ("opened", "value", "closed"):
        real = getattr(WP._Reader, name_)

        def wrap(self, *args, _real=real, _name=name_):
            calls.append((_name,) + args)
            return _real(self, *args)

        monkeypatch.setattr(WP._Reader, name_, wrap)
    compared = 0
    for name, data in SAMPLES:
        if saveindex.of_bytes(data) is None:
            continue
        del calls[:]
        WP.parse(data)
        walked = list(calls)
        monkeypatch.setattr(saveindex, "ENABLED", False)
        saveindex.forget()
        del calls[:]
        try:
            WP.parse(data)
        finally:
            monkeypatch.setattr(saveindex, "ENABLED", True)
            saveindex.forget()
        assert walked == calls, name
        compared += len(walked)
    assert compared > 5000


# --- the readers that look lines up ---------------------------------------------------------------


def _characters(text: str):
    c = world_full.Characters(text)
    return c._start, c._end, dict(c._at), list(c._ids), list(c._offsets)


def _characters_before(text: str):
    """world_full.Characters.__init__ as it was: three multiline patterns over the save."""
    match = re.search(r"^character_manager[ \t]*=[ \t]*\{", text, re.M)
    if not match:
        return 0, 0, {}, [], []
    after = world_full._AFTER_CHARACTERS.search(text, match.end())
    start = match.start()
    end = after.start() if after else sg.matching_brace(text, match.end() - 1)
    at = {}
    for m in re.finditer(r"^\t+id=\{ id=(\d+) type=73 \}[ \t]*$", text[start:end], re.M):
        at[int(m.group(1))] = start + m.start()
    ids = sorted(at, key=at.get)
    return start, end, at, ids, [at[i] for i in ids]


def _country_order_before(text: str) -> list[str]:
    match = re.search(r"^countries[ \t]*=[ \t]*\{", text, re.M)
    if not match:
        return []
    begin = match.end()
    after = world_full._AFTER_COUNTRIES.search(text, begin)
    end = after.start() if after else sg.matching_brace(text, begin - 1)
    first = re.compile(r"^([ \t]*)[A-Za-z0-9_\-]+[ \t]*=", re.M).search(text, begin)
    if not first:
        return []
    pattern = re.compile(rf"^{re.escape(first.group(1))}([A-Za-z0-9_]{{3}})[ \t]*=[ \t]*\{{", re.M)
    return [m.group(1) for m in pattern.finditer(text, begin, end)]


def _leader_skills_before(text: str) -> dict:
    out: dict[str, tuple[int, int]] = {}
    found = list(world._RANK_BLOCK.finditer(text))
    for i, m in enumerate(found):
        end = min(m.end() + 3000, found[i + 1].start() if i + 1 < len(found) else len(text))
        chunk = text[m.end():end]
        cut = chunk.find("character={")
        if cut >= 0:
            chunk = chunk[:cut]
        a, d = world._ATTACK.search(chunk), world._DEFENSE.search(chunk)
        out[m.group(1)] = (int(a.group(1)) if a else 0, int(d.group(1)) if d else 0)
    return out


def _cosmetic_before(text: str) -> dict[str, str]:
    start = text.find("\ncountries={")
    out: dict[str, str] = {}
    tag = None
    for found, cosmetic in world._COSMETIC.findall(text, start) if start >= 0 else ():
        if found:
            tag = found
        elif tag:
            out.setdefault(tag, cosmetic)
    return out


def _heads_before(text: str):
    start = text.find("\ncountries={")
    if start < 0:
        return [], []
    heads = [(m.start(), m.group(1)) for m in world._COUNTRY_HEAD.finditer(text, start)]
    return [p for p, _ in heads], [t for _, t in heads]


def _root_blocks_before(text: str, key: str):
    needle = "\n" + key
    starts = [0] if text.startswith(key) else []
    pos = text.find(needle)
    while pos != -1:
        starts.append(pos + 1)
        pos = text.find(needle, pos + 1)
    return [(begin, m.end() - 1) for begin in starts
            if (m := sg._ASSIGNS_BLOCK.match(text, begin + len(key)))]


def _country_lines_before(text: str) -> list[tuple]:
    start = re.search(r"(?m)^countries=\{", text)
    return [(m.group(1) or "", m.group(2) or "", m.group(3) or "")
            for m in peace._COUNTRY_LINE.finditer(text, start.end() if start else 0)]


def _country_lines_now(text: str) -> list[tuple]:
    start = sg.line_search(text, peace._COUNTRIES_BODY, peace._COUNTRIES_LINE)
    return [(m.group(1) or "", m.group(2) or "", m.group(3) or "")
            for m in peace._country_lines(text, start.end() if start else 0)]


def _savescan(text: str):
    scan = savescan.SaveScan(text)
    scan._index()
    return dict(scan._spans), list(scan._order)


def _savescan_before(text: str):
    spans: dict = {}
    order: list = []
    text = text.replace("\r\n", "\n") if "\r\n" in text[:200] else text
    start = text.find("\ncountries={")
    if start < 0:
        return spans, order
    end = text.find("\nfaction={", start)
    if end < 0:
        end = sg.matching_brace(text, start + len("\ncountries="))
    found = list(savescan._COUNTRY.finditer(text, start, end))
    for i, m in enumerate(found):
        stop = found[i + 1].start() if i + 1 < len(found) else end
        spans.setdefault(m.group(1), (m.start(), stop))
        order.append(m.group(1))
    return spans, order


def _industry_find_before(text: str, key: str, indent: int, start: int = 0):
    m = re.compile(rf"(?m)^\t{{{indent}}}{re.escape(key)}=\{{").search(text, start, len(text))
    if m is None:
        return None
    return m.end() - 1, _industry_close_scan(text, m.end() - 1)


ROOTS = ("countries", "states", "GER", "id", "none")

#: Each reader, and the reading it replaced (written out above from the code before the change,
#: with the patterns that code used, which the modules still hold).
READERS = [
    ("characters", _characters, _characters_before),
    ("country order", world_full._country_order, _country_order_before),
    ("leader skills", world.leader_skills, _leader_skills_before),
    ("cosmetic tags", world.read_cosmetic, _cosmetic_before),
    ("country heads", world._country_heads, _heads_before),
    ("root blocks", lambda t: [sg._find_root_blocks(t, k) for k in ROOTS],
     lambda t: [_root_blocks_before(t, k) for k in ROOTS]),
    ("peace: cores and claims", _country_lines_now, _country_lines_before),
    ("save scan", _savescan, _savescan_before),
    ("industry: a country's block", lambda t: [industry_save.find(t, k, n) for k, n in
                                               (("GER", 1), ("SOV", 1), ("units", 2), ("countries", 0))],
     lambda t: [_industry_find_before(t, k, n) for k, n in
                (("GER", 1), ("SOV", 1), ("units", 2), ("countries", 0))]),
]


@needs_numpy
@pytest.mark.parametrize("label,now,before", READERS, ids=[r[0] for r in READERS])
def test_637_a_reader_finds_by_the_index_what_its_patterns_found(label, now, before, monkeypatch):
    something = 0
    for name, text in _each_text():
        want = before(text)
        assert now(text) == want, name
        indexed = saveindex.of(text) is not None
        something += indexed and bool(want) and want not in ((0, 0, {}, [], []), ([], []), ({}, []))
        # and with the index switched off, the same reader on its old way
        monkeypatch.setattr(saveindex, "ENABLED", False)
        saveindex.forget()
        sg._TEXT_MEMO = None
        try:
            assert now(text) == want, name
        finally:
            monkeypatch.setattr(saveindex, "ENABLED", True)
            sg._TEXT_MEMO = None
    assert something >= 4, f"{label}: no indexed sample had anything to find"


@needs_numpy
def test_637_claims_dynamic_tags_and_the_peace_facts_read_the_same_without_the_index(monkeypatch):
    compared = 0
    for name, text in _each_text():
        if saveindex.of(text) is None:
            continue
        got = (diplomacy_claims._country_spans(text), world.dynamic_tags(text),
               dataclasses.asdict(peace.read_save(text)), peace.saved_aims(text, "GER"),
               peace._section(text, "states"), industry_save.read(text, "GER", key=None).__dict__)
        monkeypatch.setattr(saveindex, "ENABLED", False)
        saveindex.forget()
        sg._TEXT_MEMO = None
        try:
            want = (diplomacy_claims._country_spans(text), world.dynamic_tags(text),
                    dataclasses.asdict(peace.read_save(text)), peace.saved_aims(text, "GER"),
                    peace._section(text, "states"), industry_save.read(text, "GER", key=None).__dict__)
        finally:
            monkeypatch.setattr(saveindex, "ENABLED", True)
            sg._TEXT_MEMO = None
        assert repr(got) == repr(want), name
        compared += 1
    assert compared >= 40
