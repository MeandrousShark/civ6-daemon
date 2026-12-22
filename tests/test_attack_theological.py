"""Theological combat: a religious unit attacks a rival religious unit via MOVE_TO + ATTACK."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402
from civ_mcp.narrate import narrate_combat_estimate  # noqa: E402
from test_attack_ghost_embarked import FAKE  # noqa: E402

WARRIOR, SPEARMAN, APOSTLE, MISSIONARY = 0, 3, 4, 5

EXTRA = r"""
GameInfo.Units[4] = {UnitType = "UNIT_APOSTLE", Combat = 0, RangedCombat = 0, Range = 0,
    Domain = "DOMAIN_LAND", ReligiousStrength = 110, SpreadCharges = 3}
GameInfo.Units[5] = {UnitType = "UNIT_MISSIONARY", Combat = 0, RangedCombat = 0, Range = 0,
    Domain = "DOMAIN_LAND", ReligiousStrength = 100, SpreadCharges = 3}
CombatResultParameters = {ATTACKER = "att", DEFENDER = "def", COMBAT_STRENGTH = "cs", DAMAGE_TO = "dmg"}
CombatManager = {SimulateAttackVersus = function(a, d)
    return {att = {cs = 110, dmg = 41}, def = {cs = 98, dmg = 77}}
end}
unit.GetComponentID = function() return 1 end
unit.GetReligionType = function() return 2 end
enemy.GetReligionType = function() return SAME_RELIGION and 2 or 3 end
"""

# Live InGame: Map.GetUnitsAt leaves religious units out; only each owner's unit list has them.
HIDE_RELIGIOUS_FROM_TILES = r"""
local realGetUnitsAt = Map.GetUnitsAt
Map.GetUnitsAt = function(x, y)
    local list = realGetUnitsAt(x, y)
    if list == nil then return nil end
    local keep = {}
    for u in list:Units() do
        local info = GameInfo.Units[u:GetType()]
        if not (info and (info.ReligiousStrength or 0) > 0) then keep[#keep + 1] = u end
    end
    return {Units = function()
        local i = 0
        return function() i = i + 1; return keep[i] end
    end}
end
for _, p in pairs(Players) do p.IsAlive = function() return true end end
"""


def _run(
    builder,
    *,
    attacker=APOSTLE,
    defender=APOSTLE,
    can_op="mv",
    at_peace=False,
    same_religion=False,
    extra="",
):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATTACKER_TYPE, g.DEFENDER_TYPE = attacker, defender
    g.COMPONENT_ID, g.IN_OWNER_LIST, g.WATER, g.CAN_OP = 1234, True, False, can_op
    lua.execute("REQ = {}")
    g.ENEMY_OWNER = 5 if at_peace else 63
    g.AT_PEACE = at_peace
    g.SAME_RELIGION = same_religion
    # `unit` is local to FAKE, so the extras go in the same chunk
    game = FAKE.replace("return 63 end", "return ENEMY_OWNER end").replace(
        "[63] = {GetUnits", "[ENEMY_OWNER] = {GetUnits"
    )
    lua.execute(game.replace("UnitManager = {", EXTRA + "\nUnitManager = {", 1))
    lua.execute(
        "Players[0].GetDiplomacy = function() return {IsAtWarWith = function() return not AT_PEACE end} end"
    )
    lua.execute(HIDE_RELIGIOUS_FROM_TILES)
    if extra:
        lua.execute(extra)
    lua.execute(builder(1, 6, 4))
    req = lua.globals().REQ
    return lines, [req[i] for i in range(1, len(req) + 1)]


def test_apostle_attacks_a_rival_apostle_with_the_move_attack_operation() -> None:
    lines, requests = _run(lq.build_attack_unit)
    assert requests == ["mv"]
    rep = next(l for l in lines if l.startswith("OK:THEOLOGICAL_ATTACK|"))
    assert "target:UNIT_APOSTLE at (6,4)" in rep
    assert "enemy HP:100 -> ?/100" in rep and "your HP:100 -> ?" in rep
    assert "sim:110,98,77,41" in rep and "from:5,4" in rep


def test_attack_and_estimate_need_no_war() -> None:
    lines, requests = _run(lq.build_attack_unit, at_peace=True)
    assert requests == ["mv"]
    assert any(l.startswith("OK:THEOLOGICAL_ATTACK|") for l in lines)
    lines, _ = _run(lq.build_combat_estimate_query, at_peace=True)
    assert any(l.startswith("ESTIMATE|") for l in lines), lines


def test_a_unit_of_our_own_religion_is_not_a_target() -> None:
    lines, requests = _run(lq.build_attack_unit, at_peace=True, same_religion=True)
    assert requests == []
    assert any(l.startswith("ERR:NO_ENEMY|") for l in lines)


def test_a_military_attacker_still_needs_war() -> None:
    lines, requests = _run(
        lq.build_attack_unit, attacker=0, defender=SPEARMAN, at_peace=True
    )
    assert requests == []
    assert any(l.startswith("ERR:NOT_AT_WAR|") for l in lines)


def test_religious_unit_ignores_a_military_unit_on_the_tile() -> None:
    lines, requests = _run(lq.build_attack_unit, defender=SPEARMAN)
    assert requests == []
    err = next(l for l in lines if l.startswith("ERR:NO_ENEMY|"))
    assert "religious units can only attack religious units of another religion" in err


def test_blocked_attack_is_reported_and_not_requested() -> None:
    lines, requests = _run(lq.build_attack_unit, can_op="nope")
    assert requests == []
    assert any(l.startswith("ERR:ATTACK_BLOCKED|") for l in lines)


def test_military_attacker_path_is_unchanged() -> None:
    lines, requests = _run(lq.build_attack_unit, attacker=0, defender=SPEARMAN)
    assert requests == ["mv"]
    assert any(l.startswith("OK:MELEE_ATTACK|") for l in lines)


def test_estimate_uses_religious_strength_and_the_engine_sim() -> None:
    lines, _ = _run(lq.build_combat_estimate_query)
    est = lq.parse_combat_estimate(lines, 0, 0)
    assert est is not None, lines
    assert (est.attacker_cs, est.defender_cs) == (110, 110)
    assert est.sim == lq.CombatSim(110, 98, 77, 41)
    assert est.expected_damage_to_defender == 77
    text = narrate_combat_estimate(est)
    assert (
        "Theological" in text
        and "Engine sim" in text
        and "damage to defender 77" in text
    )


def test_estimate_without_a_religious_target_errors() -> None:
    lines, _ = _run(lq.build_combat_estimate_query, defender=SPEARMAN)
    assert any(l.startswith("ERR:NO_ENEMY|") for l in lines)


# --- readback --------------------------------------------------------------------


class _Conn:
    """Scripted game: estimate, then the attack line, then a followup with the real damage."""

    def __init__(self, attack_line: str, followup: list[str]):
        self.attack_line = attack_line
        self.followup = followup

    async def execute_write(self, lua: str, timeout: float = 5.0):
        if "ESTIMATE|" in lua:
            return [
                "ESTIMATE|UNIT_APOSTLE|UNIT_APOSTLE|110|110|0|theological combat (x)|100|100|110,98,77,41"
            ]
        if "THEOLOGICAL_ATTACK" in lua:
            return [self.attack_line]
        if "ATTACKER|" in lua:
            return self.followup
        return []


def test_attack_unit_reports_damage_dealt_and_taken(monkeypatch) -> None:
    async def no_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    monkeypatch.setattr(lq, "build_combat_estimate_query", lambda *a: "ESTIMATE|")
    monkeypatch.setattr(lq, "build_attack_unit", lambda *a: "THEOLOGICAL_ATTACK")
    followup = ["ATTACKER|59/100|5,4", "UNIT|UNIT_APOSTLE|23/100|owner:2"]
    gs = GameState(
        _Conn(
            "OK:THEOLOGICAL_ATTACK|target:UNIT_APOSTLE at (6,4)|enemy HP:100 -> ?/100"
            "|your HP:100 -> ?|sim:110,98,77,41|from:5,4",
            followup,
        )
    )  # type: ignore[arg-type]
    gs._local_player_id = 0

    async def no_popup(*a, **k):
        return ""

    monkeypatch.setattr(gs, "dismiss_popup", no_popup)
    out = asyncio.run(gs.attack_unit(1, 6, 4))
    assert "Theological" in out
    assert "enemy HP:100 -> 23/100" in out and "your HP:100 -> 59" in out
    assert "damage dealt:77" in out


# --- get_units CAN ATTACK ------------------------------------------------------------

from test_units_attack_fog import FAKE as UNITS_FAKE  # noqa: E402

REL_ROW = '{UnitType = "UNIT_APOSTLE", Combat = 0, RangedCombat = 0, Range = 0, ReligiousStrength = 110}'


def _units(
    can_move_attack: bool, at_war: bool = True, same: bool = False
) -> list[lq.UnitInfo]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute('SEEN = {["6,4"] = true}')
    lua.execute(UNITS_FAKE)
    lua.execute(
        f"""
        GameInfo.Religions = function() return function() return nil end end
        GameInfo.Units[0] = {REL_ROW}
        GameInfo.Units[1] = {REL_ROW}
        UnitOperationTypes = {{PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m", MOVE_TO = "mv"}}
        UnitOperationMoveModifiers = {{ATTACK = 1}}
        Players[0].GetDiplomacy = function() return {{IsAtWarWith = function() return {str(at_war).lower()} end}} end
        MINE.GetReligionType = function() return 2 end
        ENEMY.GetReligionType = function() return {2 if same else 3} end
        UnitManager.CanStartOperation = function(_, op, _, p) return {str(can_move_attack).lower()} and op == "mv" and p.m == 1 end
        """
    )
    lua.execute(HIDE_RELIGIOUS_FROM_TILES)
    lua.execute(lq.build_units_query())
    return lq.parse_units_response(lines)


def test_apostle_lists_a_rival_religious_unit_as_a_target() -> None:
    assert [u.targets for u in _units(True)] == [["UNIT_APOSTLE@6,4(100hp)"]]


def test_apostle_lists_nothing_when_the_engine_refuses_the_attack() -> None:
    assert [u.targets for u in _units(False)] == [[]]


def test_apostle_lists_a_rival_religious_unit_at_peace() -> None:
    assert [u.targets for u in _units(True, at_war=False)] == [
        ["UNIT_APOSTLE@6,4(100hp)"]
    ]


def test_apostle_skips_a_unit_of_its_own_religion() -> None:
    assert [u.targets for u in _units(True, at_war=False, same=True)] == [[]]


# --- move guard for religious units ----------------------------------------------

OUR_APOSTLE_ON_TILE = r"""
GameInfo.Units[4].FormationClass = "FORMATION_CLASS_CIVILIAN"
local ours = {
    GetX = function() return 6 end, GetY = function() return 4 end,
    GetOwner = function() return 0 end, GetType = function() return 4 end,
    GetID = function() return 88 end, GetComponentID = function() return 2222 end,
    GetReligionType = function() return 2 end,
}
Players[0].GetUnits = function() return {Members = function() return ipairs({ours}) end} end
"""


def test_religious_move_refuses_a_tile_with_our_own_religious_unit() -> None:
    lines, requests = _run(lq.build_move_unit, extra=OUR_APOSTLE_ON_TILE)
    assert requests == []
    assert any(
        l.startswith("ERR:STACKING_CONFLICT|") and "UNIT_APOSTLE" in l for l in lines
    ), lines


def test_religious_move_onto_a_rival_religious_unit_is_sent_as_an_attack() -> None:
    lines, requests = _run(lq.build_move_unit)
    assert requests == ["mv"]
    assert any(l.startswith("OK:CAPTURE_MOVE|6,4") for l in lines), lines


# --- military units and rival religious units ------------------------------------

RIVAL_APOSTLE_BEHIND_SPEARMAN = r"""
local rival = {
    GetX = function() return 6 end, GetY = function() return 4 end,
    GetOwner = function() return 63 end, GetType = function() return 4 end,
    GetID = function() return 99 end, GetComponentID = function() return 3333 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetReligionType = function() return 3 end,
}
local base = Players[63].GetUnits
Players[63].GetUnits = function()
    local list = {}
    for _, m in base():Members() do list[#list + 1] = m end
    list[#list + 1] = rival
    return {Members = function() return ipairs(list) end}
end
"""


def test_military_unit_at_war_attacks_a_lone_rival_apostle() -> None:
    lines, requests = _run(lq.build_attack_unit, attacker=WARRIOR, defender=APOSTLE)
    assert requests == ["mv"]
    assert any(
        l.startswith("OK:MELEE_ATTACK|target:UNIT_APOSTLE at (6,4)") for l in lines
    ), lines


def test_military_unit_at_peace_finds_no_enemy_for_a_lone_rival_apostle() -> None:
    lines, requests = _run(
        lq.build_attack_unit, attacker=WARRIOR, defender=APOSTLE, at_peace=True
    )
    assert requests == []
    assert any(l.startswith("ERR:NO_ENEMY|") for l in lines), lines


def test_military_attack_prefers_a_military_unit_on_the_same_tile() -> None:
    lines, requests = _run(
        lq.build_attack_unit,
        attacker=WARRIOR,
        defender=SPEARMAN,
        extra=RIVAL_APOSTLE_BEHIND_SPEARMAN,
    )
    assert requests == ["mv"]
    assert any(l.startswith("OK:MELEE_ATTACK|target:UNIT_SPEARMAN") for l in lines), (
        lines
    )


def test_military_move_onto_a_lone_rival_apostle_at_war_is_an_attack_move() -> None:
    lines, requests = _run(lq.build_move_unit, attacker=WARRIOR, defender=APOSTLE)
    assert requests == ["mv"]
    assert any(l.startswith("OK:CAPTURE_MOVE|6,4") for l in lines), lines


def test_military_move_onto_a_rival_apostle_at_peace_is_not_an_attack_move() -> None:
    lines, requests = _run(
        lq.build_move_unit, attacker=WARRIOR, defender=APOSTLE, at_peace=True
    )
    assert requests == []
    assert not any(l.startswith("OK:CAPTURE_MOVE") for l in lines), lines
    assert any(l.startswith("ERR:BLOCKED|") for l in lines), lines


APOSTLE_BESIDE_SCOUT = r"""
local apostle = {
    GetX = function() return 6 end, GetY = function() return 4 end,
    GetOwner = function() return 63 end, GetType = function() return 2 end,
    GetID = function() return 55 end, GetComponentID = function() return 5555 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
}
local base = Players[63].GetUnits
Players[63].GetUnits = function()
    local list = {}
    for _, m in base():Members() do list[#list + 1] = m end
    list[#list + 1] = apostle
    return {Members = function() return ipairs(list) end}
end
"""


def _military_units(
    *, at_war: bool = True, enemy_is_apostle: bool = True, extra_apostle: bool = False
) -> list[lq.UnitInfo]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute('SEEN = {["6,4"] = true}')
    lua.execute(UNITS_FAKE)
    owner = 63 if at_war else 5
    lua.execute(
        f"""
        Players[0].GetDiplomacy = function() return {{IsAtWarWith = function() return {str(at_war).lower()} end}} end
        ENEMY.GetOwner = function() return {owner} end
        """
    )
    if enemy_is_apostle:
        lua.execute(f"GameInfo.Units[1] = {REL_ROW}")
    if extra_apostle:
        lua.execute(f"GameInfo.Units[2] = {REL_ROW}\n" + APOSTLE_BESIDE_SCOUT)
    lua.execute(HIDE_RELIGIOUS_FROM_TILES)
    lua.execute(lq.build_units_query())
    return lq.parse_units_response(lines)


def test_military_unit_lists_a_lone_rival_apostle_at_war() -> None:
    assert [u.targets for u in _military_units()] == [["UNIT_APOSTLE@6,4(100hp)"]]


def test_military_unit_does_not_list_a_lone_rival_apostle_at_peace() -> None:
    assert [u.targets for u in _military_units(at_war=False)] == [[]]


def test_military_unit_lists_the_scout_not_the_apostle_on_its_tile() -> None:
    units = _military_units(enemy_is_apostle=False, extra_apostle=True)
    assert [u.targets for u in units] == [["UNIT_SCOUT@6,4(100hp)"]]
