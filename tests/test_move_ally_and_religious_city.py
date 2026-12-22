"""Only units of civs at war with us (and barbarians) make a move a capture; an ally's unit is a stack-mate.
A religious unit is refused onto a foreign city center (it spreads from next to the city or inside its borders)."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

SWORDSMAN, APOSTLE = 0, 1
TARGET = (49, 11)

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_SWORDSMAN", Combat = 35, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"},
        [1] = {UnitType = "UNIT_APOSTLE", Combat = 0, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_SUPPORT", ReligiousStrength = 60, SpreadCharges = 3},
    },
}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
function mkUnit(x, y, owner, typ)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetOwner = function() return owner end, GetType = function() return typ end,
        GetID = function() return x * 1000 + y end,
        GetMovesRemaining = function() return 4 end,
    }
end
ALL_UNITS = {mkUnit(48, 11, 0, MOVER_TYPE)}
local function ownedBy(pid)
    local out = {}
    for _, u in ipairs(ALL_UNITS) do
        if u:GetOwner() == pid then out[#out + 1] = u end
    end
    return out
end
local function playerStub(pid)
    return {
        IsAlive = function() return true end,
        GetUnits = function() return {Members = function() return ipairs(ownedBy(pid)) end} end,
        GetDiplomacy = function()
            return {IsAtWarWith = function(_, o) return WAR[o] == true end}
        end,
    }
end
Players = {}
for _, pid in ipairs({0, 2, 3, 63}) do Players[pid] = playerStub(pid) end
local function plotAt(x, y)
    local p = PLOTS[x .. "," .. y] or {}
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsWater = function() return false end,
        IsLake = function() return false end,
        IsCity = function() return p.city == true end,
        GetOwner = function() return p.owner or -1 end,
        GetDistrictType = function() return -1 end,
    }
end
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetUnitsAt = function(x, y)
        local here = {}
        for _, u in ipairs(ALL_UNITS) do
            if u:GetX() == x and u:GetY() == y then here[#here + 1] = u end
        end
        return {Units = function()
            local i = 0
            return function()
                i = i + 1
                return here[i]
            end
        end}
    end,
    GetPlot = plotAt,
    GetPlotByIndex = function(i) return plotAt(i % 100, math.floor(i / 100)) end,
}
UnitManager = {
    GetUnit = function() return ALL_UNITS[1] end,
    CanStartOperation = function() return true end,
    GetMoveToPath = function(_, idx) return {idx} end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
"""


def _run(
    mover_type: int,
    *,
    target_units: tuple[tuple[int, int], ...] = (),
    war: tuple[int, ...] = (),
    plot_owner: int = -1,
    city: bool = False,
) -> tuple[list[str], list[str]]:
    """Move a unit from (48,11) onto TARGET. target_units are (owner, type) pairs standing there."""
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.MOVER_TYPE = mover_type
    lua.execute("REQ = {}")
    lua.execute("WAR = {" + ", ".join(f"[{w}] = true" for w in war) + "}")
    city_flag = "true" if city else "false"
    lua.execute(
        f'PLOTS = {{["{TARGET[0]},{TARGET[1]}"] = {{city = {city_flag}, owner = {plot_owner}}}}}'
    )
    lua.execute(FAKE)
    for owner, typ in target_units:
        lua.execute(
            f"ALL_UNITS[#ALL_UNITS + 1] = mkUnit({TARGET[0]}, {TARGET[1]}, {owner}, {typ})"
        )
    lua.execute(lq.build_move_unit(1, TARGET[0], TARGET[1]))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_ally_unit_on_the_target_is_a_stack_mate_not_a_capture() -> None:
    lines, requests = _run(SWORDSMAN, target_units=((2, SWORDSMAN),), war=(3,))
    assert requests == ["mv"]
    assert "OK:MOVING_TO|49,11|from:48,11" in lines
    assert not any(l.startswith("OK:CAPTURE_MOVE") for l in lines)


def test_peaceful_civ_unit_on_the_target_is_not_a_capture() -> None:
    lines, requests = _run(SWORDSMAN, target_units=((3, SWORDSMAN),), war=())
    assert requests == ["mv"]
    assert "OK:MOVING_TO|49,11|from:48,11" in lines


def test_unit_of_a_civ_we_are_at_war_with_is_a_capture() -> None:
    lines, requests = _run(SWORDSMAN, target_units=((3, SWORDSMAN),), war=(3,))
    assert requests == ["mv"]
    assert "OK:CAPTURE_MOVE|49,11|from:48,11" in lines


def test_barbarian_unit_on_the_target_is_a_capture() -> None:
    lines, requests = _run(SWORDSMAN, target_units=((63, SWORDSMAN),), war=())
    assert requests == ["mv"]
    assert "OK:CAPTURE_MOVE|49,11|from:48,11" in lines


def test_religious_unit_is_refused_onto_a_foreign_city_center() -> None:
    lines, requests = _run(APOSTLE, city=True, plot_owner=3, war=())
    assert requests == []
    assert any(
        l.startswith("ERR:FOREIGN_CITY_CENTER|")
        and "spread from an adjacent tile or inside its borders" in l
        for l in lines
    )


def test_religious_unit_may_enter_its_own_city_center() -> None:
    lines, requests = _run(APOSTLE, city=True, plot_owner=0, war=())
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:FOREIGN_CITY_CENTER") for l in lines)


def test_religious_unit_on_open_ground_is_not_refused_by_the_city_rule() -> None:
    lines, requests = _run(APOSTLE, war=())
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:FOREIGN_CITY_CENTER") for l in lines)


def test_land_unit_onto_a_foreign_city_center_is_not_refused_by_the_religious_rule() -> (
    None
):
    lines, _ = _run(SWORDSMAN, city=True, plot_owner=3, war=(3,))
    assert not any(l.startswith("ERR:FOREIGN_CITY_CENTER") for l in lines)
