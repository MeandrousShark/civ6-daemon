"""end_turn returns an AI statement to us as soon as the recorder's counter rises.

Each poll reads the turn and the counter in one GameCore read. A rise probes the
sessions once; a missing counter leaves the 45s probe as the only check.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import civ_mcp.lua as lq
from civ_mcp import end_turn as et
from civ_mcp.game_state import GameState

MALI = lq.DiplomacySession(
    session_id=9,
    other_player_id=3,
    other_civ_name="Mali",
    other_leader_name="Mansa Musa",
    choices=[],
    dialogue_text="Our lands are ours alone.",
    buttons="",
    statement_type="WARNING_DONT_SETTLE_NEAR_ME",
)


def _snap(turn: int) -> lq.TurnSnapshot:
    return lq.TurnSnapshot(
        turn=turn, units={}, cities={}, current_research="", current_civic=""
    )


class Game:
    """A scripted engine during an AI pause.

    ``counters[i]`` is the recorder counter on read ``i`` (read 0 is the baseline
    taken just before the request; the last value repeats). The turn moves on from
    read ``advance_read``. Mali's session is visible from read ``session_from_read``
    on, or from virtual time ``session_at`` on, whichever is set. Reads before the
    send (the pre-send session check) see nothing unless ``session_at`` is 0.
    """

    def __init__(
        self,
        turn: int,
        counters,
        *,
        advance_read: int | None = None,
        session_from_read: int | None = None,
        session_at: float | None = None,
    ):
        self.start = turn
        self.counters = counters
        self.advance_read = advance_read
        self.session_from_read = session_from_read
        self.session_at = session_at
        self.reads = -1
        self.clock = 0.0
        self.sent = 0
        self.writes: list[str] = []

    @property
    def turn(self) -> int:
        advanced = self.advance_read is not None and self.reads >= self.advance_read
        return self.start + (1 if advanced else 0)

    def counter(self):
        return self.counters[min(max(self.reads, 0), len(self.counters) - 1)]

    def sessions(self) -> list[lq.DiplomacySession]:
        if self.session_from_read is not None and self.reads >= self.session_from_read:
            return [MALI]
        if self.session_at is not None and self.clock >= self.session_at:
            return [MALI]
        return []


class Conn:
    def __init__(self, game: Game):
        self.game = game

    async def execute_write(self, lua, timeout=5.0):
        self.game.writes.append(lua)
        if lua == lq.build_end_turn():
            self.game.sent += 1
        return []

    async def execute_read(self, lua, timeout=5.0):
        if lua == et._TURN_AND_COUNTER_LUA:
            self.game.reads += 1
            counter = self.game.counter()
            shown = "nil" if counter is None else str(counter)
            return [str(self.game.turn), f"DIPLO|{shown}"]
        return []


class State(GameState):
    async def get_diplomacy_sessions(self):
        return self.conn.game.sessions()

    async def _take_snapshot(self, overview=None):
        return _snap(self.conn.game.turn)


@pytest.fixture
def run(monkeypatch):
    """Run execute_end_turn against a scripted Game.

    Returns ``_run(game) -> (out, probes, sleeps, gs)``. ``probes`` holds the read
    count at each call of the diplomacy probe; ``sleeps`` the delays requested.
    """
    current: dict[str, Game] = {}
    sleeps: list[float] = []
    probes: list[int] = []

    async def fake_sleep(delay):
        sleeps.append(delay)
        if "game" in current:
            current["game"].clock += delay

    async def none(*_a, **_k):
        return None

    async def empty(*_a, **_k):
        return ""

    async def not_dropped(*_a, **_k):
        return False

    async def no_units(*_a, **_k):
        return set()

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(et, "_end_turn_gate", none)
    monkeypatch.setattr(et, "_close_diplomacy_before_end_turn", none)
    monkeypatch.setattr(et, "_stuck_reply_refusal", none)
    monkeypatch.setattr(et, "_world_congress_gate", none)
    monkeypatch.setattr(et, "_special_session_message", none)
    monkeypatch.setattr(et, "_first_blocker_hint", empty)
    monkeypatch.setattr(et, "_read_unit_ids", no_units)
    monkeypatch.setattr(et, "_end_turn_request_dropped", not_dropped)

    original = et._check_mid_turn_diplomacy

    async def counted(gs, lua, turn_before):
        probes.append(gs.conn.game.reads)
        return await original(gs, lua, turn_before)

    monkeypatch.setattr(et, "_check_mid_turn_diplomacy", counted)

    def _run(game: Game):
        current["game"] = game
        gs = State(Conn(game))  # type: ignore[arg-type]
        gs._last_snapshot = _snap(game.start)

        async def turn_number(_gs):
            return game.turn

        monkeypatch.setattr(et, "_get_turn_number", turn_number)
        out = asyncio.run(et.execute_end_turn(gs))
        return out, probes, sleeps, gs

    return _run


def test_a_statement_to_us_is_returned_on_the_first_rise(run):
    game = Game(100, [0, 1], session_from_read=1)
    out, probes, sleeps, gs = run(game)
    assert "Mali" in out and "WARNING_DONT_SETTLE_NEAR_ME" in out
    assert probes == [1], "probed once, on the poll that saw the rise"
    assert game.clock < 5, "returned well before the 45s probe"
    assert gs._pending_end_turn is True and game.sent == 1


def test_a_rise_that_finds_nothing_is_probed_once_and_polling_goes_on(run):
    game = Game(100, [0, 1], advance_read=5)
    out, probes, _, _ = run(game)
    assert out.startswith("Turn 100 -> 101")
    assert probes == [1], "no second probe while the counter stays put"


def test_each_new_rise_is_probed_again(run):
    game = Game(100, [0, 1, 2], session_from_read=2)
    out, probes, _, _ = run(game)
    assert probes == [1, 2]
    assert "Mali" in out


def test_a_missing_counter_keeps_the_45_second_probe(run):
    game = Game(100, [None], session_at=50)
    out, probes, sleeps, _ = run(game)
    assert "Mali" in out
    assert len(probes) == 1, "one probe, from the 45s fallback"
    assert sum(sleeps) >= 45


def test_the_counter_at_the_send_is_the_baseline(run):
    # Read 0 (the baseline) is 3: the same count on the polls is not a rise.
    game = Game(100, [3, 3, 3], advance_read=3)
    out, probes, _, _ = run(game)
    assert out.startswith("Turn 100 -> 101")
    assert probes == []


def test_the_recorder_is_installed_before_the_request(run):
    game = Game(100, [0, 0], advance_read=2)
    run(game)
    install = lq.build_recorder_install()
    assert install in game.writes
    assert game.writes.index(install) < game.writes.index(lq.build_end_turn())


def test_turn_and_counter_read_parses_both_values():
    class Lines:
        def __init__(self, lines):
            self.lines = lines

        async def execute_read(self, lua, timeout=5.0):
            return self.lines

    def read(lines):
        gs = SimpleNamespace(conn=Lines(lines))
        return asyncio.run(et._read_turn_and_counter(gs))

    assert read(["155", "DIPLO|2"]) == (155, 2)
    assert read(["155", "DIPLO|nil"]) == (155, None)
    assert read([]) == (None, None)


def test_rise_needs_a_known_earlier_counter():
    gs = SimpleNamespace(_diplo_counter_seen=None)
    readings = [None, 0, 0, 1, 1, 0, 1]
    seen = [et._diplo_rose(gs, value) for value in readings]
    assert seen == [False, False, False, True, False, False, True]
