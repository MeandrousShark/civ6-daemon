"""A war declaration warns (does not refuse) when the target has defensive pacts."""

from __future__ import annotations

import asyncio

import pytest

from civ_mcp.game_state import GameState
from civ_mcp.lua.diplomacy import build_defensive_pacts_query, parse_defensive_pacts

lupa = pytest.importorskip("lupa.lua51")

FAKE = r"""
Game = {GetLocalPlayer = function() return 0 end}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {
    [2] = {GetCivilizationShortDescription = function() return "Rome" end},
    [4] = {GetCivilizationShortDescription = function() return "Egypt|X" end},
    [5] = {GetCivilizationShortDescription = function() return "Gaul" end},
}
local function major(pacts)
    return {
        IsAlive = function() return true end,
        IsMajor = function() return true end,
        GetDiplomacy = function()
            return {HasDefensivePact = function(_, j) return pacts[j] == true end}
        end,
    }
end
Players = {}
for i = 0, 62 do Players[i] = nil end
Players[0] = major({})
Players[2] = major({})
Players[4] = major({})
Players[3] = major({[2] = true, [4] = true, [0] = true})
Players[5] = major({[2] = true})
"""


def _pacts(target: int) -> list[str]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE)
    lua.execute(build_defensive_pacts_query(target))
    return lines


def test_query_lists_third_party_pacts_and_ours() -> None:
    got = parse_defensive_pacts(_pacts(3))
    assert sorted(got) == [
        (0, "player 0", True),
        (2, "Rome", False),
        (4, "Egypt/X", False),
    ]


def test_query_is_empty_for_a_civ_without_pacts() -> None:
    assert parse_defensive_pacts(_pacts(5)) == [(2, "Rome", False)]
    assert parse_defensive_pacts(_pacts(2)) == []


def test_parser_ignores_other_lines() -> None:
    assert parse_defensive_pacts(["PACT|x|bad|OTHER", "---", "PACT|1|Rome"]) == []


class _Conn:
    def __init__(self, pact_lines: list[str] | Exception) -> None:
        self.pact_lines = pact_lines
        self.calls: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.calls.append(lua)
        if "HasDefensivePact" in lua:
            if isinstance(self.pact_lines, Exception):
                raise self.pact_lines
            return self.pact_lines
        return ["OK:DECLARED|war"]


def _gs(conn: _Conn, monkeypatch) -> GameState:
    gs = GameState(conn)  # type: ignore[arg-type]

    async def _no_cleanup(*_a, **_k):
        return None

    monkeypatch.setattr(gs, "_cleanup_war_diplomacy", _no_cleanup)
    return gs


def _declare(conn: _Conn, monkeypatch, action: str = "DECLARE_SURPRISE_WAR") -> str:
    gs = _gs(conn, monkeypatch)
    return asyncio.run(gs.send_diplomatic_action(3, action))


def test_war_with_third_party_pacts_warns_but_still_declares(monkeypatch) -> None:
    conn = _Conn(["PACT|2|Rome|OTHER", "PACT|4|Egypt/X|OTHER"])
    out = _declare(conn, monkeypatch)
    assert out.startswith("DECLARED|war")
    assert (
        "Warning: player 3 has defensive pacts with Rome, Egypt/X; they may join this war."
        in out
    )
    assert any("RequestSession" in c or "DECLARE" in c for c in conn.calls)


def test_our_own_pact_gets_its_own_warning(monkeypatch) -> None:
    out = _declare(_Conn(["PACT|0|player 0|US"]), monkeypatch)
    assert "we have a defensive pact with player 3" in out
    assert "defensive pacts with" not in out


def test_no_pacts_means_no_warning(monkeypatch) -> None:
    out = _declare(_Conn([]), monkeypatch)
    assert out == "DECLARED|war"


def test_failed_pact_check_does_not_block_the_declaration(monkeypatch) -> None:
    conn = _Conn(RuntimeError("lua gone"))
    out = _declare(conn, monkeypatch)
    assert out == "DECLARED|war"


def test_non_war_actions_do_not_query_pacts(monkeypatch) -> None:
    conn = _Conn(["PACT|2|Rome|OTHER"])
    gs = _gs(conn, monkeypatch)

    async def _no_close(*_a, **_k):
        return None

    monkeypatch.setattr(gs, "_close_diplomacy_view_after", _no_close)
    out = asyncio.run(gs.send_diplomatic_action(3, "DIPLOMATIC_DELEGATION"))
    assert "Warning" not in out
    assert not any("HasDefensivePact" in c for c in conn.calls)
