"""#914: the two vanilla files whose braces do not balance at the end of the file are read as the
game reads them; any other imbalance is still refused."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import baked
from hoi4_harness import steer_patch as sp
from hoi4_harness.event_steer import EDGES, _Doc

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
SUB = "common/doctrines/subdoctrines/sea/navy_submarine_doctrines.txt"
TSR = "common/national_focus/TSR_lingguang_incident_joint_branch.txt"


@pytest.mark.parametrize("text", [
    "a = { x = 1 }\n}\n",                    # a stray } at the end
    "a = { x = 1 }\n}\n# note\n}\n",          # more of them, comments between
    "a = { x = 1 }\nb = { y = { z = 2 } \n",  # the last top-level block left open
])
def test_914_end_of_file_cases_are_read(text):
    doc = _Doc(text, strict=EDGES)
    assert doc.close
    with pytest.raises(ValueError):
        _Doc(text)                            # strict is unchanged


@pytest.mark.parametrize("text", [
    "a = { x = 1 }\n}\nb = { y = 2 }\n",      # a stray } with an entry after it
    "a = { x = { y = 1\n",                    # two blocks open at the end: where one ends is a guess
    "a = { x = 1 }\n} c = d\n",               # a stray } with a value after it
])
def test_914_any_other_imbalance_is_still_refused(text):
    with pytest.raises(ValueError):
        _Doc(text, strict=EDGES)


@pytest.fixture(scope="module")
def vanilla():
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    index = baked.offline_channel(INSTALL, "GER").index
    return index, sp.build(index)


def test_914_both_vanilla_files_are_read_and_get_rows(vanilla):
    index, catalog = vanilla
    assert SUB not in catalog.skipped and TSR not in catalog.skipped
    sub = [i for i in catalog.items if i.file == SUB]
    assert "long_range_submarines" in {i.id for i in sub} | {i.name for i in sub}
    assert any(i.file == TSR for i in catalog.items)


def test_914_a_submarine_doctrine_can_be_weighed_and_the_copy_is_the_original_plus_gates(vanilla):
    index, catalog = vanilla
    item = next(i for i in catalog.items if i.file == SUB and i.steerable)
    args = sp.want_args(index, item.kind, item.id, "more")
    assert args["row"] == item.row
    original = (INSTALL / SUB).read_text(encoding="utf-8-sig")
    patched, count = sp.patch_text(item.kind, original)
    assert count >= 1
    from test_417_steer_patch import strip

    assert strip(sp.HEADER + "\n" + patched) == original     # the gates and nothing else
