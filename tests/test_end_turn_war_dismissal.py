"""A war declaration dismissed during end_turn: the turn report must match what the game did."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from civ_mcp import end_turn as et
from civ_mcp import lua as lq
from poll_fakes import with_counter


class Gs:
    def __init__(self, sessions):
        self.sessions = sessions
        self.writes: list[str] = []
        self.conn = SimpleNamespace(execute_write=self._write)
        self._pending_end_turn = True
        self._pending_end_turn_from = 100

    async def get_diplomacy_sessions(self):
        return self.sessions

    async def _write(self, lua, timeout=5.0):
        self.writes.append(lua)
        return []


def _war(
    name: str = "Spain", statement: str = "DECLARE_SURPRISE_WAR"
) -> SimpleNamespace:
    return SimpleNamespace(
        is_at_war=True,
        other_player_id=3,
        other_civ_name=name,
        other_leader_name="Philip II",
        dialogue_text="We are at war.",
        reason_text="",
        deal_summary="",
        deal_unconfirmed=False,
        buttons="",
        statement_type=statement,
    )


def _turns(monkeypatch, readings: list[int]) -> None:
    """Each poll reads the next value; the last value repeats."""
    seq = list(readings)

    async def turn_number(_gs):
        return seq.pop(0) if len(seq) > 1 else seq[0]

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(et, "_get_turn_number", turn_number)

    monkeypatch.setattr(et, "_read_turn_and_counter", with_counter(turn_number))
    monkeypatch.setattr(asyncio, "sleep", no_sleep)


def test_war_dismissal_reports_the_normal_advance_when_the_turn_moved(monkeypatch):
    gs = Gs([_war()])
    _turns(monkeypatch, [100, 100, 101])
    msg, advanced = asyncio.run(et._check_mid_turn_diplomacy(gs, "lua", 100))
    assert (msg, advanced) == (None, True)
    assert lq.build_diplomacy_respond(3, "EXIT") in gs.writes


def test_war_dismissal_without_an_advance_asks_for_a_turn_check_first(monkeypatch):
    gs = Gs([_war()])
    _turns(monkeypatch, [100])
    msg, advanced = asyncio.run(et._check_mid_turn_diplomacy(gs, "lua", 100))
    assert advanced is False
    assert msg.startswith("WAR DECLARED by Spain (Philip II)! Session dismissed.")
    assert "Check get_game_overview for the turn before calling end_turn again" in msg
    assert "Turn did not advance" not in msg
    assert "Reassess:" in msg


def test_war_dismissal_that_advances_after_the_window_is_not_claimed_as_advanced(
    monkeypatch,
):
    # The window is 20s: a turn that moves after it is only visible to the next check.
    gs = Gs([_war()])
    _turns(monkeypatch, [100] * 10 + [101])
    msg, advanced = asyncio.run(et._check_mid_turn_diplomacy(gs, "lua", 100))
    assert advanced is False and msg is not None
    assert "get_game_overview" in msg
