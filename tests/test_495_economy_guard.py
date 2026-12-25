"""#495: economy, fuel and state-control claims the game contradicted (fact-check of the
1941-1943 GER game, and the live 1944-02 Hessen case) are caught; true ones pass."""

from hoi4_harness import chat_facts as CF
from hoi4_harness.perception import Perception

#: GER on 1943-07: the log's resource lines, the save's production lines, the live top bar and
#: the map (Kaluga Soviet with 52 German divisions in it; Hessen German; Westfalen British
#: from 1944-01-03 to 02-17).
ECO = CF.Economy(me="GER", net={"steel": 187, "rubber": 32, "aluminium": 172, "oil": 125,
                                "tungsten": -18, "chromium": -31},
                 short={"tungsten": 18.1, "chromium": 30.0}, lines_read=True, civ=166, mil=159,
                 dock=26, running=154, air_running=7, fuel=557_055, max_fuel=998_500,
                 control={"kaluga": "SOV", "hessen": "GER", "westfalen": "ENG", "smolensk": "SOV"})


def kinds(text, eco=ECO):
    return [(w.lower(), k) for w, k, _why in CF.economy_claims(text, eco)]


def test_495_invented_steel_and_rubber_shortages():
    text = ("mototrize costs steel and rubber i don't have spare right now. my pp is 6 and the rifles "
            "are running dry, so trucks can wait. infantry first")
    assert kinds(text) == [("steel", "shortage"), ("rubber", "shortage")]
    assert CF.drop_economy(text, ECO) == "my pp is 6 and the rifles are running dry, so trucks can wait. " \
                                         "infantry first"


def test_495_factories_doing_nothing_and_half_the_front_out_of_fuel():
    text = ("yeah the supply out by smolensk is trash, half the front's sitting out of fuel and my "
            "factories are doing nothing right now. still moving though")
    assert kinds(text) == [("doing nothing", "idle"), ("out of fuel", "fuel")]
    assert CF.drop_economy(text, ECO) == "still moving though"


def test_495_half_of_them_idle_with_no_steel_or_rubber():
    text = "lol on paper sure. half of them are idle with no steel or rubber to run them, so the view's lying"
    asked = "buddy i got a god eyes view u have 158 mil factories"
    got = {(w.lower(), k) for w, k, _y in CF.economy_claims(text, ECO, asked)}
    assert got == {("steel", "shortage"), ("rubber", "shortage"), ("idle", "idle")}
    # without the line it answers, "half of them" names nothing: only the shortages are checked
    assert set(kinds(text)) == {("steel", "shortage"), ("rubber", "shortage")}


def test_495_still_holding_kaluga_and_not_giving_up_that_ground():
    assert kinds("still holding kaluga, but rifles are running dry so nothing big from me") == [
        ("kaluga", "holding")]
    text = ("yeah kaluga's bleeding, they've been out of supply for days. not pulling it back yet tho, "
            "i'm not giving up that ground for free")
    assert kinds(text) == [("kaluga", "holding")]
    assert CF.drop_economy(text, ECO) == "yeah kaluga's bleeding, they've been out of supply for days."


def test_495_hessen_said_lost_while_german():
    for text in ("stabilizing? not really. hessen's gone and i'm trying to hold westfalen and the rhine.",
                 "my screen has hessen as lost, so frankfurt's probably not mine anymore.",
                 "yeah it's yours then, hessen's gone on my map too."):
        assert ("hessen", "lost") in kinds(text), text
        assert "westfalen" not in [w for w, _k in kinds(text)]          # "trying to hold" is no claim


def test_495_westfalen_lost_to_the_brits_was_true():
    # Live 1944-01-09: ctl state=57 to=ENG on 1944-01-03, back to GER only on 02-17.
    assert kinds("westfalen's gone, that's a core state lost to the brits.") == []


def test_495_agreeing_with_a_wrong_count_the_person_supplied():
    asked = "thats cap bruv u only got like 14 factories on air stuff"
    reply = ("lol fair, 14 is what's left of the air side after the bombing. the rest are idle with no "
             "fuel to run them, i'm not gonna argue the number with you")
    assert [k for _w, k, _y in CF.agreed_numbers(reply, asked, ECO)] == ["count"]
    assert {k for _w, k in kinds(reply)} == {"count", "idle", "fuel"}
    assert CF.agreed_numbers("nah, it's more like 7 on air", asked, ECO) == []


def test_495_true_claims_pass():
    assert kinds("chromium's short so the tanks come out slow") == []
    assert kinds("tungsten is running low for the tank line") == []
    low = CF.Economy(me="GER", fuel=90_000, max_fuel=998_500)
    assert kinds("half the front's sitting out of fuel", low) == []
    assert kinds("i'm holding hessen") == []
    assert kinds("if steel runs out we're done?") == []
    assert CF.economy_claims("anything", None) == []


def test_495_true_lines_a_player_says_are_not_cut():
    """The review's false positives: captures, other countries' troubles, denials, changes."""
    eco = CF.Economy(me="GER", net={"steel": 12, "oil": 125}, lines_read=True, civ=166, mil=159,
                     running=154, air_running=7, fuel=557_055, max_fuel=998_500,
                     control={"kaluga": "GER", "moscow": "SOV", "smolensk": "SOV"})
    for text in ("i've taken kaluga.", "kaluga fell to my panzers last week.", "the soviets lost kaluga.",
                 "lost 3 divs near kaluga", "the soviets are still holding moscow.",
                 "the soviets took smolensk. i'm keeping my reserves there.",
                 "i'm not short on steel, oil is the problem.", "italy is starving for steel.",
                 "the uk has like 60 mil factories.", "built 12 mil factories this year.",
                 "my divisions in norway are doing nothing, the rest are in russia.",
                 "the french are out of fuel."):
        assert CF.economy_claims(text, eco) == [], text
    assert [k for _w, k, _y in CF.economy_claims("plenty of steel here but low on oil.", eco)] == ["shortage"]
    sov = CF.Economy(me="SOV", control={"minsk": "GER"})
    assert CF.economy_claims("minsk is german now.", sov) == []
    assert [k for _w, k, _y in CF.economy_claims("minsk is still ours.", sov)] == ["holding"]


def test_495_captures_lines_beside_a_state_futures_and_line_counts_are_not_claims():
    """The second review's false positives."""
    eco = CF.Economy(me="GER", net={"steel": 12}, lines_read=True, civ=166, mil=159, running=159,
                     air_running=7, control={"kaluga": "GER", "hessen": "GER", "bryansk": "GER",
                                             "moscow": "SOV", "smolensk": "SOV"})
    for text in ("kaluga has fallen, moscow next.", "kaluga's been taken, finally.", "kaluga is taken.",
                 "hessen's gone quiet since the bombing stopped.",
                 "hessen's lost a lot of factories to bombing.",
                 "i lost bryansk for a day but took it back.", "we're holding outside smolensk.",
                 "still holding near moscow.", "moscow's mine by christmas.",
                 "we took smolensk back and moscow is mine soon.", "i have 60 mil factories on infantry.",
                 "my 40 mil factories on guns are maxed.", "the reports say hessen is lost but it isn't."):
        assert CF.economy_claims(text, eco) == [], text
    said = "no idea why my screen had hessen as lost."
    assert [k for _w, k, _y in CF.economy_claims(said, eco)] == ["lost"]
    assert CF.agreed_numbers("14 is cute. i've got way more", "u only got like 14 factories on air stuff",
                             eco) == []


def test_495_a_correction_or_their_own_count_is_not_agreeing():
    asked = "thats cap bruv u only got like 14 factories on air stuff"
    assert CF.agreed_numbers("no way, i've got 7 on air, not 14.", asked, ECO) == []
    assert CF.agreed_numbers("lol fair", "i have 300 mil factories lol", ECO) == []
    reply = "lol fair, 14 is what's left of the air side."
    wrong = CF.agreed_numbers(reply, asked, ECO)
    assert CF.drop_economy("ok. 14 it is then.", ECO, numbers=("14",)) == "ok."
    assert wrong


def _responder(tmp_path, monkeypatch, chat):
    from test_371_chat_fact_guard import _world

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    monkeypatch.setattr(r, "_economy", lambda: ECO)
    return w, r


def test_495_a_wrong_claim_goes_back_once_with_the_numbers(tmp_path, monkeypatch):
    def chat(text, session, **_):
        if "were not sent" in text:
            assert "none is idle" in text and "kaluga is controlled by SOV" in text
            return {"messages": [{"to": "person", "text": "every factory's busy, the lines just want more"}],
                    "wants_plan_change": False}
        line = "my factories are doing nothing. still holding kaluga"
        return {"messages": [{"to": "person", "text": line}], "wants_plan_change": False}

    w, r = _responder(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "hows the economy")
    result = r.chat_turn()
    assert len(r.chat_session.prompts) == 2
    assert [s.message.text for s in result.sent] == ["every factory's busy, the lines just want more"]


def test_495_a_second_wrong_answer_is_cut(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "hessen's gone. the west is a mess though"}],
                "wants_plan_change": False}

    w, r = _responder(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "wym frankfurt holds")
    result = r.chat_turn()
    assert [s.message.text for s in result.sent] == ["the west is a mess though"]


def test_495_control_alerts_name_the_state():
    p = Perception(None, "GER")
    assert p._names([785]) == "785"
    p.state_name = lambda sid: {785: "Picardy"}.get(sid, f"state {sid}")
    assert p._names([785, 9999]) == "Picardy (785), 9999"
