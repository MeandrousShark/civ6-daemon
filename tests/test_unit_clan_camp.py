"""unit_action disperse_camp / raid_camp: a military unit on a barbarian camp runs the Barbarian Clans command, then the camp and gold are read back."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {[0] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"}},
    Improvements = {[7] = {ImprovementType = "IMPROVEMENT_FARM"}, [8] = {ImprovementType = "IMPROVEMENT_BARBARIAN_CAMP"}},
}
GameInfo.UnitCommands = {}
local COMMANDS = {UNITCOMMAND_TREAT_WITH_CLAN_DISPERSE = {Hash = 111}, UNITCOMMAND_TREAT_WITH_CLAN_RAID = {Hash = 222}}
for name, row in pairs(COMMANDS) do
    if MODE_ON then GameInfo.UnitCommands[name] = row end
end
Locale = {Lookup = function(s) return s end}
local unit = {
    GetX = function() return 40 end,
    GetY = function() return 10 end,
    GetType = function() return 0 end,
    GetMovesRemaining = function() return MOVES end,
}
local plot = {GetImprovementType = function() return IMPROVEMENT end}
Players = {[0] = {GetTreasury = function() return {GetGoldBalance = function() return GOLD end} end}}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartCommand = function() return CAN_COMMAND, nil end,
    RequestCommand = function(_, hash) REQ[#REQ + 1] = hash end,
}
Map = {GetPlot = function() return plot end}
"""


def _run(
    *,
    disperse: bool = True,
    improvement: int = 8,
    moves: int = 2,
    can_command: bool = True,
    mode_on: bool = True,
    gold: float = 500,
) -> tuple[list[str], list[float]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.MODE_ON = mode_on
    g.IMPROVEMENT = improvement
    g.MOVES = moves
    g.CAN_COMMAND = can_command
    g.GOLD = gold
    lua.execute("REQ = {}")
    lua.execute(FAKE)
    lua.execute(lq.build_clan_camp_command(7, disperse))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_disperse_on_a_camp_orders_the_disperse_command_and_reads_the_gold_before() -> (
    None
):
    lines, requests = _run(disperse=True, gold=500)
    assert requests == [111]
    assert "OK:CLAN_SENT|UNIT_WARRIOR|40|10|500.00" in lines


def test_raid_on_a_camp_orders_the_raid_command() -> None:
    lines, requests = _run(disperse=False, gold=500)
    assert requests == [222]
    assert "OK:CLAN_SENT|UNIT_WARRIOR|40|10|500.00" in lines


def test_unit_not_on_a_camp_is_refused_without_an_order() -> None:
    lines, requests = _run(improvement=7)  # a farm, not a camp
    assert requests == []
    assert (
        "ERR:NOT_ON_CAMP|UNIT_WARRIOR at (40,10) is not on a barbarian camp. Move it onto the camp first."
    ) in lines


def test_unit_on_a_tile_with_no_improvement_is_refused_without_an_order() -> None:
    lines, requests = _run(improvement=-1)
    assert requests == []
    assert any(l.startswith("ERR:NOT_ON_CAMP|") for l in lines)


def test_mode_off_is_refused_without_an_order() -> None:
    lines, requests = _run(mode_on=False)
    assert requests == []
    assert any(
        l.startswith("ERR:MODE_OFF|Barbarian Clans mode is not active") for l in lines
    )


def test_zero_moves_is_refused_and_the_message_names_the_moves() -> None:
    lines, requests = _run(moves=0, can_command=False)
    assert requests == []
    assert any(
        l.startswith(
            "ERR:CANNOT_COMMAND|UNIT_WARRIOR cannot disperse the camp at (40,10), moves left 0. "
            "No moves left"
        )
        for l in lines
    )


def test_game_refusal_with_moves_left_names_the_moves_too() -> None:
    lines, requests = _run(moves=2, can_command=False)
    assert requests == []
    assert any(
        l.startswith(
            "ERR:CANNOT_COMMAND|UNIT_WARRIOR cannot disperse the camp at (40,10), moves left 2. "
            "The game refuses it now."
        )
        for l in lines
    )


def test_state_line_parses_to_the_camp_flag_and_gold() -> None:
    assert lq.parse_clan_state(["CLAN_STATE|1|530.00"]) == {"camp": True, "gold": 530.0}
    assert lq.parse_clan_state(["CLAN_STATE|0|512.00"]) == {
        "camp": False,
        "gold": 512.0,
    }
    assert lq.parse_clan_state([]) is None


class _ClanConn:
    """Returns the command's reply, then the readbacks in order (the default repeats once they run out)."""

    def __init__(
        self,
        reply: list[str],
        readbacks: list[list[str]],
        default: list[str] | None = None,
    ) -> None:
        self.reply = reply
        self.readbacks = list(readbacks)
        self.default = default or ["CLAN_STATE|1|500.00"]
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0):
        self.writes.append(lua)
        if "CLAN_SENT" in lua:
            return self.reply
        if "CLAN_STATE" in lua:
            return self.readbacks.pop(0) if self.readbacks else self.default
        return []


SENT = ["OK:CLAN_SENT|UNIT_WARRIOR|40|10|500.00"]


def test_disperse_with_the_camp_gone_is_reported_as_dispersed() -> None:
    conn = _ClanConn(SENT, [["CLAN_STATE|0|512.00"]])
    result = asyncio.run(GameState(conn).treat_clan_camp(7, disperse=True))  # type: ignore[arg-type]
    assert (
        result
        == "UNIT_WARRIOR at (40,10). CAMP DISPERSED. Gold 500.00 -> 512.00 (+12.00)."
    )
    assert "UNITCOMMAND_TREAT_WITH_CLAN_DISPERSE" in conn.writes[0]


def test_disperse_with_the_camp_still_there_is_not_called_dispersed() -> None:
    conn = _ClanConn(SENT, [])
    result = asyncio.run(GameState(conn).treat_clan_camp(7, disperse=True))  # type: ignore[arg-type]
    assert result.startswith(
        "UNIT_WARRIOR at (40,10). ACCEPTED BUT THE CAMP IS STILL THERE after ~1s"
    )
    assert "CAMP DISPERSED." not in result


def test_raid_that_moves_the_gold_is_reported_with_the_change() -> None:
    conn = _ClanConn(SENT, [["CLAN_STATE|1|530.00"]])
    result = asyncio.run(GameState(conn).treat_clan_camp(7, disperse=False))  # type: ignore[arg-type]
    assert (
        result
        == "UNIT_WARRIOR at (40,10). RAIDED, camp still there. Gold 500.00 -> 530.00 (+30.00)."
    )
    assert "UNITCOMMAND_TREAT_WITH_CLAN_RAID" in conn.writes[0]


def test_raid_without_a_gold_change_says_so() -> None:
    conn = _ClanConn(SENT, [])
    result = asyncio.run(GameState(conn).treat_clan_camp(7, disperse=False))  # type: ignore[arg-type]
    assert result == (
        "UNIT_WARRIOR at (40,10). ACCEPTED BUT NO GOLD CHANGE after ~1s (camp still there). "
        "Gold 500.00 -> 500.00 (+0.00)."
    )


def test_unit_action_routes_the_two_camp_actions_to_disperse_and_raid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from civ_mcp import server

    calls: list[tuple[int, bool]] = []

    class _Game:
        async def treat_clan_camp(self, unit_index: int, disperse: bool) -> str:
            calls.append((unit_index, disperse))
            return "ok"

    class _Camera:
        def push(self, x: int, y: int, label: str) -> None:
            pass

    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game())
    monkeypatch.setattr(server, "_get_camera", lambda ctx: _Camera())
    monkeypatch.setattr(server, "_logged", _logged)
    asyncio.run(server.unit_action(None, 65562, "disperse_camp"))
    asyncio.run(server.unit_action(None, 65562, "raid_camp"))
    assert calls == [(26, True), (26, False)]


def test_refused_order_passes_the_reason_through_and_reads_nothing_back() -> None:
    conn = _ClanConn(
        [
            "ERR:NOT_ON_CAMP|UNIT_WARRIOR at (40,10) is not on a barbarian camp. Move it onto the camp first."
        ],
        [],
    )
    result = asyncio.run(GameState(conn).treat_clan_camp(7, disperse=True))  # type: ignore[arg-type]
    assert result == (
        "Error: NOT_ON_CAMP|UNIT_WARRIOR at (40,10) is not on a barbarian camp. Move it onto the camp first."
    )
    assert not any("CLAN_STATE" in w for w in conn.writes)
