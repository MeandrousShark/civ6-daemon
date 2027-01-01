"""The settle advisors only use cities, borders and hills the player can know about."""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq
from civ_mcp.narrate import narrate_settle_candidates

lupa = pytest.importorskip("lupa.lua51")

# 20x20 flat land, square distance. Player 0 is us, player 1 a rival with one
# city at (10,10). HIDDEN, HILLS and BORDER are sets of "x,y".
WORLD = r"""
local function key(x, y) return x .. "," .. y end
local function at(i) return key(i % 20, math.floor(i / 20)) end
Map = {
    GetGridSize = function() return 20, 20 end,
    GetPlotDistance = function(a, b, c, d) return math.max(math.abs(a - c), math.abs(b - d)) end,
    GetPlot = function(x, y)
        if x < 0 or y < 0 or x > 19 or y > 19 then return nil end
        local no = function() return false end
        return {
            GetIndex = function() return y * 20 + x end,
            GetOwner = function() return BORDER[key(x, y)] and 1 or -1 end,
            IsHills = function() return HILLS[key(x, y)] or false end,
            IsWater = no, IsMountain = no, IsFreshWater = no, IsCoastalLand = no, IsRiver = no,
            GetYield = function() return 1 end,
            GetResourceType = function() return -1 end,
        }
    end,
}
Game = {GetLocalPlayer = function() return 0 end}
UnitManager = {GetUnit = function()
    return {GetX = function() return SX end, GetY = function() return SY end}
end}
local function seen(_, x, y) return not HIDDEN[y and key(x, y) or at(x)] end
PlayersVisibility = {[0] = {IsRevealed = seen, IsVisible = seen}}
local city = {GetX = function() return 10 end, GetY = function() return 10 end,
    GetID = function() return 7 end, GetPopulation = function() return 10 end}
local function player(cities)
    return {
        IsAlive = function() return true end, IsMajor = function() return true end,
        GetTechs = function() return {HasTech = function() return false end} end,
        GetCities = function() return {
            Members = function() return ipairs(cities) end,
            GetCapitalCity = function() return cities[1] end,
        } end,
    }
end
Players = {[0] = player({}), [1] = player({city})}
GameInfo = {}
"""


def _candidates(query, hidden=(), hills=(), border=(), at=(10, 10)):
    rt = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    rt.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    for name, tiles in (("HIDDEN", hidden), ("HILLS", hills), ("BORDER", border)):
        body = ", ".join(f'["{x},{y}"] = true' for x, y in tiles)
        rt.execute(f"{name} = {{{body}}}")
    rt.execute(f"SX, SY = {at[0]}, {at[1]}")
    rt.execute(WORLD)
    rt.execute(
        query.replace("math.min(5,", "math.min(999,").replace(
            "math.min(10,", "math.min(999,"
        )
    )
    return {(c.x, c.y): c for c in lq.parse_settle_advisor_response(lines)}


QUERIES = [lq.build_settle_advisor_query(1), lq.build_global_settle_scan()]


@pytest.mark.parametrize("query", QUERIES)
def test_revealed_rival_city_blocks_and_presses(query):
    got = _candidates(query)
    assert (12, 10) not in got
    assert got[14, 10].loyalty_pressure < 0
    assert got[14, 10].unexplored_tiles == 0


@pytest.mark.parametrize("query", QUERIES)
def test_hidden_rival_city_is_not_given_away(query):
    got = _candidates(query, hidden=[(10, 10)])
    assert (12, 10) in got
    assert got[12, 10].loyalty_pressure > 0
    assert got[12, 10].unexplored_tiles == 1


@pytest.mark.parametrize("query", QUERIES)
def test_foreign_border_tiles_are_not_offered(query):
    got = _candidates(query, hidden=[(10, 10)], border=[(12, 10)])
    assert (12, 10) not in got and (12, 11) in got


@pytest.mark.parametrize("query", QUERIES)
def test_hidden_hills_add_no_defense(query):
    hill = [(15, 10)]
    assert _candidates(query, hills=hill)[14, 10].defense_score == 1
    assert _candidates(query, hills=hill, hidden=hill)[14, 10].defense_score == 0


def test_narration_marks_partial_scores():
    site = _candidates(QUERIES[0], hidden=[(10, 10)])[12, 10]
    assert "1 tiles unexplored (score is partial)" in narrate_settle_candidates([site])
    site.unexplored_tiles = 0
    assert "unexplored" not in narrate_settle_candidates([site])
