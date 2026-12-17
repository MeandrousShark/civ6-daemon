"""A blocked move into city-state land never claims suzerainty is needed when we are the suzerain."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402
from test_move_blocked_reason import FAKE, WARRIOR  # noqa: E402

# Players[2] is the city-state; give it an influence object with a settable suzerain
INFLUENCE = r"""
Players[2].GetInfluence = function()
    return {GetSuzerain = function() return SUZERAIN end}
end
"""


def _lines(code: str, suzerain: int, with_influence: bool = True) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.UNIT_TYPE = WARRIOR
    g.IS_CITY = False
    g.OWNER = 2
    g.MAJOR = False
    g.AT_WAR = False
    g.SUZERAIN = suzerain
    lua.execute(FAKE)
    if with_influence:
        lua.execute(INFLUENCE)
    lua.execute(code)
    return lines


def _diagnose(suzerain: int, with_influence: bool = True) -> str:
    return lq.parse_blocked_diagnostic(
        _lines(
            lq.build_unit_position_query(7, move_target_x=6, move_target_y=4),
            suzerain,
            with_influence,
        )
    )


def test_suzerain_is_not_told_to_get_suzerainty() -> None:
    reason = _diagnose(suzerain=0)
    assert "need suzerainty" not in reason
    assert "need Open Borders" not in reason
    assert "we are its suzerain" in reason
    assert "city-state territory (Macedon)" in reason


def test_someone_elses_suzerainty_keeps_the_border_hint() -> None:
    assert (
        _diagnose(suzerain=5)
        == "city-state territory (Macedon) - need suzerainty or Open Borders"
    )


def test_unreadable_influence_keeps_the_border_hint() -> None:
    assert "need suzerainty or Open Borders" in _diagnose(0, with_influence=False)


def test_suzerain_check_query_reports_the_owner_civ() -> None:
    code = lq.build_suzerain_check_query(6, 4)
    assert lq.parse_suzerain_check(_lines(code, suzerain=0)) == "Macedon"
    assert lq.parse_suzerain_check(_lines(code, suzerain=5)) is None
    assert lq.parse_suzerain_check(_lines(code, 0, with_influence=False)) is None


class DiagConn:
    """GameCore diagnostic cannot see influence; the InGame recheck can."""

    def __init__(self, suzerain: int):
        self.suzerain = suzerain

    async def execute_write(self, lua: str, timeout: float = 5.0):
        if "MOVE_TO" in lua:
            return ["ERR:BLOCKED|No path to (6,4) this turn. No order was given."]
        return _lines(lua, self.suzerain)

    async def execute_read(self, lua: str, timeout: float = 5.0):
        return _lines(lua, self.suzerain, with_influence=False)


def test_move_result_drops_the_suzerainty_claim_for_our_own_city_state() -> None:
    out = asyncio.run(GameState(DiagConn(0)).move_unit(7, 6, 4))  # type: ignore[arg-type]
    assert "need suzerainty" not in out
    assert "we are its suzerain" in out
    assert "Unit keeps its moves" in out


def test_move_result_keeps_the_hint_for_a_foreign_city_state() -> None:
    out = asyncio.run(GameState(DiagConn(5)).move_unit(7, 6, 4))  # type: ignore[arg-type]
    assert "need suzerainty or Open Borders" in out
