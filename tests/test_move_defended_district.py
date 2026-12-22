"""A move onto an enemy district with hit points is refused: the engine turns it into a melee attack on the district."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_CUIRASSIER", Combat = 50, FormationClass = "FORMATION_CLASS_LAND_COMBAT", Domain = "DOMAIN_LAND"},
        [1] = {UnitType = "UNIT_SETTLER", Combat = 0, FormationClass = "FORMATION_CLASS_CIVILIAN", Domain = "DOMAIN_LAND"},
    },
    Districts = {
        DISTRICT_CITY_CENTER = {Index = 5, DistrictType = "DISTRICT_CITY_CENTER"},
        [5] = {DistrictType = "DISTRICT_CITY_CENTER"},
        [7] = {DistrictType = "DISTRICT_OPPIDUM"},
    },
}
DefenseTypes = {DISTRICT_OUTER = "outer", DISTRICT_GARRISON = "garrison"}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
Players = {
    [0] = {GetDiplomacy = function() return {IsAtWarWith = function() return true end} end},
}
local unit = {
    GetX = function() return 40 end, GetY = function() return 10 end,
    GetType = function() return 0 end,
    GetMovesRemaining = function() return 4 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function() return true end,
    GetMoveToPath = function(_, idx) return PATHS[idx] or {} end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
local civilian = {
    GetOwner = function() return 2 end,
    GetType = function() return 1 end,
}
local enemyList = {Units = function()
    local done = false
    return function()
        if done then return nil end
        done = true
        return civilian
    end
end}
-- Garrison 99/100 and walls 293/300, as on a Gaul Oppidum
local district = {
    GetMaxDamage = function(_, t) return t == DefenseTypes.DISTRICT_GARRISON and 100 or 300 end,
    GetDamage = function(_, t) return t == DefenseTypes.DISTRICT_GARRISON and 1 or 7 end,
}
CityManager = {GetDistrictAt = function(plot) return plot.district end}
local function plotAt(x, y)
    local here = (x == 41 and y == 9) and DISTRICT_HERE
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        GetOwner = function() return here and 2 or -1 end,
        GetDistrictType = function() return here and DISTRICT_IDX or -1 end,
        district = here and district or nil,
    }
end
Map = {
    GetUnitsAt = function(x, y)
        if ENEMY_AT_TARGET and x == 41 and y == 9 then return enemyList end
        return nil
    end,
    GetPlot = plotAt,
    GetPlotByIndex = function(i) return plotAt(i % 100, math.floor(i / 100)) end,
}
"""


def _run(
    *, district: bool, hostile: bool, city_center: bool = False
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.DISTRICT_HERE = district
    g.DISTRICT_IDX = 5 if city_center else 7
    g.ENEMY_AT_TARGET = hostile
    lua.execute("REQ = {}; PATHS = {[941] = {941}}")
    lua.execute(FAKE)
    lua.execute(lq.build_move_unit(1, 41, 9))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_move_onto_a_civilian_on_a_defended_enemy_district_is_refused() -> None:
    lines, requests = _run(district=True, hostile=True)
    assert requests == []
    assert (
        "ERR:DEFENDED_DISTRICT|Target tile has enemy DISTRICT_OPPIDUM (garrison 99/100, "
        "walls 293/300) at (41,9). Moving there is a melee attack on the district, not a move. "
        "To strike it, call unit_action with action attack at target_x=41, target_y=9."
    ) in lines


def test_plain_move_onto_a_defended_enemy_district_is_refused() -> None:
    lines, requests = _run(district=True, hostile=False)
    assert requests == []
    assert any(l.startswith("ERR:DEFENDED_DISTRICT|") for l in lines)


def test_capture_of_a_civilian_on_open_ground_is_still_ordered() -> None:
    lines, requests = _run(district=False, hostile=True)
    assert requests == ["mv"]
    assert "OK:CAPTURE_MOVE|41,9|from:40,10" in lines


def test_moving_into_an_occupied_enemy_city_center_is_refused() -> None:
    lines, requests = _run(district=True, hostile=True, city_center=True)
    assert requests == []
    assert any(
        l.startswith("ERR:DEFENDED_DISTRICT|Target tile has enemy DISTRICT_CITY_CENTER")
        for l in lines
    )


def test_moving_into_an_empty_enemy_city_center_is_not_refused_as_a_district_fight() -> (
    None
):
    lines, requests = _run(district=True, hostile=False, city_center=True)
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:DEFENDED_DISTRICT|") for l in lines)
