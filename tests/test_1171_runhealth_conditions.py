"""#1171: runhealth counted every op 25 ok=2 ack (a rule's condition answered "no") as an order
the game refused. V1-B, about 22:12: GER had about 1506 of them out of about 2470 acks."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from hoi4_harness import mb_ops

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("runhealth", ROOT / "scripts" / "runhealth.py")
H = importlib.util.module_from_spec(spec)
spec.loader.exec_module(H)


def _rows(folder: Path, rows: list[dict]) -> list[dict]:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "memchannel.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rows


def test_1171_condition_answers_are_their_own_line_and_not_refusals(tmp_path):
    rows = [{"kind": "post", "op": 25}, {"kind": "ack", "op": 25, "ok": 2},
            {"kind": "post", "op": 25}, {"kind": "ack", "op": 25, "ok": 2},
            {"kind": "post", "op": 25}, {"kind": "ack", "op": 25, "ok": 1},
            {"kind": "post", "op": 11}, {"kind": "ack", "op": 11, "ok": 2},
            {"kind": "post", "op": 136}, {"kind": "ack", "op": 136, "ok": 1},
            {"kind": "post", "op": 136}, {"kind": "ack", "op": 136, "ok": 0}]
    lines = H.order_lines(tmp_path, _rows(tmp_path, rows))
    assert lines[0].startswith("orders: posted 3, acknowledged ok=1 1, ")
    assert "refused by the game (ok=2) 1" in lines[0]
    assert "unknown op or argument (ok=0) 1" in lines[0]
    assert lines[-1] == "conditions asked: 3, answered yes 1, no 2"


def test_1171_no_condition_line_without_condition_questions(tmp_path):
    rows = [{"kind": "post", "op": 136}, {"kind": "ack", "op": 136, "ok": 1}]
    assert not any(line.startswith("conditions") for line in H.order_lines(tmp_path, _rows(tmp_path, rows)))


def test_1171_the_condition_op_is_the_one_the_mod_uses():
    assert H.COND_OP == mb_ops.OP_COND
