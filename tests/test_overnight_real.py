"""The rig against copies of the real save, settings and game.log (HOI4_REAL_SAVE=1 only).

Inputs are copied into tmp_path first; the real folder is only read. The save's player field is
compared, never printed: assertions on it carry no message.
"""

import importlib.util
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

REAL = Path("C:/Users/joaqu/OneDrive/Documents/Paradox Interactive/Hearts of Iron IV")
pytestmark = pytest.mark.skipif(os.environ.get("HOI4_REAL_SAVE") != "1" or not REAL.is_dir(),
                                reason="real-save test: set HOI4_REAL_SAVE=1")

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "overnight.py"
REPO_MOD = Path(__file__).resolve().parents[1] / "mod"
spec = importlib.util.spec_from_file_location("overnight_real_under_test", SCRIPT)
ov = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ov
spec.loader.exec_module(ov)


@pytest.fixture(scope="module")
def copies(tmp_path_factory):
    root = tmp_path_factory.mktemp("real-copies")
    user = root / "Hearts of Iron IV"
    (user / "save games").mkdir(parents=True)
    (user / "logs").mkdir()
    for rel in ("settings.txt", "pdx_settings.txt", "dlc_load.json", "save games/autosave.hoi4",
                "logs/game.log"):
        if (REAL / rel).is_file():
            shutil.copyfile(REAL / rel, user / rel)
    return user


def test_the_rig_builds_from_the_1941_autosave_without_leaking_the_player(copies, tmp_path):
    save = copies / "save games" / "autosave.hoi4"
    head = ov.save_header(save)
    assert head["text"] and not head["ironman"]
    assert head["date"][:3] == (1941, 5, 1)
    tag = ov.save_player_tag(save)
    assert tag is not None
    rig = ov.Rig(tmp_path / "rig")
    started = time.perf_counter()
    manifest = ov.build_rig(rig, real_user=copies, repo_mod=REPO_MOD, saves=[save])
    took = time.perf_counter() - started
    assert took < 30
    assert manifest["start_date"][:3] == (1941, 5, 1)
    for path in (rig.root / "rig.json", rig.user / "continue_game.json", rig.user / "dlc_load.json"):
        assert f'"{tag}"' not in path.read_text(encoding="utf-8")
    settings = (rig.user / "settings.txt").read_text(encoding="utf-8")
    assert ov.volume_is_zero(settings) and ov.get_key(settings, "save_as_binary") == "no"
    assert ov.get_key(settings, "autosave") == "DAILY"
    assert ov.mod_matches(REPO_MOD, rig.user / "mod" / "llm_bridge") == []
    with save.open("rb") as handle:
        header_text = handle.read(4096).decode("utf-8", errors="replace")
    assert f'player="{tag}"' not in ov.redact(header_text)


def test_the_real_game_log_parses_into_stamped_lines_and_baseline_numbers(copies):
    log = copies / "logs" / "game.log"
    if not log.is_file():
        pytest.skip("no game.log")
    started = time.perf_counter()
    lines = ov.read_lines(log)
    took = time.perf_counter() - started
    assert lines, "no stamped lines"
    states = [line for line in lines if line.body.startswith("LLMB|v5|state|")]
    metrics = ov.baseline_metrics(lines)
    print(json.dumps({"lines": len(lines), "state_lines": len(states), "parse_s": round(took, 2),
                      "seconds_per_game_day": metrics["seconds_per_game_day"],
                      "worst_state_gap_days": metrics["state_gap_days"]}))
    assert took < 30
    assert all(line.game[0] >= 1936 for line in states)
