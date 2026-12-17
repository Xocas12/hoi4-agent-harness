"""Track 6: flattened map modes on a synthetic map (numpy + Pillow; skipped without them).

The synthetic game: a 160x100 provinces.bmp of 10x10-pixel provinces (16 columns x 10 rows,
id = row*16 + col + 1). Columns 0 and 15 are sea. Land states are 2x2 provinces. AAA owns the
west, BBB the middle, CCC the east; AAA and BBB are at war, CCC is neutral.
"""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

from hoi4_harness import mapmodes  # noqa: E402
from hoi4_harness.identifiers import Playset  # noqa: E402
from hoi4_harness.map_snapshots import DifferentGame, NoMomentum, Ring  # noqa: E402

COLS, ROWS, CELL = 16, 10, 10
SECRET = "Secret Person Name"
AAA, BBB, CCC = (200, 0, 0), (0, 0, 200), None   # CCC is HSV in colors.txt


def pid(col: int, row: int) -> int:
    return row * COLS + col + 1


def colour_of(p: int) -> tuple[int, int, int]:
    return (p % 256, 77, 133)


def is_land(col: int) -> bool:
    return 1 <= col <= 14


def states() -> dict[int, list[int]]:
    """State id -> provinces (2x2 blocks over land columns 1..14)."""
    out = {}
    sid = 1
    for srow in range(ROWS // 2):
        for scol in range(7):
            c, r = 1 + 2 * scol, 2 * srow
            out[sid] = [pid(c, r), pid(c + 1, r), pid(c, r + 1), pid(c + 1, r + 1)]
            sid += 1
    return out


def owner_of_state(sid: int) -> str:
    scol = (sid - 1) % 7
    return "AAA" if scol < 3 else ("BBB" if scol < 6 else "CCC")


def write_game(root: Path) -> Path:
    (root / "common" / "countries").mkdir(parents=True)
    (root / "map").mkdir()
    (root / "history" / "states").mkdir(parents=True)
    (root / "localisation" / "english").mkdir(parents=True)
    arr = np.zeros((ROWS * CELL, COLS * CELL, 3), dtype=np.uint8)
    defs = ["0;0;0;0;land;false;unknown;0"]
    for r in range(ROWS):
        for c in range(COLS):
            p = pid(c, r)
            arr[r * CELL:(r + 1) * CELL, c * CELL:(c + 1) * CELL] = colour_of(p)
            kind = "land" if is_land(c) else "sea"
            defs.append(f"{p};{colour_of(p)[0]};{colour_of(p)[1]};{colour_of(p)[2]};{kind};false;plains;1")
    Image.fromarray(arr).save(root / "map" / "provinces.bmp")
    (root / "map" / "definition.csv").write_text("\n".join(defs) + "\n", encoding="utf-8")
    loc = ["l_english:"]
    for sid, provs in states().items():
        (root / "history" / "states" / f"{sid}-S.txt").write_text(
            f'state = {{ id = {sid} name = "STATE_{sid}" history = {{ owner = {owner_of_state(sid)} }} '
            f'provinces = {{ {" ".join(map(str, provs))} }} }}\n', encoding="utf-8")
        loc.append(f' STATE_{sid}:0 "Land{sid}" # comment')
    loc.append(f' VICTORY_POINTS_{pid(2, 2)}:0 "Capitalia"')
    (root / "localisation" / "english" / "state_names_l_english.yml").write_text(
        "\n".join(loc) + "\n", encoding="utf-8-sig")
    (root / "common" / "countries" / "colors.txt").write_text(
        "AAA = {\n\tcolor = rgb { 10 10 10 }\n\tcolor_ui = rgb { 200 0 0 }\n}\n"
        "BBB = {\n\tcolor_ui = rgb { 0 0 200 }\n}\n"
        "CCC = {\n\tcolor = hsv { 0.33 0.8 0.8 }\n}\n", encoding="utf-8")
    return root


def save_text(prov_ctl: dict[int, str] | None = None, owners: dict[int, str] | None = None,
              date: str = "1941.6.1.1", wars=(("AAA", "BBB"),), infra: dict[int, int] | None = None) -> str:
    prov_ctl = prov_ctl or {}
    owners = owners or {sid: owner_of_state(sid) for sid in states()}
    lines = ["HOI4txt", f'date="{date}"', f'player="{SECRET}"', "provinces={"]
    for p in sorted(set(prov_ctl) | {pid(2, 2)}):
        lines.append(f"\t{p}={{")
        if p in prov_ctl:
            lines.append(f'\t\tcontroller="{prov_ctl[p]}"')
        if p == pid(2, 2):
            lines.append("\t\tvictory_points=20")
            lines += ["\t\tbuildings={", "\t\t\tsupply_node={", "\t\t\t\tlevel=1", "\t\t\t}", "\t\t}"]
        lines.append("\t}")
    lines.append("}")
    lines.append("states={")
    for sid in states():
        lines += [f"\t{sid}={{", "\t\tbuildings={", "\t\t\tinfrastructure={",
                  f"\t\t\t\tlevel={(infra or {}).get(sid, 3)}", "\t\t\t}", "\t\t}",
                  f'\t\towner="{owners[sid]}"', "\t}"]
    lines.append("}")
    lines.append("countries={")
    for a, b in wars:
        lines += [f"\t{a}={{", "\t\tdiplomacy={", "\t\t\tactive_relations={", f"\t\t\t\t{b}={{",
                  "\t\t\t\t\twar_relation={", f'\t\t\t\t\t\tfirst="{a}"', f'\t\t\t\t\t\tsecond="{b}"',
                  "\t\t\t\t\t}", "\t\t\t\t}", "\t\t\t}", "\t\t}", "\t}"]
    lines.append("}")
    lines += ["faction={", "\tid={ id=1 type=88 }", "\tcolor={ 10 20 30 }", "\tmembers={", '\t\t"AAA"',
              "\t}", '\ttemplate="faction_template_axis"', "}"]
    lines.append("strategic_air={\n}")
    return "\n".join(lines) + "\n"


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_MAP_CACHE", str(tmp_path / "cache"))
    root = write_game(tmp_path / "game")
    return Playset.from_paths(root)


def rect_mode(img_path: Path, image: mapmodes.MapImage, p: int) -> tuple[int, int, int]:
    """The most common colour inside province ``p`` (its edges and the header excluded)."""
    arr = np.asarray(Image.open(img_path).convert("RGB"))
    c, r = (p - 1) % COLS, (p - 1) // COLS
    x0, y0 = image.pixel_for(c * CELL + 2, r * CELL + 2)
    x1, y1 = image.pixel_for(c * CELL + 8, r * CELL + 8)
    block = arr[y0:y1, x0:x1].reshape(-1, 3)
    return Counter(map(tuple, block.tolist())).most_common(1)[0][0]


def colours_in(img_path: Path, image: mapmodes.MapImage, p: int) -> set[tuple[int, int, int]]:
    arr = np.asarray(Image.open(img_path).convert("RGB"))
    c, r = (p - 1) % COLS, (p - 1) // COLS
    x0, y0 = image.pixel_for(c * CELL + 1, r * CELL + 1)
    x1, y1 = image.pixel_for(c * CELL + 9, r * CELL + 9)
    return set(map(tuple, arr[y0:y1, x0:x1].reshape(-1, 3).tolist()))


def test_read_save_takes_only_the_map_blocks_and_the_date():
    sv = mapmodes.read_save(save_text({pid(3, 4): "BBB"}))
    assert sv.date == "1941.6.1.1"
    assert sv.prov_ctl == {pid(3, 4): "BBB"}
    assert sv.state_owner[1] == "AAA" and sv.state_owner[7] == "CCC"
    assert sv.enemies_of("AAA") == {"BBB"} and sv.enemies_of("CCC") == set()
    assert sv.factions[0].members == ["AAA"] and sv.factions[0].color == (10, 20, 30)
    assert sv.vp == {pid(2, 2): 20.0} and sv.supply_nodes == {pid(2, 2)}
    assert SECRET not in repr(sv)
    with pytest.raises(mapmodes.MapUnavailable):
        mapmodes.read_save(b"PK\x03\x04zipped")


def test_control_colours_each_province_by_its_controller(game, tmp_path):
    occupied = pid(5, 3)          # AAA's land held by BBB
    img = mapmodes.render(save_text({occupied: "BBB"}), "AAA", "control", tmp_path / "m" / "control.png",
                          playset=game)
    assert img.changed and img.path.is_file() and img.sidecar_path.is_file()
    assert rect_mode(img.path, img, pid(1, 5)) == AAA
    assert rect_mode(img.path, img, pid(8, 5)) == BBB
    # occupied: stripes in the owner's colour over the controller's
    assert {AAA, BBB} <= colours_in(img.path, img, occupied)
    # the neutral is dimmed, not drawn in its own colour
    ccc = mapmodes.country_colours(game)["CCC"]
    assert ccc == mapmodes._hsv(0.33, 0.8, 0.8)
    neutral = rect_mode(img.path, img, pid(14, 5))
    assert neutral != ccc and neutral == tuple(int(v * 0.35 + 150 * 0.65) for v in ccc)
    # the sea
    assert rect_mode(img.path, img, pid(15, 9)) == mapmodes.SEA
    # the front between AAA's and BBB's land is black
    arr = np.asarray(Image.open(img.path).convert("RGB"))
    x, y = img.pixel_for(7 * CELL, 5 * CELL + 5)     # the AAA|BBB column border
    assert (arr[y, x - 2:x + 2] == 0).all(axis=1).any()


def test_header_and_sidecar_name_states_and_never_the_player(game, tmp_path):
    img = mapmodes.render(save_text(), "AAA", "control", tmp_path / "control.png", playset=game)
    text = img.sidecar_path.read_text(encoding="utf-8")
    assert "Land1 AAA" in text and "Land7 CCC" in text
    assert "A1:" in text and "## Grid" in text
    for f in (img.path, img.sidecar_path):
        assert SECRET.encode() not in f.read_bytes()
        assert b"player" not in f.read_bytes()


def test_upscale_is_capped_and_tokens_stay_in_budget(game, tmp_path):
    img = mapmodes.render(save_text(), "AAA", "political", tmp_path / "p.png", playset=game)
    crop_w = img.crop[2] - img.crop[0]
    assert img.width <= 1.5 * crop_w + 1
    assert img.tokens == mapmodes.tokens_for(img.width, img.height)
    # a large crop: long side at most 1568, the whole image within 1600 tokens
    for cw, ch in ((5632, 2048), (1100, 1100), (3000, 600), (300, 200)):
        w, h = mapmodes.output_size(cw, ch, header_h=60)
        assert max(w, h) <= mapmodes.LONG_SIDE_CAP
        assert mapmodes.tokens_for(w, h + 60) <= mapmodes.MAX_TOKENS + 2
        assert w <= 1.5 * cw + 1


def test_momentum_colours_gains_losses_and_others(game, tmp_path):
    # gained: AAA's own province BBB held before and AAA holds now; lost: AAA's own, now BBB's;
    # other: a BBB province CCC took
    gained, lost, other = pid(5, 1), pid(3, 1), pid(10, 7)
    before = save_text({gained: "BBB"}, date="1941.5.1.1")
    after = save_text({lost: "BBB", other: "CCC"})
    img = mapmodes.render(after, "AAA", "momentum", tmp_path / "momentum.png", prev=before, playset=game)
    assert rect_mode(img.path, img, gained) == mapmodes.GAINED
    assert rect_mode(img.path, img, lost) == mapmodes.LOST
    assert rect_mode(img.path, img, other) == mapmodes.MOVED
    assert "1 provinces gained by AAA, 1 lost" in img.note
    text = img.sidecar_path.read_text(encoding="utf-8")
    assert "1941.5.1.1 -> 1941.6.1.1" in text and "31 days" in text
    assert "[+1 -0 provinces]" in text and "[+0 -1 provinces]" in text


def test_momentum_refuses_a_different_game(game, tmp_path):
    flipped = {sid: ("CCC" if sid <= 6 else owner_of_state(sid)) for sid in states()}   # 6/35 states
    with pytest.raises(DifferentGame, match="different game, no momentum"):
        mapmodes.render(save_text(), "AAA", "momentum", tmp_path / "x.png",
                        prev=save_text(owners=flipped, date="1941.5.1"), playset=game)
    out = mapmodes.render_set(tmp_path / "tree", save_text(), "AAA", playset=game,
                              prev=save_text(owners=flipped, date="1941.5.1"))
    assert "momentum" not in out and "control" in out
    index = (tmp_path / "tree" / "maps" / "INDEX.md").read_text(encoding="utf-8")
    assert "momentum: not drawn: different game, no momentum" in index
    assert not (tmp_path / "tree" / "maps" / "momentum.png").exists()
    with pytest.raises(NoMomentum):
        mapmodes.render(save_text(), "AAA", "momentum", tmp_path / "y.png", playset=game)


def test_render_set_uses_the_ring_and_skips_unchanged_images(game, tmp_path):
    ring = Ring(tmp_path / "run")
    tree = tmp_path / "tree"
    first = mapmodes.render_set(tree, save_text(date="1941.6.1.1"), "AAA", playset=game, ring=ring)
    assert set(first) == {"control", "political", "factions", "infrastructure"}   # one day: no momentum
    assert "no earlier snapshot" in (tree / "maps" / "INDEX.md").read_text(encoding="utf-8") or \
        "need two game days" in (tree / "maps" / "INDEX.md").read_text(encoding="utf-8")
    again = mapmodes.render_set(tree, save_text(date="1941.6.1.1"), "AAA", playset=game, ring=ring)
    assert not any(i.changed for i in again.values())
    later = mapmodes.render_set(tree, save_text({pid(5, 3): "BBB"}, date="1941.6.9.1"), "AAA",
                                playset=game, ring=ring, momentum_days=(7, 30))
    assert later["control"].changed and later["momentum"].changed
    assert "momentum_30d" in later
    assert ring.dates() == ["1941.6.1", "1941.6.9"]
    assert rect_mode(later["momentum"].path, later["momentum"], pid(5, 3)) == mapmodes.LOST
    for name in ("control", "political", "factions", "infrastructure", "momentum", "INDEX"):
        assert (tree / "maps" / f"{name}.{'md' if name == 'INDEX' else 'png'}").is_file()


def test_live_ctl_and_pc_lines_overlay_the_save(game, tmp_path):
    sv = save_text()
    taken_state = 2          # AAA-owned, provinces pid(3,0) pid(4,0) pid(3,1) pid(4,1)
    img = mapmodes.render(sv, "AAA", "control", tmp_path / "c.png", playset=game,
                          live_ctl={taken_state: "BBB"}, live_date="1941.6.3.12")
    for p in states()[taken_state]:
        assert BBB in colours_in(img.path, img, p)
    text = img.sidecar_path.read_text(encoding="utf-8")
    assert "Land2 BBB (owner AAA)" in text
    assert "1941.6.3.12" in text and "live control for 1 states" in text

    class StateControl:          # live_front's record shape
        controller = "BBB"
    img2 = mapmodes.render(sv, "AAA", "control", tmp_path / "c2.png", playset=game,
                           live_ctl={taken_state: StateControl()})
    assert BBB in colours_in(img2.path, img2, states()[taken_state][0])

    # pc: BBB holds the first and fourth province of state 3
    line = "[12:00][1941.6.3.12] LLMB|v5|pc|tag=BBB|state=3|own=9"
    assert mapmodes.parse_pc_line(line) == (3, "BBB", [True, False, False, True] + [False] * 12)
    pc = mapmodes.parse_pc_lines([line])
    ctl, _ = mapmodes.controller_array(mapmodes.read_save(sv), mapmodes._static(playset=game).layer,
                                       live_pc=pc)
    s3 = states()[3]
    assert [ctl[p] for p in s3] == ["BBB", "AAA", "AAA", "BBB"]
    # and a pc line clearing a bit hands the province back to the other side
    pc2 = mapmodes.parse_pc_lines(["LLMB|v5|pc|tag=AAA|state=3|own=6"])
    ctl, _ = mapmodes.controller_array(mapmodes.read_save(save_text({s3[0]: "BBB"})),
                                       mapmodes._static(playset=game).layer, live_pc=pc2)
    assert [ctl[p] for p in s3] == ["BBB", "AAA", "AAA", "BBB"]
    assert mapmodes.parse_pc_line("LLMB|v5|pc|state=3|own=9") is None        # no tag
    assert mapmodes.parse_pc_line("LLMB|v5|pc|tag=AAA|state=x|own=9") is None
    assert mapmodes.parse_pc_line("LLMB|v5|pc|tag=AAA|state=3|own=70000") is None


def test_factions_and_infrastructure_modes(game, tmp_path):
    sv = save_text(infra={1: 10, 7: 0})
    f = mapmodes.render(sv, "AAA", "factions", tmp_path / "f.png", playset=game)
    assert rect_mode(f.path, f, pid(1, 1)) == (10, 20, 30)
    assert rect_mode(f.path, f, pid(8, 1)) == mapmodes.NO_FACTION
    i = mapmodes.render(sv, "AAA", "infrastructure", tmp_path / "i.png", playset=game)
    assert rect_mode(i.path, i, pid(1, 1)) == (30, 35, 90)          # level 10: darkest
    assert rect_mode(i.path, i, pid(13, 1)) == (247, 244, 214)      # level 0: palest
    assert "infra 10" in i.sidecar_path.read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        mapmodes.render(sv, "AAA", "divisions", tmp_path / "d.png", playset=game)


def test_raster_is_cached_decimated(game, tmp_path):
    st = mapmodes._static(playset=game)
    cached = list((Path(os.environ["HOI4_MAP_CACHE"])).glob("pid-*-s2.npy"))
    assert len(cached) == 1
    assert st.raster.pid.shape == (ROWS * CELL // 2, COLS * CELL // 2)
    assert int(st.raster.pid[0, 0]) == pid(0, 0)


def test_live_ctl_from_log_lines_takes_state_control_only():
    lines = [
        "[17:17:52][1941.06.01.01]: LLMB|v5|div|tag=AAA|state=2|ctl=AAA|own=3|own_weak=0|foe=9|foe_weak=0",
        "[17:18:00][1941.06.02.05]: LLMB|v5|div|tag=AAA|state=2|ctl=BBB|own=0|own_weak=0|foe=12|foe_weak=0",
        "[17:18:01][1941.06.02.06]: LLMB|v5|ctl|state=9|to=CCC|from=BBB|owner=BBB",
        "[17:18:02][1941.06.02.07]: LLMB|v5|div|tag=AAA|state=4|ctl=[?ROOT.GetTag]|own=1",
        "[17:18:02][1941.06.02.07]: LLMB|v5|state|tag=AAA|pp=12",
    ]
    ctl, newest = mapmodes.live_ctl_from_lines(lines)
    assert ctl == {2: "BBB", 9: "CCC"}
    assert newest == "1941.06.02.06"
    ctl, _ = mapmodes.live_ctl_from_lines(lines, since="1941.6.2.5")   # the save already has 06.02.05
    assert ctl == {9: "CCC"}


def test_live_lines_older_than_the_save_are_ignored(game, tmp_path):
    img = mapmodes.render(save_text(date="1941.6.5.1"), "AAA", "control", tmp_path / "c.png",
                          playset=game, live_ctl={2: "BBB"}, live_date="1941.6.3.12")
    assert BBB not in colours_in(img.path, img, states()[2][0])
    assert "live control" not in img.sidecar_path.read_text(encoding="utf-8")


# --- review fixes -----------------------------------------------------------------------------


def test_render_set_takes_live_fronts_iso_dates_and_stamps(game, tmp_path):
    """live_front's LiveFront.date and StateControl.since are ISO; they reach the ring and title."""
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class StateControl:          # live_front.StateControl's exact fields
        state: int
        controller: str
        owner: str | None
        source: str
        since: str | None

    sv = save_text(date="1941.6.1.1")
    control = {sid: StateControl(sid, owner_of_state(sid), owner_of_state(sid), "save", None)
               for sid in states()}
    control[2] = StateControl(2, "BBB", "AAA", "live", "1941-06-03")
    ring = Ring(tmp_path / "run")
    out = mapmodes.render_set(tmp_path / "tree", sv, "AAA", playset=game, ring=ring,
                              live_ctl=control, live_date="1941-06-03", modes=("control",))
    assert ring.dates() == ["1941.6.3"]
    text = out["control"].sidecar_path.read_text(encoding="utf-8")
    assert "CONTROL  AAA  1941.6.3" in text
    assert BBB in colours_in(out["control"].path, out["control"], states()[2][0])
    # a stamp tuple, and a date object, work too
    assert mapmodes.hoi4_date((1941, 6, 3, 12)) == "1941.6.3.12"
    import datetime
    assert mapmodes.hoi4_date(datetime.date(1941, 6, 3)) == "1941.6.3"
    assert mapmodes.hoi4_date("1941.05.02.24") == "1941.05.02.24"
    with pytest.raises(ValueError, match="not a HOI4 or ISO date"):
        mapmodes.hoi4_date("last tuesday")
    with pytest.raises(ValueError, match="not a HOI4 or ISO date"):
        mapmodes.render_set(tmp_path / "t2", sv, "AAA", playset=game, live_ctl=control,
                            live_date="1941/06/03", modes=("control",))


def test_an_iso_live_date_before_the_save_is_stale(game, tmp_path):
    st = mapmodes._static(playset=game)
    sv = mapmodes.read_save(save_text(date="1941.6.5.1"))
    old = mapmodes._Scene(sv, "AAA", st, {2: "BBB"}, None, "1941-06-03")
    assert old.stale_live and old.date == "1941.6.5.1" and old.live_states == []
    # the same day as the save is kept: an ISO date carries no hour
    same = mapmodes._Scene(sv, "AAA", st, {2: "BBB"}, None, "1941-06-05")
    assert not same.stale_live and same.live_states == [2]
    out = mapmodes.render_set(tmp_path / "tree", sv, "AAA", playset=game, live_ctl={2: "BBB"},
                              live_date="1941-06-03", modes=("control",))
    index = (tmp_path / "tree" / "maps" / "INDEX.md").read_text(encoding="utf-8")
    assert "log is older than the save" in index
    assert BBB not in colours_in(out["control"].path, out["control"], states()[2][0])


def test_pc_lines_in_the_plans_format_need_the_callers_tag_and_refusals_are_counted(game, tmp_path):
    plan_line = "[10:00][1941.06.02.03]: LLMB|v5|pc|state=3|own=9"      # PLAN Track 5 decision 2
    bits = [True, False, False, True] + [False] * 12
    assert mapmodes.parse_pc_line(plan_line, tag="BBB") == (3, "BBB", bits)
    assert mapmodes.parse_pc_line("LLMB|v5|pc|state=3|own=13,2", tag="bbb")[2][16:18] == [False, True]
    # a tag on the line wins over the caller's
    assert mapmodes.parse_pc_line("LLMB|v5|pc|tag=CCC|state=3|own=1", tag="BBB")[1] == "CCC"
    got = mapmodes.parse_pc_lines([plan_line, "LLMB|v5|pc|state=x|own=1", "LLMB|v5|div|state=3"], tag="BBB")
    assert dict(got) == {3: ("BBB", [True, False, False, True] + [False] * 12)}
    assert len(got.rejected) == 1 and "bad state" in got.rejected[0][0]
    untagged = mapmodes.parse_pc_lines([plan_line])
    assert not untagged and "no tag" in untagged.rejected[0][0]
    mapmodes.render_set(tmp_path / "tree", save_text(), "AAA", playset=game, live_pc=untagged,
                        live_date="1941.6.2.3", modes=("control",))
    index = (tmp_path / "tree" / "maps" / "INDEX.md").read_text(encoding="utf-8")
    assert "1 pc line(s) refused, first: no tag" in index


def test_a_live_update_does_not_rewrite_the_save_only_modes(game, tmp_path):
    sv = save_text(date="1941.6.1.1")
    tree = tmp_path / "tree"
    modes = ("control", "political", "factions", "infrastructure")
    mapmodes.render_set(tree, sv, "AAA", playset=game, modes=modes)
    # the log moved nothing, only its date is newer
    again = mapmodes.render_set(tree, sv, "AAA", playset=game, modes=modes,
                                live_ctl={1: "AAA"}, live_date="1941.6.2.5")
    assert {m: i.changed for m, i in again.items()} == {"control": True, "political": False,
                                                        "factions": False, "infrastructure": False}
    # a new save still re-renders them
    later = mapmodes.render_set(tree, save_text(date="1941.6.9.1"), "AAA", playset=game, modes=modes)
    assert all(i.changed for i in later.values())


def test_the_legend_counts_only_states_the_log_moved(game, tmp_path):
    class StateControl:
        def __init__(self, controller, source):
            self.controller, self.source = controller, source

    control = {sid: StateControl(owner_of_state(sid), "save") for sid in states()}
    control[1] = StateControl("AAA", "live")          # agrees with the save
    control[2] = StateControl("BBB", "live")          # moved
    control[3] = StateControl("BBB", "save")          # a save-sourced entry is never live
    img = mapmodes.render(save_text(), "AAA", "control", tmp_path / "c.png", playset=game,
                          live_ctl=control, live_date="1941.6.2.5")
    text = img.sidecar_path.read_text(encoding="utf-8")
    assert "live control for 1 states from the log" in text
    assert BBB not in colours_in(img.path, img, states()[3][0])
    quiet = mapmodes.render(save_text(), "AAA", "control", tmp_path / "q.png", playset=game,
                            live_ctl={1: "AAA"}, live_date="1941.6.2.5")
    text = quiet.sidecar_path.read_text(encoding="utf-8")
    assert "live control for" not in text and "no control change since the save" in text


def test_atomic_write_retries_while_a_reader_holds_the_file(tmp_path, monkeypatch):
    target = tmp_path / "x.png"
    mapmodes._atomic_write(target, b"a")
    real = os.replace
    calls = []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(mapmodes.os, "replace", flaky)
    monkeypatch.setattr(mapmodes, "REPLACE_SLEEP", 0.001)
    mapmodes._atomic_write(target, b"b")
    assert target.read_bytes() == b"b" and len(calls) == 3


def test_a_mode_that_cannot_be_written_is_reported_and_the_rest_still_render(game, tmp_path, monkeypatch):
    real = mapmodes._replace

    def locked(src, dst):
        if Path(dst).name == "political.png":
            os.unlink(src)
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(mapmodes, "_replace", locked)
    out = mapmodes.render_set(tmp_path / "tree", save_text(), "AAA", playset=game,
                              modes=("control", "political", "factions"))
    assert set(out) == {"control", "factions"}
    index = (tmp_path / "tree" / "maps" / "INDEX.md").read_text(encoding="utf-8")
    assert "political: not drawn: write failed" in index and "control.png" in index


def test_a_small_theatre_is_widened_not_left_tiny():
    assert mapmodes._span(1000, 1200, 560, 5000) == (820, 1380)
    assert mapmodes._span(0, 50, 560, 5000) == (0, 560)                # shifted off the edge
    assert mapmodes._span(4990, 5000, 560, 5000) == (4440, 5000)
    assert mapmodes._span(0, 100, 560, 160) == (0, 160)                 # a map smaller than that
    assert mapmodes._span(100, 900, 560, 5000) == (100, 900)            # big enough already
    w, h = mapmodes.output_size(*mapmodes.MIN_CROP, header_h=60)
    assert mapmodes.tokens_for(w, h + 60) >= 700
