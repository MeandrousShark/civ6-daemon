"""end_turn after a special session vote resumed the congress, and the header refresh.

The vote lets the paused end_turn finish on its own, so the next call can find
the game one turn further on. It must end that turn, not report the old one.
"""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.lua as lq
from civ_mcp import end_turn as et
from civ_mcp.game_state import GameState
from poll_fakes import with_counter


def _snap(turn: int, *units: lq.UnitInfo) -> lq.TurnSnapshot:
    return lq.TurnSnapshot(
        turn=turn,
        units={u.unit_id: u for u in units},
        cities={},
        current_research="",
        current_civic="",
    )


def _unit(uid: int, name: str = "Warrior") -> lq.UnitInfo:
    return lq.UnitInfo(
        unit_id=uid,
        unit_index=uid,
        name=name,
        unit_type="UNIT_WARRIOR",
        x=5,
        y=6,
        moves_remaining=2,
        max_moves=2,
        health=100,
        max_health=100,
    )


class Conn:
    """Scripted game: ACTION_ENDTURN moves the turn on by one."""

    def __init__(self, turn: int):
        self.turn = turn
        self.sent = 0

    async def execute_write(self, lua, timeout=5.0):
        if lua == lq.build_end_turn():
            self.sent += 1
            self.turn += 1
        return []

    async def execute_read(self, lua, timeout=5.0):
        return []


class State(GameState):
    async def check_game_over(self):
        return None

    async def close_own_sessions(self):
        return []

    async def get_diplomacy_sessions(self):
        return []

    async def get_pending_deals(self):
        return []

    async def dismiss_popup(self, close_diplomacy=True):
        return ""

    async def get_threat_scan(self):
        return []

    async def _take_snapshot(self, overview=None):
        # Start-of-turn state: the old warrior is gone, a new one exists
        return _snap(self.conn.turn, _unit(2, "Slinger"))


@pytest.fixture
def stubs(monkeypatch):
    async def none(*_a, **_k):
        return None

    async def empty(*_a, **_k):
        return ""

    async def no_sleep(_s):
        return None

    async def no_units(_gs):
        return set()

    async def not_dropped(_gs, _t):
        return False

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    monkeypatch.setattr(et, "_end_turn_gate", none)
    monkeypatch.setattr(et, "_close_diplomacy_before_end_turn", none)
    monkeypatch.setattr(et, "_stuck_reply_refusal", none)
    monkeypatch.setattr(et, "_world_congress_gate", none)
    monkeypatch.setattr(et, "_special_session_message", none)
    monkeypatch.setattr(et, "_first_blocker_hint", empty)
    monkeypatch.setattr(et, "_read_unit_ids", no_units)
    monkeypatch.setattr(et, "_end_turn_request_dropped", not_dropped)


def _run(monkeypatch, conn, gs):
    async def turn_number(_gs):
        return conn.turn

    monkeypatch.setattr(et, "_get_turn_number", turn_number)

    monkeypatch.setattr(et, "_read_turn_and_counter", with_counter(turn_number))
    return asyncio.run(et.execute_end_turn(gs))


def _paused_at_154(conn, resumed: bool) -> State:
    """T154's end_turn paused for a special session; the vote then moved the game to T155."""
    gs = State(conn)  # type: ignore[arg-type]
    gs._last_snapshot = _snap(154, _unit(1))
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 154
    gs._special_resumed = resumed
    conn.turn = 155
    return gs


def test_end_turn_after_a_special_session_resume_ends_the_current_turn(
    stubs, monkeypatch
):
    conn = Conn(155)
    gs = _paused_at_154(conn, resumed=True)
    out = _run(monkeypatch, conn, gs)
    assert conn.sent == 1 and conn.turn == 156, "T155 was ended"
    assert out.startswith("Turn 155 -> 156")
    assert "Carried over: Turn 154 -> 155" in out
    assert "Warrior (UNIT_WARRIOR) was killed" in out  # T154's events are kept
    assert gs._pending_end_turn is False and gs._special_resumed is False
    assert gs._last_snapshot.turn == 156


def test_without_a_resume_the_in_flight_request_is_reported_not_resent(
    stubs, monkeypatch
):
    conn = Conn(155)
    gs = _paused_at_154(conn, resumed=False)
    out = _run(monkeypatch, conn, gs)
    assert conn.sent == 0 and conn.turn == 155
    assert out.startswith("Turn 154 -> 155") and "Carried over" not in out


def test_a_resume_that_has_not_advanced_yet_still_waits_for_the_transition(
    stubs, monkeypatch
):
    conn = Conn(154)
    gs = _paused_at_154(conn, resumed=True)
    conn.turn = 154  # AI turns still processing at the first poll

    polls = {"n": 0}

    async def turn_number(_gs):
        polls["n"] += 1
        return 154 if polls["n"] <= 3 else 155

    monkeypatch.setattr(et, "_get_turn_number", turn_number)

    monkeypatch.setattr(et, "_read_turn_and_counter", with_counter(turn_number))
    out = asyncio.run(et.execute_end_turn(gs))
    assert conn.sent == 0
    assert out.startswith("Turn 154 -> 155") and "Carried over" not in out
    assert gs._special_resumed is False


def test_vote_special_session_marks_the_resume(monkeypatch):
    class VoteConn:
        async def execute_write(self, lua, timeout=5.0):
            if "SPECIAL_VOTES" in lua or "special" in lua.lower():
                return ["OK:SPECIAL_VOTES|1|10|100", "---END---"]
            return []

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    gs = GameState(VoteConn())  # type: ignore[arg-type]
    monkeypatch.setattr(lq, "build_special_session_vote", lambda *a, **k: "special")
    monkeypatch.setattr(lq, "build_special_session_state", lambda: "state")
    out = asyncio.run(gs.vote_special_session([], submit=False))
    assert "Not submitted" in out and gs._special_resumed is False
    asyncio.run(gs.vote_special_session([], submit=True))
    assert gs._special_resumed is True


def test_header_is_refreshed_when_a_diplomacy_path_advanced_the_turn(
    stubs, monkeypatch
):
    conn = Conn(145)
    gs = State(conn)  # type: ignore[arg-type]
    calls = {"after_probe": False}

    async def probe(_gs, _lua, _turn_before):
        calls["after_probe"] = True
        conn.turn = 146  # the war session was dismissed and the game moved on
        return None, True

    # Polling never sees the advance; only the diplomacy path reports it.
    async def polling_turn(_gs):
        return 146 if calls["after_probe"] else 145

    monkeypatch.setattr(et, "_get_turn_number", polling_turn)

    monkeypatch.setattr(et, "_read_turn_and_counter", with_counter(polling_turn))
    monkeypatch.setattr(et, "_check_mid_turn_diplomacy", probe)
    monkeypatch.setattr(et, "_poll_special_session", lambda *a, **k: _none())
    monkeypatch.setattr(et, "_poll_wc_stall", lambda *a, **k: _none())
    out = asyncio.run(et.execute_end_turn(gs))
    assert out.startswith("Turn 145 -> 146"), out.splitlines()[0]


async def _none():
    return None


class FailingSnapshotState(State):
    async def _take_snapshot(self, overview=None):
        raise RuntimeError("snapshot unavailable")


def test_failed_snapshot_after_resume_polls_from_the_live_turn(stubs, monkeypatch):
    # The vote advanced T154 -> T155 and the fresh snapshot throws, so the
    # fallback snapshot is T154's. The request for T155 must not be taken for
    # the old transition: pending stays set until the turn passes 155.
    sent: list[int] = []
    polls = {"n": 0}
    pending_during_polls: list[bool] = []

    class HoldConn(Conn):
        async def execute_write(self, lua, timeout=5.0):
            if lua == lq.build_end_turn():
                sent.append(155)
            return []

    conn = HoldConn(155)
    gs = FailingSnapshotState(conn)  # type: ignore[arg-type]
    gs._last_snapshot = _snap(154, _unit(1))
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 154
    gs._special_resumed = True

    async def turn_number(_gs):
        polls["n"] += 1
        # Calls 1-2: live baseline and polls while T155 is processing
        if sent:
            pending_during_polls.append(gs._pending_end_turn)
        return 155 if polls["n"] <= 4 else 156

    monkeypatch.setattr(et, "_get_turn_number", turn_number)

    monkeypatch.setattr(et, "_read_turn_and_counter", with_counter(turn_number))
    out = asyncio.run(et.execute_end_turn(gs))
    assert sent == [155], "exactly one request, for T155"
    assert pending_during_polls[:3] == [True, True, True]
    assert gs._pending_end_turn is False
    assert out.startswith("Turn 155 -> 156"), out.splitlines()[0]
    assert "Turn 154 -> 155" not in out


def test_unreadable_turn_blocks_the_request(stubs, monkeypatch):
    conn = Conn(155)
    gs = FailingSnapshotState(conn)  # type: ignore[arg-type]

    async def no_turn(_gs):
        return None

    monkeypatch.setattr(et, "_get_turn_number", no_turn)

    monkeypatch.setattr(et, "_read_turn_and_counter", with_counter(no_turn))
    out = asyncio.run(et.execute_end_turn(gs))
    assert conn.sent == 0 and gs._pending_end_turn is False
    assert "Call end_turn again" in out
