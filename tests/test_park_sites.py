"""get_park_sites: ready and almost-valid National Park diamonds.

The stub map is a flat hex grid in axial coordinates, so NORTHWEST and NORTHEAST
of a bottom tile (x, y) are (x-1, y+1) and (x, y+1), and the top is (x-1, y+2).
Only the tiles of the diamond under test are revealed.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

lupa = pytest.importorskip("lupa.lua51")

from civ_mcp import server  # noqa: E402
from civ_mcp.lua.parks import (  # noqa: E402
    ParkSites,
    build_park_sites_query,
    narrate_park_sites,
    parse_park_sites,
)

DIAMOND = ((5, 5), (4, 6), (5, 6), (4, 7))

FAKE = r"""
Game = {
    GetLocalPlayer = function() return 0 end,
    GetNationalParks = function()
        return {GetPossibleParkTiles = function() return GAMETILES end}
    end,
}
local function rows(list)
    return setmetatable({}, {__call = function()
        local i = 0
        return function() i = i + 1; return list[i] end
    end})
end
local function table_with(list, keys)
    local t = rows(list)
    for k, v in pairs(keys) do rawset(t, k, v) end
    return t
end
GameInfo = {
    AppealHousingChanges = rows({
        {Description = "LOC_TOOLTIP_APPEAL_BREATHTAKING", MinimumValue = 4},
        {Description = "LOC_TOOLTIP_APPEAL_CHARMING", MinimumValue = 2},
    }),
    GlobalParameters = {CITY_MAX_BUY_PLOT_RANGE = {Value = "3"},
                        PLOT_INFLUENCE_MAX_ACQUIRE_DISTANCE = {Value = "5"}},
    Improvements = {[1] = {Name = "Farm", Removable = true}},
    Features = {
        [1] = {FeatureType = "FEATURE_JUNGLE", Name = "Rainforest", Removable = true,
               Appeal = -1, RemoveTech = "TECH_BRONZE_WORKING"},
        [2] = {FeatureType = "FEATURE_FOREST", Name = "Woods", Removable = true, Appeal = 1},
    },
    Technologies = {TECH_BRONZE_WORKING = {Index = 3, Name = "Bronze Working"}},
    Buildings = {},
    CivilizationTraits = rows({{CivilizationType = "CIVILIZATION_BRAZIL", TraitType = "TRAIT_AMAZON"}}),
    LeaderTraits = rows({}),
    TraitModifiers = rows({{TraitType = "TRAIT_AMAZON", ModifierId = "EXTRA_APPEAL"}}),
    BuildingModifiers = rows({}),
    Modifiers = {EXTRA_APPEAL = {ModifierType = "MODIFIER_PLAYER_CITIES_ADJUST_FEATURE_APPEAL_MODIFIER"}},
    ModifierArguments = rows({
        {ModifierId = "EXTRA_APPEAL", Name = "FeatureType", Value = "FEATURE_JUNGLE"},
        {ModifierId = "EXTRA_APPEAL", Name = "Amount", Value = "2"},
    }),
}
PlayerConfigurations = {[0] = {
    GetCivilizationTypeName = function() return CIV end,
    GetLeaderTypeName = function() return "LEADER_X" end,
}}
Locale = {Lookup = function(s) return s end}
DirectionTypes = {DIRECTION_NORTHEAST = 0, DIRECTION_EAST = 1, DIRECTION_SOUTHEAST = 2,
                  DIRECTION_SOUTHWEST = 3, DIRECTION_WEST = 4, DIRECTION_NORTHWEST = 5,
                  NUM_DIRECTION_TYPES = 6}
local DX = {[0] = 0, [1] = 1, [2] = 1, [3] = 0, [4] = -1, [5] = -1}
local DY = {[0] = 1, [1] = 0, [2] = -1, [3] = -1, [4] = 0, [5] = 1}

local function index(x, y) return (y + 50) * 100 + (x + 50) end
local plots = {}
local function plotAt(x, y)
    local idx = index(x, y)
    if plots[idx] then return plots[idx] end
    local function f(k, default)
        local t = TILES[x .. "," .. y]
        if t and t[k] ~= nil then return t[k] end
        return default
    end
    local p = {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return idx end,
        GetOwner = function() return f("owner", 0) end,
        GetDistrictType = function() return f("district", -1) end,
        GetWonderType = function() return -1 end,
        IsNationalPark = function() return f("park", false) end,
        IsNaturalWonder = function() return f("natural", false) end,
        IsWater = function() return f("water", false) end,
        IsMountain = function() return f("mountain", false) end,
        IsImpassable = function() return f("mountain", false) end,
        GetImprovementType = function() return f("imp", -1) end,
        GetFeatureType = function() return f("feature", -1) end,
        GetAppeal = function()
            if f("broken", false) then error("boom") end
            return f("appeal", 3)
        end,
    }
    plots[idx] = p
    return p
end
Map = {
    GetPlot = plotAt,
    GetPlotByIndex = function(idx) return plotAt(idx % 100 - 50, math.floor(idx / 100) - 50) end,
    GetAdjacentPlot = function(x, y, d) return plotAt(x + DX[d], y + DY[d]) end,
    GetPlotDistance = function(ax, ay, bx, by)
        local dx, dy = bx - ax, by - ay
        return math.max(math.abs(dx), math.abs(dy), math.abs(dx + dy))
    end,
}
PlayersVisibility = {[0] = {IsRevealed = function(_, idx)
    local p = Map.GetPlotByIndex(idx)
    return REVEALED[p:GetX() .. "," .. p:GetY()] == true
end}}
local cityList = {}
for _, c in ipairs(CITIES) do
    table.insert(cityList, {
        GetID = function() return c.id end, GetName = function() return c.name end,
        GetOwner = function() return 0 end,
        GetX = function() return c.x end, GetY = function() return c.y end,
        GetBuildings = function() return {HasBuilding = function() return false end} end,
    })
end
Cities = {GetPlotPurchaseCity = function(plot)
    local t = TILES[plot:GetX() .. "," .. plot:GetY()]
    local id = t and t.city or 1
    for _, c in ipairs(cityList) do if c:GetID() == id then return c end end
end}
Players = {[0] = {
    GetCities = function()
        return {Members = function() return ipairs(cityList) end}
    end,
    GetTechs = function() return {HasTech = function() return HASTECH end} end,
}}
"""

YORK = {"id": 1, "name": "York", "x": 6, "y": 5}
BATH = {"id": 2, "name": "Bath", "x": 3, "y": 7}


def _scan(
    tiles: dict[tuple[int, int], dict] | None = None,
    *,
    cities: tuple[dict, ...] = (YORK,),
    revealed: tuple[tuple[int, int], ...] = DIAMOND,
    civ: str = "CIVILIZATION_ENGLAND",
    has_tech: bool = True,
    game_tiles: tuple[tuple[int, int], ...] = (),
) -> ParkSites:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.CIV = civ
    g.HASTECH = has_tech
    g.TILES = lua.table_from(
        {f"{x},{y}": lua.table_from(v) for (x, y), v in (tiles or {}).items()}
    )
    g.REVEALED = lua.table_from({f"{x},{y}": True for x, y in revealed})
    g.CITIES = lua.table_from([lua.table_from(c) for c in cities])
    g.GAMETILES = lua.table_from([(y + 50) * 100 + (x + 50) for x, y in game_tiles])
    lua.execute(FAKE)
    lua.execute(build_park_sites_query())
    assert lines[-1] == "---END---"
    return parse_park_sites(lines[:-1])


def test_a_ready_site_lists_the_diamond_and_where_a_naturalist_stands() -> None:
    data = _scan({(4, 7): {"mountain": True, "appeal": 0}}, game_tiles=((5, 5),))
    assert (data.total, data.ready, data.charming) == (1, 1, 2)
    [site] = data.sites
    assert [(t.x, t.y) for t in site.tiles] == list(DIAMOND)
    assert site.city == "York"
    assert site.total_appeal == 9
    assert site.changes == []
    assert [(t.x, t.y) for t in site.tiles if t.can_stand] == list(DIAMOND[:3])
    assert data.game_tiles == [(5, 5)]

    text = narrate_park_sites(data)
    assert "1. [READY] bottom (5,5), city York, total appeal 9" in text
    assert "(4,7) mountain, appeal 0" in text
    assert "Naturalist can stand on: (5,5) (4,6) (5,6)\n" in text
    assert "Tiles the game itself lists as parkable now: (5,5)" in text
    assert "designate_park" in text and "game's own check decides" in text
    assert "+" not in text.split("\n")[-1]


def test_a_split_diamond_is_swapped_into_the_city_needing_fewest_moves() -> None:
    data = _scan({(4, 6): {"city": 2}, (5, 6): {"owner": -1}}, cities=(YORK, BATH))
    [site] = data.sites
    assert site.city == "York"
    assert site.changes == [
        "swap_tile (4,6) from Bath to York",
        "purchase_tile (5,6) for York",
    ]
    assert "touching that city's borders" in narrate_park_sites(data)


def test_a_tile_the_city_already_owns_may_be_beyond_buying_range() -> None:
    far = {"id": 1, "name": "York", "x": 9, "y": 5}
    [site] = _scan(cities=(far,)).sites
    assert site.city == "York"
    assert site.changes == []


def test_an_improvement_in_the_way_is_named() -> None:
    [site] = _scan({(5, 6): {"imp": 1}}).sites
    assert site.changes == ["remove_improvement Farm on (5,6)"]


def test_appeal_short_by_one_suggests_removing_rainforest_next_to_the_tile() -> None:
    # (6,5) is outside the diamond and touches (5,6) only
    data = _scan({(5, 6): {"appeal": 1}, (6, 5): {"feature": 1}})
    [site] = data.sites
    assert site.changes == ["remove_feature Rainforest on (6,5): +1 appeal to (5,6)"]


def test_one_removal_serves_two_short_tiles() -> None:
    # (4,6) is in the diamond and touches the other three tiles
    data = _scan(
        {
            (4, 6): {"feature": 1},
            (5, 5): {"appeal": 1},
            (4, 7): {"appeal": 1},
        },
        has_tech=False,
    )
    [site] = data.sites
    assert site.changes == [
        "remove_feature Rainforest on (4,6): +1 appeal to (5,5) and (4,7) "
        "(needs Bronze Working first)"
    ]


def test_rainforest_on_the_short_tile_itself_is_not_a_fix() -> None:
    [site] = _scan({(5, 6): {"appeal": 1, "feature": 1}}, revealed=DIAMOND).sites
    # it can still serve its neighbours, but not itself
    assert site.changes == ["(5,6) appeal is 1, short by 1 (no fix found)"]


@pytest.mark.parametrize(
    "tiles,civ",
    [
        # short by 2: no promised fix
        ({(5, 6): {"appeal": 0}, (6, 5): {"feature": 1}}, "CIVILIZATION_ENGLAND"),
        # woods raise appeal
        ({(5, 6): {"appeal": 1}, (6, 5): {"feature": 2}}, "CIVILIZATION_ENGLAND"),
        # Brazil's rainforest raises appeal
        ({(5, 6): {"appeal": 1}, (6, 5): {"feature": 1}}, "CIVILIZATION_BRAZIL"),
        # a builder can't clear land that isn't ours
        (
            {(5, 6): {"appeal": 1}, (6, 5): {"feature": 1, "owner": -1}},
            "CIVILIZATION_ENGLAND",
        ),
    ],
)
def test_no_fix_is_promised_when_removal_would_not_work(tiles, civ) -> None:
    [site] = _scan(tiles, civ=civ).sites
    [change] = site.changes
    assert change.startswith("(5,6) appeal is ") and change.endswith("(no fix found)")


@pytest.mark.parametrize(
    "block",
    [{"owner": 3}, {"district": 4}, {"park": True}, {"water": True}],
)
def test_a_blocked_tile_drops_the_diamond(block) -> None:
    data = _scan({(4, 7): block})
    assert data.sites == [] and data.total == 0


def test_a_diamond_with_nowhere_to_stand_is_dropped() -> None:
    data = _scan({xy: {"mountain": True} for xy in DIAMOND})
    assert data.sites == [] and data.ready == 0


def test_no_city_that_can_own_all_four_drops_the_diamond() -> None:
    far = {"id": 1, "name": "York", "x": 9, "y": 5}
    data = _scan({(4, 7): {"owner": -1}}, cities=(far,))
    assert data.sites == []


def test_nothing_found_says_so() -> None:
    data = _scan(revealed=())
    assert data.total == 0 and data.game_tiles == []
    text = narrate_park_sites(data)
    assert text.startswith("No National Park sites found near your cities.")
    assert "Tiles the game itself lists as parkable now: none" in text


def test_a_tile_that_errors_is_skipped_and_reported() -> None:
    data = _scan({(4, 7): {"broken": True}})
    assert data.sites == [] and data.skipped == 1
    assert "1 tile(s) could not be read" in narrate_park_sites(data)


def test_ready_sites_come_first_and_the_list_is_capped() -> None:
    area = tuple((x, y) for x in range(2, 11) for y in range(2, 11))
    data = _scan({(5, 6): {"imp": 1, "appeal": 5}}, revealed=area)
    assert len(data.sites) == 8
    assert data.total > 8 and data.ready > 8
    assert all(not s.changes for s in data.sites)
    totals = [s.total_appeal for s in data.sites]
    assert totals == sorted(totals, reverse=True)
    assert f"+{data.total - 8} more" in narrate_park_sites(data)


def test_a_reply_without_a_summary_is_an_error() -> None:
    with pytest.raises(ValueError):
        parse_park_sites([])


def test_the_tool_runs_the_scan_and_narrates_it(monkeypatch) -> None:
    class Conn:
        async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
            assert "GetPossibleParkTiles" in lua
            return ["PSUMMARY|0|0|2"]

    async def logged(_ctx, name, _params, fn):
        assert name == "get_park_sites"
        return await fn()

    monkeypatch.setattr(server, "_logged", logged)
    monkeypatch.setattr(server, "_get_game", lambda _ctx: SimpleNamespace(conn=Conn()))
    out = asyncio.run(server.get_park_sites(None))
    assert out.startswith("No National Park sites found")
    tool = {t.name: t for t in server.mcp._tool_manager.list_tools()}["get_park_sites"]
    assert tool.annotations.read_only_hint
