"""end_turn dismisses a session only when the AI's statement is a war declaration.

is_at_war alone is not a declaration: an enemy's deal offer or warning stays open
and is reported under its statement type.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from civ_mcp import end_turn as et


class Gs:
    def __init__(self, sessions):
        self.sessions = sessions
        self.writes: list[str] = []
        self.conn = SimpleNamespace(execute_write=self._write)
        self._pending_end_turn = True
        self._pending_end_turn_from = 100
        self._diplo_counter_seen = None

    async def get_diplomacy_sessions(self):
        return self.sessions

    async def _write(self, lua, timeout=5.0):
        self.writes.append(lua)
        return []

    def exits(self, player_id: int) -> int:
        return sum(1 for w in self.writes if w == _exit(player_id))


def _exit(player_id: int) -> str:
    import civ_mcp.lua as lq

    return lq.build_diplomacy_respond(player_id, "EXIT")


def _session(
    name: str,
    leader: str,
    player_id: int,
    statement: str,
    *,
    at_war: bool,
    deal: str = "",
) -> SimpleNamespace:
    return SimpleNamespace(
        is_at_war=at_war,
        other_player_id=player_id,
        other_civ_name=name,
        other_leader_name=leader,
        dialogue_text="Words.",
        reason_text="",
        deal_summary=deal,
        deal_unconfirmed=False,
        buttons="",
        statement_type=statement,
    )


def _spain(statement: str = "DECLARE_SURPRISE_WAR") -> SimpleNamespace:
    return _session("Spain", "Philip II", 3, statement, at_war=True)


def _mali(at_war: bool = False) -> SimpleNamespace:
    return _session(
        "Mali", "Mansa Musa", 4, "WARNING_DONT_SETTLE_NEAR_ME", at_war=at_war
    )


def _no_clock(monkeypatch, turns: list[int]) -> None:
    seq = list(turns)

    async def turn_number(_gs):
        return seq.pop(0) if len(seq) > 1 else seq[0]

    async def counter(gs):
        return await turn_number(gs), None

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(et, "_get_turn_number", turn_number)
    monkeypatch.setattr(et, "_read_turn_and_counter", counter)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)


def _check(gs):
    return asyncio.run(et._check_mid_turn_diplomacy(gs, "lua", 100))


def test_enemy_deal_offer_at_war_is_not_dismissed(monkeypatch):
    gs = Gs([_session("Greece", "Pericles", 5, "MAKE_DEAL", at_war=True)])
    _no_clock(monkeypatch, [100])
    msg, advanced = _check(gs)
    assert advanced is False
    assert gs.exits(5) == 0
    assert "WAR DECLARED" not in msg
    assert "[deal offer, MAKE_DEAL]" in msg
    assert "is a deal offer (maybe peace), not a war declaration" in msg
    assert gs._pending_end_turn is True


def test_enemy_peace_offer_at_war_is_not_dismissed(monkeypatch):
    gs = Gs([_session("Greece", "Pericles", 5, "MAKE_PEACE", at_war=True)])
    _no_clock(monkeypatch, [100])
    msg, _ = _check(gs)
    assert gs.exits(5) == 0
    assert "MAKE_PEACE" in msg


def test_known_warning_at_war_is_reported_and_left_open(monkeypatch):
    gs = Gs(
        [_session("Mali", "Mansa Musa", 4, "WARNING_DONT_SETTLE_NEAR_ME", at_war=True)]
    )
    _no_clock(monkeypatch, [100])
    msg, _ = _check(gs)
    assert gs.exits(4) == 0
    assert "WARNING_DONT_SETTLE_NEAR_ME" in msg and "WAR DECLARED" not in msg


def test_unknown_statement_at_war_is_reported_and_left_open(monkeypatch):
    gs = Gs([_session("Persia", "Cyrus", 6, "", at_war=True)])
    _no_clock(monkeypatch, [100])
    msg, _ = _check(gs)
    assert gs.exits(6) == 0
    assert "statement unknown" in msg and "WAR DECLARED" not in msg


def test_declaration_without_being_at_war_is_not_dismissed(monkeypatch):
    gs = Gs([_session("Rome", "Trajan", 7, "DECLARE_SURPRISE_WAR", at_war=False)])
    _no_clock(monkeypatch, [100])
    msg, _ = _check(gs)
    assert gs.exits(7) == 0
    assert "WAR DECLARED" not in msg


def test_real_war_declaration_is_dismissed_and_named_once(monkeypatch):
    gs = Gs([_spain()])
    _no_clock(monkeypatch, [100] * 12)
    msg, advanced = _check(gs)
    assert advanced is False
    assert gs.exits(3) == 1
    assert msg.count("WAR DECLARED by Spain (Philip II)") == 1
    assert "Spain (Philip II), Spain (Philip II)" not in msg


def test_war_and_another_session_are_reported_together(monkeypatch):
    gs = Gs([_spain(), _mali()])
    _no_clock(monkeypatch, [100])
    msg, advanced = _check(gs)
    assert advanced is False
    assert gs.exits(3) == 1 and gs.exits(4) == 0
    assert msg.startswith("WAR DECLARED by Spain (Philip II)! (auto-dismissed)")
    assert "Mali (Mansa Musa) [active, WARNING_DONT_SETTLE_NEAR_ME]" in msg
    assert "Use respond_to_diplomacy" in msg


def test_session_that_appears_after_a_war_is_reported_with_it(monkeypatch):
    # The first sweep sees only the war. Then the counter rises during the 20s
    # window and the re-check finds Mali's warning: both go in one report.
    sessions = [[_spain()], [_spain(), _mali()]]
    calls = {"n": 0}

    class Recheck(Gs):
        async def get_diplomacy_sessions(self):
            index = min(calls["n"], len(sessions) - 1)
            calls["n"] += 1
            return sessions[index]

    gs = Recheck([])
    gs._diplo_counter_seen = 0
    counters = iter([1, 1, 1])

    async def turn_and_counter(_gs):
        return 100, next(counters, 1)

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(et, "_read_turn_and_counter", turn_and_counter)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    msg, advanced = _check(gs)
    assert advanced is False
    assert gs.exits(3) == 1 and gs.exits(4) == 0
    assert msg.startswith("WAR DECLARED by Spain (Philip II)! (auto-dismissed)")
    assert "Mali (Mansa Musa) [active, WARNING_DONT_SETTLE_NEAR_ME]" in msg
    assert gs._pending_end_turn is True
