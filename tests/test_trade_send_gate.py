"""propose_trade sends stay refused until CIV_MCP_TRADE_SEND is set; test mode is unaffected."""

import asyncio

import pytest

from civ_mcp import server


class _Game:
    def __init__(self) -> None:
        self.sent: list[tuple] = []
        self.tested: list[tuple] = []

    async def propose_trade(self, player, offer, request, allow_last_copy=False) -> str:
        self.sent.append((player, offer, request))
        return "OK:SENT"

    async def test_trade(self, player, offer, request) -> str:
        self.tested.append((player, offer, request))
        return "OK:TESTED"


@pytest.fixture
def game(monkeypatch):
    gs = _Game()

    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: gs)
    monkeypatch.setattr(server, "_logged", _logged)
    monkeypatch.delenv(server.TRADE_SEND_ENV, raising=False)
    return gs


def test_send_is_refused_without_the_env_flag(game) -> None:
    out = asyncio.run(server.propose_trade(None, 3, offer_gold=10, mode="send"))
    assert out.startswith("Error: propose_trade sends are off")
    assert "CIV_MCP_TRADE_SEND=1" in out
    assert "by hand" in out
    assert game.sent == []


def test_default_mode_is_a_send_and_is_refused(game) -> None:
    out = asyncio.run(server.propose_trade(None, 3, offer_gold=10))
    assert out.startswith("Error: propose_trade sends are off")
    assert game.sent == []


def test_send_goes_through_when_the_flag_is_set(game, monkeypatch) -> None:
    monkeypatch.setenv(server.TRADE_SEND_ENV, "1")
    out = asyncio.run(server.propose_trade(None, 3, offer_gold=10, mode="send"))
    assert out == "OK:SENT"
    assert len(game.sent) == 1


def test_test_mode_stays_allowed_without_the_flag(game) -> None:
    out = asyncio.run(server.propose_trade(None, 3, offer_gold=10, mode="test"))
    assert out == "OK:TESTED"
    assert game.tested and game.sent == []
