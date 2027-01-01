"""An end-turn request whose reply is lost is checked, never run twice."""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.lua as lq
from civ_mcp import connection
from civ_mcp import end_turn as et
from civ_mcp.connection import ReplyLostError
from test_connection_framing import FakeTuner
from test_end_turn_stale_resume import Conn, State, _run, _snap, stubs  # noqa: F401


class DroppingTuner(FakeTuner):
    """Hangs up instead of answering the first command."""

    def __init__(self) -> None:
        super().__init__()
        self._drops = 1

    def _run(self, code: str) -> list[bytes]:  # type: ignore[override]
        if self._drops:
            self._drops -= 1
            raise ConnectionResetError("game went away")
        return FakeTuner._run(code)


def _send(monkeypatch, code: str):
    """Run ``code`` against a DroppingTuner; return (result or error, commands seen)."""
    monkeypatch.setattr(connection, "RECONNECT_DELAY", 0)

    async def go():
        tuner = DroppingTuner()
        await tuner.start()
        conn = connection.GameConnection(port=tuner.port)
        try:
            await conn.connect()
            try:
                result = await conn.execute_write(code)
            except ReplyLostError as e:
                result = e
            assert conn.is_connected
            return result, len(tuner.commands)
        finally:
            await conn.disconnect()
            await tuner.stop()

    return asyncio.run(go())


def test_ordinary_command_is_replayed(monkeypatch):
    result, commands = _send(monkeypatch, 'print("hi"); print("---END---")')
    assert result == ["hi"] and commands == 2


@pytest.mark.parametrize("code", [lq.build_end_turn(), lq.build_wc_resume()])
def test_end_turn_request_is_not_replayed(monkeypatch, code):
    result, commands = _send(monkeypatch, code)
    assert isinstance(result, ReplyLostError) and commands == 1


class LossyConn(Conn):
    """Loses the reply to the first end-turn request."""

    def __init__(self, turn: int, landed: bool, error: Exception):
        super().__init__(turn)
        self.landed = landed
        self.error: Exception | None = error

    async def execute_write(self, lua, timeout=5.0):
        if lua == lq.build_end_turn() and self.error is not None:
            error, self.error = self.error, None
            self.sent += 1
            self.turn += self.landed
            raise error
        return await super().execute_write(lua, timeout)


def _game(landed: bool, error: Exception):
    conn = LossyConn(154, landed, error)
    gs = State(conn)  # type: ignore[arg-type]
    gs._last_snapshot = _snap(154)
    return conn, gs


@pytest.fixture
def real_drop_check(stubs, monkeypatch):  # noqa: F811
    async def dropped(gs, turn_before):
        return gs.conn.turn <= turn_before

    monkeypatch.setattr(et, "_end_turn_request_dropped", dropped)


def test_lost_reply_that_landed_advances_once(real_drop_check, monkeypatch):
    conn, gs = _game(True, ReplyLostError("lost"))
    assert _run(monkeypatch, conn, gs).startswith("Turn 154 -> 155")
    assert conn.sent == 1 and conn.turn == 155


def test_lost_reply_that_never_landed_can_be_sent_again(real_drop_check, monkeypatch):
    conn, gs = _game(False, ReplyLostError("lost"))
    assert "not accepted" in _run(monkeypatch, conn, gs)
    assert gs._pending_end_turn is False and conn.turn == 154
    assert _run(monkeypatch, conn, gs).startswith("Turn 154 -> 155")
    assert conn.sent == 2 and gs._end_turn_unconfirmed is False


@pytest.mark.parametrize("landed", [True, False])
def test_failed_reconnect_is_checked_by_the_next_call(
    real_drop_check, monkeypatch, landed
):
    conn, gs = _game(landed, ConnectionError("no game"))
    with pytest.raises(ConnectionError):
        _run(monkeypatch, conn, gs)
    assert gs._pending_end_turn is True
    out = _run(monkeypatch, conn, gs)
    assert out.startswith("Turn 154 -> 155") if landed else "not accepted" in out
    assert conn.sent == 1
