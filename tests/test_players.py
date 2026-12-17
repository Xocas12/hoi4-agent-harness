"""players.py: a planned row of a dead process, badges."""

from __future__ import annotations

from hoi4_harness.players import Player, PlayersRegistry


def test_planned_row_of_a_dead_process_reads_stopped(tmp_path):
    registry = PlayersRegistry(tmp_path / "players.json", alive=lambda pid: pid == 1)
    registry.register("SOV", "claude-cli", "haiku", pid=2, status="planned")   # baked responder, dead
    registry.register("GER", "claude-cli", "sonnet", pid=1, status="planned")  # alive
    status = {p.tag: p.status for p in registry.players()}
    assert status == {"SOV": "stopped", "GER": "planned"}
    assert {p.tag: p.alive for p in registry.players()} == {"SOV": False, "GER": True}


def test_badge_names_the_model():
    assert Player("SOV", "claude-cli", "claude-haiku-4-5").badge() == "AI · haiku-4-5"
    assert Player("SOV", "claude-cli", "sonnet").badge() == "AI · sonnet"
    assert Player("SOV").badge() == "AI"
