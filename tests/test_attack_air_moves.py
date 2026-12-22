"""Air units take the air strike path: no moves, live range and engine refusals get air messages, and the melee approach and ZOC guards never run for them."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

BIPLANE = 0

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_BIPLANE", Combat = 80, RangedCombat = 75, Range = 4, Domain = "DOMAIN_AIR", ZoneOfControl = false},
        [1] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = true},
    },
    Districts = {DISTRICT_CITY_CENTER = {Index = 5}},
    Features = {},
    Civics = {},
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
    GetMovesRemaining = function() return MOVES end,
    GetRange = function() return LIVE_RANGE end,
    HasMovedIntoZOC = function() return ZOC_FLAG end,
    GetExperience = function() return {HasPromotion = function() return false end} end,
}
local enemy = {
    GetOwner = function() return 2 end,
    GetType = function() return 1 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetExperience = function() return {HasPromotion = function() return false end} end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op)
        if op == "aa" then return AIR_OK end
        return false
    end,
    -- No path to any tile beside the target: the melee approach guard would refuse
    GetMoveToPath = function() return {} end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
local function plotAt(x, y)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsCity = function() return false end,
        GetOwner = function() return -1 end,
        IsWater = function() return false end,
        IsMountain = function() return false end,
        IsHills = function() return false end,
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
        if x ~= TARGET_X or y ~= TARGET_Y then return nil end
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


def _run(
    *,
    moves: int = 6,
    air_ok: bool = True,
    zoc: bool = True,
    live_range: int | None = 6,
    start: tuple[int, int] = (34, 10),
    target: tuple[int, int] = (40, 10),
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.START_X, g.START_Y = start
    g.TARGET_X, g.TARGET_Y = target
    g.ATTACKER_TYPE = BIPLANE
    g.MOVES = moves
    g.AIR_OK = air_ok
    g.ZOC_FLAG = zoc
    g.LIVE_RANGE = live_range
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_attack_unit(1, target[0], target[1]))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_air_unit_with_no_moves_gets_the_aircraft_message() -> None:
    lines, requests = _run(moves=0, air_ok=False)
    assert requests == []
    assert (
        "ERR:NO_MOVES|Aircraft has no moves left this turn (already attacked, "
        "rebased or just bought). Wait until next turn." in lines
    )
    assert not any("melee" in l.lower() for l in lines)


def test_air_unit_six_tiles_out_in_zone_of_control_is_not_run_through_the_melee_guard() -> (
    None
):
    lines, requests = _run()
    assert requests == ["aa"]
    assert any(
        l.startswith("OK:AIR_ATTACK|target:UNIT_WARRIOR at (40,10)") for l in lines
    )
    assert not any(l.startswith(("ERR:NOT_REACHABLE", "ERR:ZOC")) for l in lines)


def test_air_unit_the_engine_refuses_gets_an_air_message() -> None:
    lines, requests = _run(air_ok=False)
    assert requests == []
    assert any(
        l.startswith("ERR:ATTACK_BLOCKED|Cannot air-attack UNIT_WARRIOR at (40,10).")
        for l in lines
    )
    assert not any(l.startswith(("ERR:NOT_REACHABLE", "ERR:ZOC")) for l in lines)


def test_air_unit_out_of_live_range_gets_the_air_range_message() -> None:
    lines, requests = _run(live_range=4)
    assert requests == []
    assert (
        "ERR:OUT_OF_RANGE|Target at distance 6 but air range is 4. Rebase closer first."
        in lines
    )


def test_air_unit_adjacent_combat_estimate_is_ranged() -> None:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.START_X, g.START_Y = 39, 10
    g.TARGET_X, g.TARGET_Y = 40, 10
    g.ATTACKER_TYPE = BIPLANE
    g.MOVES = 6
    g.AIR_OK = True
    g.ZOC_FLAG = False
    g.LIVE_RANGE = None
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_combat_estimate_query(1, 40, 10))
    est = next(l for l in lines if l.startswith("ESTIMATE|"))
    assert (
        est.split("|")[5] == "1"
    )  # is_ranged: an air strike takes no melee retaliation
