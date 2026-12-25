"""#450 (parity wave 4b, D6): answers to our diplomatic requests and docking / air base access,
read by diffing two saves in a row (diplomacy_claims)."""

from __future__ import annotations

import pytest

from hoi4_harness import diplomacy_claims as dc
from hoi4_harness import hooks


def _rel(kind: str, first: str, second: str, since: str = "1939.11.2.2") -> str:
    return (f'\t\t\t\t\t{kind}={{\n\t\t\t\t\t\tfirst="{first}"\n\t\t\t\t\t\tsecond="{second}"\n'
            f'\t\t\t\t\t\tstart_date="{since}"\n\t\t\t\t\t}}\n')


def _request(n: int, action: str, actor: str, recipient: str, date: str = "1939.11.20.2") -> str:
    return (f'\t\t\t{n}={{\n\t\t\t\tid={{ id={100 + n} type=4713 }}\n\t\t\t\t{action}={{\n'
            f'\t\t\t\t\ttype=0\n\t\t\t\t\tactor="{actor}"\n\t\t\t\t\trecipient="{recipient}"\n'
            f'\t\t\t\t\tdate="{date}"\n\t\t\t\t}}\n\t\t\t}}\n')


def _save(date: str, relations: dict[str, dict[str, list[str]]], requests: dict[str, list[str]]) -> str:
    """A 1.20 text save: ``relations`` tag -> other -> the relation blocks in tag's
    active_relations; ``requests`` recipient -> its incoming_diplomatic_action entries."""
    out = [f'HOI4txt\ndate="{date}"\ncountries={{\n']
    for tag in ("GER", "ITA", "SWE", "ENG", "HUN"):
        out.append(f"\t{tag}={{\n\t\tcores={{ 1 }}\n\t\tdiplomacy={{\n\t\t\tactive_relations={{\n")
        for other, blocks in relations.get(tag, {}).items():
            out.append(f"\t\t\t\t{other}={{\n\t\t\t\t\tcached_sum=10\n" + "".join(blocks) + "\t\t\t\t}\n")
        out.append("\t\t\t}\n\t\t}\n\t\tincoming_diplomatic_action={\n")
        out.extend(requests.get(tag, []))
        out.append("\t\t}\n\t}\n")
    out.append("}\nstates={\n}\n")
    return "".join(out)


@pytest.fixture(autouse=True)
def _fresh():
    dc._SEEN.clear()
    dc._REPLIES.clear()
    yield
    dc._SEEN.clear()
    dc._REPLIES.clear()


def _ctx(tmp_path, text: str, name: str) -> hooks.ViewContext:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return hooks.ViewContext(None, "GER", "SWE", path, None)


def test_450_parse_reads_access_pairs_held_by_first_and_not_the_requests_blocks():
    text = _save("1939.12.1.2",
                 {"GER": {"ITA": [_rel("docking_rights", "GER", "ITA")]},
                  "ENG": {"GER": [_rel("air_base_access", "ENG", "GER"),
                                  _rel("military_access", "ENG", "GER")]}},
                 {"SWE": [_request(0, "docking_rights", "GER", "SWE")]})
    diplo = dc.parse(text)
    assert set(diplo.access) == {
        dc.Access("docking_rights", "GER", "ITA", "1939.11.2.2"),
        dc.Access("air_base_access", "ENG", "GER", "1939.11.2.2"),
        dc.Access("military_access", "ENG", "GER", "1939.11.2.2")}
    assert len(diplo.access) == 3
    assert [(r.action, r.actor, r.recipient) for r in diplo.requests] == [("docking_rights", "GER", "SWE")]


def test_450_an_accepted_ask_a_refused_ask_and_an_accepted_offer():
    pending = {"SWE": [_request(0, "docking_rights", "GER", "SWE"),
                       _request(1, "offer_air_base_access", "GER", "SWE")],
               "HUN": [_request(0, "air_base_access", "GER", "HUN")],
               "ITA": [_request(0, "market_access_rights", "GER", "ITA")]}
    first = dc.parse(_save("1939.12.1.2", {}, pending))
    assert dc.observe(first, "GER") == []                       # the baseline says nothing
    after = dc.parse(_save("1940.1.1.2",
                           {"GER": {"SWE": [_rel("docking_rights", "GER", "SWE", "1939.12.12.2")]},
                            "SWE": {"GER": [_rel("air_base_access", "SWE", "GER", "1939.12.14.2")]}},
                           {}))
    texts = [t for _d, t in dc.observe(after, "GER")]
    assert texts == [
        "HUN refused your request for air base access, or it lapsed: no air base access in force",
        "SWE accepted your request for docking rights",
        "ITA answered your market access rights request, or it lapsed (the save does not say which)",
        "SWE accepted your offer of air base access",
    ]
    # Not again on the next read of the same save, and still listed for the 45 days after it.
    assert [t for _d, t in dc.observe(after, "GER")] == texts


def test_450_access_granted_to_or_by_us_and_ended_without_a_request():
    before = dc.parse(_save("1940.1.1.2", {"GER": {"ITA": [_rel("air_base_access", "GER", "ITA")]}}, {}))
    dc.observe(before, "GER")
    after = dc.parse(_save("1940.2.1.2",
                           {"ITA": {"GER": [_rel("docking_rights", "ITA", "GER")]},
                            "GER": {"HUN": [_rel("docking_rights", "GER", "HUN"),
                                            _rel("military_access", "GER", "HUN")]},
                            # Between two others: not ours, never said.
                            "ENG": {"SWE": [_rel("docking_rights", "ENG", "SWE")]}}, {}))
    assert [t for _d, t in dc.observe(after, "GER")] == [
        "HUN granted you docking rights",
        "you granted ITA docking rights",
        "your air base access in ITA ended",
    ]                                       # military access is the mod's daily k=access line


def test_450_a_right_already_in_force_and_a_request_still_waiting():
    have = {"GER": {"SWE": [_rel("docking_rights", "GER", "SWE")]}}
    dc.observe(dc.parse(_save("1940.1.1.2", have, {"SWE": [_request(0, "docking_rights", "GER", "SWE")],
                                                   "HUN": [_request(0, "docking_rights", "GER", "HUN")]})),
               "GER")
    later = dc.parse(_save("1940.2.1.2", have, {"HUN": [_request(0, "docking_rights", "GER", "HUN")]}))
    assert [t for _d, t in dc.observe(later, "GER")] == [
        "SWE answered your request for docking rights (it was already in force)"]


def test_450_a_loaded_older_save_resets_the_baseline_and_drops_later_answers():
    asked = {"SWE": [_request(0, "docking_rights", "GER", "SWE")]}
    granted = {"GER": {"SWE": [_rel("docking_rights", "GER", "SWE")]}}
    dc.observe(dc.parse(_save("1940.1.1.2", {}, asked)), "GER")
    assert len(dc.observe(dc.parse(_save("1940.2.1.2", granted, {})), "GER")) == 1
    # The game loaded from 1940.1.15: the answer of 2.1 is another timeline's.
    assert dc.observe(dc.parse(_save("1940.1.15.2", {}, asked)), "GER") == []
    # From that baseline, a refusal this time.
    assert [t for _d, t in dc.observe(dc.parse(_save("1940.2.15.2", {}, {})), "GER")] == [
        "SWE refused your request for docking rights, or it lapsed: no docking rights in force"]


def test_450_answers_age_out_after_45_days():
    dc.observe(dc.parse(_save("1940.1.1.2", {}, {"SWE": [_request(0, "docking_rights", "GER", "SWE")]})),
               "GER")
    assert len(dc.observe(dc.parse(_save("1940.2.1.2", {}, {})), "GER")) == 1
    assert len(dc.observe(dc.parse(_save("1940.3.1.2", {}, {})), "GER")) == 1    # 29 days
    assert dc.observe(dc.parse(_save("1940.3.20.2", {}, {})), "GER") == []      # 48 days


def test_450_the_proposals_view_and_the_header_show_them(tmp_path):
    asked = {"SWE": [_request(0, "docking_rights", "GER", "SWE")]}
    eng = {"ENG": {"GER": [_rel("air_base_access", "ENG", "GER")]}}
    first = _ctx(tmp_path, _save("1940.1.1.2", eng, asked), "a.hoi4")
    assert dc.header(first) == []
    view = hooks.VIEWS["proposals"].fn(first, None)
    assert view["answered_lately"] == "none seen between the last saves"
    assert view["access_in_force"] == ["ENG has air base access in your country (since 1939.11.2)"]
    second = _ctx(tmp_path, _save("1940.2.1.2", {"GER": {"SWE": [_rel("docking_rights", "GER", "SWE")]},
                                                 "ENG": {"GER": [_rel("air_base_access", "ENG", "GER")]}},
                                  {}), "b.hoi4")
    assert dc.header(second) == [
        "- ANSWERS AND ACCESS (since the last saves): SWE accepted your request for docking rights "
        "(proposals view)"]
    view = hooks.VIEWS["proposals"].fn(second, None)
    assert view["answered_lately"] == ["1940.2.1: SWE accepted your request for docking rights"]
    assert view["access_in_force"] == ["ENG has air base access in your country (since 1939.11.2)",
                                       "you have docking rights in SWE (since 1939.11.2)"]
    one = hooks.VIEWS["proposals"].fn(second, "eng")
    assert one["answered_lately"] == "none seen between the last saves"
    assert one["access_in_force"] == ["ENG has air base access in your country (since 1939.11.2)"]


def test_450_an_offered_right_is_stored_by_the_giver_and_read_the_right_way_round():
    """Every 1.20 save looked at has IRQ's ``offer_air_base_access={ first="IRQ" second="ENG" }``
    in IRQ's relations: ENG holds air base access in Iraq."""
    diplo = dc.parse(_save("1940.1.1.2", {"HUN": {"GER": [_rel("offer_air_base_access", "HUN", "GER")]}}, {}))
    assert diplo.access == [dc.Access("air_base_access", "GER", "HUN", "1939.11.2.2")]
    assert dc._access_lines(diplo, "GER") == ["you have air base access in HUN (since 1939.11.2)"]


def test_450_two_saves_of_one_day_are_ordered_by_the_hour():
    """Review of #450: the monthly autosave at hour 1 and a named save at hour 12 of the same day
    were read as a reload, and the answer between them was lost."""
    asked = {"ITA": [_request(0, "docking_rights", "GER", "ITA")]}
    granted = {"GER": {"ITA": [_rel("docking_rights", "GER", "ITA")]}}
    assert dc.observe(dc.parse(_save("1941.5.1.1", {}, asked)), "GER") == []
    assert [t for _d, t in dc.observe(dc.parse(_save("1941.5.1.12", granted, {})), "GER")] == [
        "ITA accepted your request for docking rights"]


def test_450_another_game_is_a_new_baseline_not_a_diff():
    """Review of #450: one process playing two games for one tag (bench scenarios) must not diff
    unrelated saves; the save's game_unique_id tells them apart."""
    def game(text: str, ident: str) -> str:
        return text.replace("\ncountries={", f'\ngame_unique_id="{ident}"\ncountries={{', 1)

    asked = {"SWE": [_request(0, "docking_rights", "GER", "SWE")]}
    dc.observe(dc.parse(game(_save("1936.1.1.12", {}, asked), "aaaa-1")), "GER")
    other = dc.parse(game(_save("1939.9.1.12", {}, {}), "bbbb-2"))
    assert other.game == "bbbb-2"
    assert dc.observe(other, "GER") == []
    # The same game goes on diffing as before.
    later = dc.parse(game(_save("1939.10.1.12", {"GER": {"SWE": [_rel("docking_rights", "GER", "SWE")]}}, {}),
                          "bbbb-2"))
    assert [t for _d, t in dc.observe(later, "GER")] == ["SWE granted you docking rights"]
