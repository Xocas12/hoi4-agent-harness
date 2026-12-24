"""Track 9b on real saves: the espionage and DLC pages, the alerts and the patched MIO files.
Opt-in: HOI4_REAL_SAVE=1. Inputs are copied into tmp_path; nothing under the user folder or the
install is written."""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import dlc_page, domain_glue, mio, spy_page
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.identifiers import Playset

pytestmark = pytest.mark.skipif(os.environ.get("HOI4_REAL_SAVE") != "1",
                                reason="real-save test: set HOI4_REAL_SAVE=1")

USER = Path(os.path.expanduser("~")) / "OneDrive" / "Documents" / "Paradox Interactive" / "Hearts of Iron IV"
SAVES = USER / "save games"
GAME = Path(r"C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def _copy(tmp_path, name: str) -> str:
    src = SAVES / name
    if not src.exists():
        pytest.skip(f"no {name}")
    dst = tmp_path / name
    shutil.copyfile(src, dst)
    return sg.read_text(dst)


def _ctx(text, tag, **kw):
    return SimpleNamespace(tag=tag, player="SOV", save_text=text, public=None, world=None,
                           index=None, intel={}, game_dir=GAME, **kw)


@pytest.fixture(scope="module")
def save41(tmp_path_factory):
    return _copy(tmp_path_factory.mktemp("s41"), "autosave.hoi4")


@pytest.fixture(scope="module")
def save43(tmp_path_factory):
    return _copy(tmp_path_factory.mktemp("s43"), "GER_1943_10_11_01.hoi4")


def test_every_page_renders_on_the_1941_save_and_shows_what_the_screens_do(save41):
    started = time.time()
    pages = domain_glue.render_all(_ctx(save41, "GER"))
    took = time.time() - started
    print(f"\n16 pages for GER on the 1941 save: {took:.1f}s, "
          f"{sum(len(p) for p in pages.values())} chars")
    assert not [p for p, text in pages.items() if "page failed" in text]
    spy = pages["espionage.md"]
    assert "Name: Abwehr" in spy and "Operative slots: 8" in spy
    # Another country's agency is never on GER's page.
    others = set(re.findall(r'\tintelligence_agency=\{\n\t\t\tname="([^"]+)"', save41)) - {"Abwehr"}
    assert others and not [n for n in others if n in spy]
    assert "- from SOV: 69 states" in pages["dlc/occupation.md"]
    assert "GER_plan_z" in pages["dlc/decisions_missions.md"]
    assert "faction: axis" in pages["dlc/faction.md"]
    sellers = re.findall(r"(?m)^- [A-Z][A-Z0-9]{2}: ", pages["dlc/market.md"])
    assert len(sellers) >= 20
    assert "lend_lease from D08" in pages["dlc/volunteers_lend_lease.md"]
    assert took < 90


def test_balance_of_power_on_the_real_save_finds_the_active_range(save41):
    page = dlc_page.bop_page(_ctx(save41, "FIN"))
    assert "FIN_power_balance" in page and "Value -0.950" in page
    assert "Active range: " in page
    assert "FIN" not in dlc_page.bop_page(_ctx(save41, "GER")).split("\n", 1)[1]


def test_exiles_and_lend_lease_on_the_1943_save(save43):
    ex = dlc_page.read_exile(save43, "POL")
    assert ex["exiled_in"] == "ENG"
    assert len(ex["exiles"]) == 7 and {e["host"] for e in ex["exiles"]} == {"ENG"}
    ll = dlc_page.read_lend_lease(save43, "GER")
    assert {"to": "JAP", "since": "1943.7.9", "ic_given": 456.0} in ll["sent"]


def test_the_detectors_between_two_real_saves(save41, save43):
    started = time.time()
    alerts = spy_page.detect_save(_ctx(save41, "GER"), _ctx(save43, "GER")) + \
        dlc_page.detect_save(_ctx(save41, "GER"), _ctx(save43, "GER"))
    print(f"\n{len(alerts)} alerts in {time.time() - started:.1f}s: "
          + "; ".join(sorted({a.kind for a in alerts})))
    assert alerts and all(a.tag == "GER" and 1 <= a.severity <= 3 for a in alerts)
    assert len({a.key for a in alerts}) == len(alerts)


def test_the_real_mio_files_patch_and_parse():
    if not (GAME / "common" / "military_industrial_organization").is_dir():
        pytest.skip("needs the HOI4 install")
    index = SimpleNamespace(playset=Playset.from_paths(GAME), tags=set(), states={})
    started = time.time()
    files = mio.live_mod_files(index, "GER")
    size = sum(len(t) for t in files.values())
    print(f"\nlive MIO files: {len(files)} files, {size / 1e6:.1f} MB, {time.time() - started:.1f}s")
    for rel, text in files.items():
        body = text.split("\n", 1)[1]
        assert body.count("{") == body.count("}"), rel
    policies = [t for r, t in files.items() if "/policies/" in r]
    assert policies and all("has_mio_flag = llmb_pol " in t for t in policies)
    known = mio.policies(index)
    assert "mio_policy_general_ruthless_contracts" in known
    line, = mio.attach_mio_policy({"mio": "GER_henschel_organization",
                                   "policy": "mio_policy_general_ruthless_contracts"}, "GER", index)
    n = mio.row(mio.policy_table(index), "mio_policy_general_ruthless_contracts")
    assert f"set_mio_flag = {{ flag = llmb_pol value = {n} }} }}" in line
    # Every policy and every trait has its own row: no two share a flag value.
    assert len(set(mio.policy_table(index))) == len(known)
    lib = mio.library(index)
    table = mio.trait_table(lib)
    assert len(set(table)) == len(table) and all(t in table for m in lib.mios for t in lib.tree(m))


def test_no_mod_line_of_this_track_in_the_real_log_is_misread(tmp_path):
    log = USER / "logs" / "game.log"
    if not log.exists():
        pytest.skip("no game.log")
    copy = tmp_path / "game.log"
    shutil.copyfile(log, copy)
    lines = copy.read_text(encoding="utf-8", errors="replace").splitlines()
    # Lines of other kinds are never taken for spy or dlc lines.
    for tag in ("GER", "SOV"):
        for a in spy_page.detect_lines(lines, tag) + dlc_page.detect_lines(lines, tag):
            assert a.kind.startswith(("spy_", "dlc_"))
    assert all(spy_page.parse_line(x) is None for x in lines if "LLMB|v5|spy|" not in x)
