"""The luxury last-copy guard: propose_trade refuses a send that gives away our last copy.

The check reads our live stock before any session is opened. Test mode only warns.
"""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.lua as lq
from civ_mcp import server
from civ_mcp.game_state import GameState
from ruleset_stubs import GATHERING_STORM, run_lua
from trade_fakes import PROPOSED, TradeConn, response_event

GOLD_10 = {"type": "GOLD", "amount": 10}
WINE = {"type": "RESOURCE", "name": "RESOURCE_WINE", "amount": 1}
IRON = {"type": "RESOURCE", "name": "RESOURCE_IRON", "amount": 1}
WINE_LAST = "LUXCOPY|RESOURCE_WINE|RESOURCECLASS_LUXURY|1"
ACCEPTED = [response_event("ACCEPTED", "AI_ACCEPT_DEAL", PROPOSED)]


class LuxConn(TradeConn):
    """TradeConn that answers the luxury stock read with ``luxury_lines``."""

    def __init__(self, luxury_lines: list[str]) -> None:
        super().__init__()
        self.luxury_lines = luxury_lines

    async def execute_write(self, lua, timeout=5.0):
        if "LUXCOPY|" in lua:
            self.steps.append("luxury")
            return self.luxury_lines
        return await super().execute_write(lua, timeout)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


def _send(conn, offer, request=(GOLD_10,), allow=False) -> str:
    return asyncio.run(
        GameState(conn).propose_trade(
            3, list(offer), list(request), allow_last_copy=allow
        )
    )


def test_a_last_copy_is_refused_and_nothing_is_sent() -> None:
    conn = LuxConn([WINE_LAST])
    out = _send(conn, [WINE])
    assert out == (
        "Error: nothing was sent. This deal would give away our last copy of "
        "RESOURCE_WINE (we own 1, offering 1). Pass allow_last_copy=True to send it "
        "anyway."
    )
    assert conn.steps == ["luxury"] and conn.sends == []


def test_a_spare_copy_is_sent() -> None:
    conn = LuxConn(["LUXCOPY|RESOURCE_WINE|RESOURCECLASS_LUXURY|3"])
    conn.response = ACCEPTED
    out = _send(conn, [{**WINE, "amount": 2}])
    assert "nothing was sent" not in out
    assert "prepare" in conn.steps and "propose" in conn.steps


def test_the_override_sends_the_last_copy() -> None:
    conn = LuxConn([WINE_LAST])
    conn.response = ACCEPTED
    out = _send(conn, [WINE], allow=True)
    assert "nothing was sent" not in out
    assert "prepare" in conn.steps and "propose" in conn.steps


def test_a_strategic_resource_is_not_checked() -> None:
    conn = LuxConn(["LUXCOPY|RESOURCE_IRON|RESOURCECLASS_STRATEGIC|1"])
    conn.response = ACCEPTED
    out = _send(conn, [IRON])
    assert "nothing was sent" not in out
    assert "prepare" in conn.steps and "propose" in conn.steps


def test_a_gold_only_offer_reads_no_stock() -> None:
    conn = LuxConn([])
    conn.response = ACCEPTED
    _send(conn, [GOLD_10], request=[WINE])
    assert "luxury" not in conn.steps


@pytest.mark.parametrize(
    "lines",
    [
        [],
        ["LUXCOPY|RESOURCE_WINE|?|?"],
        ["LUXCOPY|RESOURCE_WINE|RESOURCECLASS_LUXURY|?"],
    ],
)
def test_an_unreadable_count_is_refused_even_with_the_override(lines) -> None:
    conn = LuxConn(lines)
    out = _send(conn, [WINE], allow=True)
    assert out.startswith(
        "Error: nothing was sent. Could not read our live copy count of RESOURCE_WINE"
    )
    assert conn.steps == ["luxury"] and conn.sends == []


def test_an_invalid_resource_name_is_unreadable_and_nothing_is_read() -> None:
    conn = LuxConn([])
    bad = {"type": "RESOURCE", "name": "RESOURCE_WINE!", "amount": 1}
    out = _send(conn, [bad])
    assert out.startswith(
        "Error: nothing was sent. Could not read our live copy count of RESOURCE_WINE!"
    )
    assert conn.steps == [] and conn.sends == []


def test_test_mode_warns_about_a_last_copy_and_still_probes() -> None:
    conn = LuxConn([WINE_LAST])
    conn.response = [response_event("ADJUSTED")]
    out = asyncio.run(GameState(conn).test_trade(3, [WINE], [GOLD_10]))
    assert (
        "\nWARNING: this deal would give away our last copy of RESOURCE_WINE "
        "(we own 1, offering 1). A send would be refused unless allow_last_copy=True."
    ) in out
    assert "test" in conn.sends


def test_test_mode_warns_when_the_count_is_unreadable() -> None:
    conn = LuxConn([])
    conn.response = [response_event("ADJUSTED")]
    out = asyncio.run(GameState(conn).test_trade(3, [WINE], [GOLD_10]))
    assert (
        "\nWARNING: could not read our live copy count of RESOURCE_WINE; "
        "a send would be refused."
    ) in out
    assert "test" in conn.sends


def test_test_mode_says_nothing_about_a_spare_copy() -> None:
    conn = LuxConn(["LUXCOPY|RESOURCE_WINE|RESOURCECLASS_LUXURY|2"])
    conn.response = [response_event("ADJUSTED")]
    out = asyncio.run(GameState(conn).test_trade(3, [WINE], [GOLD_10]))
    assert "last copy" not in out and "could not read" not in out


def test_the_read_reports_class_and_stock_under_the_ruleset() -> None:
    lines, _ = run_lua(
        lq.build_luxury_copies(["RESOURCE_IRON", "RESOURCE_WINE", "RESOURCE_NOPE"]),
        GATHERING_STORM,
    )
    assert lq.parse_luxury_copies(lines) == {
        "RESOURCE_IRON": ("RESOURCECLASS_STRATEGIC", 2),
        "RESOURCE_WINE": ("RESOURCECLASS_LUXURY", 4),
        "RESOURCE_NOPE": ("?", None),
    }


def test_the_tool_passes_allow_last_copy_to_the_send(monkeypatch) -> None:
    seen: list[bool] = []

    class _Game:
        async def propose_trade(self, player, offer, request, allow_last_copy=False):
            seen.append(allow_last_copy)
            return "OK:SENT"

    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game())
    monkeypatch.setattr(server, "_logged", _logged)
    monkeypatch.setenv(server.TRADE_SEND_ENV, "1")
    out = asyncio.run(
        server.propose_trade(
            None,
            3,
            offer_resources="RESOURCE_WINE",
            mode="send",
            allow_last_copy=True,
        )
    )
    assert out == "OK:SENT"
    assert seen == [True]
