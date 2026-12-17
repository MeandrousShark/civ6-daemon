"""A ground attack on a fogged tile is refused before any order (ERR:NOT_VISIBLE). A NO_ENEMY refusal
on a tile of a civ we are at war with names the war-sync fallback (a ranged or air attack first)."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = false},
        [1] = {UnitType = "UNIT_SPEARMAN", Combat = 25, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = false},
    },
    Districts = {DISTRICT_CITY_CENTER = {Index = 5}},
    Features = {},
}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m",
                      RANGE_ATTACK = "ra", AIR_ATTACK = "aa", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
DefenseTypes = {DISTRICT_OUTER = "outer", DISTRICT_GARRISON = "garrison"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
local unit = {
    GetX = function() return 5 end, GetY = function() return 4 end,
    GetType = function() return 0 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetMovesRemaining = function() return 2 end,
    HasMovedIntoZOC = function() return false end,
}
local enemy = {
    GetOwner = function() return 63 end,
    GetType = function() return 1 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetX = function() return 6 end, GetY = function() return 4 end,
    GetID = function() return 77 end,
    GetComponentID = function() return 1234 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op) return op == "mv" end,
    GetMoveToPath = function() return {} end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
PlayersVisibility = {[0] = {IsVisible = function(_, x, y) return VISIBLE end}}
Players = {
    [0] = {GetDiplomacy = function()
        return {IsAtWarWith = function(_, o) return WAR[o] == true end}
    end},
    [63] = {
        IsAlive = function() return true end,
        GetUnits = function()
            return {Members = function()
                if ENEMY_PRESENT then return ipairs({enemy}) end
                return ipairs({})
            end}
        end,
    },
}
local function plotAt(x, y)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsWater = function() return false end,
        IsMountain = function() return false end,
        IsHills = function() return false end,
        IsCity = function() return false end,
        GetFeatureType = function() return -1 end,
        GetRouteType = function() return -1 end,
        IsRiverCrossingToPlot = function() return false end,
        GetOwner = function() return (x == 6 and y == 4) and TILE_OWNER or -1 end,
    }
end
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetUnitsAt = function(x, y)
        if not (ENEMY_PRESENT and x == 6 and y == 4) then return nil end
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
    builder,
    *,
    visible: bool = True,
    enemy_present: bool = True,
    tile_owner: int = -1,
    war: tuple[int, ...] = (),
    attacker: int = 0,
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.VISIBLE = visible
    g.ENEMY_PRESENT = enemy_present
    g.TILE_OWNER = tile_owner
    lua.execute("REQ = {}; WAR = {" + ", ".join(f"[{w}] = true" for w in war) + "}")
    lua.execute(FAKE)
    lua.execute(builder(1, 6, 4))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_visible_enemy_is_attacked_as_before() -> None:
    lines, requests = _run(lq.build_attack_unit, visible=True)
    assert requests == ["mv"]
    assert any(l.startswith("OK:MELEE_ATTACK|target:UNIT_SPEARMAN") for l in lines)


def test_enemy_on_a_fogged_tile_is_refused_before_any_order() -> None:
    lines, requests = _run(lq.build_attack_unit, visible=False)
    assert requests == []
    assert (
        "ERR:NOT_VISIBLE|Target (6,4) is in fog: we cannot see it now, so the unit list there is stale. "
        "Move a unit or spotter in sight first; no order was given."
    ) in lines


def test_no_enemy_at_war_with_the_tile_owner_gets_the_war_sync_hint() -> None:
    lines, requests = _run(
        lq.build_attack_unit, enemy_present=False, tile_owner=2, war=(2,)
    )
    assert requests == []
    assert (
        "ERR:NO_ENEMY|No hostile unit at (6,4). If war was declared this turn, try a ranged or "
        "air attack first; combat may need a turn to sync"
    ) in lines


def test_no_enemy_at_peace_with_the_tile_owner_has_no_hint() -> None:
    lines, requests = _run(
        lq.build_attack_unit, enemy_present=False, tile_owner=2, war=()
    )
    assert requests == []
    assert "ERR:NO_ENEMY|No hostile unit at (6,4)" in lines
    assert not any("combat may need a turn to sync" in l for l in lines)


def test_no_enemy_on_unowned_ground_has_no_hint() -> None:
    lines, _ = _run(lq.build_attack_unit, enemy_present=False, tile_owner=-1, war=())
    assert "ERR:NO_ENEMY|No hostile unit at (6,4)" in lines
    assert not any("combat may need a turn to sync" in l for l in lines)
