"""#246 item 10: ships and convoys sunk, the player's own losses and kills only, deduplicated (the
save writes one sinking once per country that records it), recent ones in the brief."""

from __future__ import annotations

from hoi4_harness import losses as L


def _ship(name, country, killer, date, hull="destroyer", convoy="no"):
    return (f'\t\tsunk_ship={{\n\t\t\tname="{name}"\n\t\t\tcountry="{country}"\n'
            f'\t\t\tkiller_country="{killer}"\n\t\t\tdefinition={hull}\n\t\t\tdate="{date}"\n'
            f'\t\t\tconvoy={convoy}\n\t\t}}\n')


SAVE = ("countries={\n"
        + _ship("U-41", "GER", "ENG", "1940.2.3.1", "submarine")
        + _ship("U-41", "GER", "ENG", "1940.2.3.1", "submarine")          # a second record of it
        + _ship("HMS Diana", "ENG", "GER", "1940.1.20.4")
        + _ship("ORP Wicher", "POL", "GER", "1939.9.18.12")                # too old for the brief
        + _ship("Some Ship", "FRA", "ITA", "1940.2.1.1")                   # not ours: never kept
        + "}\nsunk_convoys_history={\n"
        "\tsunk_convoy={\n\t\tmonth=23280\n\t\tconvoys=4\n\t\tkiller_country=\"ENG\"\n\t\towner=\"GER\"\n\t}\n"
        "\tsunk_convoy={\n\t\tmonth=23281\n\t\tconvoys=5\n\t\tkiller_country=\"GER\"\n\t\towner=\"ENG\"\n\t}\n"
        "\tsunk_convoy={\n\t\tmonth=23281\n\t\tconvoys=2\n\t\tkiller_country=\"PRU\"\n\t\towner=\"ECU\"\n\t}\n"
        "}\n")


def test_read_keeps_own_losses_and_kills_once():
    got = L.read(SAVE, "GER")
    assert got.lost == [("1940-02-03", "U-41", "submarine", "ENG")]
    assert [r[1] for r in got.sank] == ["ORP Wicher", "HMS Diana"]
    assert got.convoys_lost == [(23280, 4, "ENG")]
    assert got.convoys_sunk == [(23281, 5, "ENG")]


def test_brief_lines_cover_the_recent_window():
    lines = L.brief_lines(L.read(SAVE, "GER"), "1940-02-08")
    assert lines[0] == ("  Ships sunk, last 60 days: you LOST 1 (U-41 [submarine] to ENG); "
                        "you sank 1 (1 destroyer)")
    assert lines[1] == "  Convoys sunk, this month and last: you LOST 4 to ENG; you sank 5 of ENG's"


def test_nothing_recent_nothing_said():
    assert L.brief_lines(L.read(SAVE, "GER"), "1942-01-01") == []
