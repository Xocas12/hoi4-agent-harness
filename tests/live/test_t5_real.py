"""Track 5 on the real save, log and install. Opt-in: HOI4_REAL_SAVE=1.

Inputs are copied into tmp_path first; the install is only read. Nothing prints the save
header's player field: the only header fact read is the ironman flag.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("HOI4_REAL_SAVE") != "1",
                                reason="real-save test: set HOI4_REAL_SAVE=1")

from hoi4_harness import mb_ops, memchannel, mod_docs, modgen, modlines  # noqa: E402

DOCS = Path(os.environ.get("HOI4_DOCS_DIR")
            or Path.home() / "OneDrive" / "Documents" / "Paradox Interactive" / "Hearts of Iron IV")
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
REPO_MOD = Path(__file__).resolve().parents[2] / "mod" / "llm_bridge"


def _copy(tmp_path: Path, src: Path) -> Path:
    if not src.is_file():
        pytest.skip(f"{src.name} not here")
    dst = tmp_path / "in" / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


@pytest.fixture(scope="module")
def index():
    from hoi4_harness import baked

    if not GAME.exists():
        pytest.skip("no HOI4 install")
    return baked.offline_channel(GAME, "SOV")


def test_intel_thresholds_are_values_the_defines_gate_items_at():
    """Both directions: every band edge is a gate level of the 1.20 defines, and every gate
    level is a band edge (else floor(band) hides an item the game shows: 0.4 was missing)."""
    text = (GAME / "common" / "defines" / "00_defines.lua").read_text(encoding="utf-8", errors="replace")
    gates = modlines.intel_gate_values(text)
    assert "CIVILIAN_MIN_INTEL_TO_SHOW_RAIL_STAUS" in gates[0.4]
    assert "NAVAL_DOMINANCE_INTEL_LOW" in gates[0.4]
    assert all("RANGE_AT_LOWEST" not in name for names in gates.values() for name in names)
    for threshold in modlines.INTELB_THRESHOLDS:
        assert threshold in gates, threshold
    for level, names in gates.items():
        assert level in modlines.INTELB_THRESHOLDS, (level, names)


def test_real_ledger_gives_per_target_bands_where_the_old_line_gave_one_value(tmp_path):
    """The old intel line logged one value set per date for every target (fog audit). The bands
    of the save's own ledger differ by target, so the new line carries what the old one lost."""
    from hoi4_harness import world_file, world_full
    from hoi4_harness.adapters import savegame as sg

    save = _copy(tmp_path, DOCS / "save games" / "autosave.hoi4")
    assert not memchannel.save_is_ironman(save)               # a text, non-ironman save
    text = sg.read_text(save)
    order = world_full.country_order(text)
    ledger = world_file.read_ledger(save, "GER", order)
    assert len(ledger) > 20
    rows = {}
    for tag, intel in ledger.items():
        rows[tag] = tuple(modlines.band_of(getattr(intel, k) or 0.0)
                          for k in ("civilian", "army", "navy", "air"))
        for kind, band in zip(("civilian", "army", "navy", "air"), rows[tag], strict=True):
            level = getattr(intel, kind) or 0.0
            assert modlines.floor(band) <= level                # the gate never shows more
    assert len(set(rows.values())) >= 8, sorted(set(rows.values()))

    log = _copy(tmp_path, DOCS / "logs" / "game.log")
    old = [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines()
           if "|v5|intel|tag=GER|" in line]
    by_date: dict[str, set] = {}
    for line in old:
        date = line.split("][", 1)[1].split("]", 1)[0]
        values = tuple(re.findall(r"\|(?:civ|army|navy|air)=([^|]+)", line))
        by_date.setdefault(date, set()).add(values)
    if by_date:
        # the bug the bands replace: one value set for every target on (nearly) every tick
        single = sum(1 for v in by_date.values() if len(v) == 1)
        assert single >= 0.95 * len(by_date), (single, len(by_date))


def test_real_log_mb_lines_parse_and_old_lines_are_ignored(tmp_path):
    log = _copy(tmp_path, DOCS / "logs" / "game.log")
    follow = memchannel.LogFollower(log, from_end=False)
    lines = follow()
    assert len(lines) > 50000
    assert [modlines.parse_mb(x) for x in lines if "LLMB" in x][:2000].count(None) == 2000
    assert all(modlines.parse_intelb(x) is None for x in lines[:5000])
    assert follow() == []


def test_full_install_generation_on_the_real_playset(tmp_path, index):
    """What an install writes: the playset probe with pc lines, the mailbox ops for two
    countries over every state, the switch on. Then the whole installed mod passes the
    documentation check. Sizes and times are printed for the report."""
    mod = tmp_path / "llm_bridge"
    shutil.copytree(REPO_MOD, mod)
    channel = index
    started = time.perf_counter()
    modgen.write_probe(mod, channel.index)
    probe_s = time.perf_counter() - started
    pc = (mod / modgen.PC_PATH).read_text(encoding="utf-8")
    assert pc.count("state = ") > 900 and "controls_province" in pc
    tables = mb_ops.Tables.from_index(channel.index)
    ops = mb_ops.all_ops(mb_ops.baked_body_fn(channel))
    started = time.perf_counter()
    written = mb_ops.install(mod, ["SOV", "GER"], tables, ops)
    ops_s = time.perf_counter() - started
    modgen.write_live_config(mod, True)
    sizes = {p.name: p.stat().st_size for p in written}
    sov = (mod / mb_ops.ops_file("SOV")).read_text(encoding="utf-8")
    refused = re.findall(r"^# op (\d+) (\S+) not generated: (.*)$", sov, flags=re.M)
    leaves_ok = sov.count(mb_ops.ok_call(1))          # llmb_r1 = yes: the leaves' "ran" (#438)
    leaves_refused = None
    # the surface op's leaf calls the press tree install_live writes (#428); install alone does not
    from hoi4_harness import surface_ops

    checker = mod_docs.check(mod, also_defined=set(mod_docs.playset_defined(GAME))
                             | {surface_ops.press_effect(t) for t in ("SOV", "GER")})
    report = {"probe_and_pc_s": round(probe_s, 1), "ops_two_tags_s": round(ops_s, 1),
              "bytes": sizes, "pc_bytes": len(pc), "ops_not_generated": refused,
              "leaves_ok": leaves_ok, "leaves_refused": leaves_refused,
              "undocumented": checker.missing[:5]}
    print(json.dumps(report, indent=1))
    assert checker.missing == []
    assert leaves_ok > 1000
    # 12 MB when this was written; Track 8 made a front order role-aware (it clears and sets the
    # own and the foe flags in two branches, front_orders.effect), so op 13's leaf went from about
    # 400 to 824 characters and the every-state worst case to ~14 MB. #438 (no indentation, the
    # llmb_r1/llmb_r2 ok-sets, ai_directive as two trees): 4.55 MB with these tables (every state,
    # no province domain), and 2.42 MB with SOV's own states below.
    assert sizes["llm_bridge_mb_ops_SOV.txt"] < 5_000_000
    # with the states a country can order (its own and its neighbours'), as Track 3 should pass
    own = [int(s) for s, info in channel.index.states.items() if info.owner in ("SOV",)]
    small = mb_ops.dispatch_text("SOV", ops, tables, states=own)
    print(json.dumps({"sov_states": len(own), "sov_ops_bytes_own_states": len(small.encode())}))
    assert len(small.encode()) < 2_700_000
    tables_json = json.loads((mod / mb_ops.TABLES_FILE).read_text(encoding="utf-8"))
    assert tables_json["ops"]["change_law"]["op"] == 11


def test_pc_bit_order_is_the_map_layer_order(index):
    from hoi4_harness.mapdata import MapLayer

    order = modgen.state_provinces(index.index.playset)
    layer = MapLayer(width=0, height=0, provinces={}, adjacent={}, straits={})
    layer._read_states(index.index.playset)
    assert order == {sid: list(s.provinces) for sid, s in layer.states.items()}
    assert len(order) > 900 and max(len(p) for p in order.values()) > 16   # multi-chunk states exist
