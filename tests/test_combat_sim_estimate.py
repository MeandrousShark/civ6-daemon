"""The combat estimate carries the engine's own combat sim and shows it in the estimate text."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.narrate import narrate_combat_estimate  # noqa: E402
from test_combat_estimate_requirements import FAKE_GAME  # noqa: E402

SIM_FAKE = r"""
do
    local a = UnitManager.GetUnit()
    a.GetComponentID = function() return 1 end
    for d in Map.GetUnitsAt(TGT_X):Units() do d.GetComponentID = function() return 2 end end
end
CombatResultParameters = {ATTACKER = "att", DEFENDER = "def", COMBAT_STRENGTH = "cs", DAMAGE_TO = "dmg"}
if SIM_MODE ~= "missing" then
    CombatManager = {SimulateAttackVersus = function(attId, defId)
        if SIM_MODE == "nil" then return nil end
        if SIM_MODE == "boom" then error("sim failed") end
        assert(attId == 1 and defId == 2)
        return {att = {cs = 52, dmg = 9}, def = {cs = 38.4, dmg = 31}}
    end}
end
"""


def _estimate(sim_mode: str) -> lq.CombatEstimate:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    g = lua.globals()
    lines: list[str] = []
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATT_TYPE = 0
    g.TGT_X = 11
    g.DISTRICT = -1
    g.NO_REQ_TABLES = False
    g.SIM_MODE = sim_mode
    g.ATT_PROMOS = lua.table_from({})
    g.DEF_PROMOS = lua.table_from({})
    lua.execute(FAKE_GAME)
    lua.execute(SIM_FAKE)
    lua.execute(lq.build_combat_estimate_query(1, 11, 10))
    est = lq.parse_combat_estimate(lines, 0, 0)
    assert est is not None, lines
    return est


def test_engine_sim_numbers_are_carried_on_the_estimate() -> None:
    est = _estimate("ok")
    assert est.sim == lq.CombatSim(
        attacker_cs=52, defender_cs=38, damage_to_defender=31, damage_to_attacker=9
    )
    assert est.expected_damage_to_defender == 31
    assert est.expected_damage_to_attacker == 9
    # The formula estimate is still computed alongside it
    assert est.est_damage_to_defender > 0


def test_estimate_text_shows_the_sim_line() -> None:
    text = narrate_combat_estimate(_estimate("ok"))
    assert "Engine sim: CS 52 vs 38, damage to defender 31, to attacker 9" in text


@pytest.mark.parametrize("mode", ["nil", "boom", "missing"])
def test_estimate_falls_back_when_the_sim_is_unavailable(mode: str) -> None:
    est = _estimate(mode)
    assert est.sim is None
    assert est.expected_damage_to_defender == est.est_damage_to_defender
    assert "Engine sim" not in narrate_combat_estimate(est)


def test_sim_decides_likely_kill() -> None:
    est = _estimate("ok")
    est.defender_hp = 30
    assert "LIKELY KILL" in narrate_combat_estimate(est)
    est.defender_hp = 100
    assert "LIKELY KILL" not in narrate_combat_estimate(est)


def test_old_nine_field_estimate_line_still_parses() -> None:
    line = "ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|25|20|1||100|100"
    est = lq.parse_combat_estimate([line], 0, 0)
    assert est is not None and est.sim is None


def test_ranged_estimate_has_no_damage_to_attacker() -> None:
    line = "ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|25|20|1||100|100|25,20,33,0"
    est = lq.parse_combat_estimate([line], 0, 0)
    assert est is not None and est.sim is not None
    assert est.expected_damage_to_attacker == 0
    assert "to attacker" not in narrate_combat_estimate(est).split("Engine sim:")[1]
