"""A war declaration whose state lags is re-checked before it is reported as uncertain."""

import asyncio

import pytest

import civ_mcp.game_state as game_state_mod
from civ_mcp.game_state import GameState

WARN = (
    "WARN:WAR_UNCERTAIN|DECLARE_SURPRISE_WAR session completed but war state not yet "
    "confirmed for America. Check next turn."
)


class _Conn:
    """Declaration answers WARN; the war-state reads flip to AT_WAR after N reads."""

    def __init__(
        self, at_war_after: int | None, declare_lines: list[str] | None = None
    ):
        self.at_war_after = at_war_after
        self.declare_lines = declare_lines if declare_lines is not None else [WARN]
        self.state_reads = 0

    async def execute_write(self, code: str, timeout: float = 5.0) -> list[str]:
        if "RequestSession" in code:
            return list(self.declare_lines)
        if "AT_WAR" in code:
            self.state_reads += 1
            flipped = (
                self.at_war_after is not None and self.state_reads >= self.at_war_after
            )
            return ["AT_WAR" if flipped else "AT_PEACE"]
        raise AssertionError("unexpected query")


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch):
    monkeypatch.setattr(game_state_mod, "_WAR_CONFIRM_STEP_S", 0)


def _declare(conn: _Conn, action: str = "DECLARE_SURPRISE_WAR") -> str:
    async def run() -> str:
        gs = GameState(conn)
        try:
            return await gs.send_diplomatic_action(2, action)
        finally:
            gs.cancel_war_cleanup()

    return asyncio.run(run())


def test_lagging_war_state_is_confirmed_on_recheck():
    conn = _Conn(at_war_after=2)
    result = _declare(conn)
    assert result == (
        "WAR_DECLARED|DECLARE_SURPRISE_WAR on player 2; now at war (confirmed on re-check)"
    )
    assert conn.state_reads == 2


def test_war_that_never_shows_keeps_the_warning():
    conn = _Conn(at_war_after=None)
    result = _declare(conn)
    assert result == WARN
    assert conn.state_reads == game_state_mod._WAR_CONFIRM_TRIES


def test_no_recheck_when_the_declaration_already_reports_war():
    conn = _Conn(
        at_war_after=None,
        declare_lines=["OK:WAR_DECLARED|DECLARE_FORMAL_WAR on India, now at war"],
    )
    result = _declare(conn, "DECLARE_FORMAL_WAR")
    assert result.startswith("WAR_DECLARED|DECLARE_FORMAL_WAR on India")
    assert conn.state_reads == 0
