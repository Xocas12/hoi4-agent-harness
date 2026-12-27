"""#637: the whole-save check read a 75 MB save's text from its first character.

prodcmd.whole looks for the checksum line a finished save ends with. The pattern was searched
from the start of the text, so it was tried at each of the save's four million line breaks:
2.0 to 2.8 s of CPU for every save (measured 12-27 on a 1941 save), in the production ledger's
thread of each responder, and again in the production route and the desk, beside the world
tree's build. The line can only start at the text's last line break, so the search starts
there: the same answer in under a millisecond."""

from __future__ import annotations

import re

import pytest

from hoi4_harness import prodcmd

_BEFORE = re.compile(r'(?:\A|\n)checksum="[0-9A-Fa-f]+"\Z')


def before(text: str) -> bool:
    """prodcmd.whole as it was."""
    if text.count("{") != text.count("}"):
        return False
    end = text.rstrip()
    return end.endswith("}") or _BEFORE.search(end) is not None


BODY = 'date="1936.1.1.12"\ncountries={\n\tGER={\n\t\tname="Reich"\n\t}\n}\n'
CASES = [
    "",
    "\n",
    'checksum="ab12"',                                     # the line alone
    '\nchecksum="ab12"',
    'checksum="ab12"\n',
    BODY,                                                  # ends with its last block's brace
    BODY.rstrip(),
    BODY + 'statistics_collection_enabled=no\nchecksum="9fb4d1bd00189a27b6b6666acb34a1ac"',
    BODY + 'statistics_collection_enabled=no\r\nchecksum="9FB4D1BD"\r\n',
    BODY + 'checksum="9fb4d1bd"   \n\n',
    BODY + 'statistics_collection_enabled=no\n',           # all but the checksum
    BODY + 'statistics_collection_enabled=no\nchecksum="9fb4d1',      # the checksum cut short
    BODY + 'checksum="not hex"',
    BODY + 'x=1 checksum="ab12"',                          # not a line of its own
    BODY + 'checksum="ab12"\nx=1',                         # not the last line
    BODY + 'checksum="ab12"\nchecksum="cd34"',
    BODY[: len(BODY) // 2],                                # braces still open
    BODY[: len(BODY) // 2] + '\nchecksum="ab12"',
    'a={ b="}" }\nchecksum="ab12"',
    "a=1\nb=2",
    "a=1\nb={ }",
    'checksum="ab12"\na={ }',
]


@pytest.mark.parametrize("text", CASES)
def test_637_the_whole_save_check_answers_as_it_did(text):
    assert prodcmd.whole(text) == before(text)


def test_637_the_cases_cover_both_answers():
    answers = [before(text) for text in CASES]
    assert answers.count(True) >= 8 and answers.count(False) >= 8


def test_637_the_checksum_line_is_looked_for_from_the_last_line_break_on(monkeypatch):
    class Spy:
        def __init__(self, real):
            self.real, self.started = real, []

        def search(self, text, pos=0, *end):
            self.started.append(pos)
            return self.real.search(text, pos, *end)

    spy = Spy(prodcmd._CHECKSUM)
    monkeypatch.setattr(prodcmd, "_CHECKSUM", spy)
    text = BODY * 2000 + 'statistics_collection_enabled=no\nchecksum="9fb4d1bd00189a27"'
    assert prodcmd.whole(text)
    assert spy.started == [text.rfind("\n")]               # not from the save's first character
    assert not prodcmd.whole(text[:-10])                   # the checksum cut short
    assert spy.started == [text.rfind("\n")] * 2
