"""form_alliance re-reads the diplomatic state after a short wait and reports FORMED when it is allied.

The Lua call reads the state before the game settles, so REJECTED or FAILED can come back
for an alliance that exists. The re-read goes through get_diplomacy, the same read that
showed ALLIED live.
"""

from __future__ import annotations

import asyncio

import civ_mcp.lua as lq
from civ_mcp import game_state
from civ_mcp.game_state import GameState


def _civ(pid: int, name: str, state: str) -> str:
    return f"CIV|{pid}|{name}|Leader|1|0|{state}|0|0|0|0|0|0"


class _Conn:
    def __init__(
        self, proposal: list[str], states: list[str] | Exception, events: list[str]
    ):
        self.proposal = proposal
        self.states = states
        self.events = events

    async def execute_write(self, code: str, timeout: float = 5.0) -> list[str]:
        if "SendWorkingDeal" in code:
            self.events.append("proposal")
            return self.proposal
        self.events.append("states")
        if isinstance(self.states, Exception):
            raise self.states
        return self.states


def _run(
    monkeypatch, proposal, states, other: int = 2
) -> tuple[str, list[str], list[tuple]]:
    events: list[str] = []
    sleeps: list[tuple] = []

    async def _no_view(self, *args, **kwargs):
        return None

    async def _fake_sleep(delay, *args, **kwargs):
        sleeps.append(("sleep", delay))
        events.append("sleep")

    monkeypatch.setattr(GameState, "_close_diplomacy_view_after", _no_view)
    monkeypatch.setattr(game_state.asyncio, "sleep", _fake_sleep)
    gs = GameState(_Conn(proposal, states, events))
    out = asyncio.run(gs.form_alliance(other, "MILITARY"))
    return out, events, sleeps


ALLIED = [_civ(2, "Greece", "ALLIED"), "ALLIANCE|2|MILITARY|1"]
ALLIED_NO_TYPE = [_civ(2, "Greece", "ALLIED")]
FRIENDS = [_civ(2, "Greece", "DECLARED_FRIEND")]


def test_rejected_result_that_formed_reports_formed(monkeypatch) -> None:
    out, events, _ = _run(
        monkeypatch,
        ["OK:REJECTED|Greece rejected the MILITARY alliance proposal"],
        ALLIED,
    )
    assert out == "FORMED|MILITARY alliance formed with Greece"
    assert events == ["proposal", "sleep", "states"]


def test_accepted_result_reports_formed_after_the_reread(monkeypatch) -> None:
    out, _, _ = _run(
        monkeypatch, ["OK:ACCEPTED|MILITARY alliance formed with Greece"], ALLIED
    )
    assert out == "FORMED|MILITARY alliance formed with Greece"


def test_the_type_is_named_only_when_the_reread_shows_it(monkeypatch) -> None:
    out, _, _ = _run(
        monkeypatch,
        ["OK:REJECTED|Greece rejected the MILITARY alliance proposal"],
        ALLIED_NO_TYPE,
    )
    assert out == "FORMED|alliance formed with Greece"


def test_the_reread_type_wins_over_the_requested_one(monkeypatch) -> None:
    states = [_civ(2, "Greece", "ALLIED"), "ALLIANCE|2|RESEARCH|1"]
    out, _, _ = _run(
        monkeypatch,
        ["OK:REJECTED|Greece rejected the MILITARY alliance proposal"],
        states,
    )
    assert out == "FORMED|RESEARCH alliance formed with Greece"


def test_the_reread_waits_a_positive_time_before_reading(monkeypatch) -> None:
    _, events, sleeps = _run(
        monkeypatch,
        ["OK:REJECTED|Greece rejected the MILITARY alliance proposal"],
        ALLIED,
    )
    assert sleeps and sleeps[0][1] > 0
    assert events.index("sleep") < events.index("states")


def test_not_allied_after_the_wait_keeps_the_proposal_result(monkeypatch) -> None:
    out, _, _ = _run(
        monkeypatch,
        ["OK:REJECTED|Greece rejected the MILITARY alliance proposal"],
        FRIENDS,
    )
    assert out == "REJECTED|Greece rejected the MILITARY alliance proposal"


def test_unclear_status_stays_unclear_when_still_not_allied(monkeypatch) -> None:
    out, _, _ = _run(
        monkeypatch,
        ["OK:FAILED|Alliance proposal sent but status unclear (state=1)"],
        FRIENDS,
    )
    assert out == "FAILED|Alliance proposal sent but status unclear (state=1)"


def test_an_alliance_with_another_civ_does_not_count(monkeypatch) -> None:
    states = [_civ(2, "Greece", "DECLARED_FRIEND"), _civ(3, "Egypt", "ALLIED")]
    out, _, _ = _run(
        monkeypatch,
        ["OK:REJECTED|Greece rejected the MILITARY alliance proposal"],
        states,
    )
    assert out == "REJECTED|Greece rejected the MILITARY alliance proposal"


def test_a_refusal_is_returned_without_a_reread(monkeypatch) -> None:
    out, events, sleeps = _run(
        monkeypatch, ["ERR:ALREADY_ALLIED|Already in an alliance"], ALLIED
    )
    assert out == "Error: ALREADY_ALLIED|Already in an alliance"
    assert events == ["proposal"] and sleeps == []


def test_a_failed_reread_keeps_the_proposal_result(monkeypatch) -> None:
    out, _, _ = _run(
        monkeypatch,
        ["OK:REJECTED|Greece rejected the MILITARY alliance proposal"],
        RuntimeError("tuner dropped"),
    )
    assert out == "REJECTED|Greece rejected the MILITARY alliance proposal"


def test_the_lua_names_only_the_type_the_game_reports() -> None:
    lua = lq.build_form_alliance(2, "MILITARY")
    accepted = lua[lua.index("local postState") : lua.index("OK:ACCEPTED|")]
    assert "MILITARY" not in accepted.replace('"MILITARY","RELIGIOUS"', "")
