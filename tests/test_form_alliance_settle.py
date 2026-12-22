"""form_alliance re-reads the diplomatic state after a short wait and reports FORMED when it is allied.

The outcome read runs once the session is closed, so REJECTED or FAILED can come back
for an alliance that exists. The re-read goes through get_diplomacy, the same read that
showed ALLIED live.
"""

from __future__ import annotations

import asyncio

import civ_mcp.lua as lq
from civ_mcp import game_state
from civ_mcp.game_state import GameState
from trade_fakes import PROPOSED, AllianceConn, response_event

OTHER = 2


def _civ(pid: int, name: str, state: str) -> str:
    return f"CIV|{pid}|{name}|Leader|1|0|{state}|0|0|0|0|0|0"


def _answer(act: str, sub: str = "NONE") -> list[str]:
    return [response_event(act, sub, PROPOSED, player=OTHER)]


def _run(monkeypatch, response, states, post_state: int = 1, check=None):
    conn = AllianceConn(other=OTHER, post_state=post_state, states=states)
    conn.response = response
    if check is not None:
        conn.check_reply = check
    sleeps: list[float] = []

    async def _no_view(self, *args, **kwargs):
        return None

    async def _fake_sleep(delay, *args, **kwargs):
        sleeps.append(delay)
        conn.steps.append("sleep")

    monkeypatch.setattr(GameState, "_close_diplomacy_view_after", _no_view)
    monkeypatch.setattr(game_state.asyncio, "sleep", _fake_sleep)
    out = asyncio.run(GameState(conn).form_alliance(OTHER, "MILITARY"))
    return out, conn, sleeps


ALLIED = [_civ(2, "Greece", "ALLIED"), "ALLIANCE|2|MILITARY|1"]
ALLIED_NO_TYPE = [_civ(2, "Greece", "ALLIED")]
FRIENDS = [_civ(2, "Greece", "DECLARED_FRIEND")]
REFUSED = _answer("REJECTED", "AI_REFUSE_DEAL")


def test_rejected_result_that_formed_reports_formed(monkeypatch) -> None:
    out, conn, _ = _run(monkeypatch, REFUSED, ALLIED, post_state=0)
    assert out == "FORMED|MILITARY alliance formed with Greece"
    assert conn.steps[-3:] == ["outcome", "sleep", "states"]


def test_accepted_result_reports_formed_after_the_reread(monkeypatch) -> None:
    out, conn, _ = _run(
        monkeypatch, _answer("ACCEPTED", "AI_ACCEPT_DEAL"), ALLIED, post_state=0
    )
    assert out == "FORMED|MILITARY alliance formed with Greece"
    assert "accept" in conn.steps


def test_the_type_is_named_only_when_the_reread_shows_it(monkeypatch) -> None:
    out, _, _ = _run(monkeypatch, REFUSED, ALLIED_NO_TYPE, post_state=0)
    assert out == "FORMED|alliance formed with Greece"


def test_the_reread_type_wins_over_the_requested_one(monkeypatch) -> None:
    states = [_civ(2, "Greece", "ALLIED"), "ALLIANCE|2|RESEARCH|1"]
    out, _, _ = _run(monkeypatch, REFUSED, states, post_state=0)
    assert out == "FORMED|RESEARCH alliance formed with Greece"


def test_the_reread_waits_a_positive_time_before_reading(monkeypatch) -> None:
    _, conn, sleeps = _run(monkeypatch, REFUSED, ALLIED, post_state=0)
    assert conn.steps[conn.steps.index("states") - 1] == "sleep"
    assert sleeps and sleeps[-1] > 0


def test_not_allied_after_the_wait_keeps_the_proposal_result(monkeypatch) -> None:
    out, _, _ = _run(monkeypatch, REFUSED, FRIENDS, post_state=1)
    assert out == "REJECTED|Greece rejected the MILITARY alliance proposal"


def test_unclear_status_stays_unclear_when_still_not_allied(monkeypatch) -> None:
    out, _, _ = _run(monkeypatch, _answer("EQUALIZE_FAILED"), FRIENDS, post_state=1)
    assert out == "FAILED|Alliance proposal sent but status unclear (state=1)"


def test_an_alliance_with_another_civ_does_not_count(monkeypatch) -> None:
    states = [_civ(2, "Greece", "DECLARED_FRIEND"), _civ(3, "Egypt", "ALLIED")]
    out, _, _ = _run(monkeypatch, REFUSED, states, post_state=1)
    assert out == "REJECTED|Greece rejected the MILITARY alliance proposal"


def test_a_refusal_is_returned_without_a_reread(monkeypatch) -> None:
    out, conn, sleeps = _run(
        monkeypatch,
        [],
        ALLIED,
        check=["ERR:ALREADY_ALLIED|Already in an alliance"],
    )
    assert out == "Error: ALREADY_ALLIED|Already in an alliance"
    assert conn.steps == ["check"] and sleeps == []


def test_a_failed_reread_keeps_the_proposal_result(monkeypatch) -> None:
    out, _, _ = _run(monkeypatch, REFUSED, RuntimeError("tuner dropped"), post_state=1)
    assert out == "REJECTED|Greece rejected the MILITARY alliance proposal"


def test_the_outcome_names_only_the_type_the_game_reports() -> None:
    lua = lq.build_alliance_outcome(2, "MILITARY", refused=True)
    accepted = lua[lua.index("local postState") : lua.index("OK:ACCEPTED|")]
    assert "MILITARY" not in accepted.replace('"MILITARY","RELIGIOUS"', "")
