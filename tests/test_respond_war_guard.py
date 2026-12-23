"""respond_to_diplomacy refuses a NEGATIVE that would declare a surprise war.

The game turns a NEGATIVE to WARNING_TOO_MANY_TROOPS_NEAR_ME into a surprise
war from us (live T215). The guard reads the newest AI opener in the log.
"""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.lua as lq
from civ_mcp import server
from civ_mcp.connection import LuaError
from civ_mcp.diplo_log import DiplomacyLogWatch, latest_unanswered_opener
from civ_mcp.game_state import GameState

HEADER = "Game Turn, From, To, Initiator, Type, SubType, Response, Message\n"
# Live T215 rows: player 2 opened with the warning, we answered NEGATIVE.
OPENER = (
    "215, 2, 0, 2, WARNING_TOO_MANY_TROOPS_NEAR_ME, NONE, INITIAL, "
    "Processing Statement\n"
)
OUR_NEGATIVE = (
    "215, 0, 2, 2, WARNING_TOO_MANY_TROOPS_NEAR_ME, NONE, NEGATIVE, "
    "Processing Statement\n"
)
OUR_POSITIVE = OUR_NEGATIVE.replace("NEGATIVE", "POSITIVE")
MAKE_DEAL_OPENER = "215, 2, 0, 2, MAKE_DEAL, NONE, INITIAL, Processing Statement\n"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


class RespondConn:
    """Answers the calls diplomacy_respond makes and records every write."""

    def __init__(self, turn_line: str | None = "DQ|0|215|0|0|g1", raises=False):
        self.turn_line = turn_line
        self.raises = raises
        self.writes: list[str] = []

    async def execute_write(self, lua, timeout=5.0):
        self.writes.append(lua)
        if 'print("DQ|"' in lua:
            if self.raises:
                raise LuaError("queue check failed")
            return [self.turn_line] if self.turn_line else []
        if "AddResponse" in lua:
            return ["OK:RESPONSE_SENT"]
        if "SESSION_OPEN" in lua:
            return ["SESSION_CLOSED"]
        return []


def _csv(tmp_path, *rows: str):
    path = tmp_path / "DiplomacyManager.csv"
    path.write_text(HEADER + "".join(rows))
    return path


def _gs(conn, csv=None) -> GameState:
    gs = GameState(conn)  # type: ignore[arg-type]
    if csv is not None:
        gs._diplo_log = DiplomacyLogWatch(csv)
    return gs


def _respond(gs, response="NEGATIVE", confirm_war=False) -> str:
    return asyncio.run(gs.diplomacy_respond(2, response, confirm_war=confirm_war))


def _sent(conn, response: str) -> bool:
    return lq.build_diplomacy_respond(2, response) in conn.writes


def test_negative_to_an_unanswered_troops_warning_is_refused(tmp_path):
    conn = RespondConn()
    out = _respond(_gs(conn, _csv(tmp_path, OPENER)))
    assert out.startswith("Error: WOULD_DECLARE_WAR|"), out
    assert "surprise war" in out and "150 grievances" in out
    assert "get_war_options" in out and "POSITIVE" in out
    assert "confirm_war=True" in out
    assert not _sent(conn, "NEGATIVE")


def test_confirm_war_sends_the_negative_anyway(tmp_path):
    conn = RespondConn()
    out = _respond(_gs(conn, _csv(tmp_path, OPENER)), confirm_war=True)
    assert not out.startswith("Error"), out
    assert "Note:" not in out
    assert _sent(conn, "NEGATIVE")


def test_a_warning_already_answered_this_turn_does_not_block(tmp_path):
    for answer in (OUR_NEGATIVE, OUR_POSITIVE):
        conn = RespondConn()
        out = _respond(_gs(conn, _csv(tmp_path, OPENER, answer)))
        assert not out.startswith("Error"), out
        assert _sent(conn, "NEGATIVE")


def test_a_new_warning_after_an_answer_is_refused_again(tmp_path):
    conn = RespondConn()
    text = OPENER + OUR_POSITIVE + OPENER
    out = _respond(_gs(conn, _csv(tmp_path, text)))
    assert out.startswith("Error: WOULD_DECLARE_WAR|"), out
    assert not _sent(conn, "NEGATIVE")


def test_a_different_statement_type_does_not_block(tmp_path):
    conn = RespondConn()
    out = _respond(_gs(conn, _csv(tmp_path, MAKE_DEAL_OPENER)))
    assert not out.startswith("Error"), out
    assert _sent(conn, "NEGATIVE")


def test_only_the_newest_opener_decides(tmp_path):
    # The warning is older than a deal opener from the same AI this turn.
    conn = RespondConn()
    out = _respond(_gs(conn, _csv(tmp_path, OPENER, MAKE_DEAL_OPENER)))
    assert not out.startswith("Error"), out
    assert _sent(conn, "NEGATIVE")


def test_warnings_from_other_turns_or_players_do_not_block(tmp_path):
    other_turn = OPENER.replace("215,", "214,", 1)
    other_player = OPENER.replace("215, 2, 0", "215, 3, 0", 1)
    for row in (other_turn, other_player):
        conn = RespondConn()
        out = _respond(_gs(conn, _csv(tmp_path, row)))
        assert not out.startswith("Error"), out
        assert _sent(conn, "NEGATIVE")


@pytest.mark.parametrize("response", ["POSITIVE", "EXIT"])
def test_positive_and_exit_are_not_checked(tmp_path, response):
    conn = RespondConn()
    out = _respond(_gs(conn, _csv(tmp_path, OPENER)), response)
    assert not out.startswith("Error"), out
    assert "Note:" not in out
    assert lq.build_diplomacy_respond(2, response) in conn.writes


def test_a_missing_log_sends_the_negative_with_a_note():
    # conftest points the log at a file that does not exist
    conn = RespondConn()
    out = _respond(_gs(conn))
    assert out.startswith("OK:RESPONDED|NEGATIVE"), out
    assert "statement type not checked" in out
    assert _sent(conn, "NEGATIVE")


@pytest.mark.parametrize(
    "conn_kwargs",
    [{"turn_line": None}, {"raises": True}],
    ids=["turn_unreadable", "queue_check_raises"],
)
def test_an_unreadable_turn_sends_the_negative_with_a_note(tmp_path, conn_kwargs):
    conn = RespondConn(**conn_kwargs)
    out = _respond(_gs(conn, _csv(tmp_path, OPENER)))
    assert out.startswith("OK:RESPONDED|NEGATIVE"), out
    assert "statement type not checked" in out
    assert _sent(conn, "NEGATIVE")


def test_the_tool_passes_confirm_war_through(monkeypatch):
    calls = []

    class _Game:
        async def diplomacy_respond(self, player, response, confirm_war=False):
            calls.append((player, response, confirm_war))
            return "OK"

    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game())
    monkeypatch.setattr(server, "_logged", _logged)
    asyncio.run(server.respond_to_diplomacy(None, 2, "NEGATIVE"))
    asyncio.run(server.respond_to_diplomacy(None, 2, "NEGATIVE", confirm_war=True))
    assert calls == [(2, "NEGATIVE", False), (2, "NEGATIVE", True)]


def test_latest_unanswered_opener_reads_the_live_rows():
    surprise = (
        "215, 0, 2, 0, DECLARE_SURPRISE_WAR, NONE, INITIAL, Adding to pending\n"
    )
    text = HEADER + OPENER + OUR_NEGATIVE + surprise
    assert latest_unanswered_opener(text, 0, 2, 215) is None
    assert latest_unanswered_opener(HEADER + OPENER, 0, 2, 215) == (
        "WARNING_TOO_MANY_TROOPS_NEAR_ME"
    )
    assert latest_unanswered_opener(HEADER + OPENER, 0, 2, 216) is None
