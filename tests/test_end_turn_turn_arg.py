"""end_turn(turn=N) refuses to end a turn the game has moved past.

Nothing here touches a game: the game state is a fake that answers the
turn read, and the logger, heartbeat and watchdog are stubs.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from civ_mcp import server
from civ_mcp.scripting.cli import parse_kv
from civ_mcp.scripting.daemon import coerce_params

REFLECTIONS = dict.fromkeys(
    ["tactical", "strategic", "tooling", "planning", "hypothesis"], "x"
)


class FakeGame:
    def __init__(self, live_turn: int | None) -> None:
        self.live_turn = live_turn
        self.turn_reads = 0
        self._end_turn_blocked = False
        self._diary_written_turn = None
        self.end_turn = AsyncMock(return_value="Turn 92 -> 93")
        self.get_game_overview = AsyncMock(
            return_value=SimpleNamespace(player_id=0, turn=92)
        )
        self.get_game_identity = AsyncMock(return_value=(None, None))
        self.get_diary_snapshot = AsyncMock()
        self.check_game_over = AsyncMock(return_value=None)

    async def _read_turn_quiet(self):
        self.turn_reads += 1
        return self.live_turn


@pytest.fixture
def game(monkeypatch):
    gs = FakeGame(live_turn=92)
    logger = MagicMock()
    logger._turn = 92
    logger.log_tool_call = AsyncMock()
    logger.log_error = AsyncMock()
    app = SimpleNamespace(
        game=gs,
        logger=logger,
        spatial=MagicMock(),
        camera=MagicMock(),
        watchdog=MagicMock(),
        map_capture=MagicMock(),
    )
    monkeypatch.setattr(server.heartbeat, "write", lambda *a, **k: None)
    monkeypatch.delenv("CIV_MCP_AGENT_MODEL", raising=False)
    return gs, SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))


def _end(ctx, **kw):
    return asyncio.run(server.end_turn(ctx, **REFLECTIONS, **kw))


def test_mismatched_turn_is_refused_and_nothing_is_sent(game):
    gs, ctx = game
    gs.live_turn = 92
    result = _end(ctx, turn=91)
    assert result == "Refused: the game is on turn 92, not 91. Play turn 92 first."
    assert gs.end_turn.await_count == 0
    assert gs.get_game_overview.await_count == 0
    assert gs.get_diary_snapshot.await_count == 0


def test_matching_turn_proceeds(game):
    gs, ctx = game
    assert _end(ctx, turn=92) == "Turn 92 -> 93"
    assert gs.end_turn.await_count == 1


def test_default_zero_skips_the_check(game):
    gs, ctx = game
    gs.live_turn = 93
    assert _end(ctx) == "Turn 92 -> 93"
    assert gs.turn_reads == 0
    assert gs.end_turn.await_count == 1


def test_unreadable_turn_carries_on(game):
    gs, ctx = game
    gs.live_turn = None
    assert _end(ctx, turn=91) == "Turn 92 -> 93"
    assert gs.end_turn.await_count == 1


def test_cli_keyword_arrives_as_an_int():
    # civ call passes every value as a string; the daemon coerces by signature
    params = parse_kv(["turn=92", *(f"{k}=x" for k in REFLECTIONS)])
    clean = coerce_params(server.end_turn, params)
    assert clean["turn"] == 92
