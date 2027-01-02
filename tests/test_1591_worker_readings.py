"""#1591: what the save worker reads of a save for the alert detectors, and what they make of it.

The worker sends the air and navy picture, the agency's picture, the DLC page's facts and the
battle plans without divisions. With them no detector parses the save again in the responder,
and every alert, its order and its words are what they are without the worker.
"""

from __future__ import annotations

import pickle
from types import SimpleNamespace

import pytest

import test_a68_d24_battle_plans as plans
import test_espionage as spies
import test_t9a_navy_air as sea
import test_t9b_spy_dlc as dlc
from hoi4_harness import air_navy as AN
from hoi4_harness import air_page, armies_view, dlc_page, domain_glue, hooks, navy_page, readings, spy_page
from hoi4_harness import espionage as E


def _fresh() -> None:
    readings.forget()
    readings.let_go()
    AN._CACHE.clear()
    E._CACHE.clear()


@pytest.fixture(autouse=True)
def _nothing_kept(monkeypatch):
    monkeypatch.delenv("HOI4_DETECTOR_READINGS", raising=False)
    monkeypatch.setattr(AN, "region_map", lambda index: (sea.PROVINCES, sea.NAMES, sea.SEA))
    _fresh()
    yield
    _fresh()


def _sent(*asked: tuple[str, str]) -> None:
    """The worker's answers for each (text, tag) arrive, as their pickles bring them."""
    answers = [pickle.dumps(readings.of_text("".join(list(text)), tag)) for text, tag in asked]
    readings.let_go()
    for number, ((text, _tag), answer) in enumerate(zip(asked, answers, strict=True)):
        readings.text_is(("save", number), text)
        readings.take(("save", number), pickle.loads(answer))


def _spy_contexts(tmp_path):
    index = spies._index(tmp_path)
    after = dlc._spy_save(**{
        'name="Heinz Kister"': 'name="Heinz Kister"\n\t\t\t\tstate=captured',
        '{ target="FRA" decryption=yes amount=6000 }':
            '{ target="FRA" decryption=yes amount=90000 date="1939.9.1.1" }',
        "usable_operative_slots=3": "usable_operative_slots=4",
        'date="1939.10.1.2"': 'date="1939.11.1.2"'})
    return [dlc._ctx(text, index=index) for text in (spies.SAVE, after)]


def _sea_contexts(_tmp_path):
    return [sea.ctx(sea.make_save(spot="", ger_cruiser_loc=950)),
            sea.ctx(sea.make_save(sov_ships=("battleship", "destroyer"), dominance_sov="200",
                                  sov_planes=10, convoys_lost=30, combat_date="1941.5.1.6"))]


def _dlc_contexts(tmp_path):
    (tmp_path / "common" / "bop").mkdir(parents=True)
    (tmp_path / "common" / "bop" / "TST.txt").write_text(dlc.BOP, encoding="utf-8")
    before = dlc.DLC_SAVE.replace("value=-0.3", "value=0.05").replace("resistance=55.5", "resistance=20")
    return [dlc._ctx(text, "TST", game_dir=tmp_path) for text in (before, dlc.DLC_SAVE)]


def _plan_contexts(_tmp_path):
    return [plans._tree_ctx(plans.BEFORE), plans._tree_ctx(plans.AFTER)]


CASES = {"spies": (spy_page.detect_save, _spy_contexts),
         "navy": (navy_page.detect, _sea_contexts), "air": (air_page.detect, _sea_contexts),
         "dlc": (dlc_page.detect_save, _dlc_contexts),
         "empty plans": (armies_view.detect_empty_plans, _plan_contexts)}


@pytest.mark.parametrize("case", CASES)
def test_1591_a_detector_says_the_same_from_the_workers_readings_and_reads_no_save(
        case, tmp_path, monkeypatch):
    detect, contexts = CASES[case]
    before, after = contexts(tmp_path)
    plain = detect(before, after)
    assert plain, "the two saves must differ for the detector, or this proves nothing"
    _fresh()

    _sent(*((ctx.save_text, ctx.tag.upper()) for ctx in (before, after)))

    def no(*_args, **_kw):
        raise AssertionError("the responder read the save")

    for module, name in ((AN, "read_picture"), (AN, "read_air_contacts"), (E, "picture_of"),
                         (dlc_page, "facts"), (armies_view, "_scan_of_text"), (domain_glue, "own_block")):
        monkeypatch.setattr(module, name, no)
    assert detect(before, after) == plain


def test_1591_the_pages_take_the_workers_pictures_and_do_not_change(tmp_path, monkeypatch):
    """The ciphers of the espionage page need the game's files, which the worker has not."""
    done, spy = _spy_contexts(tmp_path)
    # decrypted once and its bonus used since: only the files say that 6000 is not enough now
    used = dlc._ctx(dlc._spy_save(**{
        '{ target="FRA" decryption=yes amount=6000 }':
            '{ target="FRA" decryption=yes amount=6000 date="1939.9.1.1" }',
        'date="1939.10.1.2"': 'date="1939.12.1.2"'}), index=done.index)
    _, fleet = _sea_contexts(tmp_path)

    def pages():
        return [spy_page.render(spy), spy_page.render(used), navy_page.render(fleet), air_page.render(fleet)]

    plain = pages()
    assert "FRA: fully decrypted" in plain[0] and "FRA: progress 6000 of" in plain[1]
    _fresh()
    monkeypatch.setattr(readings, "TEXTS_KEPT", 3)
    _sent((spy.save_text, "GER"), (used.save_text, "GER"), (fleet.save_text, "SOV"))
    read = []
    monkeypatch.setattr(AN, "read_picture", lambda text: read.append("sea") or {})
    monkeypatch.setattr(E, "picture_of", lambda *_args: read.append("spies"))
    assert pages() == plain
    assert read == []


def test_1591_without_the_workers_readings_a_detector_reads_for_itself(tmp_path):
    for detect, contexts in CASES.values():
        before, after = contexts(tmp_path / detect.__module__ / detect.__name__)
        _fresh()
        plain = detect(before, after)
        _fresh()
        _sent((before.save_text, before.tag.upper()))       # the answer for the newer one is late
        assert detect(before, after) == plain


def test_1591_a_reading_the_worker_could_not_make_is_left_to_the_detector(monkeypatch):
    def broken(*_args):
        raise ValueError("a save this reader cannot place")

    for module, name, key in ((AN, "picture_to_send", "air_navy.picture"),
                              (E, "picture_to_send", "espionage.picture"),
                              (dlc_page, "facts", "dlc_page.facts"),
                              (armies_view, "empty_plans_of", "armies_view.empty_plans")):
        with monkeypatch.context() as patch:
            patch.setattr(module, name, broken)
            names = {found[0] for found in readings.of_text(sea.make_save(), "SOV")}
        assert key not in names and len(names) == 7


def test_1591_the_worker_keeps_nothing_of_a_save_it_has_answered_for():
    """Its readers keep the last text they were asked about, 150 MB for a save of 1942, and the
    worker's child lives as long as the responder."""
    text = sea.make_save()
    readings.of_text(text, "SOV")
    assert AN._PICTURE and armies_view._SCAN_CACHE and domain_glue._BLOCKS
    readings.let_go()
    assert not AN._PICTURE and not armies_view._SCAN_CACHE and not domain_glue._BLOCKS
    assert not AN._BLOCKS and domain_glue._LAST_KEY is None and dlc_page._PER_SAVE["key"] is None


def test_1591_a_save_where_an_earlier_one_lay_is_read_for_itself(monkeypatch):
    """A text that is freed leaves its id to the next one. The same date saved again after a load
    has the same first and last words, and can have the same length."""
    first = sea.make_save(sov_planes=100)
    again = sea.make_save(sov_planes=200)
    assert len(first) == len(again) and first[:256] == again[:256] and first[-64:] == again[-64:]
    plain = AN.read_air(again)
    assert plain != AN.read_air(first)
    AN._BLOCKS.clear()
    monkeypatch.setattr(AN, "id", lambda _text: 7, raising=False)        # both at one address
    AN.read_air(first)
    assert AN.read_air(again) == plain


def test_1591_a_picture_holds_its_text_so_that_no_other_can_have_its_id():
    text = sea.make_save()
    AN.picture(text)
    (held,) = AN._PICTURE.values()
    assert held["contacts"].save_text is text
    _sent((text, "SOV"))
    AN.picture(text)
    (held,) = AN._PICTURE.values()
    assert held["contacts"].save_text is text


def test_1591_the_contacts_that_were_sent_are_not_added_to():
    text = sea.make_save()
    _sent((text, "SOV"))
    AN.picture(text)["contacts"]("GER")
    assert list(readings.sent(text, "air_navy.picture")[1]) == ["SOV"]


def test_1591_the_child_lets_go_after_its_readings(monkeypatch):
    from hoi4_harness import save_worker
    from hoi4_harness.adapters import savegame as sg

    let_go = []
    monkeypatch.setattr(sg, "held_bytes", lambda: ("key", sea.make_save().encode()))
    monkeypatch.setattr(readings, "let_go", lambda: let_go.append(True))
    reply, (body,) = save_worker._op_readings({}, {"key": "key", "me": "SOV"}, [])
    assert reply == {"held": True} and len(pickle.loads(body)) == 8 and let_go == [True]


def test_1591_every_alert_keeps_its_place():
    hooks.load()
    from hoi4_harness import alerts

    before, after = (SimpleNamespace(**vars(ctx), index=None) if not hasattr(ctx, "index") else ctx
                     for ctx in _sea_contexts(None))
    plain = alerts.run(before, after)
    _fresh()
    _sent((before.save_text, "SOV"), (after.save_text, "SOV"))
    assert plain and alerts.run(before, after) == plain
