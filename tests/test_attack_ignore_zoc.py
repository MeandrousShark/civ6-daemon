"""Melee approach: units with ABILITY_IGNORE_ZOC (read from the game's type tags) are not stopped by enemy zone of control; other units still are."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

SPEARMAN, CUIRASSIER = 0, 1

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
TAGS = {
    {Type = "UNIT_SPEARMAN", Tag = "CLASS_SPEARMAN"},
    {Type = "UNIT_CUIRASSIER", Tag = "CLASS_HEAVY_CAVALRY"},
    {Type = "ABILITY_IGNORE_ZOC", Tag = "CLASS_HEAVY_CAVALRY"},
}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_SPEARMAN", Combat = 25, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT", ZoneOfControl = true},
        [1] = {UnitType = "UNIT_CUIRASSIER", Combat = 50, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT", ZoneOfControl = true},
        [2] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT", ZoneOfControl = true},
    },
    Districts = {DISTRICT_CITY_CENTER = {Index = 5}},
    Features = {},
    TypeTags = function()
        local i = 0
        return function()
            i = i + 1
            return TAGS[i]
        end
    end,
}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m",
                      RANGE_ATTACK = "ra", AIR_ATTACK = "aa", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
DefenseTypes = {DISTRICT_OUTER = "outer", DISTRICT_GARRISON = "garrison"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
Players = {[0] = {GetDiplomacy = function() return {IsAtWarWith = function() return true end} end}}

POS = {x = START_X, y = START_Y}
local unit = {
    GetX = function() return POS.x end, GetY = function() return POS.y end,
    GetType = function() return ATTACKER_TYPE end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetMovesRemaining = function() return 2 end,
    HasMovedIntoZOC = function() return false end,
}
local enemy = {
    GetOwner = function() return 2 end,
    GetType = function() return 2 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op) return op == "mv" end,
    GetMoveToPath = function(_, idx) return PATHS[idx] or {} end,
    GetReachableZonesOfControl = function() return ZOC_TILES end,
    RequestOperation = function(_, op)
        REQ[#REQ + 1] = op
        if op == "mv" then POS.x, POS.y = 39, 10 end
    end,
}
local function plotAt(x, y)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsWater = function() return false end,
        IsMountain = function() return false end,
        IsHills = function() return false end,
        IsCity = function() return false end,
        GetOwner = function() return -1 end,
        GetFeatureType = function() return -1 end,
        GetRouteType = function() return -1 end,
        IsRiverCrossingToPlot = function() return false end,
    }
end
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetUnitsAt = function(x, y)
        if x ~= 40 or y ~= 10 then return nil end
        return {Units = function()
            local done = false
            return function()
                if done then return nil end
                done = true
                return enemy
            end
        end}
    end,
    GetPlot = plotAt,
    GetPlotByIndex = function(i) return plotAt(i % 100, math.floor(i / 100)) end,
    GetAdjacentPlot = function(x, y, d)
        local dx = {1, 0, -1, -1, 0, 1}
        local dy = {0, 1, 1, 0, -1, -1}
        return plotAt(x + dx[d + 1], y + dy[d + 1])
    end,
}
"""

# Tiles beside the target (40,10): every one sits in enemy zone of control
ADJACENT_TO_TARGET = [1041, 1140, 1139, 1039, 940, 941]


def _run(
    attacker: int,
    *,
    start_in_zoc: bool,
    paths: dict[int, list[int]],
) -> tuple[list[str], list[str]]:
    zoc = list(ADJACENT_TO_TARGET) + ([1038] if start_in_zoc else [])
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATTACKER_TYPE = attacker
    g.START_X, g.START_Y = 38, 10
    lua.execute("REQ = {}")
    lua.execute(
        "PATHS = {"
        + ", ".join(
            f"[{idx}] = {{{', '.join(str(p) for p in path)}}}"
            for idx, path in paths.items()
        )
        + "}"
    )
    lua.execute("ZOC_TILES = {" + ", ".join(str(t) for t in zoc) + "}")
    lua.execute(FAKE)
    lua.execute(lq.build_attack_unit(1, 40, 10))  # two tiles west of the target
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_heavy_cavalry_two_tiles_out_is_not_refused_by_the_zoc_guard() -> None:
    # Starts outside enemy ZOC; the approach tile (39,10) is in ZOC and reachable with moves to spare
    lines, requests = _run(CUIRASSIER, start_in_zoc=False, paths={1039: [1039]})
    assert requests == ["mv"]
    assert any(
        l.startswith("OK:MELEE_ATTACK|target:UNIT_WARRIOR at (40,10)") for l in lines
    )
    assert not any(l.startswith("ERR:NOT_REACHABLE|") for l in lines)


def test_heavy_cavalry_with_no_path_to_an_approach_tile_is_still_refused() -> None:
    # Ignoring ZOC does not ignore reachability
    lines, requests = _run(CUIRASSIER, start_in_zoc=False, paths={})
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_REACHABLE|Target at (40,10) is 2 tiles away; no tile")
        for l in lines
    )


def test_normal_unit_whose_approach_enters_zone_of_control_is_refused() -> None:
    # Starts in enemy ZOC and must step into another ZOC tile to reach the target
    lines, requests = _run(SPEARMAN, start_in_zoc=True, paths={1039: [1039]})
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_REACHABLE|") and "zone of control" in l for l in lines
    )
