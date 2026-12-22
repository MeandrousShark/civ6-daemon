"""form_alliance as paced steps: check, open, propose, answer, accept, close, outcome.

Each step is its own call. The session is closed only after the AI's
acknowledgement was processed, and nothing is sent when a check fails.
"""

from __future__ import annotations

import asyncio

import pytest
from trade_fakes import PROPOSED, AllianceConn, response_event

import civ_mcp.lua as lq
from civ_mcp.diplo_log import DiplomacyLogWatch
from civ_mcp.game_state import GameState

HEADER = "Game Turn, From, To, Initiator, Type, SubType, Message\n"
ACK_PENDING_ROW = "70, 3, 0, 0, MAKE_DEAL, NONE, ACKNOWLEDGE, Adding to pending\n"
ALLIED = ["CIV|3|Egypt|Leader|1|0|ALLIED|0|0|0|0|0|0", "ALLIANCE|3|MILITARY|1"]
FRIENDS = ["CIV|3|Egypt|Leader|1|0|DECLARED_FRIEND|0|0|0|0|0|0"]


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def fast(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", fast)


def _run(conn, gs: GameState | None = None) -> str:
    gs = gs or GameState(conn)  # type: ignore[arg-type]
    return asyncio.run(gs.form_alliance(3, "MILITARY"))


def _steps(conn) -> list[str]:
    return [s for s in conn.steps if s != "events"]


class LateAck(AllianceConn):
    """The AI's acknowledgement is processed only after a few polls."""

    def __init__(self, late_polls: int) -> None:
        super().__init__(other=3, states=ALLIED, post_state=0)
        self.late_polls = late_polls
        self.polls_before_send = 0

    def _events(self) -> list[str]:
        if not self.sent:
            self.polls_before_send += 1
            if self.polls_before_send <= self.late_polls:
                return ["REC|1", "SES|3", "SEQ|9"]
        return super()._events()


class AckQueued(AllianceConn):
    """The AI's acknowledgement is logged as queued and never processed."""

    def __init__(self, csv) -> None:
        super().__init__(other=3)
        self.csv = csv

    async def execute_write(self, lua, timeout=5.0):
        if 'print("REQUESTED")' in lua:
            with open(self.csv, "a") as fh:
                fh.write(ACK_PENDING_ROW)
            self.ack = False
        return await super().execute_write(lua, timeout)


# ---------------------------------------------------------------------------
# Outcomes
# ---------------------------------------------------------------------------


def test_accepted_alliance_is_accepted_once_and_reported_formed() -> None:
    conn = AllianceConn(other=3, post_state=0, states=ALLIED)
    conn.response = [response_event("ACCEPTED", "AI_ACCEPT_DEAL", PROPOSED)]
    out = _run(conn)
    assert out == "FORMED|MILITARY alliance formed with Egypt"
    assert _steps(conn) == [
        "check",
        "prepare",
        "request",
        "propose",
        "accept",
        "close",
        "outcome",
        "states",
    ]
    accept = next(w for w in conn.writes if "ACCEPT_SENT|" in w)
    assert "US|AGREEMENT|0|?|0" in accept  # the terms as built


def test_refused_alliance_is_not_accepted_and_reports_rejected() -> None:
    conn = AllianceConn(other=3, post_state=1, states=FRIENDS)
    conn.response = [response_event("REJECTED", "AI_REFUSE_DEAL", PROPOSED)]
    out = _run(conn)
    assert out == "REJECTED|Greece rejected the MILITARY alliance proposal"
    assert "accept" not in conn.steps
    assert any("local refused = true" in w for w in conn.writes)


def test_no_answer_is_an_error_when_the_reread_shows_no_alliance() -> None:
    conn = AllianceConn(other=3, post_state=1, states=FRIENDS)
    out = _run(conn)
    assert out.startswith("Error: Egypt did not answer the alliance proposal in time")
    assert "accept" not in conn.steps and "outcome" not in conn.steps
    assert _steps(conn)[-2:] == ["close", "states"]


def test_no_answer_reports_formed_when_the_reread_shows_the_alliance() -> None:
    conn = AllianceConn(other=3, post_state=1, states=ALLIED)
    out = _run(conn)
    assert out == (
        "FORMED|MILITARY alliance formed with Egypt\n"
        "The AI did not answer in time, but the state re-read shows the alliance formed."
    )
    assert "accept" not in conn.steps and "outcome" not in conn.steps
    assert _steps(conn)[-2:] == ["close", "states"]


def test_a_counter_is_not_accepted() -> None:
    conn = AllianceConn(other=3, post_state=1, states=FRIENDS)
    conn.response = [response_event("ADJUSTED", "NONE", PROPOSED)]
    out = _run(conn)
    assert "accept" not in conn.steps
    assert out.startswith("FAILED|Alliance proposal sent but status unclear")
    assert "counter proposal, so nothing was accepted" in out


def test_terms_that_changed_on_accept_are_not_accepted() -> None:
    conn = AllianceConn(other=3, post_state=1, states=FRIENDS)
    conn.response = [response_event("ACCEPTED", "AI_ACCEPT_DEAL", PROPOSED)]
    conn.terms_differ = True
    out = _run(conn)
    assert "accept" not in conn.steps and "accept_declined" in conn.steps
    assert out.startswith("FAILED|")
    assert "changed the alliance terms, so nothing was accepted" in out
    assert _steps(conn)[-1] == "states"


def test_terms_that_changed_on_accept_report_formed_when_the_reread_shows_it() -> None:
    conn = AllianceConn(other=3, post_state=1, states=ALLIED)
    conn.response = [response_event("ACCEPTED", "AI_ACCEPT_DEAL", PROPOSED)]
    conn.terms_differ = True
    out = _run(conn)
    assert "accept" not in conn.steps and "accept_declined" in conn.steps
    assert out == (
        "FORMED|MILITARY alliance formed with Egypt\n"
        "The AI changed the alliance terms, so nothing was accepted. "
        "The state re-read shows the alliance formed."
    )


def test_a_cleanup_warning_is_kept_when_the_alliance_is_formed() -> None:
    conn = AllianceConn(other=3, post_state=0, states=ALLIED)
    conn.response = [response_event("REJECTED", "AI_REFUSE_DEAL", PROPOSED)]
    conn.queue_reply = ["DQ|0|70|1|0|g1"]
    out = _run(conn)
    assert out.startswith("FORMED|MILITARY alliance formed with Egypt")
    assert "WARNING: an AI diplomacy request is queued" in out


# ---------------------------------------------------------------------------
# Acknowledgement ordering
# ---------------------------------------------------------------------------


def test_the_deal_is_sent_only_after_the_acknowledgement_is_processed() -> None:
    conn = LateAck(late_polls=3)
    conn.response = [response_event("ACCEPTED", "AI_ACCEPT_DEAL", PROPOSED)]
    out = _run(conn)
    assert out == "FORMED|MILITARY alliance formed with Egypt"
    before_send = conn.steps[: conn.steps.index("propose")]
    # three polls without the acknowledgement, then the one that has it
    assert before_send.count("events") >= 4
    assert conn.steps.index("accept") > conn.steps.index("propose")


def test_an_unprocessed_acknowledgement_is_never_closed(tmp_path) -> None:
    csv = tmp_path / "DiplomacyManager.csv"
    csv.write_text(HEADER)
    conn = AckQueued(csv)
    gs = GameState(conn)  # type: ignore[arg-type]
    gs._diplo_log = DiplomacyLogWatch(csv)
    out = _run(conn, gs)
    assert out.startswith("Error:") and "did not acknowledge" in out
    assert "left open on purpose" in out
    assert "propose" not in conn.steps and "close" not in conn.steps


# ---------------------------------------------------------------------------
# Checks send nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        "ERR:INVALID_PLAYER|Player not found",
        "ERR:NOT_MET|Have not met this civilization",
        "ERR:AT_WAR|Cannot ally while at war",
        "ERR:ALREADY_ALLIED|Already in an alliance",
        "ERR:NOT_FRIENDS|Must be declared friends first",
        "ERR:NO_CIVIC|Civil Service civic required for alliances",
    ],
)
def test_a_failed_check_reports_the_error_and_sends_nothing(code: str) -> None:
    conn = AllianceConn(other=3)
    conn.check_reply = [code]
    out = _run(conn)
    assert out == "Error: " + code[len("ERR:") :]
    assert conn.steps == ["check"]
    assert len(conn.writes) == 1
    assert not any(
        marker in conn.writes[0]
        for marker in ("RequestSession", "SendWorkingDeal", "CloseSession")
    )


def test_an_absent_alliance_system_sends_nothing() -> None:
    conn = AllianceConn(other=3)
    conn.check_reply = [
        lq.UNSUPPORTED_PREFIX + "Alliance types are not available (requires GS)"
    ]
    out = _run(conn)
    assert out == "Error: Alliance types are not available (requires GS)"
    assert conn.steps == ["check"]


def test_the_check_and_outcome_chunks_change_nothing_in_the_game() -> None:
    for lua in (
        lq.build_form_alliance(3, "MILITARY"),
        lq.build_alliance_outcome(3, "MILITARY", refused=False),
    ):
        for marker in ("RequestSession", "SendWorkingDeal", "CloseSession"):
            assert marker not in lua


def test_the_proposal_chunk_neither_requests_nor_closes_a_session() -> None:
    lua = lq.build_alliance_propose(3, "MILITARY", 9)
    assert "RequestSession" not in lua and "CloseSession" not in lua
    assert "SendWorkingDeal(DealProposalAction.PROPOSED" in lua
