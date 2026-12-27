"""#884: the production desk caps a mix count at production_target's schema maximum, and says so."""

import json
from types import SimpleNamespace

from hoi4_harness import decisions, tools


def _desk(tmp_path, mix):
    delivered = []
    desk = decisions.Desk(
        "GER", decisions.parse("all=game_ai,production=llm"), ask=lambda prompt: {"mix": mix},
        deliver=lambda order: delivered.append(order) or SimpleNamespace(channel="live", ok=True,
                                                                        text="ok"),
        index=SimpleNamespace(focuses_for=lambda tag: {}), run_dir=tmp_path,
        look=lambda view, ident: {"lines": []})
    desk.month()
    while desk.step():
        pass
    rows = [json.loads(x) for x in (tmp_path / decisions.LOG_FILE).read_text(
        encoding="utf-8").splitlines()]
    return delivered, rows


def test_884_a_count_past_the_maximum_is_sent_at_the_maximum_and_logged(tmp_path):
    cap = tools.order_schema("production_target")["properties"]["factories"]["maximum"]
    delivered, rows = _desk(tmp_path, {"infantry_equipment": 10 ** 12})
    assert {"name": "production_target",
            "arguments": {"equipment": "infantry_equipment", "factories": cap}} in delivered
    capped = [r for r in rows if r.get("what") == "capped"]
    assert capped and capped[0]["asked"] == 10 ** 12 and capped[0]["sent"] == cap


def test_884_counts_in_range_are_unchanged(tmp_path):
    delivered, rows = _desk(tmp_path, {"infantry_equipment": 20})
    assert {"name": "production_target",
            "arguments": {"equipment": "infantry_equipment", "factories": 20}} in delivered
    assert not [r for r in rows if r.get("what") == "capped"]
