"""vote_special_session reports the real vote count and any turn advance."""

from __future__ import annotations

import asyncio

import pytest

from civ_mcp.game_state import GameState


class Conn:
    """Turn reads return `turns` in order (then the last one); writes are scripted."""

    def __init__(self, vote, state, turns):
        self.vote, self.state, self.turns = vote, state, list(turns)

    async def execute_write(self, lua, timeout=5.0):
        return self.state if "WC_SS|" in lua else self.vote

    async def execute_read(self, lua, timeout=5.0):
        t = self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]
        return [str(t)]


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


def _vote(vote, state, turns, votes=5):
    gs = GameState(Conn(vote, state, turns))  # type: ignore[arg-type]
    return asyncio.run(
        gs.vote_special_session([{"sender": 1, "target": 0, "votes": -votes}])
    )


def test_count_is_the_sum_of_votes_not_the_proposal_count() -> None:
    out = _vote(
        ["OK:SPECIAL_VOTES|1|100|103|1"],
        ["WC_SS|98|1|ENDTURN_BLOCKING_UNITS|171|0"],
        [171],
    )
    assert "sent 5 vote(s) on 1 proposal(s)" in out
    assert "expected cost 100" in out and "spent 5" in out
    assert "expected cost was 100" in out  # favor drop does not match the cost


def test_a_turn_that_moved_on_is_called_out() -> None:
    out = _vote(["OK:SPECIAL_VOTES|1|100|103|1"], ["WC_SS|3|0||171|0"], [171, 171, 172])
    assert "Turn advanced to 172" in out and "ended turn 171" in out
    assert "Play turn 172 before calling end_turn" in out
    assert "Call end_turn() to continue" not in out


def test_unsettled_turn_with_nothing_blocking_warns() -> None:
    out = _vote(["OK:SPECIAL_VOTES|1|18|62|1"], ["WC_SS|44|0||171|0"], [171])
    assert "may still be ending this turn" in out and "get_game_overview" in out


def test_a_remaining_blocker_keeps_the_end_turn_hint() -> None:
    out = _vote(
        ["OK:SPECIAL_VOTES|1|18|62|1"],
        ["WC_SS|44|0|ENDTURN_BLOCKING_UNITS|171|0"],
        [171],
    )
    assert out.endswith("Turn 171. Call end_turn() to continue.")


# --- end_turn after a vote that already advanced the turn ---------------------------

from test_end_turn_stale_resume import Conn as TurnConn  # noqa: E402
from test_end_turn_stale_resume import _paused_at_154, _run, stubs  # noqa: E402,F401


def test_end_turn_after_an_advancing_vote_says_so(stubs, monkeypatch) -> None:  # noqa: F811
    conn = TurnConn(155)
    gs = _paused_at_154(conn, resumed=True)
    out = _run(monkeypatch, conn, gs)
    assert "special session vote had already advanced the game to turn 155" in out
