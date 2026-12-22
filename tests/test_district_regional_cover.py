"""Regional districts: the advisor says how many of our cities a tile's regional range covers."""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
import civ_mcp.narrate as nr
from tests.test_district_advisor import BOTH_TILES, FAKE

lupa = pytest.importorskip("lupa.lua51")

# Our cities at (26,30), (20,28) and (60,60). Plot distance is Chebyshev here,
# so (26,30) and (20,28) are both 6 from each other and (60,60) is far away.
EXTRA = r"""
GameInfo.Districts.DISTRICT_INDUSTRIAL_ZONE = {Index = 6, DistrictType = "DISTRICT_INDUSTRIAL_ZONE", RequiresPopulation = true, Hash = 1006}
local BUILDING_ROWS = {
    {PrereqDistrict = "DISTRICT_INDUSTRIAL_ZONE", RegionalRange = 6},
    {PrereqDistrict = "DISTRICT_INDUSTRIAL_ZONE", RegionalRange = 0},
    {PrereqDistrict = "DISTRICT_ENTERTAINMENT_COMPLEX", RegionalRange = 6},
}
GameInfo.Buildings = function()
    local i = 0
    return function() i = i + 1; return BUILDING_ROWS[i] end
end
local CITY_XY = {{26, 30}, {20, 28}, {60, 60}}
Players[0].GetCities = function()
    local list = {}
    for i, xy in ipairs(CITY_XY) do
        list[i] = {GetX = function() return xy[1] end, GetY = function() return xy[2] end}
    end
    return {Members = function() return ipairs(list) end}
end
Map.GetPlotDistance = function(x1, y1, x2, y2)
    return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
end
"""


def _run(district: str, with_buildings: bool) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute("HAS_ENGINE = true")
    lua.execute(FAKE)
    lua.execute("POP = 4")
    lua.execute("DISTS = {0, 2}")
    lua.execute("CAN_PRODUCE = true")
    lua.execute(f"TARGETS = {BOTH_TILES}")
    if with_buildings:
        lua.execute(EXTRA)
    lua.execute(lq.build_district_advisor_query(65536, district))
    return lines


def test_industrial_zone_counts_our_cities_within_the_factory_range() -> None:
    places = lq.parse_district_advisor_response(_run("DISTRICT_INDUSTRIAL_ZONE", True))
    assert len(places) == 2
    for p in places:
        assert (p.regional_range, p.covers, p.our_cities) == (6, 2, 3)


def test_narration_states_the_coverage() -> None:
    places = lq.parse_district_advisor_response(_run("DISTRICT_INDUSTRIAL_ZONE", True))
    out = nr.narrate_district_advisor(places, "DISTRICT_INDUSTRIAL_ZONE")
    assert "covers 2 of our 3 cities within 6" in out


def test_non_regional_district_has_no_coverage_and_no_error() -> None:
    lines = _run("DISTRICT_CAMPUS", False)
    places = lq.parse_district_advisor_response(lines)
    assert len(places) == 2
    assert all(p.regional_range == 0 and p.covers == 0 for p in places)
    assert "covers" not in nr.narrate_district_advisor(places, "DISTRICT_CAMPUS")


def test_parser_reads_the_cover_field_and_tolerates_its_absence() -> None:
    (p,) = lq.parse_district_advisor_response(["DPLOT|26,30|3|science=3|Plains|2/3/6"])
    assert (p.terrain_desc, p.covers, p.our_cities, p.regional_range) == (
        "Plains",
        2,
        3,
        6,
    )
    (q,) = lq.parse_district_advisor_response(["DPLOT|26,30|3|science=3|Plains"])
    assert (q.terrain_desc, q.regional_range) == ("Plains", 0)
