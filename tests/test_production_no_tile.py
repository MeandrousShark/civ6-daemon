"""The production listing marks districts with no legal plot in the city.

The engine's target list can hold a placeholder (plot 0, water) when nothing is
legal, so a district counts as placeable only if CanStartOperation accepts one
of its target plots.
"""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp import narrate as nr  # noqa: E402

FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
CityOperationTypes = {
    BUILD = 1, PARAM_UNIT_TYPE = "unit", PARAM_BUILDING_TYPE = "building",
    PARAM_DISTRICT_TYPE = "district", PARAM_PROJECT_TYPE = "project",
    PARAM_X = "x", PARAM_Y = "y", PARAM_INSERT_MODE = "mode", VALUE_EXCLUSIVE = 1,
}
MilitaryFormationTypes = {STANDARD_MILITARY_FORMATION = 0}
GameInfo = {
    Yields = {YIELD_GOLD = {Index = 0}},
    Units = (function() local t = {}; return setmetatable(t, {__call = function() return function() return nil end end}) end)(),
    Buildings = (function() local t = {}; return setmetatable(t, {__call = function() return function() return nil end end}) end)(),
    Districts = (function()
        local rows = {
            {Name = "DISTRICT_CAMPUS", Hash = 300, Index = 30, DistrictType = "DISTRICT_CAMPUS", Cost = 54},
            {Name = "DISTRICT_AERODROME", Hash = 301, Index = 31, DistrictType = "DISTRICT_AERODROME", Cost = 54},
            {Name = "DISTRICT_ENTERTAINMENT_COMPLEX", Hash = 302, Index = 32, DistrictType = "DISTRICT_ENTERTAINMENT_COMPLEX", Cost = 54},
        }
        local t = {}
        for _, r in ipairs(rows) do t[r.Name] = r end
        return setmetatable(t, {__call = function()
            local i = 0
            return function() i = i + 1; return rows[i] end
        end})
    end)(),
    Projects = (function() local t = {}; return setmetatable(t, {__call = function() return function() return nil end end}) end)(),
}
local bq = {
    CanProduce = function() return true end,
    GetTurnsLeft = function() return 3 end,
    GetProductionCost = function() return 0 end,
    GetCurrentProductionTypeHash = function() return 0 end,
}
local gold = {GetPurchaseCost = function() return -1 end}
local city = {
    GetID = function() return 65536 end,
    GetName = function() return "Calcutta" end,
    GetBuildQueue = function() return bq end,
    GetGold = function() return gold end,
    GetBuildings = function()
        return {HasBuilding = function() return false end, IsPillaged = function() return false end}
    end,
    GetDistricts = function() return {Members = function() return ipairs({}) end} end,
}
CityManager = {GetCity = function() return city end}
-- Campus has a legal plot (55,20); Aerodrome's only target is the placeholder plot 0;
-- Entertainment Complex has no target list at all.
TARGETS = {[300] = {55, 20}, [301] = {0}}
CityManager.GetOperationTargets = function(_, _, params)
    local t = TARGETS[params[CityOperationTypes.PARAM_DISTRICT_TYPE]]
    if t == nil then return {} end
    return {[-1] = t}
end
CityManager.CanStartOperation = function(_, _, params)
    return params[CityOperationTypes.PARAM_X] == 55 and params[CityOperationTypes.PARAM_Y] == 20
end
Map = {GetPlotByIndex = function(idx)
    if idx == 0 then return {GetX = function() return 0 end, GetY = function() return 0 end} end
    return {GetX = function() return 55 end, GetY = function() return 20 end}
end}
Players = {[0] = {
    GetTrade = function() return {GetOutgoingRouteCapacity = function() return 5 end} end,
    GetUnits = function() return {Members = function() return ipairs({}) end} end,
}}
"""


def _runtime(fake: str):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(fake)
    return lua, lines


def _listing():
    lua, lines = _runtime(FAKE)
    lua.execute(lq.build_city_production_query(65536))
    return lines, lq.parse_city_production_response(lines)


def test_only_districts_without_a_legal_plot_are_marked():
    lines, _ = _listing()
    assert "DISTRICT|DISTRICT_CAMPUS|54|3|-1" in lines
    assert "DISTRICT|DISTRICT_AERODROME|54|3|-1|NOTILE" in lines
    assert "DISTRICT|DISTRICT_ENTERTAINMENT_COMPLEX|54|3|-1|NOTILE" in lines


def test_parser_sets_no_tile_and_leaves_repairs_alone():
    _, opts = _listing()
    by_name = {o.item_name: o for o in opts}
    assert by_name["DISTRICT_CAMPUS"].no_tile is False
    assert by_name["DISTRICT_AERODROME"].no_tile is True
    assert by_name["DISTRICT_AERODROME"].is_repair is False


def test_narration_says_no_valid_tile():
    _, opts = _listing()
    text = nr.narrate_city_production(opts)
    aero = next(x for x in text.splitlines() if "DISTRICT_AERODROME" in x)
    campus = next(x for x in text.splitlines() if "DISTRICT_CAMPUS" in x)
    assert aero.endswith("(no valid tile)")
    assert "no valid tile" not in campus
