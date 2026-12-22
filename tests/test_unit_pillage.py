"""unit_action pillage: orders the pillage on the unit's tile and reads it back (the T38 Holy Site case is accepted but not pillaged)."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {[0] = {UnitType = "UNIT_TANK", Combat = 85, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"}},
    Improvements = {[7] = {ImprovementType = "IMPROVEMENT_FARM"}},
    Districts = {[9] = {DistrictType = "DISTRICT_HOLY_SITE"}},
}
UnitOperationTypes = {PILLAGE = "pil", PARAM_X = "x", PARAM_Y = "y", MOVE_TO = "mv"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
local unit = {
    GetX = function() return 40 end, GetY = function() return 10 end,
    GetType = function() return 0 end,
    GetMovesRemaining = function() return MOVES end,
    GetMaxDamage = function() return 100 end,
    GetDamage = function() return DAMAGE end,
}
local district = {IsPillaged = function() return DISTRICT_PILLAGED end}
local plot = {
    GetIndex = function() return 1040 end,
    GetImprovementType = function() return IMPROVEMENT end,
    GetDistrictType = function() return DISTRICT end,
    IsImprovementPillaged = function() return IMPROVEMENT_PILLAGED end,
}
local P = {
    GetTechs = function()
        return {GetResearchingTech = function() return 46 end, GetResearchProgress = function() return 120.5 end}
    end,
    GetTreasury = function() return {GetGoldBalance = function() return 500 end} end,
    GetReligion = function() return {GetFaithBalance = function() return 20 end} end,
}
Players = {[0] = P}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op) return op == "pil" and CAN_PILLAGE end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
CityManager = {GetDistrictAt = function() return district end}
Map = {GetPlot = function() return plot end}
"""


def _run(
    *,
    improvement: int = 7,
    district: int = -1,
    moves: int = 4,
    can_pillage: bool = True,
    improvement_pillaged: bool = False,
    district_pillaged: bool = False,
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.IMPROVEMENT = improvement
    g.DISTRICT = district
    g.MOVES = moves
    g.DAMAGE = 0
    g.CAN_PILLAGE = can_pillage
    g.IMPROVEMENT_PILLAGED = improvement_pillaged
    g.DISTRICT_PILLAGED = district_pillaged
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_pillage_unit(7))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_pillage_orders_the_operation_and_reports_the_readings_from_before() -> None:
    lines, requests = _run()
    assert requests == ["pil"]
    sent = lq.parse_pillage_sent(
        next(l for l in lines if l.startswith("OK:PILLAGE_SENT|"))[3:]
    )
    assert sent == {
        "unit": "UNIT_TANK",
        "target": "IMPROVEMENT_FARM",
        "x": 40,
        "y": 10,
        "hp": 100.0,
        "max_hp": 100.0,
        "moves": 4.0,
        "gold": 500.0,
        "faith": 20.0,
        "science": 120.5,
        "imp_pillaged": False,
        "district_pillaged": False,
    }


def test_district_tile_names_the_district_as_the_target() -> None:
    lines, requests = _run(improvement=-1, district=9)
    assert requests == ["pil"]
    assert any(
        l.startswith("OK:PILLAGE_SENT|UNIT_TANK|DISTRICT_HOLY_SITE|40|10|")
        for l in lines
    )


def test_empty_tile_is_refused_without_an_order() -> None:
    lines, requests = _run(improvement=-1, district=-1)
    assert requests == []
    assert (
        "ERR:NOTHING_TO_PILLAGE|UNIT_TANK at (40,10) has no improvement or district to pillage."
    ) in lines


def test_unit_without_moves_is_refused_without_an_order() -> None:
    lines, requests = _run(moves=0)
    assert requests == []
    assert any(l.startswith("ERR:NO_MOVES|") for l in lines)


def test_game_refusal_is_passed_on_with_the_target_named() -> None:
    lines, requests = _run(can_pillage=False)
    assert requests == []
    assert any(
        l.startswith(
            "ERR:CANNOT_PILLAGE|The game refuses to pillage IMPROVEMENT_FARM at (40,10)"
        )
        for l in lines
    )


def test_readback_line_parses_to_flags_hp_moves_and_yields() -> None:
    state = lq.parse_pillage_state(
        ["PILLAGE_STATE|1|1|0|90.00|100.00|2.00|510.00|22.00|130.00"]
    )
    assert state == {
        "alive": True,
        "imp_pillaged": True,
        "district_pillaged": False,
        "hp": 90.0,
        "max_hp": 100.0,
        "moves": 2.0,
        "gold": 510.0,
        "faith": 22.0,
        "science": 130.0,
    }


class _PillageConn:
    """Returns the pillage order's reply, then the readbacks in order."""

    STILL = ["PILLAGE_STATE|1|0|0|100.00|100.00|0.00|500.00|20.00|120.50"]

    def __init__(self, reply: list[str], readbacks: list[list[str]]) -> None:
        self.reply = reply
        self.readbacks = list(readbacks)
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0):
        self.writes.append(lua)
        if "PILLAGE_SENT" in lua:
            return self.reply
        if "PILLAGE_STATE" in lua:
            return self.readbacks.pop(0) if self.readbacks else self.STILL
        return []


SENT = (
    "OK:PILLAGE_SENT|UNIT_TANK|IMPROVEMENT_FARM|40|10|100|100|4|500.00|20.00|120.50|0|0"
)


def test_pillage_that_flips_the_flag_is_reported_with_the_yield_changes() -> None:
    conn = _PillageConn(
        [SENT],
        [["PILLAGE_STATE|1|1|0|100.00|100.00|0.00|510.00|20.00|125.50"]],
    )
    result = asyncio.run(GameState(conn).pillage_unit(7))  # type: ignore[arg-type]
    assert result == (
        "Pillage ordered on IMPROVEMENT_FARM at (40,10). | PILLAGED: improvement. | "
        "HP 100/100 -> 100/100 | moves 4 -> 0 | gold +10.0 | faith +0.0 | science +5.0 (current research)"
    )


def test_order_accepted_but_tile_still_unpillaged_says_so() -> None:
    conn = _PillageConn([SENT], [])
    result = asyncio.run(GameState(conn).pillage_unit(7))  # type: ignore[arg-type]
    assert "ACCEPTED BUT NOT PILLAGED" in result
    assert "| PILLAGED:" not in result


def test_refused_order_returns_the_game_reason_and_no_readback() -> None:
    conn = _PillageConn(
        ["ERR:CANNOT_PILLAGE|The game refuses to pillage IMPROVEMENT_FARM at (40,10)."],
        [],
    )
    result = asyncio.run(GameState(conn).pillage_unit(7))  # type: ignore[arg-type]
    assert (
        result
        == "Error: CANNOT_PILLAGE|The game refuses to pillage IMPROVEMENT_FARM at (40,10)."
    )
    assert not any("PILLAGE_STATE" in w for w in conn.writes)
