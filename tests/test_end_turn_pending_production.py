"""end_turn after a diplomacy pause: production changed during the turn.

The paused call keeps the start-of-turn snapshot as its baseline, so the turn's
production changes are not in it. Those changes must not read as completions.
"""

from __future__ import annotations

import asyncio

import pytest

import civ_mcp.lua as lq
from civ_mcp import end_turn as et
from civ_mcp.game_state import GameState
from poll_fakes import with_counter


def _city(
    cid: int,
    name: str,
    building: str,
    intact: tuple[str, ...] = (),
    pillaged: tuple[str, ...] = (),
) -> lq.CitySnapshot:
    return lq.CitySnapshot(
        city_id=cid,
        name=name,
        population=3,
        currently_building=building,
        x=59,
        y=15,
        intact=frozenset(intact),
        pillaged=frozenset(pillaged),
    )


def _snap(turn: int, *cities: lq.CitySnapshot) -> lq.TurnSnapshot:
    return lq.TurnSnapshot(
        turn=turn,
        units={},
        cities={c.city_id: c for c in cities},
        current_research="",
        current_civic="",
    )


class Conn:
    def __init__(self, turn: int):
        self.turn = turn

    async def execute_write(self, lua, timeout=5.0):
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
        # The live state after the turn advanced
        return self.live_snapshot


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


def _paused_on_219(
    conn: Conn, live: list[lq.CitySnapshot], pillaged: tuple[str, ...] = ()
) -> State:
    """T219 paused for a diplomacy session; the game moved on to T220 meanwhile.

    Start of T219: Stirling on Gov Science (with ``pillaged`` buildings),
    Edinburgh empty.
    """
    conn.turn = 220
    gs = State(conn)  # type: ignore[arg-type]
    gs._last_snapshot = _snap(
        219,
        _city(7, "Stirling", "BUILDING_GOV_SCIENCE", pillaged=pillaged),
        _city(8, "Edinburgh", "nothing"),
    )
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 219
    gs.live_snapshot = _snap(220, *live)
    return gs


def _resume(monkeypatch, conn: Conn, gs: State) -> str:
    async def turn_number(_gs):
        return conn.turn

    monkeypatch.setattr(et, "_get_turn_number", turn_number)

    monkeypatch.setattr(et, "_read_turn_and_counter", with_counter(turn_number))
    return asyncio.run(et.execute_end_turn(gs))


def test_a_city_switched_mid_turn_is_not_reported_as_finished(stubs, monkeypatch):
    # Stirling switched to a Factory repair, Edinburgh to a Builder: neither finished
    conn = Conn(220)
    gs = _paused_on_219(
        conn,
        [
            _city(7, "Stirling", "BUILDING_FACTORY"),
            _city(8, "Edinburgh", "UNIT_BUILDER"),
        ],
    )
    out = _resume(monkeypatch, conn, gs)
    assert out.startswith("Turn 219 -> 220"), out.splitlines()[0]
    assert "finished building" not in out


def test_a_repair_finished_after_a_mid_turn_switch_is_reported(stubs, monkeypatch):
    conn = Conn(220)
    gs = _paused_on_219(
        conn,
        [_city(7, "Stirling", "nothing", ("BUILDING_FACTORY",))],
        pillaged=("BUILDING_FACTORY",),
    )
    out = _resume(monkeypatch, conn, gs)
    assert "Stirling repaired BUILDING_FACTORY. Now: nothing." in out
    assert "GOV_SCIENCE" not in out


def test_a_project_we_switched_this_turn_is_not_reported_finished(stubs, monkeypatch):
    conn = Conn(220)
    gs = State(conn)  # type: ignore[arg-type]
    gs._last_snapshot = _snap(
        219, _city(7, "Stirling", "PROJECT_LAUNCH_EARTH_SATELLITE")
    )
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 219
    gs.live_snapshot = _snap(220, _city(7, "Stirling", "BUILDING_FACTORY"))
    gs._production_touched = {7}
    out = _resume(monkeypatch, conn, gs)
    assert "finished building" not in out
    assert gs._production_touched == set()


class SetConn(Conn):
    """A production set with scripted write and readback replies."""

    def __init__(self, write, read=(), raises=None):
        super().__init__(220)
        self.write = list(write)
        self.read = list(read)
        self.raises = raises

    async def execute_write(self, lua, timeout=5.0):
        if self.raises is not None:
            raise self.raises
        return self.write

    async def execute_read(self, lua, timeout=5.0):
        return self.read


def test_set_city_production_records_the_city() -> None:
    conn = SetConn(["OK:PRODUCING|BUILDING_GRANARY"], ["CONFIRMED|6 turns"])
    gs = GameState(conn)  # type: ignore[arg-type]
    asyncio.run(gs.set_city_production(7, "BUILDING", "BUILDING_GRANARY"))
    assert gs._production_touched == {7}


def test_a_refused_set_does_not_mark_the_city() -> None:
    refusal = "ERR:CANNOT_PRODUCE|PROJECT_LAUNCH_MOON_LANDING cannot be produced"
    conn = SetConn([refusal])
    gs = GameState(conn)  # type: ignore[arg-type]
    out = asyncio.run(
        gs.set_city_production(7, "PROJECT", "PROJECT_LAUNCH_MOON_LANDING")
    )
    assert out.startswith("Error: CANNOT_PRODUCE")
    assert gs._production_touched == set()


def test_a_set_the_game_did_not_persist_does_not_mark_the_city() -> None:
    conn = SetConn(["OK:PRODUCING|BUILDING_GRANARY"], ["NOT_SET|unknown"])
    gs = GameState(conn)  # type: ignore[arg-type]
    out = asyncio.run(gs.set_city_production(7, "BUILDING", "BUILDING_GRANARY"))
    assert out.startswith("Error: SILENT_FAILURE")
    assert gs._production_touched == set()


def test_a_set_that_fails_mid_write_still_marks_the_city() -> None:
    conn = SetConn([], raises=ConnectionError("lost"))
    gs = GameState(conn)  # type: ignore[arg-type]
    with pytest.raises(ConnectionError):
        asyncio.run(gs.set_city_production(7, "BUILDING", "BUILDING_GRANARY"))
    assert gs._production_touched == {7}


def test_a_refused_set_before_the_resume_does_not_hide_a_completion(
    stubs, monkeypatch
):
    # The live case: a refused set during the pause must not hide the Satellite
    refusal = "ERR:CANNOT_PRODUCE|PROJECT_LAUNCH_MOON_LANDING cannot be produced"
    conn = SetConn([refusal])
    gs = State(conn)  # type: ignore[arg-type]
    gs._last_snapshot = _snap(
        219, _city(7, "Stirling", "PROJECT_LAUNCH_EARTH_SATELLITE")
    )
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 219
    out = asyncio.run(
        gs.set_city_production(7, "PROJECT", "PROJECT_LAUNCH_MOON_LANDING")
    )
    assert out.startswith("Error: CANNOT_PRODUCE")
    conn.write = []
    gs.live_snapshot = _snap(220, _city(7, "Stirling", "nothing"))
    out = _resume(monkeypatch, conn, gs)
    assert (
        "Stirling finished building PROJECT_LAUNCH_EARTH_SATELLITE. Now: nothing."
        in out
    )


def test_the_turn_start_item_completing_is_still_reported(stubs, monkeypatch):
    conn = Conn(220)
    gs = State(conn)  # type: ignore[arg-type]
    gs._last_snapshot = _snap(219, _city(7, "Stirling", "BUILDING_GRANARY"))
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 219
    gs.live_snapshot = _snap(
        220, _city(7, "Stirling", "nothing", ("BUILDING_GRANARY",))
    )
    out = _resume(monkeypatch, conn, gs)
    assert "Stirling finished building BUILDING_GRANARY. Now: nothing." in out
