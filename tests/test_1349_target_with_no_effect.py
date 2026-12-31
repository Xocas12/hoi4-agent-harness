"""#1349: V1-B, production_target orders were delivered and their lines got no factory; the model
was told "delivered" and never that nothing happened."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import industry_save, production, savescan


def _line(ref, active, requested):
    body = [("equipment_variant_index", [("id", ref), ("type", "70")]),
            ("requested_factories", requested)]
    if active:
        body.append(("active_factories", active))
    return ("military_lines", body)


def _say(monkeypatch, variables, lines):
    designs = {"1": ("small_plane_airframe_2", "", "GER"), "2": ("infantry_equipment_2", "", "GER")}
    industry = industry_save.Industry("GER")
    industry.date, industry.designs, industry.production = "1941.5.22", designs, lines
    monkeypatch.setattr(industry_save, "from_context", lambda ctx: industry)
    monkeypatch.setattr(savescan, "of", lambda ctx: SimpleNamespace(
        country=lambda tag, key: variables))

    def target_id(ident, index):
        known = {"fighter": "fighter", "small_plane_airframe_2": "fighter",
                 "infantry_equipment": "infantry_equipment",
                 "infantry_equipment_2": "infantry_equipment"}
        if ident not in known:
            raise production.hooks.OrderError(ident)
        return known[ident], "role"

    monkeypatch.setattr(production, "target_id", target_id)
    return production.dead_targets(SimpleNamespace(tag="GER", index=None))


def test_1349_a_target_whose_line_got_no_factory_is_reported_with_why(monkeypatch):
    out = _say(monkeypatch, {"llmb_pt_fighter": "20.000", "llmb_pt_infantry_equipment": "6.000",
                             "llmb_pt_arms_factory": "90.000"},
               [_line("2", 17, 17), _line("1", 0, 28)])
    assert len(out) == 1 and "NO EFFECT in the 1941.5.22 save: fighter 20 (" in out[0]
    assert "0 of 28 factories" in out[0] and "No order of yours moves a line" in out[0]
    assert "infantry_equipment" not in out[0] and "arms_factory" not in out[0]


def test_1349_a_target_with_no_line_says_there_is_none(monkeypatch):
    out = _say(monkeypatch, {"llmb_pt_fighter": "8.000"}, [_line("2", 17, 17)])
    assert "fighter 8: there is no line for it" in out[0]


def test_1349_a_working_or_cleared_target_says_nothing(monkeypatch):
    assert _say(monkeypatch, {"llmb_pt_fighter": "8.000", "llmb_pt_infantry_equipment": "0.000"},
                [_line("1", 3, 8)]) == []
