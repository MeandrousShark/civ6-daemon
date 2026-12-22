"""The Gain Sources query runs under Lua and reports the game's own turns count."""

from __future__ import annotations

import pytest

from civ_mcp.lua import spy_sources

lupa = pytest.importorskip("lupa.lua51")

BASE = """
Game = {GetLocalPlayer = function() return 0 end}
Locale = {Lookup = function(x) return x end}
city = {GetName = function() return "Gaul|X" end}
CityManager = {GetCityAt = function(x, y)
    if x == 12 and y == 7 then return city end
    return nil
end}
"""


def _run(players: str) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(BASE + players)
    lua.execute(spy_sources.build_city_sources_query(12, 7))
    return lines


def test_reports_the_boost_turns_left() -> None:
    lines = _run(
        "Players = {[0] = {GetDiplomacy = function() return "
        "{GetSourceTurnsRemaining = function() return 3 end} end}}"
    )
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "OK", 3, "Gaul/X"
    )


def test_a_failing_call_is_unknown_not_an_error() -> None:
    lines = _run(
        "Players = {[0] = {GetDiplomacy = function() return "
        "{GetSourceTurnsRemaining = function() error('gone') end} end}}"
    )
    assert spy_sources.parse_city_sources(lines).status == "UNKNOWN"


def test_no_city_at_the_tile() -> None:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(
        BASE.replace("if x == 12 and y == 7 then return city end", "")
        + "Players = {}\nMap = {GetPlot = function() return nil end}\n"
        + "CityManager.GetDistrictAt = function() return nil end"
    )
    lua.execute(spy_sources.build_city_sources_query(12, 7))
    assert spy_sources.parse_city_sources(lines).status == "NONE"


# A district of a city on tile (20, 9): the mission's target is the district, not the city centre
DISTRICT_BASE = (
    BASE
    + """
Map = {GetPlot = function(x, y) return {x = x, y = y} end}
DISTRICT = {GetCity = function() return city end}
CityManager.GetDistrictAt = function(plot)
    if plot.x == 20 and plot.y == 9 then return DISTRICT end
    return nil
end
"""
)


def _run_district(
    players: str, x: int = 20, y: int = 9, base: str = DISTRICT_BASE
) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x_) for x_ in v))
    lua.execute(base + players)
    lua.execute(spy_sources.build_city_sources_query(x, y))
    return lines


def test_a_district_tile_reports_its_owning_citys_boost() -> None:
    lines = _run_district(
        "Players = {[0] = {GetDiplomacy = function() return "
        "{GetSourceTurnsRemaining = function(_, c) return c == city and 3 or -1 end} end}}"
    )
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "OK", 3, "Gaul/X"
    )


def test_a_district_with_no_boost_reports_zero_turns() -> None:
    lines = _run_district(
        "Players = {[0] = {GetDiplomacy = function() return "
        "{GetSourceTurnsRemaining = function() return 0 end} end}}"
    )
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "OK", 0, "Gaul/X"
    )


def test_a_failing_district_lookup_is_unknown_not_none() -> None:
    lines = _run_district(
        "Players = {[0] = {GetDiplomacy = function() return "
        "{GetSourceTurnsRemaining = function() return 0 end} end}}",
        base=DISTRICT_BASE.replace(
            "CityManager.GetDistrictAt = function(plot)",
            "CityManager.GetDistrictAt = function(plot) error('gone')",
        ),
    )
    assert spy_sources.parse_city_sources(lines).status == "UNKNOWN"


def test_an_empty_tile_with_no_district_is_none() -> None:
    lines = _run_district("Players = {}", x=5, y=5)
    assert spy_sources.parse_city_sources(lines).status == "NONE"


def test_a_district_with_no_readable_city_is_unknown_owner_not_none() -> None:
    base = DISTRICT_BASE.replace(
        "DISTRICT = {GetCity = function() return city end}",
        "DISTRICT = {GetCity = function() return nil end}",
    )
    lines = _run_district("Players = {}", base=base)
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "UNKNOWN", 0, "", "owner"
    )


def test_a_district_whose_city_call_errors_is_unknown_owner() -> None:
    base = DISTRICT_BASE.replace(
        "DISTRICT = {GetCity = function() return city end}",
        "DISTRICT = {GetCity = function() error('gone') end}",
    )
    lines = _run_district("Players = {}", base=base)
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "UNKNOWN", 0, "", "owner"
    )


def test_a_failing_boost_on_a_district_is_unknown_boost_with_its_city() -> None:
    lines = _run_district(
        "Players = {[0] = {GetDiplomacy = function() return "
        "{GetSourceTurnsRemaining = function() error('gone') end} end}}"
    )
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "UNKNOWN", 0, "Gaul/X", "boost"
    )


def test_a_failing_boost_on_a_city_is_unknown_boost() -> None:
    lines = _run(
        "Players = {[0] = {GetDiplomacy = function() return "
        "{GetSourceTurnsRemaining = function() error('gone') end} end}}"
    )
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "UNKNOWN", 0, "Gaul/X", "boost"
    )


def test_a_throwing_city_lookup_is_unknown_city_not_an_error() -> None:
    lines = _run("Players = {}\nCityManager.GetCityAt = function() error('gone') end")
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "UNKNOWN", 0, "", "city"
    )


def test_a_throwing_city_name_read_is_unknown_city_not_an_error() -> None:
    lines = _run("Players = {}\ncity.GetName = function() error('gone') end")
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "UNKNOWN", 0, "", "city"
    )


def test_an_infinite_boost_is_unknown_boost_not_an_error() -> None:
    lines = _run(
        "Players = {[0] = {GetDiplomacy = function() return "
        "{GetSourceTurnsRemaining = function() return math.huge end} end}}"
    )
    assert spy_sources.parse_city_sources(lines) == spy_sources.CitySources(
        "UNKNOWN", 0, "Gaul/X", "boost"
    )
