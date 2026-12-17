"""get_units target scan: air units ask the engine about AIR_ATTACK, not RANGE_ATTACK.

A bomber with a hostile unit 3 tiles away used to make RANGE_ATTACK raise inside
canHit, which failed the whole units snapshot (every end_turn lost its post-turn
snapshot). The scan now asks AIR_ATTACK for air units and treats an engine error
as "can't hit" instead of failing.
"""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "mods",
    RANGE_ATTACK = 101, AIR_ATTACK = 102, MOVE_TO = 103, FORTIFY = 104, ALERT = 105,
    BUILD_IMPROVEMENT = 106}
UnitOperationMoveModifiers = {ATTACK = 1}
UnitCommandTypes = {PROMOTE = 1, UPGRADE = 2}
CombatResultParameters = {DAMAGE_TO = 1}
DefenseTypes = {DISTRICT_GARRISON = 1}
CityOperationTypes = {}
MilitaryFormationTypes = {}
PlayersVisibility = {[0] = {IsVisible = function() return true end, IsRevealed = function() return true end}}
GameInfo = setmetatable({
    Units = {
        UNIT_JET_BOMBER = {UnitType = "UNIT_JET_BOMBER", Domain = "DOMAIN_AIR", Combat = 0,
            RangedCombat = 0, Bombard = 120, Range = 10, Index = 1},
        UNIT_TANK = {UnitType = "UNIT_TANK", Domain = "DOMAIN_LAND", Combat = 85,
            RangedCombat = 0, Bombard = 0, Range = 0, Index = 2},
        UNIT_WARRIOR = {UnitType = "UNIT_WARRIOR", Domain = "DOMAIN_LAND", Combat = 20,
            RangedCombat = 0, Bombard = 0, Range = 0, Index = 3},
    },
}, {__index = function() return function() return nil end end})

-- Engine stub: RANGE_ATTACK on an air unit raises, as the live game did
OPS = {}
AIR_RAISES = false
local function unitObj(id, owner, x, y, utype, moves)
    local u = {id = id, owner = owner, x = x, y = y, utype = utype, moves = moves, dmg = 0}
    function u:GetID() return self.id end
    function u:GetOwner() return self.owner end
    function u:GetX() return self.x end
    function u:GetY() return self.y end
    function u:GetType() return self.utype end
    function u:GetName() return self.utype end
    function u:GetComponentID() return self.id end
    function u:GetMovesRemaining() return self.moves end
    function u:GetMaxDamage() return 100 end
    function u:GetDamage() return self.dmg end
    function u:GetBuildCharges() return 0 end
    function u:GetGreatPerson() return nil end
    function u:GetSpreadCharges() return 0 end
    function u:GetReligionType() return -1 end
    function u:GetRange() return GameInfo.Units[self.utype].Range end
    function u:GetFormationClass() return "" end
    return setmetatable(u, {__index = function(_, k)
        if string.sub(k, 1, 3) == "Get" then return function() return 0 end end
        return nil
    end})
end
BOMBER = unitObj(7, 0, 10, 10, "UNIT_JET_BOMBER", 15)
ENEMY = unitObj(9, 1, 13, 10, "UNIT_WARRIOR", 1)
local friends = {BOMBER}
local enemies = {ENEMY}
local function unitsOf(list)
    return {
        Members = function()
            local i = 0
            return function()
                i = i + 1
                if list[i] then return i, list[i] end
            end
        end,
        Units = function()
            local i = 0
            return function()
                i = i + 1
                return list[i]
            end
        end,
    }
end
Players = {
    [0] = {
        GetUnits = function() return unitsOf(friends) end,
        GetDiplomacy = function()
            return {IsAtWarWith = function(_, o) return o == 1 end}
        end,
        GetCities = function() return unitsOf({}) end,
    },
    [1] = {
        GetUnits = function() return unitsOf(enemies) end,
        GetCities = function() return unitsOf({}) end,
    },
}
for pid = 2, 63 do Players[pid] = {GetUnits = function() return unitsOf({}) end, GetCities = function() return unitsOf({}) end} end
Map = {
    GetPlotDistance = function(ax, ay, bx, by)
        return math.max(math.abs(ax - bx), math.abs(ay - by))
    end,
    GetPlot = function() return nil end,
    GetUnitsAt = function(tx, ty)
        local found = {}
        for _, e in ipairs(enemies) do
            if e.x == tx and e.y == ty then found[#found + 1] = e end
        end
        return unitsOf(found)
    end,
}
UnitManager = {
    CanStartOperation = function(u, op, _, params)
        OPS[#OPS + 1] = op
        if op == UnitOperationTypes.RANGE_ATTACK and GameInfo.Units[u:GetType()].Domain == "DOMAIN_AIR" then
            error("function expected instead of nil")
        end
        if op == UnitOperationTypes.AIR_ATTACK then
            if AIR_RAISES then error("engine refused the air check") end
            return params[UnitOperationTypes.PARAM_X] == 13
        end
        return false
    end,
    CanStartCommand = function() return false end,
}
"""


def _run_query(extra: str = "") -> tuple[object, list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE)
    if extra:
        lua.execute(extra)
    lua.execute(lq.build_units_query())
    return lua, lines


def test_air_unit_scan_asks_air_attack_and_lists_the_target():
    lua, lines = _run_query()
    ops = [lua.eval(f"OPS[{i}]") for i in range(1, lua.eval("#OPS") + 1)]
    assert 102 in ops  # AIR_ATTACK
    assert 101 not in ops  # never RANGE_ATTACK for an air unit
    bomber = next(line for line in lines if line.startswith("7|"))
    assert "UNIT_WARRIOR@13,10" in bomber


def test_engine_error_on_one_target_does_not_fail_the_scan():
    # the engine raises on the air check itself: the unit still lists, with no target
    lua, lines = _run_query("AIR_RAISES = true")
    bomber = next(line for line in lines if line.startswith("7|"))
    assert "UNIT_WARRIOR@" not in bomber
    assert lua.eval("#OPS") == 1  # the air check was reached and refused
