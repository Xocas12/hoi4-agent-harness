"""#544: the production command route never edited a line in rehearsal 9.

``ProductionRoute._read`` took a save as whole only if it ended with ``}``. A 1.20 text save ends
with ``checksum="..."``, so every read was refused as "not whole", and ``retry()`` gave up on the
waiting targets without a word. The fixture is cut from rehearsal 9's own autosave
(autosave-final-1941-11-01.hoi4): its header, GER's production block, GER's designs and the save's
real last lines, line for line (the game wrote CRLF line ends, the fixture has LF; read_text
reads both alike). GER's 19 lines read from it are the 19 read from the whole save.
"""

import os
import re
import struct
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, decisions, prodcmd
from hoi4_harness import industry_save as save
from hoi4_harness.baked import Delivered

FIXTURE = Path(__file__).parent / "fixtures" / "r9_autosave" / "ger_1941_11_01.hoi4"
LAY = cmdchannel.load_layouts()
RVA = {int(LAY["commands"][n].get("ctor_rva") or LAY["commands"][n]["factory_rva"], 16): n
       for n in prodcmd.NEEDED}


def real_save() -> str:
    return FIXTURE.read_text(encoding="utf-8")


class Index:
    def equipment_archetype(self, ident):
        family = re.sub(r"_\d+$", "", ident)
        return family if family.endswith(("_equipment", "_chassis", "_vehicle")) else None

    def equipment_archetype_types(self, family):
        return ("infantry",)


class Game:
    """The DLL's side: each CAutosave writes ``text`` (rehearsal 9's save) as the autosave."""

    def __init__(self, folder: Path, text: str):
        self.autosave, self.text = folder / "autosave.hoi4", text
        self.posted: list[tuple] = []
        self.stamp, self.tick = 1_700_000_000, 0.0

    def post_wait(self, recipe, timeout=5.0, **_kw):
        name = RVA[recipe.ctor_rva]
        if name == "CAutosave":
            self.autosave.write_text(self.text, encoding="utf-8", newline="")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            self.posted.append((name,))
        else:
            _kind, ident = struct.unpack_from("<8xII", recipe.blob, recipe.args[0].offset)
            self.posted.append((name, ident, recipe.args[1]))
        return cmdchannel.Ack(1, posted=True)

    def clock(self):
        self.tick += 0.25
        return self.tick


def route(game, mod=None):
    said = []
    r = prodcmd.ProductionRoute(
        "GER", mod or (lambda o: Delivered("live", True, text="minimum set")), lambda: game,
        game.autosave, Index(), lambda: {"GER": 1}, log=said.append, clock=game.clock,
        sleep=lambda s: None)
    r.said = said
    return r


def order(equipment, factories):
    return {"name": "production_target", "arguments": {"equipment": equipment, "factories": factories}}


def test_544_the_fixture_ends_as_a_1_20_save_ends():
    text = real_save()
    assert text.startswith("HOI4txt\n") and 'version="Operation Postern v1.20' in text[:400]
    assert re.search(r'statistics_collection_enabled=no\r?\nchecksum="9b259496ad3249690851fd416417cf4f"\Z',
                     text)
    assert len(prodcmd.lines(save.read(text, "GER"))) == 19


def test_544_a_whole_1_20_save_that_ends_with_its_checksum_is_whole():
    text = real_save()
    assert not text.rstrip().endswith("}")          # what the old test asked for
    assert prodcmd.whole(text)
    assert prodcmd.whole(text.replace("\n", "\r\n")) and prodcmd.whole(text + "\n")
    assert prodcmd.whole("a={\n\tb=1\n}\n")          # one that ends with its last brace still is


def test_544_a_1_20_save_cut_off_mid_write_is_not_whole():
    text = real_save()
    assert not prodcmd.whole(text[:len(text) // 2])                       # braces still open
    assert not prodcmd.whole(text[:text.rindex("checksum=")])             # all but the checksum
    # cut just after the last block closes: balanced and ending with }, so it is taken, as the
    # old test took it; the game writes the two short lines after it in the same write
    assert prodcmd.whole(text[:text.rindex("statistics_collection")])
    assert not prodcmd.whole(text[:-10])                                  # the checksum cut short


def test_544_the_route_reads_the_lines_of_a_real_1_20_autosave_and_edits_one(tmp_path):
    game = Game(tmp_path, real_save())
    r = route(game)
    got = r(order("artillery_equipment", 20))
    # GER's artillery line in that save is line 5 with 14 factories
    assert ("CAddProductionLineFactoriesCommand", 5, 6) in game.posted, (got.text, r.said)
    assert "line 5 +6 factories" in got.text and r.pending == {}
    assert [row.id for row in r._lines][:3] == [6, 5, 272]


def test_544_a_target_that_waits_is_carried_at_the_monthly_review_from_a_real_save(tmp_path):
    game = Game(tmp_path, real_save())
    r = route(game, mod=lambda o: Delivered("queued", True, text="minimum queued"))
    desk = decisions.Desk("GER", decisions.parse("all=game_ai"), ask=lambda prompt: None,
                          deliver=r.mod, run_dir=tmp_path,
                          routes=decisions.routes_for(r.mod, r, ["production"]))
    r(order("artillery_equipment", 20))             # the game is held: the mod's order is queued
    assert r.pending == {"artillery_equipment": 20}
    desk.month()
    assert ("CAddProductionLineFactoriesCommand", 5, 6) in game.posted and r.pending == {}
    rows = (tmp_path / "decisions.jsonl").read_text(encoding="utf-8")
    assert "carried late" in rows and "line 5 +6 factories" in rows


def test_544_a_target_that_waits_at_the_review_is_logged_and_recorded_with_its_reason(tmp_path):
    game = Game(tmp_path, real_save()[:-10])        # every save the game writes is cut short
    said = []
    r = route(game)
    r.pending = {"artillery_equipment": 20, "infantry_equipment": 30}
    desk = decisions.Desk("GER", decisions.parse("all=game_ai"), ask=lambda prompt: None,
                          deliver=r.mod, run_dir=tmp_path, log=said.append,
                          routes=decisions.routes_for(r.mod, r, ["production"]))
    desk.month()
    assert r.pending == {"artillery_equipment": 20, "infantry_equipment": 30}      # kept
    for target, want in r.pending.items():
        line = f"{target} -> {want} waits: the save was not whole when it was read"
        assert sum(line in s for s in said) == 1, said          # once in the shared log
        assert not any(line in s for s in r.said)
    rows = (tmp_path / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
    waits = [row for row in rows if '"what": "waits"' in row]
    assert len(waits) == 2 and all("not whole" in row for row in waits)


def test_544_a_target_given_up_at_the_review_is_recorded(tmp_path):
    game = Game(tmp_path, real_save())
    r = route(game)
    r.pending = {"ship_hull_light": 2}             # never the command route's: no design, no line
    r.indexes = lambda: {}
    desk = decisions.Desk("GER", decisions.parse("all=game_ai"), ask=lambda prompt: None,
                          deliver=r.mod, run_dir=tmp_path,
                          routes=decisions.routes_for(r.mod, r, ["production"]))
    desk.month()
    assert r.pending == {}
    rows = (tmp_path / "decisions.jsonl").read_text(encoding="utf-8")
    assert '"what": "given up"' in rows and "ship_hull_light -> 2 given up" in rows


REHEARSAL9 = Path(os.environ.get("HOI4_R9_AUTOSAVE",
                                  "C:/dev/hoi4-rehearse/rehearsal9/scored/autosave-final-1941-11-01.hoi4"))


@pytest.mark.skipif(not REHEARSAL9.is_file(), reason="rehearsal 9's autosave is only on the rig's PC")
def test_544_the_route_reads_the_lines_of_rehearsal_9s_whole_autosave(tmp_path):
    text = REHEARSAL9.read_text(encoding="utf-8", errors="replace")
    game = Game(tmp_path, text)
    r = route(game)
    r._read(game)
    assert len(r._lines) == 19 and r._lines == prodcmd.lines(save.read(real_save(), "GER"))


def test_544_a_binary_save_is_given_up_not_kept_waiting(tmp_path):
    game = Game(tmp_path, "HOI4bin" + "\x00{" * 50)
    r = route(game)
    r.pending = {"artillery_equipment": 20}
    assert r.retry() == [] and r.pending == {}
    assert r.unsettled and r.unsettled[0][0] == "given up" and "binary" in r.unsettled[0][1]
