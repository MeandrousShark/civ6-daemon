"""A civilian of a civ we are at peace with on an at-war enemy city tile does not hide the city from an attack."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402
from test_attack_empty_city import FAKE as CITY_FAKE  # noqa: E402

MAN_AT_ARMS, ARCHER, BUILDER, BIPLANE = 0, 1, 2, 3
NEUTRAL = 5

EXTRA = r"""
GameInfo.Units[2] = {UnitType = "UNIT_BUILDER", Combat = 0, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = false}
GameInfo.Units[3] = {UnitType = "UNIT_BIPLANE", Combat = 80, RangedCombat = 75, Range = 4, Domain = "DOMAIN_AIR", ZoneOfControl = false}
GameInfo.Districts[5] = {DistrictType = "DISTRICT_CITY_CENTER", Index = 5}
city.GetOwner = function() return CITY_OWNER end
garrison.GetX = function() return 6 end
garrison.GetY = function() return 4 end
Cities = {GetPlotPurchaseCity = function(plot)
    if plot:GetX() == 6 and plot:GetY() == 4 then return city end
    return nil
end}
local basePlot = Map.GetPlot
Map.GetPlot = function(x, y)
    local p = basePlot(x, y)
    p.GetDistrictType = function() return (x == 6 and y == 4) and 5 or -1 end
    return p
end
Players[0].GetDiplomacy = function() return {IsAtWarWith = function(_, o) return WAR_WITH[o] == true end} end
local builder = {
    GetX = function() return BUILDER_X end, GetY = function() return BUILDER_Y end,
    GetOwner = function() return NEUTRAL end, GetType = function() return BUILDER_TYPE end,
    GetID = function() return 77 end, GetComponentID = function() return 7777 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
}
Players[NEUTRAL] = {GetUnits = function() return {Members = function() return ipairs({builder}) end} end}
Map.GetUnitsAt = function(x, y)
    if x ~= BUILDER_X or y ~= BUILDER_Y then return nil end
    return {Units = function()
        local done = false
        return function()
            if done then return nil end
            done = true
            return builder
        end
    end}
end
local canOperate = UnitManager.CanStartOperation
UnitManager.CanStartOperation = function(u, op, a, p)
    if op == "aa" then return AIR_OK end
    return canOperate(u, op, a, p)
end
"""


def _run(
    attacker: int,
    start: tuple[int, int],
    target: tuple[int, int] = (6, 4),
    *,
    builder: tuple[int, int] = (6, 4),
    at_war: bool = True,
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
    g.CITY_OWNER = 2
    g.GARRISON_DMG = 50
    g.MOVES = 2
    g.BUILDER_X, g.BUILDER_Y = builder
    g.BUILDER_TYPE = BUILDER
    g.NEUTRAL = NEUTRAL
    lua.execute(f"REQ = {{}}; PATHS = {{}}; WAR_WITH = {{[2] = {str(at_war).lower()}}}")
    lua.execute(CITY_FAKE + EXTRA)
    lua.execute(lq.build_attack_unit(1, target[0], target[1]))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_melee_attack_on_an_at_war_city_with_a_neutral_builder_names_the_city() -> None:
    lines, requests = _run(MAN_AT_ARMS, (5, 4))
    assert requests == ["mv@6,4:1"]
    attack = next(l for l in lines if l.startswith("OK:MELEE_ATTACK"))
    assert attack.startswith("OK:MELEE_ATTACK|target:CITY_CENTER (TARSUS) at (6,4)")
    assert "|enemy HP:150 -> ?/200" in attack
    assert attack.endswith("|city_owner:2")


def test_ranged_attack_on_an_at_war_city_with_a_neutral_builder_names_the_city() -> None:
    lines, requests = _run(ARCHER, (4, 4), can_range=True)
    assert requests == ["ra@6,4:nil"]
    attack = next(l for l in lines if l.startswith("OK:RANGE_ATTACK"))
    assert "target:CITY_CENTER (TARSUS) at (6,4)|pre_hp:150/200" in attack
    assert attack.endswith("|city_owner:2")


def test_air_strike_on_an_at_war_city_with_a_neutral_builder_names_the_city() -> None:
    lines, requests = _run(BIPLANE, (5, 4), air_ok=True)
    assert requests == ["aa@6,4:nil"]
    attack = next(l for l in lines if l.startswith("OK:AIR_ATTACK"))
    assert "target:CITY_CENTER (TARSUS) at (6,4)|pre_hp:150/200" in attack
    assert attack.endswith("|city_owner:2")


@pytest.mark.parametrize(
    "attacker, start, can_range",
    [(MAN_AT_ARMS, (5, 4), False), (ARCHER, (5, 4), True)],
    ids=["melee", "ranged"],
)
def test_neutral_builder_on_a_plain_tile_is_still_not_at_war(
    attacker: int, start: tuple[int, int], can_range: bool
) -> None:
    lines, requests = _run(
        attacker, start, target=(7, 4), builder=(7, 4), can_range=can_range
    )
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_AT_WAR|Cannot attack UNIT_BUILDER") for l in lines
    ), lines


@pytest.mark.parametrize(
    "attacker, start, can_range",
    [(MAN_AT_ARMS, (5, 4), False), (ARCHER, (4, 4), True)],
    ids=["melee", "ranged"],
)
def test_neutral_builder_in_a_city_we_are_at_peace_with_is_still_not_at_war(
    attacker: int, start: tuple[int, int], can_range: bool
) -> None:
    lines, requests = _run(attacker, start, at_war=False, can_range=can_range)
    assert requests == []
    assert any(
        l.startswith("ERR:NOT_AT_WAR|Cannot attack UNIT_BUILDER") for l in lines
    ), lines


class _Conn:
    """Scripted game: the melee strike line, then a followup listing the builder on the city tile."""

    def __init__(self, attack_line: str, followup: list[str]):
        self.attack_line = attack_line
        self.followup = followup

    async def execute_write(self, lua: str, timeout: float = 5.0):
        if "ESTIMATE|" in lua:
            return []
        if "ATTACKER|" in lua:
            return self.followup
        return [self.attack_line]


def test_post_combat_line_describes_the_city_not_the_neutral_builder(monkeypatch) -> None:
    async def no_popup(*a, **k):
        return ""

    followup = [
        "ATTACKER|100/100|5,4",
        "UNIT|UNIT_BUILDER|100/100|owner:5",
        "CITY_OWNER|2",
        "CITY_DEF|wall:0/100|garrison:100/200",
    ]
    gs = GameState(
        _Conn(
            "OK:MELEE_ATTACK|target:CITY_CENTER (TARSUS) at (6,4)|enemy HP:150 -> ?/200"
            "|your HP:100 -> ? CS:45|from:5,4|city_owner:2",
            followup,
        )
    )  # type: ignore[arg-type]
    gs._local_player_id = 0
    monkeypatch.setattr(gs, "dismiss_popup", no_popup)
    out = asyncio.run(gs.attack_unit(1, 6, 4))
    assert "damage dealt:50" in out
    assert "Post-combat: Walls 0/100, City garrison 100/200" in out
    assert "UNIT_BUILDER" not in out
