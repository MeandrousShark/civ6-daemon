"""remove_heresy (Inquisitor) and launch_inquisition (Apostle) unit actions."""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.lua as lq
from civ_mcp.game_state import GameState

lupa = pytest.importorskip("lupa.lua51")

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
Locale = {Lookup = function(s) return s end}
GameInfo = {
    Units = {[7] = {UnitType = UNIT_TYPE, SpreadCharges = 3}},
    UnitOperations = {
        UNITOPERATION_REMOVE_HERESY = {Hash = 11},
        UNITOPERATION_LAUNCH_INQUISITION = {Hash = 12},
    },
    Religions = {[0] = {Name = "Judaism"}, [1] = {Name = "Christianity"}},
}
REQUESTS = {}
UNIT = {
    GetX = function() return 3 end, GetY = function() return 4 end,
    GetType = function() return 7 end,
    GetSpreadCharges = function() return CHARGES end,
    GetMovesRemaining = function() return MOVES end,
    GetName = function() return "Unit" end,
}
UnitManager = {
    GetUnit = function() return UNIT end,
    CanStartOperation = function(_, h, _, p) OPCHECK = {h, p}; return CAN end,
    RequestOperation = function(_, h, p) REQUESTS[#REQUESTS + 1] = h end,
}
CITY = {
    GetName = function() return "Delhi" end,
    GetReligion = function() return {GetReligionsInCity = function()
        return {{Religion = 1, Followers = 5}, {Religion = 0, Followers = 2}, {Religion = -1, Followers = 9}}
    end} end,
}
Cities = {GetCityInPlot = function(x, y) if x == CITY_X then return CITY end end}
Map = {GetAdjacentPlot = function(x, y, d)
    return {GetX = function() return x + 1 end, GetY = function() return y end}
end}
"""


def _run(builder, *, unit="UNIT_INQUISITOR", can=True, moves=2, charges=3, city_x=3):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(
        f'UNIT_TYPE = "{unit}" CAN = {str(can).lower()} MOVES = {moves} CHARGES = {charges} CITY_X = {city_x}'
    )
    lua.execute(FAKE)
    lua.execute(builder)
    req = lua.globals().REQUESTS
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_remove_heresy_uses_the_unit_operation_hash_and_reports_counts() -> None:
    lines, req = _run(lq.build_remove_heresy(0))
    assert req == [11]
    assert lines[0] == "OK:HERESY_REMOVAL|Unit|Delhi|Christianity:5,Judaism:2|3|4"


def test_remove_heresy_finds_a_city_next_to_the_unit() -> None:
    lines, _ = _run(lq.build_remove_heresy(0), city_x=4)
    assert "|Delhi|" in lines[0]


def test_remove_heresy_refused_by_the_engine_sends_nothing() -> None:
    lines, req = _run(lq.build_remove_heresy(0), can=False)
    assert req == [] and lines[0].startswith("ERR:CANNOT_REMOVE_HERESY|")


def test_remove_heresy_needs_moves() -> None:
    lines, req = _run(lq.build_remove_heresy(0), moves=0)
    assert req == [] and lines[0].startswith("ERR:NO_MOVES|")


def test_launch_inquisition_with_a_fresh_apostle() -> None:
    lines, req = _run(lq.build_launch_inquisition(0), unit="UNIT_APOSTLE")
    assert req == [12]
    assert lines[0].startswith("OK:INQUISITION_LAUNCHED|") and "consumed" in lines[0]


def test_launch_inquisition_refuses_a_used_apostle() -> None:
    lines, req = _run(lq.build_launch_inquisition(0), unit="UNIT_APOSTLE", charges=2)
    assert req == []
    assert lines[0].startswith("ERR:NOT_FRESH|") and "used 1 of its 3" in lines[0]


def test_launch_inquisition_is_apostle_only() -> None:
    lines, req = _run(lq.build_launch_inquisition(0), unit="UNIT_MISSIONARY")
    assert req == [] and lines[0].startswith("ERR:CANNOT_LAUNCH_INQUISITION|")


def test_launch_inquisition_refused_by_the_engine() -> None:
    lines, req = _run(lq.build_launch_inquisition(0), unit="UNIT_APOSTLE", can=False)
    assert req == [] and lines[0].startswith("ERR:CANNOT_LAUNCH_INQUISITION|")


class _Conn:
    async def execute_write(self, lua, timeout=5.0):
        if "HERESY_REMOVAL" in lua:
            return [
                "OK:HERESY_REMOVAL|Unit|Delhi|Christianity:5,Judaism:2|3|4",
                "---END---",
            ]
        return ["CITYREL|Delhi|Christianity:5", "---END---"]


def test_game_state_reports_before_and_after(monkeypatch) -> None:
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    monkeypatch.setattr(lq, "build_remove_heresy", lambda *a: "HERESY_REMOVAL")
    monkeypatch.setattr(lq, "build_city_religion_counts", lambda *a: "after")
    out = asyncio.run(GameState(_Conn()).remove_heresy(1))  # type: ignore[arg-type]
    assert "removed heresy in Delhi" in out
    assert "before: Christianity:5,Judaism:2" in out and "After: Christianity:5" in out
