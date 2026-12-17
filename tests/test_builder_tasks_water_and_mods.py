"""get_builder_tasks Lua: water resource tasks and ruleset-derived improvements.

The query runs inside the game, so these tests execute it against a small
stub of the engine API (plots, cities, units, GameInfo rows) under a plain
Lua interpreter. They skip when no interpreter is installed.
"""

from civ_mcp import lua as lq
from lua_stub import needs_lua, run_lua

# Land tiles; every other tile in the city window is water.
_LAND = [(9, 10), (10, 10), (11, 10), (11, 11), (9, 12), (10, 12), (10, 7)]

_STUB = """
local LAND = {}
for _, p in ipairs(LAND_LIST) do LAND[p[1] .. "," .. p[2]] = true end
local RES = RES_TABLE
local OUT = {}
print = function(s) table.insert(OUT, tostring(s)) end

local function members(items)
    local i = 0
    return function()
        i = i + 1
        if items[i] then return i, items[i] end
    end
end

local city = {
    GetX = function() return 10 end,
    GetY = function() return 10 end,
    GetName = function() return "LOC_CITY_TESTVILLE" end,
}
local cities = { city }
local players = {
    [0] = {
        GetCities = function() return { Members = function() return members(cities) end } end,
        GetUnits = function() return { Members = function() return members({}) end } end,
        GetTechs = function() return { HasTech = function(_, idx) return idx == 5 end } end,
        GetResources = function() return {
            IsResourceVisible = function() return true end,
            GetResourceAmount = function() return 0 end,
            GetResourceStockpileCap = function() return 0 end,
        } end,
    },
}
Players = setmetatable({}, { __index = function(_, k) return players[k] end })
Game = { GetLocalPlayer = function() return 0 end }
Locale = { Lookup = function(s) return s == "LOC_CITY_TESTVILLE" and "Testville" or tostring(s) end }

local function isWater(x, y) return not LAND[x .. "," .. y] end

local function makePlot(x, y)
    local resIdx = RES[x .. "," .. y]
    return {
        GetOwner = function() return 0 end,
        IsWater = function() return isWater(x, y) end,
        IsMountain = function() return false end,
        IsHills = function() return false end,
        GetDistrictType = function() return -1 end,
        GetImprovementType = function() return -1 end,
        GetResourceType = function() return resIdx or -1 end,
        GetFeatureType = function() return -1 end,
        GetTerrainType = function() return 0 end,
        IsImprovementPillaged = function() return false end,
    }
end

local DIRS = { {1, 0}, {-1, 0}, {0, 1}, {0, -1}, {1, -1}, {-1, 1} }
Map = {
    GetPlot = function(x, y)
        if x < -50 or y < -50 then return nil end
        return makePlot(x, y)
    end,
    GetAdjacentPlot = function(x, y, d)
        local o = DIRS[d + 1]
        return makePlot(x + o[1], y + o[2])
    end,
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
}

local resourceRows = {
    [0] = { ResourceType = "RESOURCE_FISH", ResourceClassType = "RESOURCECLASS_BONUS" },
    { ResourceType = "RESOURCE_HORSES", ResourceClassType = "RESOURCECLASS_STRATEGIC" },
    { ResourceType = "RESOURCE_OIL", ResourceClassType = "RESOURCECLASS_STRATEGIC" },
    { ResourceType = "DLV_BISON", ResourceClassType = "RESOURCECLASS_BONUS" },
    { ResourceType = "RESOURCE_WHEAT", ResourceClassType = "RESOURCECLASS_BONUS" },
    { ResourceType = "RESOURCE_MYSTERY", ResourceClassType = "RESOURCECLASS_BONUS" },
}
GameInfo = { Resources = resourceRows }

local impRows = {
    { ImprovementType = "IMPROVEMENT_FISHING_BOATS", Domain = "DOMAIN_SEA", PrereqTech = "TECH_SAILING" },
    { ImprovementType = "IMPROVEMENT_OIL_WELL", Domain = "DOMAIN_LAND" },
    { ImprovementType = "IMPROVEMENT_OFFSHORE_OIL_RIG", Domain = "DOMAIN_SEA", PrereqTech = "TECH_PLASTICS" },
    { ImprovementType = "IMPROVEMENT_PASTURE", Domain = "DOMAIN_LAND" },
    { ImprovementType = "IMPROVEMENT_CAMP", Domain = "DOMAIN_LAND" },
    { ImprovementType = "IMPROVEMENT_FARM", Domain = "DOMAIN_LAND" },
}
GameInfo.Improvements = {}
for _, row in ipairs(impRows) do GameInfo.Improvements[row.ImprovementType] = row end
GameInfo.Terrains = { [0] = { TerrainType = "TERRAIN_GRASS" } }
GameInfo.Features = {}
GameInfo.Technologies = {
    TECH_SAILING = { Index = 5 },
    TECH_PLASTICS = { Index = 9 },
}
GameInfo.Units = {}
local valid = {
    { "IMPROVEMENT_FISHING_BOATS", "RESOURCE_FISH" },
    { "IMPROVEMENT_OIL_WELL", "RESOURCE_OIL" },
    { "IMPROVEMENT_OFFSHORE_OIL_RIG", "RESOURCE_OIL" },
    { "IMPROVEMENT_PASTURE", "RESOURCE_HORSES" },
    { "IMPROVEMENT_CAMP", "DLV_BISON" },
}
GameInfo.Improvement_ValidResources = function()
    local i = 0
    return function()
        i = i + 1
        if valid[i] then
            return { ImprovementType = valid[i][1], ResourceType = valid[i][2] }
        end
    end
end

-- Query body follows
"""

_TAIL = """
for _, line in ipairs(OUT) do io.write(line, "\\n") end
"""


def _run_query() -> list[str]:
    lands = ", ".join(f"{{{x}, {y}}}" for x, y in _LAND)
    resources = {
        (9, 10): 3,  # DLV_BISON -> CAMP
        (10, 12): 1,  # HORSES -> PASTURE
        (9, 12): 4,  # WHEAT (table has FARM)
        (10, 7): 5,  # RESOURCE_MYSTERY, not in table or fallback
        (12, 10): 0,  # FISH on a coastal water tile
        (13, 10): 0,  # FISH on a water tile with no land next to it
        (12, 11): 2,  # OIL on a coastal water tile (offshore rig is locked)
    }
    res_lua = ", ".join(f'["{x},{y}"] = {idx}' for (x, y), idx in resources.items())
    stub = (
        _STUB.replace("LAND_LIST", "{" + lands + "}")
        .replace("RES_TABLE", "{" + res_lua + "}")
    )
    query = lq.build_builder_tasks_query().replace(
        lq.SENTINEL, "---END---"
    )
    return run_lua(stub + query + _TAIL)


def _task_rows(lines: list[str]) -> dict[str, str]:
    rows = {}
    for line in lines:
        if line.startswith("TASK|"):
            parts = line.split("|")
            rows[parts[2]] = parts[3]
    return rows


@needs_lua
def test_coastal_water_resource_gets_a_fishing_boat_task() -> None:
    rows = _task_rows(_run_query())
    assert rows.get("12,10") == "IMPROVEMENT_FISHING_BOATS"


@needs_lua
def test_water_tile_without_adjacent_land_is_skipped() -> None:
    rows = _task_rows(_run_query())
    assert "13,10" not in rows


@needs_lua
def test_water_tile_without_resource_is_not_a_task() -> None:
    rows = _task_rows(_run_query())
    assert "12,8" not in rows


@needs_lua
def test_water_resource_uses_the_sea_domain_improvement() -> None:
    rows = _task_rows(_run_query())
    assert rows.get("12,11") == "IMPROVEMENT_OFFSHORE_OIL_RIG_LOCKED"


@needs_lua
def test_modded_resource_resolves_from_ruleset_table() -> None:
    rows = _task_rows(_run_query())
    assert rows.get("9,10") == "IMPROVEMENT_CAMP"


@needs_lua
def test_vanilla_resource_resolves_from_ruleset_table() -> None:
    rows = _task_rows(_run_query())
    assert rows.get("10,12") == "IMPROVEMENT_PASTURE"


@needs_lua
def test_hardcoded_fallback_used_when_table_has_no_row() -> None:
    rows = _task_rows(_run_query())
    assert rows.get("9,12") == "IMPROVEMENT_FARM"


@needs_lua
def test_unknown_resource_still_reports_unknown() -> None:
    rows = _task_rows(_run_query())
    assert rows.get("10,7") == "UNKNOWN"


def test_query_parses_water_and_modded_rows() -> None:
    """Python side: a water task row parses like any land row."""
    tasks, _ = lq.parse_builder_tasks(
        [
            "TASK|high|12,10|IMPROVEMENT_FISHING_BOATS|FISH|bonus|Testville|-1|999",
            "TASK|high|9,10|IMPROVEMENT_CAMP|DLV_BISON|bonus|Testville|-1|999",
        ]
    )
    assert [(t.x, t.y, t.improvement) for t in tasks] == [
        (12, 10, "IMPROVEMENT_FISHING_BOATS"),
        (9, 10, "IMPROVEMENT_CAMP"),
    ]
