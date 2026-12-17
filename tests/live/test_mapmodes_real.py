"""Track 6 on real saves: pixels sampled against the save. Opt-in: HOI4_REAL_SAVE=1.

Inputs are copied into tmp_path first; the game install is only read. The save header's player
field is read to prove it never reaches an output, and is never printed.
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

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

from hoi4_harness import mapmodes  # noqa: E402
from hoi4_harness.identifiers import Playset  # noqa: E402

DOCS = Path(os.environ.get("HOI4_DOCS_DIR")
            or Path.home() / "OneDrive" / "Documents" / "Paradox Interactive" / "Hearts of Iron IV")
SAVES = DOCS / "save games"
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def _copy(tmp_path: Path, name: str) -> Path:
    src = SAVES / name
    if not src.is_file():
        pytest.skip(f"{name} not in the save folder")
    dst = tmp_path / "in" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


@pytest.fixture(scope="module")
def static():
    if not (GAME / "map" / "provinces.bmp").is_file():
        pytest.skip("no HOI4 install")
    playset = Playset.from_paths(GAME)
    return mapmodes._static(playset=playset)


def _header_people(save: Path) -> list[bytes]:
    """The header's ``user=`` values (the person's account name). Never printed."""
    return re.findall(rb'\buser="([^"]+)"', save.read_bytes()[:4000])


def _has(arr, x: int, y: int, colours, r: int = 2) -> bool:
    block = arr[max(0, y - r):y + r + 1, max(0, x - r):x + r + 1].reshape(-1, 3)
    want = np.array(list(colours), dtype=np.int16)
    return bool((np.abs(block[:, None, :].astype(np.int16) - want[None, :, :]).sum(axis=2) == 0).any())


def test_spr_momentum_1937_9_9_to_12_4(static, tmp_path):
    old = _copy(tmp_path, "SPR_1937_09_09_15.hoi4")
    new = _copy(tmp_path, "SPR_1937_12_04_15.hoi4")
    a, b = mapmodes.read_save(old), mapmodes.read_save(new)
    raw = {p for p in set(a.prov_ctl) | set(b.prov_ctl) if a.prov_ctl.get(p) != b.prov_ctl.get(p)}
    assert len(raw) == 280                      # the research count: province controller entries
    img = mapmodes.render(b, "SPR", "momentum", tmp_path / "maps" / "momentum.png", prev=a,
                          layer=static.layer, playset=static.playset)
    ca, _ = mapmodes.controller_array(a, static.layer)
    cb, _ = mapmodes.controller_array(b, static.layer)
    gained = [p for p in cb if cb[p] == "SPR" and ca.get(p) not in (None, "SPR")]
    lost = [p for p in cb if ca.get(p) == "SPR" and cb[p] != "SPR"]
    assert (len(gained), len(lost)) == (32, 12)
    assert f"{len(gained)} provinces gained by SPR, {len(lost)} lost" in img.note
    # a small theatre is widened rather than left under the plan's ~700-token floor
    assert 700 <= img.tokens <= mapmodes.MAX_TOKENS + 2
    arr = np.asarray(Image.open(img.path).convert("RGB"))[img.header_h:]
    # which province each output pixel shows, from the same raster the renderer used
    sub = mapmodes._Scene(b, "SPR", static).sample(img.crop, img.width, img.height - img.header_h)
    mostly = 0
    for provinces, colour, wrong in ((gained, mapmodes.GAINED, mapmodes.LOST),
                                     (lost, mapmodes.LOST, mapmodes.GAINED)):
        for p in provinces:
            px = arr[sub == p]
            assert len(px), f"province {p} outside the momentum crop"
            right = int((px == colour).all(axis=1).sum())
            assert right >= 0.1 * len(px), f"province {p}: {right}/{len(px)} pixels {colour}"
            assert not (px == wrong).all(axis=1).any(), f"province {p} shows {wrong}"
            mostly += right >= 0.5 * len(px)
    # a victory-point label may sit on a small province; nearly all must read clearly anyway
    assert mostly >= 0.9 * 44
    # and nothing else is painted as a gain or a loss
    changed = set(gained) | set(lost)
    marked = (arr == mapmodes.GAINED).all(axis=2) | (arr == mapmodes.LOST).all(axis=2)
    painted = set(np.unique(sub[marked]).tolist())
    assert painted <= changed


def test_twenty_state_centres_match_the_save_controller(static, tmp_path):
    save = _copy(tmp_path, "autosave.hoi4")
    sv = mapmodes.read_save(save)
    img = mapmodes.render(sv, "SOV", "control", tmp_path / "maps" / "control.png",
                          layer=static.layer, playset=static.playset)
    scene = mapmodes._Scene(sv, "SOV", static)
    focus = set(scene.side) | set(scene.enemies)
    arr = np.asarray(Image.open(img.path).convert("RGB"))
    candidates = []
    for sid, state in sorted(static.layer.states.items()):
        ctl = {scene.ctl_map[p] for p in state.provinces if p in scene.ctl_map}
        if len(ctl) != 1 or static.layer.state_pixels(sid) < 3000:
            continue
        try:
            xy = img.pixel_for(*static.layer.interior_point("state", sid))
        except Exception:  # noqa: BLE001
            continue
        if xy is not None:
            candidates.append((sid, ctl.pop(), xy))
    assert len(candidates) >= 20
    step = len(candidates) / 20
    picked = [candidates[int(i * step)] for i in range(20)]
    for sid, ctl, (x, y) in picked:
        base = static.colours.get(ctl) or mapmodes._fallback_colour(ctl)
        owner = sv.state_owner[sid]
        expect = [base]
        if ctl not in focus and owner != "SOV":
            expect = [tuple(int(v * 0.35 + 150 * 0.65) for v in base)]
        if owner != ctl:           # occupied: the owner's stripes are there too
            expect.append(static.colours.get(owner) or mapmodes._fallback_colour(owner))
        assert _has(arr, x, y, expect, r=3), f"state {sid}: expected {ctl}"
    # the controller each picked state shows is the save's own statement of it
    for sid, ctl, _ in picked:
        explicit = {sv.prov_ctl.get(p, sv.state_owner[sid]) for p in static.layer.states[sid].provinces
                    if p in scene.ctl_map}
        assert explicit == {ctl}


def test_warm_render_speed_and_no_player_field(static, tmp_path):
    save = _copy(tmp_path, "autosave.hoi4")
    people = _header_people(save)
    t0 = time.perf_counter()
    first = mapmodes.render_set(tmp_path / "tree", save, "GER", layer=static.layer, playset=static.playset)
    total = time.perf_counter() - t0
    for name, img in first.items():
        assert img.seconds < 2.0, f"{name} took {img.seconds:.2f} s"
        assert img.tokens <= mapmodes.MAX_TOKENS + 2
        assert max(img.width, img.height) <= mapmodes.LONG_SIDE_CAP
    assert total < 2.0 * (len(first) + 1)
    t0 = time.perf_counter()
    again = mapmodes.render_set(tmp_path / "tree", save, "GER", layer=static.layer, playset=static.playset)
    assert not any(i.changed for i in again.values())
    assert time.perf_counter() - t0 < 1.5
    for f in (tmp_path / "tree" / "maps").iterdir():
        data = f.read_bytes()
        assert b"player=" not in data and b"user=" not in data
        leaked = any(person in data for person in people)
        assert not leaked, f"{f.name} carries the save header's user field"


def test_live_overlay_from_the_real_game_log(static, tmp_path):
    """The log after the 1941.5.1 autosave really moves a state, and the map repaints it.

    The div lines the game wrote after that save all agree with it, so on their own they would
    prove nothing: a real-format ``ctl`` line (as the mod writes on a control change) is appended
    to the copied log, and the test fails if the log moves no state at all."""
    src = DOCS / "logs" / "game.log"
    if not src.is_file():
        pytest.skip("no game.log")
    log = tmp_path / "in" / "game.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, log)
    save = _copy(tmp_path, "autosave.hoi4")
    sv = mapmodes.read_save(save)
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    ctl, newest = mapmodes.live_ctl_from_lines(lines, since=sv.date)
    if not ctl:
        pytest.skip("no div/ctl lines newer than the save in this game.log")
    assert newest and all(re.fullmatch(r"[A-Z][A-Z0-9]{2}", t) for t in ctl.values())
    assert set(ctl) <= set(static.layer.states)

    # a large enemy-held state in SOV's control map, held by its own owner: the appended line
    # has the Soviets retake it (in this save the Germans hold almost all of the Soviet west)
    base = mapmodes.render(sv, "SOV", "control", tmp_path / "base" / "control.png",
                           layer=static.layer, playset=static.playset)
    scene0 = mapmodes._Scene(sv, "SOV", static)
    sov = static.colours.get("SOV") or mapmodes._fallback_colour("SOV")
    picked = holder = None
    for sid, state in sorted(static.layer.states.items()):
        provs = [p for p in state.provinces if p in scene0.ctl_map]
        held = {scene0.ctl_map[p] for p in provs}
        owner = sv.state_owner.get(sid)
        if (not provs or sid in ctl or held != {owner} or owner not in scene0.enemies
                or static.layer.state_pixels(sid) < 3000
                or (static.colours.get(owner) or mapmodes._fallback_colour(owner)) == sov):
            continue
        try:
            xy = base.pixel_for(*static.layer.interior_point("state", sid))
        except Exception:  # noqa: BLE001
            continue
        if xy is not None:
            picked, holder = sid, owner
            break
    assert picked is not None, "no enemy-held state inside SOV's control crop"
    stamp = "1941.05.03.01"
    assert mapmodes._hour_number(stamp) > mapmodes._hour_number(newest)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(f"[22:03:40][{stamp}]: LLMB|v5|ctl|state={picked}|to=SOV|from={holder}|owner={holder}\n")
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    ctl, newest = mapmodes.live_ctl_from_lines(lines, since=sv.date)
    assert newest == stamp and ctl[picked] == "SOV"
    moved = mapmodes.live_changes(sv, ctl)
    assert moved, "the log moved no state: this test would pass vacuously"
    assert picked in moved

    img = mapmodes.render(sv, "SOV", "control", tmp_path / "maps" / "control.png", live_ctl=ctl,
                          live_date=newest, layer=static.layer, playset=static.playset)
    text = img.sidecar_path.read_text(encoding="utf-8")
    assert f"live control for {len(moved)} states" in text and newest in text
    assert "foe" not in text
    name = static.names.get(static.layer.states[picked].name_key, "")
    assert f"{picked} {name} SOV (owner {holder})" in text
    # every state the log moved has the log's controller in the array the image was drawn from
    scene = mapmodes._Scene(sv, "SOV", static, ctl, None, newest)
    for sid in moved:
        provs = [p for p in static.layer.states[sid].provinces if p in scene.ctl_map]
        assert provs and {scene.ctl_map[p] for p in provs} == {ctl[sid]}
    # and the pixels: SOV's colour with the owner's stripes where the save showed the owner
    own = static.colours.get(holder) or mapmodes._fallback_colour(holder)
    x, y = img.pixel_for(*static.layer.interior_point("state", picked))
    arr = np.asarray(Image.open(img.path).convert("RGB"))
    assert _has(arr, x, y, [sov], r=3) and _has(arr, x, y, [own], r=3)
    bx, by = base.pixel_for(*static.layer.interior_point("state", picked))
    before = np.asarray(Image.open(base.path).convert("RGB"))
    assert not _has(before, bx, by, [sov], r=3) and _has(before, bx, by, [own], r=3)
