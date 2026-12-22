"""end_turn warns about met civs with no delegation or embassy from us."""

from __future__ import annotations

import asyncio

import civ_mcp.lua as lq
from civ_mcp import end_turn as et


def _civ(pid=3, name="Gaul", **kw) -> lq.CivInfo:
    fields = {
        "player_id": pid,
        "civ_name": name,
        "leader_name": "L",
        "has_met": True,
        "is_at_war": False,
        "has_delegation": False,
        "has_embassy": False,
        "available_actions": [],
    }
    fields.update(kw)
    return lq.CivInfo(**fields)


def _messages(civs):
    return [e.message for e in et._embassy_gap_events(civs)]


def test_delegation_offered_is_named_with_its_cost():
    assert _messages([_civ(available_actions=["DIPLOMATIC_DELEGATION"])]) == [
        "No delegation with Gaul (25g)"
    ]


def test_embassy_offered_after_diplomatic_service_is_named_with_its_cost():
    assert _messages([_civ(available_actions=["RESIDENT_EMBASSY"])]) == [
        "No embassy with Gaul (50g)"
    ]


def test_nothing_offered_stays_quiet():
    assert _messages([_civ()]) == []


def test_delegation_or_embassy_we_hold_is_fine():
    civs = [_civ(has_delegation=True), _civ(pid=4, has_embassy=True)]
    assert _messages(civs) == []


def test_offered_embassy_is_named_even_with_a_delegation_we_hold():
    assert _messages(
        [_civ(has_delegation=True, available_actions=["RESIDENT_EMBASSY"])]
    ) == ["No embassy with Gaul (50g)"]


def test_delegation_is_not_suggested_again_when_we_hold_one():
    civ = _civ(
        has_delegation=True,
        available_actions=["DIPLOMATIC_DELEGATION", "RESIDENT_EMBASSY"],
    )
    assert _messages([civ]) == ["No embassy with Gaul (50g)"]


def test_embassy_we_hold_is_not_suggested_again():
    assert (
        _messages([_civ(has_embassy=True, available_actions=["RESIDENT_EMBASSY"])])
        == []
    )


def test_war_unmet_and_already_represented_civs_are_skipped():
    civs = [
        _civ(is_at_war=True, available_actions=["DIPLOMATIC_DELEGATION"]),
        _civ(pid=4, has_met=False),
    ]
    assert _messages(civs) == []


def test_warning_is_low_priority_diplomacy_info():
    (event,) = et._embassy_gap_events(
        [_civ(available_actions=["DIPLOMATIC_DELEGATION"])]
    )
    assert event.priority == 3 and event.category == "diplomacy"


class Conn:
    async def execute_write(self, lua, timeout=5.0):
        return []

    async def execute_read(self, lua, timeout=5.0):
        return []


class WarningGS:
    """Everything else reads empty; only get_diplomacy carries data."""

    def __init__(self, civs=None, error=None):
        self.conn = Conn()
        self._civs = civs or []
        self._error = error

    async def get_diplomacy(self):
        if self._error is not None:
            raise self._error
        return self._civs


def _warnings(gs):
    events, _score = asyncio.run(et._check_empire_warnings(gs, None))  # type: ignore[arg-type]
    return [e.message for e in events if e.category == "diplomacy"]


def test_empire_warnings_include_the_embassy_gap():
    gs = WarningGS([_civ(available_actions=["DIPLOMATIC_DELEGATION"])])
    assert _warnings(gs) == ["No delegation with Gaul (25g)"]


def test_empire_warnings_survive_a_failed_diplomacy_read():
    assert _warnings(WarningGS(error=RuntimeError("lua error"))) == []
