"""A ranged or air strike on an enemy city tile names the city (garrison HP, walls), even when a unit is garrisoned in it. Melee still names the unit."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

BIPLANE, ARCHER, GATLING, WARRIOR = 0, 1, 2, 3

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_BIPLANE", Combat = 80, RangedCombat = 75, Range = 4, Domain = "DOMAIN_AIR", ZoneOfControl = false},
        [1] = {UnitType = "UNIT_ARCHER", Combat = 15, RangedCombat = 25, Range = 2, Domain = "DOMAIN_LAND", ZoneOfControl = true},
        [2] = {UnitType = "UNIT_DLV_GATLING_GUN", Combat = 50, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = true},
        [3] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = true},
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
Players = {
    [0] = {GetDiplomacy = function() return {IsAtWarWith = function() return true end} end},
    [2] = {GetCities = function() return {Members = function() return ipairs({city}) end} end},
}

POS = {x = START_X, y = START_Y}
local unit = {
    GetX = function() return POS.x end, GetY = function() return POS.y end,
    GetType = function() return ATTACKER_TYPE end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetMovesRemaining = function() return 2 end,
    HasMovedIntoZOC = function() return false end,
    GetExperience = function() return {HasPromotion = function() return false end} end,
}
local gatling = {
    GetOwner = function() return 2 end,
    GetType = function() return 2 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetExperience = function() return {HasPromotion = function() return false end} end,
}
local garrison = {
    GetType = function() return 5 end,
    GetMaxDamage = function(_, t) return t == DefenseTypes.DISTRICT_GARRISON and 200 or 100 end,
    GetDamage = function(_, t) return t == DefenseTypes.DISTRICT_GARRISON and 50 or 0 end,
}
city = {
    GetX = function() return 38 end, GetY = function() return 8 end,
    GetName = function() return "SAMARKAND" end,
    GetDistricts = function() return {Members = function() return ipairs({garrison}) end} end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op)
        if op == "ra" then return CAN_RANGE end
        if op == "aa" then return AIR_OK end
        return true
    end,
    GetMoveToPath = function() return {} end,
    RequestOperation = function(_, op)
        REQ[#REQ + 1] = op
        if op == "mv" then POS.x, POS.y = 37, 8 end
    end,
}
local function plotAt(x, y)
    local isCity = (x == 38 and y == 8)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsCity = function() return isCity end,
        GetOwner = function() return isCity and 2 or -1 end,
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
        if x ~= 38 or y ~= 8 then return nil end
        return {Units = function()
            local done = false
            return function()
                if done then return nil end
                done = true
                return gatling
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
    attacker: int,
    start: tuple[int, int],
    *,
    can_range: bool = False,
    air_ok: bool = False,
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATTACKER_TYPE = attacker
    g.START_X, g.START_Y = start
    g.CAN_RANGE = can_range
    g.AIR_OK = air_ok
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_attack_unit(1, 38, 8))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_biplane_strike_on_a_garrisoned_city_names_the_city() -> None:
    lines, requests = _run(BIPLANE, (36, 8), air_ok=True)
    assert requests == ["aa"]
    attack = next(l for l in lines if l.startswith("OK:AIR_ATTACK"))
    assert attack.startswith(
        "OK:AIR_ATTACK|target:CITY_CENTER (SAMARKAND) at (38,8)|pre_hp:150/200|"
    )
    assert "UNIT_DLV_GATLING_GUN" not in attack
    assert attack.endswith("|city_owner:2")


def test_ranged_strike_on_a_garrisoned_city_names_the_city() -> None:
    lines, requests = _run(ARCHER, (36, 8), can_range=True)
    assert requests == ["ra"]
    attack = next(l for l in lines if l.startswith("OK:RANGE_ATTACK"))
    assert attack.startswith(
        "OK:RANGE_ATTACK|target:CITY_CENTER (SAMARKAND) at (38,8)|pre_hp:150/200|"
    )
    assert attack.endswith("|city_owner:2")


def test_melee_attack_on_the_garrisoned_city_still_names_the_unit() -> None:
    lines, requests = _run(WARRIOR, (37, 8))
    assert requests == ["mv"]
    attack = next(l for l in lines if l.startswith("OK:MELEE_ATTACK"))
    assert attack.startswith("OK:MELEE_ATTACK|target:UNIT_DLV_GATLING_GUN at (38,8)")


class _Conn:
    """Scripted game: no estimate, the air strike line, then a followup showing the city and its garrison unit."""

    def __init__(self, attack_line: str, followup: list[str]):
        self.attack_line = attack_line
        self.followup = followup

    async def execute_write(self, lua: str, timeout: float = 5.0):
        if "ESTIMATE|" in lua:
            return []
        if "ATTACKER|" in lua:
            return self.followup
        return [self.attack_line]


def test_post_combat_line_describes_the_city_not_the_garrison_unit(monkeypatch) -> None:
    async def no_popup(*a, **k):
        return ""

    followup = [
        "ATTACKER|100/100|36,8",
        "UNIT|UNIT_DLV_GATLING_GUN|42/100|owner:2",
        "CITY_OWNER|2",
        "CITY_DEF|wall:0/100|garrison:100/200",
    ]
    gs = GameState(
        _Conn(
            "OK:AIR_ATTACK|target:CITY_CENTER (SAMARKAND) at (38,8)|pre_hp:150/200"
            "|bomber HP:100|range:4 dist:2|from:36,8|city_owner:2",
            followup,
        )
    )  # type: ignore[arg-type]
    gs._local_player_id = 0
    monkeypatch.setattr(gs, "dismiss_popup", no_popup)
    out = asyncio.run(gs.attack_unit(1, 38, 8))
    assert "damage dealt:50" in out
    assert "Post-combat: Walls 0/100, City garrison 100/200" in out
    assert "UNIT_DLV_GATLING_GUN" not in out
