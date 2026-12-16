"""Track 9a on the real 1941 autosave and game.log. Opt-in: HOI4_REAL_SAVE=1.

Inputs are copied into tmp_path first; the game install is only read. The save header's player
field is read to prove it never reaches a page, and is never printed.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("HOI4_REAL_SAVE") != "1",
                                reason="real-save test: set HOI4_REAL_SAVE=1")

from hoi4_harness import air_navy as AN  # noqa: E402
from hoi4_harness import air_page, navair_links, navy_page, world_public  # noqa: E402
from hoi4_harness.identifiers import IdentifierIndex, Playset  # noqa: E402

DOCS = Path(os.environ.get("HOI4_DOCS_DIR")
            or Path.home() / "OneDrive" / "Documents" / "Paradox Interactive" / "Hearts of Iron IV")
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    src = DOCS / "save games" / "autosave.hoi4"
    if not src.is_file() or not (GAME / "map").is_dir():
        pytest.skip("no autosave or no HOI4 install")
    tmp = tmp_path_factory.mktemp("t9a")
    save = tmp / "autosave.hoi4"
    shutil.copy2(src, save)
    log = tmp / "game.log"
    if (DOCS / "logs" / "game.log").is_file():
        shutil.copy2(DOCS / "logs" / "game.log", log)
    text = save.read_bytes().decode("utf-8", errors="replace")
    index = IdentifierIndex.build(Playset.from_paths(GAME))
    world = world_public.read(save)
    AN._PICTURE.clear()
    started = time.perf_counter()
    AN.picture(text)
    read_s = time.perf_counter() - started
    people = re.findall(r'(?m)^player="([^"]+)"', text[:4000])
    return {"text": text, "index": index, "world": world, "read_s": read_s, "log": log,
            "people": people}


def _ctx(real, tag):
    return navair_links.PageContext(tag=tag, player="", save_text=real["text"], public=real["world"],
                                    intel={}, index=real["index"])


def test_one_read_of_the_save_serves_every_page(real):
    print(f"\npicture(): {real['read_s']:.2f} s for {len(real['text']) / 1e6:.0f} MB")
    assert real["read_s"] < 6.0
    timings = {}
    for tag in ("SOV", "GER", "ENG", "ITA"):
        for name, mod in (("navy", navy_page), ("air", air_page)):
            started = time.perf_counter()
            page = mod.render(_ctx(real, tag))
            timings[f"{tag} {name}"] = (time.perf_counter() - started, len(page))
            assert len(page) <= mod.MAX_CHARS
            for person in real["people"]:
                assert f'"{person}"' not in page
    print("render (s, chars): " + ", ".join(f"{k} {v[0]:.2f}/{v[1]}" for k, v in timings.items()))
    assert max(t for t, _n in timings.values()) < 3.0


def test_no_foreign_navy_or_air_number_without_fog(real):
    """With no fog module on this branch every foreign total is ???; and no foreign task force or
    wing name reaches a page unless spotted."""
    data = AN.picture(real["text"])
    for tag in ("SOV", "GER", "ENG"):
        _friends, foes = AN.sides(real["world"], tag)
        navy = navy_page.render(_ctx(real, tag))
        air = air_page.render(_ctx(real, tag))
        section = navy.split("## Enemy navies", 1)[1].split("## Levers", 1)[0]
        for line in section.strip().splitlines()[1:]:
            assert re.fullmatch(r"- [A-Z0-9]{3}: ships \?\?\?, task forces \?\?\?, fleets \?\?\?", line), line
        foreign = air.split("## Enemy air forces", 1)[1].split("## Levers", 1)[0]
        for line in foreign.strip().splitlines()[1:]:
            assert re.fullmatch(r"- [A-Z0-9]{3}: wings \?\?\?", line), line
        for tf in data["fleets"]:
            if tf["tag"] in foes and len(tf["name"]) > 8:
                assert tf["name"] not in navy, f"{tag} page names a foreign task force"
        for rows in (data["air"].get(t, []) for t in foes):
            for w in rows:
                if len(w["wing"]) > 10:
                    assert w["wing"] not in air


def test_real_spotting_links_and_supremacy(real):
    data = AN.picture(real["text"])
    links = [(tf["tag"], tf["spotting_target"], tf["spotting_process"]) for tf in data["fleets"]
             if tf["spotting_target"]]
    print(f"\nspotting links in the save: {len(links)}; dominance regions: {len(data['dominance'])}; "
          f"sunk-convoy rows: {len(data['sunk_convoys'])}; battle reports: {len(data['combats'])}")
    assert links and all(0 <= p <= 100 for _t, _id, p in links)
    by_id = {tf["id"]: tf for tf in data["fleets"]}
    assert all(target in by_id for _t, target, _p in links)
    # every spotted target lists its spotter (the save keeps both ends)
    for _tag, target, _p in links:
        spotter_ids = {tf["id"] for tf in data["fleets"] if tf["spotting_target"] == target}
        assert spotter_ids & set(by_id[target]["spotters"])
    provinces, _names, _sea = AN.region_map(real["index"])
    seen_any = 0
    for tag, target, process in links:
        friends, foes = AN.sides(real["world"], tag)
        foes = foes | {by_id[target]["tag"]}     # count the link as hostile for the check
        seen = {s["id"]: s for s in AN.spotted(data, tag, friends, foes, provinces)}
        if process >= AN.SPOT_LOW:
            want = "exact" if process >= 100 else "medium" if process >= 70 else "low"
            got = seen.get(target)
            assert got and (got["level"] == want or got["how"] == "in battle"), (tag, target, process)
            seen_any += 1
    assert seen_any
    sov = navy_page.render(_ctx(real, "SOV"))
    assert "## Naval supremacy" in sov and "## Convoys" in sov


def test_air_contacts_are_the_countrys_own_record(real):
    data = AN.picture(real["text"])
    newest = max((r["hours"] for t in ("GER", "ENG") for rows in data["contacts"](t).values()
                  for r in rows), default=0)
    save_h = AN.date_hours(data["date"])
    print(f"\nnewest air contact {AN.hours_date(newest)} for a save dated {data['date']}")
    assert 0 <= save_h - newest <= 24 * 7       # the epoch reading is right to within days
    ger = air_page.render(_ctx(real, "GER"))
    met = ger.split("## Enemy air you met", 1)[1].split("##", 1)[0]
    assert "ENG" in met


def test_old_log_lines_raise_no_navy_or_air_alert(real):
    if not real["log"].is_file():
        pytest.skip("no game.log")
    lines = real["log"].read_text(encoding="utf-8", errors="replace").splitlines()
    found = [a for line in lines for tag in ("SOV", "GER")
             for a in navy_page.alerts_from_line(line, tag) + air_page.alerts_from_line(line, tag)]
    print(f"\n{len(lines)} game.log lines, {len(found)} navy/air alerts")
    assert found == []        # the real log predates the |an| lines: no false wake-ups


def test_the_same_save_twice_raises_nothing(real):
    ctx = _ctx(real, "SOV")
    assert navy_page.detect(ctx, ctx) == [] and air_page.detect(ctx, ctx) == []
