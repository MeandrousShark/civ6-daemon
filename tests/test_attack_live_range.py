"""Range checks and attack-target lists use the unit's live range (promotions raise it), and siege units are ranged."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

ATTACK_FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {Units = {
    [0] = {UnitType = "UNIT_BOMBARD", Combat = 45, RangedCombat = 0, Bombard = 55, Range = 2},
    [1] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0},
}}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m",
                      RANGE_ATTACK = "ra", AIR_ATTACK = "aa", MOVE_TO = "mv"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
Players = {[0] = {GetDiplomacy = function() return {IsAtWarWith = function() return true end} end}}
local unit = {
    GetX = function() return 5 end, GetY = function() return 4 end,
    GetType = function() return 0 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetMovesRemaining = function() return 2 end,
}
if LIVE_RANGE then unit.GetRange = function() return LIVE_RANGE end end
local enemy = {
    GetOwner = function() return 63 end, GetType = function() return 1 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op) return op == "ra" end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetUnitsAt = function(x, y)
        if x ~= 8 or y ~= 4 then return nil end
        return {Units = function()
            local done = false
            return function()
                if done then return nil end
                done = true
                return enemy
            end
        end}
    end,
}
"""


def _attack(live_range: int | None) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.LIVE_RANGE = live_range
    lua.execute("REQ = {}")
    lua.execute(ATTACK_FAKE)
    lua.execute(lq.build_attack_unit(1, 8, 4))  # distance 3
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_forward_observers_range_three_is_not_refused_as_out_of_range() -> None:
    lines, requests = _attack(live_range=3)
    assert requests == ["ra"]
    assert any(l.startswith("OK:RANGE_ATTACK|") for l in lines)
    assert "range:3 dist:3" in next(l for l in lines if l.startswith("OK:RANGE_ATTACK"))


def test_base_range_still_refuses_when_the_unit_has_no_live_range() -> None:
    lines, requests = _attack(live_range=None)
    assert requests == []
    assert any(
        l == "ERR:OUT_OF_RANGE|Target at distance 3 but range is 2. Move closer first."
        for l in lines
    )


def test_live_range_shorter_than_the_target_distance_is_refused() -> None:
    lines, requests = _attack(live_range=2)
    assert requests == []
    assert any(l.startswith("ERR:OUT_OF_RANGE|") for l in lines)


UNITS_FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
DefenseTypes = {DISTRICT_OUTER = 0, DISTRICT_GARRISON = 1}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_BOMBARD", Combat = 45, RangedCombat = 0, Bombard = 55, Range = 2},
        [1] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0},
        [2] = {UnitType = "UNIT_GALLEY", Combat = 20, RangedCombat = 0, Range = 0},
    },
    Districts = {DISTRICT_CITY_CENTER = {Index = 5}},
}
UnitCommandTypes = {UPGRADE = 1}
UnitOperationTypes = {PARAM_X = 1, PARAM_Y = 2, RANGE_ATTACK = 3}
UnitManager = {
    CanStartCommand = function() return false end,
    CanStartOperation = function() return true end,
}
PlayersVisibility = {[0] = {IsVisible = function() return true end}}
Map = {GetPlotDistance = function(x1, y1, x2, y2)
    return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
end}

local function unit(id, x, y, typeIdx, owner, range)
    local u = {}
    function u:GetID() return id end
    function u:GetX() return x end
    function u:GetY() return y end
    function u:GetType() return typeIdx end
    function u:GetOwner() return owner end
    function u:GetName() return "Unit" .. id end
    function u:GetBuildCharges() return 0 end
    function u:GetGreatPerson() return nil end
    function u:GetMovesRemaining() return 2 end
    function u:GetMaxMoves() return 2 end
    function u:GetMaxDamage() return 100 end
    function u:GetDamage() return 0 end
    if range then function u:GetRange() return range end end
    return u
end

BOMBARD = unit(1, 5, 4, 0, 0, 3)  -- Forward Observers: live range 3
WARRIOR = unit(2, 20, 4, 1, 0)
local FOES = {["8,4"] = unit(3, 8, 4, 2, 63), ["9,4"] = unit(4, 9, 4, 2, 63)}
Map.GetUnitsAt = function(x, y)
    local foe = FOES[x .. "," .. y]
    if not foe then return nil end
    return {Units = function()
        local done = false
        return function()
            if done then return nil end
            done = true
            return foe
        end
    end}
end
-- Enemy cities with no garrison unit: (5,7) is 3 away from the bombard, (5,8) is 4 away
local garrison = {
    GetType = function() return 5 end,
    GetMaxDamage = function() return 200 end, GetDamage = function() return 50 end,
}
local city = {
    GetX = function() return CITY_X end, GetY = function() return CITY_Y end,
    GetDistricts = function() return {Members = function() return ipairs({garrison}) end} end,
}
local function plotAt(x, y)
    local isCity = (x == CITY_X and y == CITY_Y)
    return {
        IsCity = function() return isCity end,
        GetOwner = function() return isCity and 2 or -1 end,
    }
end
Map.GetPlot = plotAt

Players = {
    [0] = {
        GetUnits = function() return {Members = function() return ipairs({BOMBARD, WARRIOR}) end} end,
        GetDiplomacy = function() return {IsAtWarWith = function() return true end} end,
    },
    [2] = {GetCities = function() return {Members = function() return ipairs({city}) end} end},
}
"""


def _targets(city_xy: tuple[int, int]) -> dict[int, list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.CITY_X, g.CITY_Y = city_xy
    lua.execute(UNITS_FAKE)
    lua.execute(lq.build_units_query())
    return {u.unit_id: u.targets for u in lq.parse_units_response(lines)}


def test_siege_unit_lists_targets_out_to_its_live_range() -> None:
    # Bombard stat, not RangedCombat, makes it ranged; Forward Observers makes the range 3
    targets = _targets((50, 50))[1]
    assert targets == ["UNIT_GALLEY@8,4(100hp)"]  # the foe at 4 tiles is out of range


def test_siege_unit_lists_an_empty_enemy_city_center_in_range() -> None:
    assert _targets((5, 7))[1] == ["UNIT_GALLEY@8,4(100hp)", "CITY_CENTER@5,7(150hp)"]
    assert "CITY_CENTER@5,8(150hp)" not in _targets((5, 8))[1]


def test_melee_unit_lists_no_city_center_beyond_adjacent() -> None:
    assert _targets((22, 4))[2] == []
