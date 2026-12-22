"""A land military unit ordered onto water is refused unless allow_embark=True (T215: a Tank embarked on a lake next to an enemy capital)."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

TANK, ARCHER, SETTLER, FRIGATE = 0, 1, 2, 3
TARGET = (49, 11)
TARGET_INDEX = 11 * 100 + 49

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_TANK", Combat = 85, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"},
        [1] = {UnitType = "UNIT_ARCHER", Combat = 0, RangedCombat = 15, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"},
        [2] = {UnitType = "UNIT_SETTLER", Combat = 0, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_CIVILIAN"},
        [3] = {UnitType = "UNIT_FRIGATE", Combat = 50, RangedCombat = 75, Domain = "DOMAIN_SEA", FormationClass = "FORMATION_CLASS_NAVAL"},
    },
}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
Players = {}
local unit = {
    GetX = function() return 48 end, GetY = function() return 11 end,
    GetType = function() return UNIT_TYPE end,
    GetMovesRemaining = function() return 4 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function() return true end,
    GetMoveToPath = function(_, idx) return PATHS[idx] or {} end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
local function plotAt(x, y)
    local isTarget = x == 49 and y == 11
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsWater = function() return (isTarget and TARGET_WATER) or WATER_PLOTS[y * 100 + x] == true end,
        IsLake = function() return isTarget and TARGET_LAKE end,
        GetOwner = function() return -1 end,
        GetDistrictType = function() return -1 end,
    }
end
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetUnitsAt = function() return nil end,
    GetPlot = plotAt,
    GetPlotByIndex = function(i) return plotAt(i % 100, math.floor(i / 100)) end,
}
"""


def _run(
    unit_type: int,
    *,
    water: bool,
    lake: bool = False,
    allow_embark: bool = False,
    path: list[tuple[int, int]] | None = None,
    water_plots: list[tuple[int, int]] | None = None,
    unit_on_water: bool = False,
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.UNIT_TYPE = unit_type
    g.TARGET_WATER = water
    g.TARGET_LAKE = lake
    steps = [TARGET_INDEX] if path is None else [y * 100 + x for x, y in path]
    waters = "".join("[%d] = true," % (y * 100 + x) for x, y in (water_plots or []))
    if unit_on_water:
        waters += "[%d] = true," % (11 * 100 + 48)
    lua.execute(
        "REQ = {}; PATHS = {[%d] = {%s}}; WATER_PLOTS = {%s}"
        % (TARGET_INDEX, ",".join(map(str, steps)), waters)
    )
    lua.execute(FAKE)
    lua.execute(lq.build_move_unit(1, TARGET[0], TARGET[1], allow_embark))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_tank_ordered_onto_a_lake_is_refused_and_the_message_names_the_lake() -> None:
    lines, requests = _run(TANK, water=True, lake=True)
    assert requests == []
    assert (
        "ERR:EMBARK_REFUSED|UNIT_TANK cannot move onto (49,11): that tile is water (lake), "
        "so the unit would embark and lose its land defense. Pass allow_embark=True to move there anyway."
    ) in lines


def test_tank_onto_open_ocean_is_refused_and_named_as_ocean() -> None:
    lines, requests = _run(TANK, water=True, lake=False)
    assert requests == []
    assert any(
        l.startswith("ERR:EMBARK_REFUSED|UNIT_TANK cannot move onto (49,11)")
        and "(ocean)" in l
        for l in lines
    )


def test_allow_embark_lets_the_tank_move_onto_the_lake() -> None:
    lines, requests = _run(TANK, water=True, lake=True, allow_embark=True)
    assert requests == ["mv"]
    assert "OK:MOVING_TO|49,11|from:48,11" in lines


def test_archer_with_only_ranged_strength_counts_as_military_and_is_refused() -> None:
    lines, requests = _run(ARCHER, water=True, lake=True)
    assert requests == []
    assert any(l.startswith("ERR:EMBARK_REFUSED|UNIT_ARCHER") for l in lines)


def test_civilian_onto_water_is_not_refused_by_this_rule() -> None:
    lines, requests = _run(SETTLER, water=True, lake=True)
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:EMBARK_REFUSED") for l in lines)


def test_naval_unit_onto_water_is_not_refused_by_this_rule() -> None:
    lines, requests = _run(FRIGATE, water=True, lake=False)
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:EMBARK_REFUSED") for l in lines)


def test_land_military_unit_onto_land_is_not_refused() -> None:
    lines, requests = _run(TANK, water=False)
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:EMBARK_REFUSED") for l in lines)


LAKE_STEP = (48, 12)
ROUTE = [(48, 12), (49, 12), TARGET]


def test_land_destination_with_a_path_over_water_is_refused() -> None:
    lines, requests = _run(TANK, water=False, path=ROUTE, water_plots=[LAKE_STEP])
    assert requests == []
    assert (
        "ERR:EMBARK_REFUSED|UNIT_TANK path to (49,11) crosses water at (48,12) and would embark. "
        "Pass allow_embark=True, or move to a land waypoint first."
    ) in lines


def test_allow_embark_lets_a_water_crossing_path_through() -> None:
    lines, requests = _run(
        TANK, water=False, path=ROUTE, water_plots=[LAKE_STEP], allow_embark=True
    )
    assert requests == ["mv"]
    assert "OK:MOVING_TO|49,11|from:48,11" in lines


def test_all_land_path_is_not_refused() -> None:
    lines, requests = _run(TANK, water=False, path=ROUTE)
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:EMBARK_REFUSED") for l in lines)


def test_unit_already_embarked_is_not_refused_for_the_path() -> None:
    lines, requests = _run(
        TANK, water=False, path=ROUTE, water_plots=[LAKE_STEP], unit_on_water=True
    )
    assert requests == ["mv"]
    assert not any(l.startswith("ERR:EMBARK_REFUSED") for l in lines)


def test_civilian_and_naval_paths_over_water_are_not_refused() -> None:
    for unit_type in (SETTLER, FRIGATE):
        lines, requests = _run(
            unit_type, water=False, path=ROUTE, water_plots=[LAKE_STEP]
        )
        assert requests == ["mv"]
        assert not any(l.startswith("ERR:EMBARK_REFUSED") for l in lines)


def test_unreadable_path_falls_back_to_the_current_behavior() -> None:
    lines, requests = _run(TANK, water=False, path=[], water_plots=[LAKE_STEP])
    assert not any(l.startswith("ERR:EMBARK_REFUSED") for l in lines)
    assert requests == []
    assert any(l.startswith("ERR:BLOCKED") for l in lines)


def test_path_that_does_not_reach_the_target_is_ignored() -> None:
    lines, requests = _run(
        TANK, water=False, path=[(48, 12), (50, 12)], water_plots=[LAKE_STEP]
    )
    assert not any(l.startswith("ERR:EMBARK_REFUSED") for l in lines)
