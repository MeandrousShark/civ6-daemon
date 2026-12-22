"""Melee approach for units with ABILITY_IGNORE_ZOC is decided by the engine's turn count (GetMoveToPathEx).

Shape of game 2 T233/T238: a Tank (heavy cavalry) at (44,22) attacks Vasteras at (46,25) through
enemy zone of control. Every plot on the engine path is reached this turn, so the attack goes in.
Units without the ability keep the zone-of-control walk.
"""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

SPEARMAN, TANK, ROBOT = 0, 1, 3
START = (44, 22)
TARGET = (46, 25)

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
TAGS = {
    {Type = "UNIT_SPEARMAN", Tag = "CLASS_SPEARMAN"},
    {Type = "UNIT_TANK", Tag = "CLASS_HEAVY_CAVALRY"},
    {Type = "ABILITY_IGNORE_ZOC", Tag = "CLASS_HEAVY_CAVALRY"},
    {Type = "UNIT_GIANT_DEATH_ROBOT", Tag = "CLASS_GIANT_DEATH_ROBOT"},
}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_SPEARMAN", Combat = 25, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT", ZoneOfControl = true},
        [1] = {UnitType = "UNIT_TANK", Combat = 85, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT", ZoneOfControl = true},
        [2] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT", ZoneOfControl = true},
        [3] = {UnitType = "UNIT_GIANT_DEATH_ROBOT", Combat = 130, RangedCombat = 120, Range = 3, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT", ZoneOfControl = true},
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
    GetMovesRemaining = function() return 4 end,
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
    GetMoveToPath = function() return {} end,
    GetMoveToPathEx = function(_, idx) return PATHS_EX[idx] end,
    GetReachableZonesOfControl = function() return ZOC_TILES end,
    RequestOperation = function(_, op)
        REQ[#REQ + 1] = op
        if op == "mv" then POS.x, POS.y = 46, 24 end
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
-- Axial hex distance, consistent with the 6 neighbour offsets used by GetAdjacentPlot below
local function hexDist(x1, y1, x2, y2)
    local dx, dy = x2 - x1, y2 - y1
    return math.max(math.abs(dx), math.abs(dy), math.abs(dx + dy))
end
Map = {
    GetPlotDistance = hexDist,
    GetUnitsAt = function(x, y)
        if x ~= 46 or y ~= 25 then return nil end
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

# Tiles beside the target (46,25), all inside enemy zone of control
ADJACENT_TO_TARGET = [2547, 2646, 2645, 2545, 2446, 2447]


def _path(plots: list[tuple[int, int]], turns: list[int]) -> str:
    """Lua table shaped like GetMoveToPathEx's return: {plots = {...}, turns = {...}, obstacles = {}}."""
    idx = ", ".join(str(y * 100 + x) for x, y in plots)
    tn = ", ".join(str(t) for t in turns)
    return f"{{plots = {{{idx}}}, turns = {{{tn}}}, obstacles = {{}}}}"


# Engine path for the T238 shape: (44,22) -> (44,23) -> (44,24) -> (45,24) -> (46,24) -> target (46,25)
T238_PLOTS = [(44, 22), (44, 23), (44, 24), (45, 24), (46, 24), (46, 25)]


def _run(attacker: int, *, engine_path: str | None) -> tuple[list[str], list[str]]:
    zoc = list(ADJACENT_TO_TARGET)
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATTACKER_TYPE = attacker
    g.START_X, g.START_Y = START
    lua.execute("REQ = {}")
    lua.execute(
        "PATHS_EX = {[2546] = "
        + (engine_path or "{plots = {}, turns = {}, obstacles = {}}")
        + "}"
    )
    lua.execute("ZOC_TILES = {" + ", ".join(str(t) for t in zoc) + "}")
    lua.execute(FAKE)
    lua.execute(lq.build_attack_unit(1, TARGET[0], TARGET[1]))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_tank_t238_shape_attacks_when_every_engine_plot_is_reached_this_turn() -> None:
    path = _path(T238_PLOTS, [1, 1, 1, 1, 1, 1])
    lines, requests = _run(TANK, engine_path=path)
    assert requests == ["mv"]
    assert any(
        l.startswith("OK:MELEE_ATTACK|target:UNIT_WARRIOR at (46,25)") for l in lines
    )
    assert not any(l.startswith("ERR:NOT_REACHABLE|") for l in lines)


def test_tank_is_refused_when_the_engine_needs_a_second_turn_for_the_path() -> None:
    path = _path(T238_PLOTS, [1, 1, 1, 1, 2, 2])
    lines, requests = _run(TANK, engine_path=path)
    assert requests == []
    assert any(
        l.startswith(
            "ERR:NOT_REACHABLE|Target at (46,25) is 5 tiles away; the engine path does not reach it this turn"
        )
        for l in lines
    )


def test_tank_is_refused_when_the_engine_path_stops_short_of_the_target() -> None:
    short = [(44, 22), (44, 23), (44, 24)]
    lines, requests = _run(TANK, engine_path=_path(short, [1, 1, 1]))
    assert requests == []
    assert any(l.startswith("ERR:NOT_REACHABLE|Target at (46,25)") for l in lines)


def test_tank_is_refused_when_the_engine_finds_no_path() -> None:
    lines, requests = _run(TANK, engine_path=None)
    assert requests == []
    assert any(l.startswith("ERR:NOT_REACHABLE|Target at (46,25)") for l in lines)


def test_spearman_with_the_same_engine_path_is_still_held_by_zone_of_control() -> None:
    # Only ignoring units trust the engine's turn count; the spearman keeps the ZOC walk,
    # which refuses because every tile beside the target is in enemy zone of control
    lines, requests = _run(SPEARMAN, engine_path=_path(T238_PLOTS, [1, 1, 1, 1, 1, 1]))
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_REACHABLE|") and "zone of control" in l for l in lines
    )


def test_giant_death_robot_attacks_when_the_engine_reaches_the_target_this_turn() -> (
    None
):
    # Not in the ZOC ability data (its Jump action is); live it took cities in one melee order from 3 tiles
    lines, requests = _run(ROBOT, engine_path=_path(T238_PLOTS, [1, 1, 1, 1, 1, 1]))
    assert requests == ["mv"]
    assert any(
        l.startswith("OK:MELEE_ATTACK|target:UNIT_WARRIOR at (46,25)") for l in lines
    )
    assert not any(l.startswith("ERR:NOT_REACHABLE|") for l in lines)


def test_giant_death_robot_is_refused_when_the_engine_needs_a_second_turn() -> None:
    lines, requests = _run(ROBOT, engine_path=_path(T238_PLOTS, [1, 1, 1, 1, 2, 2]))
    assert requests == []
    assert any(
        l.startswith(
            "ERR:NOT_REACHABLE|Target at (46,25) is 5 tiles away; the engine path does not reach it this turn"
        )
        for l in lines
    )
