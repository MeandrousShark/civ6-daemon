"""Attack estimate against an enemy city: the attack fights the city (walls, then garrison), not the unit inside it."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402
from civ_mcp.narrate import narrate_city_combat_estimate  # noqa: E402

MAN_AT_ARMS, RAM, ARCHER, CATAPULT, TOWER = 0, 1, 2, 3, 4

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_MAN_AT_ARMS", Combat = 45, RangedCombat = 0, Domain = "DOMAIN_LAND"},
        [1] = {UnitType = "UNIT_BATTERING_RAM", Combat = 40, RangedCombat = 0, Domain = "DOMAIN_LAND"},
        [2] = {UnitType = "UNIT_ARCHER", Combat = 15, RangedCombat = 25, Domain = "DOMAIN_LAND"},
        [3] = {UnitType = "UNIT_CATAPULT", Combat = 25, RangedCombat = 0, Bombard = 35, Domain = "DOMAIN_LAND"},
        [4] = {UnitType = "UNIT_SIEGE_TOWER", Combat = 30, RangedCombat = 0, Domain = "DOMAIN_LAND"},
        [9] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Domain = "DOMAIN_LAND"},
    },
    Districts = {DISTRICT_CITY_CENTER = {Index = 5}, [5] = {DistrictType = "DISTRICT_CITY_CENTER"}},
    Features = {},
    Civics = {},
}
DirectionTypes = {NUM_DIRECTION_TYPES = 6}
DefenseTypes = {DISTRICT_OUTER = "outer", DISTRICT_GARRISON = "garrison"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
Players = {[0] = {
    GetDiplomacy = function() return {IsAtWarWith = function() return true end} end,
    GetCulture = function() return {HasCivic = function() return false end} end,
}, [2] = {GetCulture = function() return {HasCivic = function() return false end} end}}

local function mkUnit(owner, utype, x, y)
    return {
        GetOwner = function() return owner end,
        GetType = function() return utype end,
        GetX = function() return x end, GetY = function() return y end,
        GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
        GetFortifyTurns = function() return 0 end,
        GetComponentID = function() return 7 end,
        GetExperience = function() return {HasPromotion = function() return false end} end,
    }
end
local att = mkUnit(0, ATT_TYPE, 10, 10)
local garrison = mkUnit(2, 9, 11, 10)
local ram = mkUnit(0, RAM_TYPE, 10, 11)
UnitManager = {GetUnit = function() return att end}

local district = {
    GetType = function() return 5 end,
    GetX = function() return 11 end, GetY = function() return 10 end,
    GetMaxDamage = function(_, t) return t == "outer" and WALLS_MAX or 200 end,
    GetDamage = function(_, t) return t == "outer" and (WALLS_MAX - WALLS_HP) or 0 end,
    GetDefenseStrength = function() return 37 end,
}
local city = {
    GetOwner = function() return 2 end,
    GetName = function() return "Madrid" end,
    GetDistricts = function() return {Members = function() return ipairs({district}) end} end,
}
Cities = {GetPlotPurchaseCity = function() return city end}

local function plotAt(x, y)
    local isCity = x == 11 and y == 10
    return {
        GetX = function() return x end, GetY = function() return y end,
        IsHills = function() return false end,
        IsWater = function() return false end,
        GetFeatureType = function() return -1 end,
        IsRiverCrossingToPlot = function() return false end,
        GetDistrictType = function() return isCity and 5 or -1 end,
        GetOwner = function() return isCity and 2 or -1 end,
    }
end
Map = {
    GetPlotDistance = function(x1, y1, x2, y2) return math.max(math.abs(x1 - x2), math.abs(y1 - y2)) end,
    GetPlot = plotAt,
    GetAdjacentPlot = function(x, y, d)
        local dx = {1, 0, -1, -1, 0, 1}
        local dy = {0, 1, 1, 0, -1, -1}
        return plotAt(x + dx[d + 1], y + dy[d + 1])
    end,
    GetUnitsAt = function(x, y)
        local list = {}
        if x == 11 and y == 10 then list = {garrison} end
        if RAM_ADJ and x == 10 and y == 11 then list = {ram} end
        if RAM_SAME and x == 10 and y == 10 then list = {att, ram} end
        return {Units = function()
            local i = 0
            return function() i = i + 1; return list[i] end
        end}
    end,
}
"""


def _lines(
    att_type: int = MAN_AT_ARMS,
    *,
    walls: tuple[int, int] = (100, 100),
    adjacent: int | None = None,
    same_tile: bool = False,
) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    out: list[str] = []
    g = lua.globals()
    g.print = lambda *v: out.append("\t".join(str(x) for x in v))
    g.ATT_TYPE = att_type
    g.RAM_TYPE = RAM if adjacent is None else adjacent
    g.RAM_ADJ = adjacent is not None
    g.RAM_SAME = same_tile
    g.WALLS_HP, g.WALLS_MAX = walls
    lua.execute(FAKE)
    lua.execute(lq.build_combat_estimate_query(1, 11, 10))
    return out


def _text(att_type: int = MAN_AT_ARMS, **kw) -> str:
    est = lq.parse_city_combat_estimate(_lines(att_type, **kw))
    assert est is not None
    return narrate_city_combat_estimate(est)


def test_city_target_reports_the_city_not_the_garrison_unit() -> None:
    lines = _lines()
    assert (
        lines[0]
        == "CITY_ESTIMATE|UNIT_MAN_AT_ARMS|DISTRICT_CITY_CENTER|Madrid|45|0|0|0|0|0|37|100|100|200|200|100"
    )
    assert not any(l.startswith("ESTIMATE|") for l in lines)
    text = _text()
    assert (
        "UNIT_MAN_AT_ARMS (CS:45, HP:100) vs CITY Madrid: def 37, walls 100/100, garrison 200/200"
        in text
    )
    assert "UNIT_WARRIOR" not in text
    assert "Engine sim:" not in text


def test_melee_against_walls_deals_a_fraction_to_the_walls() -> None:
    text = _text()
    assert "walls up: melee deals ~15% to walls (no ram adjacent)" in text
    assert "Est damage to walls:" in text
    assert "garrison untouched while walls hold" in text
    assert "Est damage to attacker:" in text


def test_melee_without_walls_hits_the_garrison() -> None:
    text = _text(walls=(0, 0))
    assert "walls 0/0" in text
    assert "no walls up: damage goes to the garrison" in text
    assert "Est damage to garrison:" in text
    assert "Est damage to walls" not in text


def test_adjacent_ram_gives_melee_full_wall_damage() -> None:
    lines = _lines(adjacent=RAM)
    assert lines[0].split("|")[8] == "1"
    text = _text(adjacent=RAM)
    assert "walls up: ram adjacent, melee deals full damage to walls" in text
    full = int(
        text.split("Est damage to walls: ~")[1].split()[0].split("(")[0].rstrip(";")
    )
    plain = int(
        _text().split("Est damage to walls: ~")[1].split()[0].split("(")[0].rstrip(";")
    )
    assert full > plain


def test_ram_stacked_on_the_attackers_own_tile_counts() -> None:
    lines = _lines(same_tile=True)
    assert lines[0].split("|")[8] == "1"
    text = _text(same_tile=True)
    assert "walls up: ram adjacent, melee deals full damage to walls" in text
    assert "no ram adjacent" not in text


def test_adjacent_siege_tower_bypasses_the_walls() -> None:
    lines = _lines(adjacent=TOWER)
    assert lines[0].split("|")[9] == "1"
    text = _text(adjacent=TOWER)
    assert (
        "siege tower adjacent, melee bypasses the walls and hits the garrison" in text
    )
    assert "Est damage to garrison:" in text


def test_siege_unit_deals_full_wall_damage_and_takes_no_return_damage() -> None:
    text = _text(CATAPULT)
    assert "walls up: siege deals full damage to walls" in text
    assert "Est damage to attacker" not in text


def test_land_ranged_unit_deals_half_to_walls_with_a_strength_penalty() -> None:
    lines = _lines(ARCHER)
    assert lines[0].startswith(
        "CITY_ESTIMATE|UNIT_ARCHER|DISTRICT_CITY_CENTER|Madrid|25|1|0|0|"
    )
    text = _text(ARCHER)
    assert "walls up: land ranged deals ~50% to walls (and -17 RS)" in text
    assert "Est damage to attacker" not in text


def test_a_unit_in_the_open_still_gets_the_per_unit_estimate() -> None:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    out: list[str] = []
    g = lua.globals()
    g.print = lambda *v: out.append("\t".join(str(x) for x in v))
    g.ATT_TYPE, g.RAM_TYPE, g.RAM_ADJ, g.RAM_SAME, g.WALLS_HP, g.WALLS_MAX = (
        MAN_AT_ARMS,
        RAM,
        False,
        False,
        0,
        0,
    )
    lua.execute(FAKE)
    lua.execute("Cities.GetPlotPurchaseCity = function() return nil end")
    lua.execute(lq.build_combat_estimate_query(1, 11, 10))
    assert any(l.startswith("ESTIMATE|UNIT_MAN_AT_ARMS|UNIT_WARRIOR|") for l in out)
    assert lq.parse_city_combat_estimate(out) is None


def test_bad_city_line_is_ignored() -> None:
    assert lq.parse_city_combat_estimate(["CITY_ESTIMATE|too|short"]) is None
    assert lq.parse_city_combat_estimate([]) is None


class _Conn:
    def __init__(self, est_lines: list[str]) -> None:
        self.est_lines = est_lines

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        if "CITY_ESTIMATE" in lua or "ESTIMATE|" in lua:
            return self.est_lines
        return [
            "OK:ATTACK_PREVIEW|MELEE_ATTACK|target:CITY_CENTER (Madrid) at (11,10)|enemy HP:200/200|your HP:100|from:10,10|city_owner:2"
        ]


def test_preview_text_carries_the_city_estimate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gs = GameState(_Conn(_lines()))  # type: ignore[arg-type]
    gs._local_player_id = 0

    async def fake_dismiss(*a, **k):
        return ""

    monkeypatch.setattr(gs, "dismiss_popup", fake_dismiss)
    out = asyncio.run(gs.attack_unit(1, 11, 10, preview=True))
    assert "vs CITY Madrid: def 37, walls 100/100, garrison 200/200" in out
    assert "walls up: melee deals ~15% to walls (no ram adjacent)" in out
    assert out.rstrip().endswith("PREVIEW|no attack made")
