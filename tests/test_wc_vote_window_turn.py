"""World Congress: the vote window shows rival favor even without a cost table, and votes
replies end with the turn they left the game on."""

from __future__ import annotations

import asyncio

from civ_mcp import server
from civ_mcp.game_state import GameState
from civ_mcp.lua.models import WorldCongressStatus
from civ_mcp.narrate import narrate_world_congress

COSTS = [0, 10, 30, 60, 100, 150, 210, 280, 360, 450, 550]


def _status(
    *, favor_costs, in_session: bool = False, favor: int = 120
) -> WorldCongressStatus:
    s = WorldCongressStatus(
        is_in_session=in_session,
        turns_until_next=-1 if in_session else 0,
        favor=favor,
        max_votes=11,
        favor_costs=favor_costs,
        resolutions=[],
        proposals=[],
    )
    s.rival_favor = [("Rome", 300), ("Gaul", 40)]
    return s


def test_rivals_line_has_max_votes_and_the_count_to_beat_them() -> None:
    out = narrate_world_congress(_status(favor_costs=COSTS))
    assert "Rivals: Rome 300 favor -> max 8 votes; Gaul 40 favor -> max 3 votes." in out
    assert "To beat any single rival on a resolution: 9 votes (360 favor)" in out


def test_rivals_are_still_listed_without_a_cost_table() -> None:
    out = narrate_world_congress(_status(favor_costs=[], in_session=True))
    assert "Rivals: Rome 300 favor; Gaul 40 favor." in out
    assert "No vote cost table" in out
    assert "max votes" not in out.split("No vote cost table")[0].split("Rivals:")[-1]


def test_no_rival_data_means_no_rivals_line() -> None:
    s = _status(favor_costs=COSTS)
    s.rival_favor = []
    assert "Rivals:" not in narrate_world_congress(s)


class _Conn:
    def __init__(self, turn_lines: list[str] | Exception) -> None:
        self.turn_lines = turn_lines

    async def execute_read(self, lua: str, timeout: float = 5.0) -> list[str]:
        if isinstance(self.turn_lines, Exception):
            raise self.turn_lines
        return self.turn_lines


def test_now_turn_line_reads_the_turn() -> None:
    assert asyncio.run(GameState(_Conn(["42"])).now_turn_line()) == "Now turn 42"  # type: ignore[arg-type]


def test_now_turn_line_says_unknown_when_unreadable() -> None:
    assert asyncio.run(GameState(_Conn([])).now_turn_line()) == "Now turn unknown"  # type: ignore[arg-type]
    assert (
        asyncio.run(GameState(_Conn(RuntimeError("gone"))).now_turn_line())
        == "Now turn unknown"
    )  # type: ignore[arg-type]


class _Game:
    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def queue_wc_votes(self, votes) -> str:
        return self.reply

    async def vote_special_session(self, votes, confirm_war, submit) -> str:
        return self.reply

    async def now_turn_line(self) -> str:
        return "Now turn 43"


def _patch(monkeypatch, reply: str) -> None:
    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game(reply))
    monkeypatch.setattr(server, "_logged", _logged)


def test_queue_wc_votes_reply_ends_with_the_turn(monkeypatch) -> None:
    _patch(monkeypatch, "Votes queued for the coming session.")
    out = asyncio.run(
        server.queue_wc_votes(
            None, '[{"hash": 1, "option": 1, "target": 0, "votes": 1}]'
        )
    )
    assert out == "Votes queued for the coming session.\nNow turn 43"


def test_vote_special_session_reply_ends_with_the_turn(monkeypatch) -> None:
    _patch(monkeypatch, "Special session: sent 1 vote(s).")
    out = asyncio.run(server.vote_special_session(None, "[]"))
    assert out == "Special session: sent 1 vote(s).\nNow turn 43"
