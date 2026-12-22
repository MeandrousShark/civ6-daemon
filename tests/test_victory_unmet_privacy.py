"""get_victory_progress shows unmet civs only as "Unmet civ".

Unmet civs keep their place in every count and total. A met civ whose capital plot
is hidden keeps its owner but loses its coordinates.
"""

from __future__ import annotations

import asyncio

from civ_mcp import lua as lq
from civ_mcp import narrate as nr
from lua_stub import needs_lua
from test_victory_culture_totals import _Conn as _CultureConn
from test_victory_culture_totals import _GS as _CultureGS
from test_victory_original_capitals import _run


def _vp(*, players=(0, 2, 3), totals=None, caps=None):
    rows = {
        0: "PLAYER|0|India|100|0|4|0|4|150|70|5|1|12|false|2|25.5|18.5|30.0",
        2: "PLAYER|2|America|100|0|4|0|4|151|70|5|1|12|false|2|25.5|18.5|30.0",
        3: "PLAYER|3|Egypt|100|0|4|0|4|152|70|5|1|12|false|2|25.5|18.5|30.0",
    }
    vp = lq.parse_victory_progress_response([rows[i] for i in players])
    vp.original_capitals = lq.parse_original_capitals(caps or [])
    vp.capitals_held = lq.original_capital_holders(vp.original_capitals)
    vp.culture_totals = totals or []
    return vp


_CAPS = [
    "ORIGCAP|0|India|1|1|1|Delhi|10|10|0|India",
    "ORIGCAP|2|America|1|0|1|Washington|49|29|2|America",
    "ORIGCAP|3|Egypt|1|0|1|Thebes|20|12|3|Egypt",
    "ORIGVIS|3|0",
    "ORIGCAP|5|Sweden|1|0|0|Stockholm|60|60|2|America",
    "ORIGCAP|6|Persia|1|0|0||-1|-1|-1|",
]


def _domination(out: str) -> list[str]:
    start = out.index("DOMINATION")
    return out[start : out.index("CULTURE (", start)].splitlines()


def test_unmet_civs_are_anonymous_and_still_counted() -> None:
    section = _domination(nr.narrate_victory_progress(_vp(caps=_CAPS)))
    assert section == [
        "DOMINATION (own all original capitals)",
        "  India (you): Delhi (10,10) owned by us | military 150 <--",
        "  America: Washington (49,29) owned by America | military 151",
        "  Egypt: Thebes owned by Egypt | military 152",
        "  Unmet civ (not met)",
        "  Unmet civ (not met)",
        "  Original capitals held: 0/3; remaining: Washington (49,29) owned by America,"
        " Thebes owned by Egypt, Unmet civ (no capital found for: Unmet civ)",
        "",
    ]


def test_no_unmet_name_city_or_coordinates_leak_into_the_summary() -> None:
    out = nr.narrate_victory_progress(_vp(caps=_CAPS))
    for hidden in ("Sweden", "Stockholm", "60,60", "Persia"):
        assert hidden not in out


def test_met_civ_with_a_hidden_plot_keeps_its_owner_without_coordinates() -> None:
    out = nr.narrate_victory_progress(_vp(caps=_CAPS))
    assert "Thebes owned by Egypt" in out
    assert "(20,12)" not in out


def test_met_civ_with_a_revealed_plot_keeps_its_coordinates() -> None:
    out = nr.narrate_victory_progress(_vp(caps=_CAPS))
    assert "Washington (49,29) owned by America" in out


def _totals(rivals_met: bool) -> list[lq.CultureTotal]:
    return [
        lq.CultureTotal(0, "India", 145, 40, 21, True),
        lq.CultureTotal(2, "Greece", 145, 235, -1, False, met=True),
        lq.CultureTotal(6, "Sweden", 145, 291, 4, False, met=rivals_met),
    ]


def test_unmet_culture_rival_is_named_only_as_unmet_civ() -> None:
    out = nr.narrate_victory_progress(_vp(totals=_totals(rivals_met=False)))
    start = out.index("CULTURE (")
    section = out[start : out.index("RELIGION (", start)]
    assert "  Highest rival domestic: 291 (Unmet civ) | need 147 more" in section
    assert "  !! RIVAL CULTURE COUNTDOWN: Unmet civ has 4 turns left" in section
    assert "  vs Unmet civ: 145/291 visiting vs domestic (need 147 more)" in section
    assert "  vs Greece: 145/235 visiting vs domestic (need 91 more)" in section
    assert "Sweden" not in out


def test_met_culture_rival_keeps_its_name() -> None:
    out = nr.narrate_victory_progress(_vp(totals=_totals(rivals_met=True)))
    assert "  Highest rival domestic: 291 (Sweden) | need 147 more" in out


def test_parse_reads_hidden_and_revealed_plots() -> None:
    caps = lq.parse_original_capitals(
        [
            "ORIGCAP|2|America|1|0|1|Washington|49|29|2|America",
            "ORIGVIS|2|0",
            "ORIGCAP|3|Egypt|1|0|1|Thebes|20|12|3|Egypt",
            "ORIGVIS|3|1",
            "ORIGCAP|0|India|1|1|1|Delhi|10|10|0|India",
        ]
    )
    assert {c.player_id: c.revealed for c in caps} == {0: True, 2: False, 3: True}


@needs_lua
def test_lua_reports_each_met_rival_plot_visibility() -> None:
    lines = _run(
        "\nPlayersVisibility = {[0] = {IsRevealed = function(_, x, y)"
        " return x == 49 and y == 29 end}}\n"
    )
    assert [l for l in lines if l.startswith("ORIGVIS|")] == [
        "ORIGVIS|2|1",
        "ORIGVIS|3|0",
    ]


@needs_lua
def test_lua_hides_plots_when_visibility_cannot_be_read() -> None:
    lines = _run()
    assert [l for l in lines if l.startswith("ORIGVIS|")] == [
        "ORIGVIS|2|0",
        "ORIGVIS|3|0",
    ]


def test_game_state_marks_culture_rivals_we_have_not_met() -> None:
    vp = asyncio.run(_CultureGS(_CultureConn(totals_fail=False)).get_victory_progress())
    assert {c.name: c.met for c in vp.culture_totals} == {"Rome": True, "Greece": False}
