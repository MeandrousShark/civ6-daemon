"""Dead unit records are not targets, and land melee units refuse embarked or naval ones."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402

WARRIOR, ARCHER, GALLEY = 0, 1, 2

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = false},
        [1] = {UnitType = "UNIT_ARCHER", Combat = 15, RangedCombat = 25, Range = 2, Domain = "DOMAIN_LAND"},
        [2] = {UnitType = "UNIT_GALLEY", Combat = 30, RangedCombat = 0, Range = 0, Domain = "DOMAIN_SEA", ZoneOfControl = false},
        [3] = {UnitType = "UNIT_SPEARMAN", Combat = 25, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = false},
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
    GetType = function() return ATTACKER_TYPE end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetMovesRemaining = function() return 2 end,
    HasMovedIntoZOC = function() return false end,
}
-- Target on (6,4). COMPONENT_ID nil makes it a ghost; IN_OWNER_LIST false means the
-- owner no longer has it even though the plot layer still reports it.
local enemy = {
    GetOwner = function() return 63 end,
    GetType = function() return DEFENDER_TYPE end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetX = function() return 6 end, GetY = function() return 4 end,
    GetID = function() return 77 end,
    GetComponentID = function() return COMPONENT_ID end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op) return op == CAN_OP end,
    GetMoveToPath = function() return {} end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
Players = {
    [0] = {GetDiplomacy = function() return {IsAtWarWith = function() return true end} end},
    [63] = {GetUnits = function()
        return {Members = function()
            if IN_OWNER_LIST then return ipairs({enemy}) end
            return ipairs({})
        end}
    end},
}
local function plotAt(x, y)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsWater = function() return x == 6 and y == 4 and WATER end,
        IsMountain = function() return false end,
        IsHills = function() return false end,
        GetFeatureType = function() return -1 end,
        GetRouteType = function() return -1 end,
        IsRiverCrossingToPlot = function() return false end,
        IsCity = function() return false end,
        GetOwner = function() return -1 end,
    }
end
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetUnitsAt = function(x, y)
        if x ~= 6 or y ~= 4 then return nil end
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
    attacker: int = WARRIOR,
    defender: int = 3,
    component_id: int | None = 1234,
    in_owner_list: bool = True,
    water: bool = False,
    can_op: str = "mv",
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATTACKER_TYPE = attacker
    g.DEFENDER_TYPE = defender
    g.COMPONENT_ID = component_id
    g.IN_OWNER_LIST = in_owner_list
    g.WATER = water
    g.CAN_OP = can_op
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(builder(1, 6, 4))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_live_target_is_attacked() -> None:
    lines, requests = _run(lq.build_attack_unit)
    assert requests == ["mv"]
    assert any(l.startswith("OK:MELEE_ATTACK|target:UNIT_SPEARMAN") for l in lines)


def test_ghost_without_component_id_is_not_a_target() -> None:
    lines, requests = _run(lq.build_attack_unit, component_id=None)
    assert requests == []
    err = next(l for l in lines if l.startswith("ERR:NO_ENEMY|"))
    assert "dead unit record" in err


def test_unit_missing_from_its_owners_list_is_a_ghost() -> None:
    lines, requests = _run(lq.build_attack_unit, in_owner_list=False)
    assert requests == []
    assert any(l.startswith("ERR:NO_ENEMY|") and "dead unit record" in l for l in lines)


def test_estimate_refuses_a_ghost_too() -> None:
    lines, _ = _run(lq.build_combat_estimate_query, component_id=None)
    assert not any(l.startswith("ESTIMATE|") for l in lines)
    assert any(l.startswith("ERR:NO_ENEMY|") and "dead unit record" in l for l in lines)


def test_ranged_attack_on_a_ghost_is_not_issued() -> None:
    lines, requests = _run(
        lq.build_attack_unit, attacker=ARCHER, component_id=None, can_op="ra"
    )
    assert requests == []
    assert any(l.startswith("ERR:NO_ENEMY|") for l in lines)


def test_land_melee_refuses_an_embarked_or_naval_target() -> None:
    lines, requests = _run(lq.build_attack_unit, defender=GALLEY, water=True)
    assert requests == []
    err = next(l for l in lines if l.startswith("ERR:CANNOT_ATTACK_EMBARKED|"))
    assert "UNIT_GALLEY at (6,4) is on water" in err
    assert "ranged unit or a naval unit" in err


def test_estimate_also_names_the_embarked_refusal() -> None:
    lines, _ = _run(lq.build_combat_estimate_query, defender=GALLEY, water=True)
    assert any(l.startswith("ERR:CANNOT_ATTACK_EMBARKED|") for l in lines)
    assert not any(l.startswith("ESTIMATE|") for l in lines)


def test_ranged_land_unit_may_shoot_an_embarked_target() -> None:
    lines, requests = _run(
        lq.build_attack_unit, attacker=ARCHER, defender=GALLEY, water=True, can_op="ra"
    )
    assert requests == ["ra"]
    assert any(l.startswith("OK:RANGE_ATTACK|") for l in lines)


def test_naval_melee_may_attack_a_ship() -> None:
    lines, requests = _run(
        lq.build_attack_unit, attacker=GALLEY, defender=GALLEY, water=True
    )
    assert requests == ["mv"]
    assert any(l.startswith("OK:MELEE_ATTACK|") for l in lines)


# --- attack that never resolves ------------------------------------------------

import asyncio  # noqa: E402

from test_attack_readback import RANGE_LINE, STALE_R, FakeConn, _gs  # noqa: E402


@pytest.fixture
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


def test_ranged_attack_with_no_effect_is_reported_as_unresolved(no_sleep) -> None:
    out = asyncio.run(_gs(FakeConn(RANGE_LINE, [STALE_R])).attack_unit(1, 52, 8))
    assert "attack did not resolve" in out
    assert "est damage dealt" not in out


def test_resolved_ranged_attack_has_no_warning(no_sleep) -> None:
    hit = ["ATTACKER|100/100|52,10", "UNIT|UNIT_WARRIOR|60/100|owner:63"]
    out = asyncio.run(_gs(FakeConn(RANGE_LINE, [STALE_R, hit])).attack_unit(1, 52, 8))
    assert "did not resolve" not in out
    assert "damage dealt:40" in out


def test_shot_absorbed_by_city_walls_is_not_flagged(no_sleep) -> None:
    walled = [*STALE_R, "CITY_DEF|wall:150/200|garrison:100/100"]
    out = asyncio.run(_gs(FakeConn(RANGE_LINE, [walled])).attack_unit(1, 52, 8))
    assert "did not resolve" not in out
    assert "city walls: 150/200" in out
