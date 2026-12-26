"""#710: three failures that were silent. An unparsable spend cap meant no cap, an unreadable
plan file read as "no plan" (and play-ai wrote a fresh plan over it), and a settle callback that
raised dropped a live order with no log line."""

from __future__ import annotations

import json
import logging
import pathlib

import pytest

from hoi4_harness import baked, live_queue, play_session, spend
from test_384_new_game_stale_plan import recording, rehearsal3, session

# --- 1. the spend cap ----------------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["$20", "20 usd", "twenty", "nan", "-5"])
def test_710_an_unparsable_spend_cap_is_an_error_naming_the_variable(raw, tmp_path, monkeypatch):
    monkeypatch.setenv(spend.SPEND_CAP_ENV, raw)
    with pytest.raises(ValueError) as caught:
        spend.Ledger(path=tmp_path / "spend.jsonl")
    assert "HOI4_SPEND_CAP_USD" in str(caught.value)
    assert raw in str(caught.value)


@pytest.mark.parametrize("raw,cap", [("20", 20.0), (" 2.5 ", 2.5), ("", None), ("0", 0.0)])
def test_710_a_plain_number_or_no_variable_still_works(raw, cap, tmp_path, monkeypatch):
    monkeypatch.setenv(spend.SPEND_CAP_ENV, raw)
    assert spend.Ledger(path=tmp_path / "spend.jsonl").cap == cap


# --- 2. an unreadable plan is not a missing one ---------------------------------------------------

def _plan_file_locked(monkeypatch):
    """Reading baked_plan.json fails as it does while OneDrive or an antivirus holds it."""
    real = pathlib.Path.read_text

    def read_text(self, *a, **k):
        if self.name == baked.PLAN_FILE:
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "read_text", read_text)


def test_710_baked_load_tells_a_missing_plan_from_an_unreadable_one(tmp_path, monkeypatch):
    assert baked.load(tmp_path / "nowhere", "1936") is None            # missing: no plan
    (tmp_path / baked.PLAN_FILE).write_text(json.dumps({"plan": {"summary": "s"}, "start": "1936"}),
                                            encoding="utf-8")
    assert baked.load(tmp_path, "1936") == {"summary": "s"}
    _plan_file_locked(monkeypatch)
    with pytest.raises(baked.PlanUnreadable) as caught:
        baked.load(tmp_path, "1936")
    assert "PermissionError" in str(caught.value)


def test_710_play_ai_does_not_replan_over_an_unreadable_plan(tmp_path, monkeypatch):
    user, matchup = rehearsal3(tmp_path)
    plan_file = matchup / "ger" / baked.PLAN_FILE
    before = plan_file.read_bytes()
    prompts, _ = recording(monkeypatch, tmp_path)
    _plan_file_locked(monkeypatch)
    s, said = session(user, new=False)
    with pytest.raises(play_session.LaunchRefused) as caught:
        s.plans()
    assert "could not be read" in str(caught.value) and "GER" in str(caught.value)
    assert prompts == [], "a fresh plan was asked for over the game's plan"
    assert plan_file.read_bytes() == before
    assert not any("wrote its plan" in line for line in said)


# --- 3. a settle that raises is logged with the order ---------------------------------------------

class _Session:
    def ready(self, tag):
        return True

    def deliver_order(self, tag, order, timeout_s):
        return {"ok": 1}


def test_710_a_settle_that_raises_is_logged_with_the_order(caplog):
    def settle(item, result):
        raise RuntimeError("delivery log is full")

    q = live_queue.LiveQueue("GER", lambda: _Session(), settle=settle)
    order = {"order": "set_front_order", "front": "west", "stance": "hold"}
    item = q.put_order(order)
    with caplog.at_level(logging.ERROR, logger="hoi4_harness.live_queue"):
        assert q.step()
    rows = [r for r in caplog.records if r.name == "hoi4_harness.live_queue"]
    assert rows, "the dropped order left no log line"
    text = rows[0].getMessage()
    assert "GER" in text and item.id in text and "set_front_order" in text and '"west"' in text
    assert rows[0].exc_info is not None and "delivery log is full" in str(rows[0].exc_info[1])
    assert q.done[item.id].is_set() and len(q) == 0          # finished, as before
