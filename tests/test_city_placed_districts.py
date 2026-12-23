"""Districts still being built are listed apart from finished ones.

The city query runs under lupa against a fake engine whose districts are
placed (IsComplete false) or finished (IsComplete true).
"""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

CITY_CENTER = "district(0, 10, 10, true)"

FAKE_HEAD = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
DefenseTypes = {DISTRICT_OUTER = 0, DISTRICT_GARRISON = 1}
local function none() return function() return nil end end
GameInfo = {
    Units = setmetatable({}, {__call = none}),
    Buildings = setmetatable({}, {__call = none}),
    Districts = setmetatable({
        [0] = {DistrictType = "DISTRICT_CITY_CENTER", Index = 0},
        [1] = {DistrictType = "DISTRICT_CAMPUS", Index = 1},
        [2] = {DistrictType = "DISTRICT_THEATER_SQUARE", Index = 2},
        DISTRICT_CITY_CENTER = {DistrictType = "DISTRICT_CITY_CENTER", Index = 0},
    }, {__call = none}),
    Projects = setmetatable({}, {__call = none}),
}
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetPlot = function() return nil end,
    GetUnitsAt = function() return nil end,
}
local function zero() return 0 end
-- complete: true, false, or nil for an engine without IsComplete
local function district(t, x, y, complete)
    local d = {
        GetType = function() return t end,
        GetX = function() return x end,
        GetY = function() return y end,
        IsPillaged = function() return false end,
        GetDefenseStrength = zero,
        GetMaxDamage = function() return 100 end,
        GetDamage = zero,
    }
    if complete ~= nil then d.IsComplete = function() return complete end end
    return d
end
local CITY = {
    GetID = function() return 65536 end,
    GetName = function() return "Rome" end,
    GetX = function() return 10 end,
    GetY = function() return 10 end,
    GetPopulation = function() return 5 end,
    GetYield = zero,
    GetBuildQueue = function() return {GetSize = zero} end,
    GetGrowth = function()
        return {
            GetAmenities = zero, GetAmenitiesNeeded = zero, GetHousing = zero,
            GetTurnsUntilGrowth = zero, GetFoodSurplus = zero, GetFood = zero,
            GetGrowthThreshold = function() return 10 end,
        }
    end,
    GetBuildings = function()
        return {HasBuilding = function() return false end, IsPillaged = function() return false end}
    end,
}
Players = {[0] = {GetCities = function() return {Members = function() return ipairs({CITY}) end} end}}
"""


def _fake(districts: str) -> str:
    return (
        FAKE_HEAD
        + f"CITY.GetDistricts = function() return {{Members = function() "
        f"return ipairs({{{districts}}}) end}} end\n"
    )


def _run(fake: str) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(fake)
    lua.execute(lq.build_cities_query())
    return lines


def _city(lines: list[str]):
    cities, _ = lq.parse_cities_response(lines)
    assert len(cities) == 1
    return cities[0]


def test_a_placed_district_is_listed_apart_from_the_finished_ones() -> None:
    lines = _run(
        _fake(
            CITY_CENTER
            + ", district(1, 11, 10, true), district(2, 12, 10, false)"
        )
    )
    city = _city(lines)
    assert city.districts == [
        "DISTRICT_CAMPUS@11,10",
        "DISTRICT_THEATER_SQUARE@12,10",
    ]
    assert city.incomplete_districts == ["DISTRICT_THEATER_SQUARE@12,10"]
    assert "CITYPLACED|65536|DISTRICT_THEATER_SQUARE@12,10" in lines


def test_finished_districts_print_no_placed_line() -> None:
    lines = _run(
        _fake(CITY_CENTER + ", district(1, 11, 10, true), district(2, 12, 10, true)")
    )
    assert _city(lines).incomplete_districts == []
    assert not any(line.startswith("CITYPLACED|") for line in lines)


def test_an_engine_without_is_complete_counts_no_district_as_placed() -> None:
    lines = _run(_fake(CITY_CENTER + ", district(1, 11, 10, nil)"))
    city = _city(lines)
    assert city.districts == ["DISTRICT_CAMPUS@11,10"]
    assert city.incomplete_districts == []
