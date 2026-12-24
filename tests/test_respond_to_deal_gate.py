"""respond_to_trade refuses a session that is known not to be a deal, and confirms accepts.

An accept reports DEAL_ACCEPTED only once the game shows the deal enacted; otherwise
it reports UNCONFIRMED.
"""

from __future__ import annotations

import asyncio

import civ_mcp.lua as lq
from civ_mcp import trade_flow
from civ_mcp.game_state import GameState

INCOMING = [
    "SES|9",
    "SNAP|500|30.0|45|0",
    "SEQ|0",
    "AITEM|THEM|GOLD|18|0|",
]


class DealConn:
    def __init__(self, statement: str, incoming=None, respond=None):
        self.statement = statement
        self.incoming = INCOMING if incoming is None else incoming
        self.respond = ["OK:DEAL_ACCEPTED|Mali"] if respond is None else respond
        self.writes: list[str] = []

    def sent_responses(self) -> list[str]:
        sent = {lq.build_respond_to_deal(3, True), lq.build_respond_to_deal(3, False)}
        return [w for w in self.writes if w in sent]

    async def execute_write(self, lua: str, timeout: float = 5.0):
        self.writes.append(lua)
        if lua == lq.build_diplomacy_session_query():
            return [
                f"SESSION|9|3|Mali|Mansa Musa|Greetings|||0|{self.statement}",
            ]
        if lua == lq.build_incoming_deal_read(3):
            return self.incoming
        if lua in self.sent_responses():
            return self.respond
        return []

    async def execute_read(self, lua: str, timeout: float = 5.0):
        return []


def _gs(conn: DealConn) -> GameState:
    gs = GameState(conn)  # type: ignore[arg-type]

    async def no_view_close(_player):
        return None

    gs._close_diplomacy_view_after = no_view_close  # type: ignore[method-assign]
    return gs


def _respond(conn: DealConn, accept: bool) -> str:
    return asyncio.run(_gs(conn).respond_to_deal(3, accept))


def _confirm(monkeypatch, enacted: bool) -> None:
    async def wait_enacted(*_args, **_kwargs):
        return enacted

    monkeypatch.setattr(trade_flow, "_wait_enacted", wait_enacted)


def test_known_non_deal_is_refused_and_nothing_is_sent():
    conn = DealConn("WARNING_DONT_SETTLE_NEAR_ME")
    result = _respond(conn, accept=True)
    assert result.startswith("Error: NOT_A_DEAL|")
    assert "WARNING_DONT_SETTLE_NEAR_ME" in result
    assert "respond_to_diplomacy" in result
    assert conn.sent_responses() == []
    assert lq.build_incoming_deal_read(3) not in conn.writes


def test_known_non_deal_is_refused_for_reject_too():
    conn = DealConn("WARNING_DONT_SETTLE_NEAR_ME")
    result = _respond(conn, accept=False)
    assert result.startswith("Error: NOT_A_DEAL|")
    assert conn.sent_responses() == []


def test_accept_is_reported_accepted_once_enactment_is_confirmed(monkeypatch):
    conn = DealConn("MAKE_DEAL")
    _confirm(monkeypatch, enacted=True)
    assert _respond(conn, accept=True) == "DEAL_ACCEPTED|Mali"
    assert len(conn.sent_responses()) == 1


def test_accept_without_enactment_is_unconfirmed_not_accepted(monkeypatch):
    conn = DealConn("MAKE_DEAL")
    _confirm(monkeypatch, enacted=False)
    result = _respond(conn, accept=True)
    assert result.startswith("UNCONFIRMED|Accept sent to Mali")
    assert "DEAL_ACCEPTED" not in result


def test_unknown_statement_is_not_refused_and_still_needs_enactment(monkeypatch):
    conn = DealConn("")
    _confirm(monkeypatch, enacted=False)
    result = _respond(conn, accept=True)
    assert len(conn.sent_responses()) == 1
    assert result.startswith("UNCONFIRMED|")


def test_reject_is_not_checked_for_enactment(monkeypatch):
    conn = DealConn("MAKE_DEAL", respond=["OK:DEAL_REJECTED|Mali"])

    async def must_not_run(*_args, **_kwargs):
        raise AssertionError("a reject has no enactment to confirm")

    monkeypatch.setattr(trade_flow, "_wait_enacted", must_not_run)
    assert _respond(conn, accept=False) == "DEAL_REJECTED|Mali"
