"""end_turn stops on a spy escape route (the user picks it) and names the free policy window."""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.lua as lq
from civ_mcp import end_turn as et
from civ_mcp.game_state import GameState
from poll_fakes import with_counter


class Conn:
    """Answers the end-turn blocker query with the given blocker lines."""

    def __init__(self, blockers: list[str]):
        self.blockers = blockers
        self.writes: list[str] = []

    async def execute_write(self, lua, timeout=5.0):
        self.writes.append(lua)
        if lua == lq.build_end_turn_blocking_query():
            return self.blockers
        return []

    async def execute_read(self, lua, timeout=5.0):
        return []


class State(GameState):
    async def check_game_over(self):
        return None

    async def get_diplomacy_sessions(self):
        return []

    async def get_pending_deals(self):
        return []

    async def dismiss_popup(self, close_diplomacy=True):
        return ""


@pytest.fixture
def stubs(monkeypatch):
    async def none(*_a, **_k):
        return None

    async def turn(_gs):
        return 141

    monkeypatch.setattr(et, "_world_congress_gate", none)
    monkeypatch.setattr(et, "_get_turn_number", turn)
    monkeypatch.setattr(et, "_read_turn_and_counter", with_counter(turn))


def _run(conn: Conn) -> str:
    return asyncio.run(et.execute_end_turn(State(conn)))  # type: ignore[arg-type]


def test_spy_escape_blocker_pauses_for_the_user(stubs):
    conn = Conn(["BLOCKING|ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE|Spy caught"])
    out = _run(conn)
    assert out == (
        "Turn paused: a spy needs an escape route. Ask the user to pick it in the "
        "game UI, or call choose_spy_escape_route(route=...), then call end_turn again."
    )


def test_spy_escape_blocker_never_writes_an_escape_or_ends_the_turn(stubs):
    conn = Conn(["BLOCKING|ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE|Spy caught"])
    _run(conn)
    assert lq.build_end_turn() not in conn.writes
    assert not any("ESCAPE_ROUTE" in w or "EspionageEscape" in w for w in conn.writes)


def test_spy_escape_is_not_auto_resolved_alongside_other_blockers(stubs):
    conn = Conn(
        [
            "BLOCKING|ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE|Spy caught",
            "BLOCKING|ENDTURN_BLOCKING_PRODUCTION|Rome needs production",
        ]
    )
    assert _run(conn).startswith("Turn paused: a spy needs an escape route.")
    assert lq.build_end_turn() not in conn.writes


def test_escape_builder_is_gone_from_the_lua_package():
    import civ_mcp.lua.espionage as espionage

    assert not hasattr(lq, "build_spy_escape_route")
    assert not hasattr(espionage, "build_spy_escape_route")


def test_escape_hint_asks_the_user():
    hint = lq.BLOCKING_TOOL_MAP["ENDTURN_BLOCKING_SPY_CHOOSE_ESCAPE_ROUTE"]
    assert "user" in hint and "Auto" not in hint


def test_civic_blocker_hint_mentions_the_free_policy_window():
    hint = lq.BLOCKING_TOOL_MAP["ENDTURN_BLOCKING_CIVIC"]
    assert hint.startswith("Use set_research(category='civic')")
    assert "Policy changes are free this turn: re-slot cards (get_policies)." in hint


def test_civic_blocker_message_carries_the_hint(stubs):
    conn = Conn(["BLOCKING|ENDTURN_BLOCKING_CIVIC|Choose a civic"])
    out = _run(conn)
    assert out.startswith("Cannot end turn")
    assert "Civic" in out and "Policy changes are free this turn" in out


class FakeGS:
    def __init__(self, lines):
        self.conn = self
        self.lines = lines

    async def execute_write(self, lua, timeout=5.0):
        return self.lines

    async def diplomacy_queue_risk(self):
        return None


def test_idle_civic_refusal_mentions_the_free_policy_window():
    out = asyncio.run(
        et._idle_slot_refusal(FakeGS(["IDLE|5|-1|0|1", "POLFREE|0", "POLCHG|0"]))
    )  # type: ignore[arg-type]
    assert out is not None
    assert "category=civic" in out
    assert "Policy changes are free this turn" in out


def test_idle_civic_refusal_omits_the_free_line_unless_the_cost_is_zero():
    for extra in (["POLFREE|120"], ["POLFREE|?"], []):
        out = asyncio.run(et._idle_slot_refusal(FakeGS(["IDLE|5|-1|0|1", *extra])))  # type: ignore[arg-type]
        assert out is not None and "category=civic" in out
        assert "free this turn" not in out


def test_idle_tech_refusal_does_not_mention_policies():
    out = asyncio.run(et._idle_slot_refusal(FakeGS(["IDLE|-1|3|1|0"])))  # type: ignore[arg-type]
    assert out is not None and "Policy" not in out
