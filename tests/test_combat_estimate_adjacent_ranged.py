"""A ranged or bombard unit next to its target still shoots: the estimate is ranged, with no return fire."""

from __future__ import annotations

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.narrate import narrate_combat_estimate  # noqa: E402
from test_combat_estimate_requirements import FAKE_GAME  # noqa: E402

CATAPULT_UNITS = r"""
GameInfo.Units[3] = {UnitType = "UNIT_CATAPULT", Combat = 0, RangedCombat = 0, Bombard = 35,
    PromotionClass = "PROMOTION_CLASS_SIEGE", Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"}
"""

ARCHER, WARRIOR, CATAPULT = 2, 1, 3


def _estimate(att_type: int, target_x: int) -> lq.CombatEstimate:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATT_TYPE = att_type
    g.TGT_X = target_x
    g.DISTRICT = -1
    g.NO_REQ_TABLES = False
    g.ATT_PROMOS = lua.table_from({})
    g.DEF_PROMOS = lua.table_from({})
    lua.execute(FAKE_GAME)
    lua.execute(CATAPULT_UNITS)
    lua.execute(lq.build_combat_estimate_query(1, target_x, 10))
    est = lq.parse_combat_estimate(lines, 0, 0)
    assert est is not None, lines
    return est


def test_adjacent_archer_is_estimated_as_ranged_with_no_return_damage() -> None:
    est = _estimate(ARCHER, target_x=11)
    assert est.is_ranged is True
    assert est.attacker_cs == 25  # ranged strength, not the 15 melee CS
    assert est.est_damage_to_defender > 0
    assert est.est_damage_to_attacker == 0
    assert est.expected_damage_to_attacker == 0
    text = narrate_combat_estimate(est)
    assert "Combat Estimate (Ranged):" in text
    assert "Est damage to attacker" not in text
    assert "WARNING" not in text


def test_archer_two_tiles_away_is_still_ranged() -> None:
    est = _estimate(ARCHER, target_x=12)
    assert est.is_ranged is True
    assert est.attacker_cs == 25
    assert est.est_damage_to_attacker == 0


def test_adjacent_catapult_uses_bombard_strength_and_takes_no_return_damage() -> None:
    est = _estimate(CATAPULT, target_x=11)
    assert est.is_ranged is True
    assert est.attacker_cs == 35
    assert est.expected_damage_to_attacker == 0
    assert "Combat Estimate (Ranged):" in narrate_combat_estimate(est)


def test_adjacent_melee_unit_is_still_melee() -> None:
    est = _estimate(WARRIOR, target_x=11)
    assert est.is_ranged is False
    assert est.attacker_cs == 20
    assert est.est_damage_to_attacker > 0
    text = narrate_combat_estimate(est)
    assert "Combat Estimate (Melee):" in text
    assert "Est damage to attacker" in text
