"""#1387: loading a save is not game days without the mod."""

from __future__ import annotations

import pytest

from hoi4_harness import connection as cn

HISTORY = ("[23:48:51][1936.01.01.12]: Executing History from -1.1.1.1 to  2.1.1.1\n"
           "[23:48:52][1936.01.01.12]: Executing History from 2.1.1.1 to  1936.1.1.12\n")


def loaded(day: int = 17) -> str:
    """The lines the game wrote when it loaded a 1942 save (livechecks/P8QUIET, 12-31)."""
    return (HISTORY + f"[23:49:12][1942.01.{day}.12]: \n\n\t\t[[ Launching SINGLEPLAYER-game ]]\n"
            f"\tStart-date: 1942.1.{day}.12\n\n"
            f"[23:49:14][1942.01.{day}.12]: Start RestoreDeviceObjects\n")


def scan(tmp_path, text: str) -> cn.LogScan:
    log = tmp_path / "game.log"
    log.write_bytes(text.encode())
    return cn.LogScan(log).poll()


def test_1387_a_loaded_save_waits_for_the_clock(tmp_path):
    s = scan(tmp_path, loaded())
    assert (s.days(), cn.state(s, "SWE")) == (0, cn.WAITING)
    assert cn.message(s, ["SWE"]) == "SWE: connects when the clock runs."


def test_1387_every_partial_read_of_the_load_stays_quiet(tmp_path):
    log, text = tmp_path / "game.log", loaded().encode()
    s = cn.LogScan(log)
    for end in range(1, len(text) + 1):
        log.write_bytes(text[:end])
        assert cn.state(s.poll(), "SWE") == cn.WAITING, text[:end][-80:]


@pytest.mark.parametrize("start", ["", loaded()], ids=["new game", "loaded save"])
def test_1387_a_game_without_the_mod_is_still_reported(tmp_path, start):
    if not start:
        start = HISTORY + ("[23:49:12][1936.01.01.12]: \n\n\t\t[[ Launching SINGLEPLAYER-game ]]\n"
                           "\tStart-date: 1936.1.1.12\n\n[23:49:14][1936.01.01.12]: Start\n")
        day = "1936.01.03"
    else:
        day = "1942.01.19"
    s = scan(tmp_path, start + f"[23:55:00][{day}.12]: something else\n")
    assert (s.days(), cn.state(s, "SWE")) == (2, cn.OFFLINE)


def test_1387_a_second_load_counts_from_its_own_date(tmp_path):
    late = loaded().replace("1942.", "1944.")
    s = scan(tmp_path, loaded() + late)
    assert s.days() == 0
    assert "1944" in str(s.first)
