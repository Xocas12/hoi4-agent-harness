"""The extension points: a plugin's view, order, news, files and header lines reach the player."""

from __future__ import annotations

import pytest

from hoi4_harness import baked, hooks


@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setattr(hooks, "VIEWS", {})
    monkeypatch.setattr(hooks, "ORDERS", {})
    monkeypatch.setattr(hooks, "NEWS", [])
    monkeypatch.setattr(hooks, "MOD_FILES", [])
    monkeypatch.setattr(hooks, "GOVERNMENT", [])
    monkeypatch.setattr(hooks, "_loaded", True)
    return hooks


def test_a_plugin_view_is_offered_and_answers(registry):
    @hooks.view("widgets", "id=TAG: that country's widgets")
    def widgets(ctx, ident):
        return {"tag": ctx.tag, "id": ident}

    assert "widgets (id=TAG: that country's widgets)" in baked._look_offer()
    from hoi4_harness.world_public import WorldWatch

    watch = WorldWatch.__new__(WorldWatch)
    watch.__init__(".", None, "GER", me="SOV", index="IDX")
    assert watch.query("widgets", "FRA") == {"tag": "SOV", "id": "FRA"}


def test_a_failing_plugin_view_is_an_error_not_a_crash(registry):
    @hooks.view("broken", "never works")
    def broken(ctx, ident):
        raise RuntimeError("boom")

    from hoi4_harness.world_public import WorldWatch

    watch = WorldWatch(".", None, "GER", me="SOV")
    assert "boom" in watch.query("broken", None)["error"]


def test_a_plugin_order_compiles_and_refuses(registry):
    @hooks.order("wave", "wave at someone", {"target": "TAG"})
    def wave(args, tag, index):
        if not args.get("target"):
            raise hooks.OrderError("wave at whom?")
        return [f"log = \"{tag} waves at {args['target']}\""]

    lines, cost = baked._order(None, "SOV", {"name": "wave", "arguments": {"target": "GER"}})
    assert lines == ['log = "SOV waves at GER"'] and cost == 0.0
    with pytest.raises(baked.PlanError, match="wave at whom"):
        baked._order(None, "SOV", {"name": "wave", "arguments": {}})
    assert "- wave: wave at someone" in baked.system_prompt("SOV", "GER")


def test_news_parsers_and_a_failing_one(registry):
    hooks.news(lambda line, tag: f"{tag} saw {line}" if "x" in line else None)
    hooks.news(lambda line, tag: 1 / 0)
    assert hooks.notes("x", "SOV") == ["SOV saw x"]
    assert hooks.notes("y", "SOV") == []


def test_owned_files_by_name_and_by_header(tmp_path):
    own = tmp_path / "common" / "x" / "llmb_SOV_widgets.txt"
    own.parent.mkdir(parents=True)
    own.write_text("a = b\n")
    patched = tmp_path / "events" / "Widgets.txt"
    patched.parent.mkdir()
    patched.write_text(hooks.patched_header("widgets", "sov") + "a = b\n")
    other = tmp_path / "events" / "Other.txt"
    other.write_text(hooks.patched_header("widgets", "GER") + "a = b\n")
    plain = tmp_path / "events" / "Plain.txt"
    plain.write_text("a = b\n")
    assert hooks.owned_files(tmp_path, "SOV") == sorted([own, patched])
    assert set(hooks.owned_files(tmp_path, None)) == {own, patched, other}


def test_save_text_reads_plain_and_zipped(tmp_path):
    import zipfile

    plain = tmp_path / "a.hoi4"
    plain.write_text("HOI4txt\ndate=1936.1.1\n")
    assert hooks.save_text(plain).startswith("HOI4txt")
    zipped = tmp_path / "b.hoi4"
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.writestr("meta", "x")
        archive.writestr("gamestate", "HOI4txt\ndate=1937.1.1\n")
    assert "1937" in hooks.save_text(zipped)
