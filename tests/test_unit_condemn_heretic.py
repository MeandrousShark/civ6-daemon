"""unit_action condemn_heretic: a military unit on the tile condemns the rival religious unit there, then the tool checks it is gone."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"},
        [1] = {UnitType = "UNIT_APOSTLE", Combat = 0, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_CIVILIAN", ReligiousStrength = 110},
    },
}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
UnitCommandTypes = {PARAM_X = "px", PARAM_Y = "py", CONDEMN_HERETIC = "condemn"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
local function mkUnit(owner, t, x, y, id)
    local u = {}
    u.GetOwner = function() return owner end
    u.GetType = function() return t end
    u.GetX = function() return x end
    u.GetY = function() return y end
    u.GetID = function() return id end
    u.GetName = function() return "Apostle" end
    u.GetComponentID = function() return id end
    u.GetReligionType = function() return -1 end
    u.GetMovesRemaining = function() return 2 end
    u.GetMaxDamage = function() return 100 end
    u.GetDamage = function() return 0 end
    return u
end
local ME = mkUnit(0, 0, UNIT_X, UNIT_Y, 11)
local HERETIC = mkUnit(2, 1, 46, 25, 77)
local function listOf(items)
    return {Members = function()
        local i = 0
        return function()
            i = i + 1
            if items[i] then return i, items[i] end
            return nil
        end
    end, FindID = function(_, id)
        for _, u in ipairs(items) do if u:GetID() == id then return u end end
        return nil
    end}
end
local alive = true
local function heretics() if alive then return {HERETIC} end return {} end
Players = {}
for pid = 0, 63 do
    Players[pid] = {
        IsAlive = function() return pid == 0 or pid == 2 end,
        GetUnits = function()
            if pid == 0 then return listOf({ME}) end
            if pid == 2 then return listOf(heretics()) end
            return listOf({})
        end,
        GetDiplomacy = function() return {IsAtWarWith = function() return false end} end,
    }
end
UnitManager = {
    GetUnit = function() return ME end,
    CanStartCommand = function(_, cmd, params, test)
        return CAN_CONDEMN, nil
    end,
    RequestCommand = function(_, cmd, params)
        REQ[#REQ + 1] = cmd
        if REMOVE_ON_ORDER then alive = false end
    end,
}
Map = {
    GetPlotDistance = function(x1, y1, x2, y2) return math.max(math.abs(x1 - x2), math.abs(y1 - y2)) end,
    GetUnitsAt = function() return nil end,
}
"""


def _run(
    *,
    unit_xy: tuple[int, int] = (46, 25),
    moves: int = 2,
    can: bool = True,
    remove: bool = True,
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.UNIT_X, g.UNIT_Y = unit_xy
    g.CAN_CONDEMN = can
    g.REMOVE_ON_ORDER = remove
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_condemn_heretic(7, 46, 25))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_unit_on_the_tile_condemns_the_rival_religious_unit() -> None:
    lines, requests = _run(unit_xy=(46, 25))
    assert requests == ["condemn"]
    assert "OK:CONDEMN_SENT|UNIT_WARRIOR|Apostle|UNIT_APOSTLE|2|77" in lines


def test_unit_elsewhere_is_told_to_move_onto_the_tile_first() -> None:
    lines, requests = _run(unit_xy=(45, 25))
    assert requests == []
    assert (
        "ERR:NOT_ON_TILE|UNIT_WARRIOR is at (45,25), not on (46,25). Move it onto the target tile first, then condemn."
    ) in lines


def test_no_rival_religious_unit_on_the_tile_is_refused() -> None:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.UNIT_X, g.UNIT_Y = 46, 25
    g.CAN_CONDEMN = True
    g.REMOVE_ON_ORDER = False
    lua.execute("REQ = {}")
    lua.execute(
        FAKE.replace(
            "local function heretics() if alive then return {HERETIC} end return {} end",
            "local function heretics() return {} end",
        )
    )
    lua.execute(lq.build_condemn_heretic(7, 46, 25))
    assert any(
        l.startswith("ERR:NO_TARGET|No rival religious unit on (46,25)") for l in lines
    )


def test_game_refusal_is_passed_on_and_nothing_is_ordered() -> None:
    lines, requests = _run(can=False)
    assert requests == []
    assert any(
        l.startswith(
            "ERR:CANNOT_CONDEMN|UNIT_WARRIOR cannot condemn UNIT_APOSTLE at (46,25)"
        )
        for l in lines
    )


def test_no_moves_is_refused() -> None:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.UNIT_X, g.UNIT_Y = 46, 25
    g.CAN_CONDEMN = True
    g.REMOVE_ON_ORDER = False
    lua.execute("REQ = {}")
    lua.execute(
        FAKE.replace(
            "GetMovesRemaining = function() return 2 end",
            "GetMovesRemaining = function() return 0 end",
        )
    )
    lua.execute(lq.build_condemn_heretic(7, 46, 25))
    assert any(l.startswith("ERR:NO_MOVES|") for l in lines)
    assert len(lua.globals().REQ) == 0


class _CondemnConn:
    def __init__(self, reply: list[str], states: list[list[str]]) -> None:
        self.reply = reply
        self.states = list(states)
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0):
        self.writes.append(lua)
        if "FindID" in lua:
            return self.states.pop(0) if self.states else ["CONDEMN_STATE|1"]
        return self.reply


SENT = ["OK:CONDEMN_SENT|UNIT_WARRIOR|Apostle|UNIT_APOSTLE|2|77"]


def test_condemned_unit_gone_after_readback_is_reported_as_condemned() -> None:
    conn = _CondemnConn(SENT, [["CONDEMN_STATE|0"]])
    result = asyncio.run(GameState(conn).condemn_heretic(7, 46, 25))  # type: ignore[arg-type]
    assert result == (
        "CONDEMNED: UNIT_WARRIOR condemned Apostle (UNIT_APOSTLE, owner 2) at (46,25); the religious unit is gone."
    )


def test_unit_still_there_after_the_readback_window_is_not_called_dead() -> None:
    conn = _CondemnConn(SENT, [])
    result = asyncio.run(GameState(conn).condemn_heretic(7, 46, 25))  # type: ignore[arg-type]
    assert result.startswith(
        "CONDEMN ACCEPTED BUT UNIT_APOSTLE still on (46,25) after ~1s"
    )
    assert "CONDEMNED" not in result


def test_refused_condemn_passes_the_reason_through() -> None:
    conn = _CondemnConn(
        ["ERR:NO_TARGET|No rival religious unit on (46,25) to condemn."], []
    )
    result = asyncio.run(GameState(conn).condemn_heretic(7, 46, 25))  # type: ignore[arg-type]
    assert result == "Error: NO_TARGET|No rival religious unit on (46,25) to condemn."
    assert not any("FindID" in w for w in conn.writes)
