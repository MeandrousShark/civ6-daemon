"""unit_action attack with melee=true: a unit that also has a ranged attack (Giant Death Robot)
takes the melee path and its checks instead of shooting. Without the option such a unit still
shoots, and a ranged strike notes how to melee. Air units and units with no melee strength are
refused, theological attackers are unchanged, the estimate follows the choice, and the server
forwards the flag only when it is set."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp import server  # noqa: E402
from civ_mcp.game_state import (  # noqa: E402
    GameState,
    _extract_attacker_hp,
    _extract_city_owner_before,
    _extract_origin,
    _extract_pre_hp,
)
from civ_mcp.narrate import narrate_combat_estimate  # noqa: E402
from civ_mcp.scripting.cli import parse_kv  # noqa: E402
from civ_mcp.scripting.daemon import coerce_params  # noqa: E402
from test_attack_preview import WORLD, _gs  # noqa: E402
from test_attack_theological import _run as theological_run  # noqa: E402
from test_city_combat_estimate import FAKE as CITY_FAKE  # noqa: E402
from test_combat_estimate_requirements import FAKE_GAME  # noqa: E402

WARRIOR, ARCHER, BOMBER = 0, 2, 3
GDR, CATAPULT = 4, 5

NOTE = "|note:ranged attack; melee=true needed for a melee attack or capture"

EXTRA = r"""
GameInfo.Units[4] = {UnitType = "UNIT_GIANT_DEATH_ROBOT", Combat = 130, RangedCombat = 120, Range = 3,
    Domain = "DOMAIN_LAND", ZoneOfControl = false}
GameInfo.Units[5] = {UnitType = "UNIT_CATAPULT", Combat = 0, RangedCombat = 0, Range = 2, Bombard = 35,
    Domain = "DOMAIN_LAND", ZoneOfControl = false}
"""


def _run(
    *,
    unit_type: int = WARRIOR,
    ranged: bool = False,
    air: bool = False,
    move_ok: bool = True,
    moves: int = 2,
    preview: bool = False,
    melee: bool = False,
) -> tuple[list[str], list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.UNIT_TYPE = unit_type
    g.RANGED_OK = ranged
    g.AIR_OK = air
    g.MOVE_OK = move_ok
    g.MOVES = moves
    lua.execute("REQ = {}")
    lua.execute(WORLD)
    lua.execute(EXTRA)
    lua.execute(lq.build_attack_unit(1, 6, 4, preview, melee))
    req_list = lua.globals().REQ
    return lines, [req_list[i] for i in range(1, len(req_list) + 1)]


def _has(lines: list[str], prefix: str) -> bool:
    return any(line.startswith(prefix) for line in lines)


def _report(lines: list[str]) -> str:
    return next(line for line in lines if line.startswith("OK:"))


# --- default output is unchanged ----------------------------------------------------


def test_default_ranged_only_unit_report_has_no_note() -> None:
    lines, requests = _run(unit_type=ARCHER, ranged=True)
    assert requests == ["ra"]
    assert (
        _report(lines)
        == "OK:RANGE_ATTACK|target:UNIT_SPEARMAN at (6,4)|pre_hp:100/100|your HP:100|range:2 dist:1|from:5,4"
    )


def test_default_melee_unit_report_is_unchanged() -> None:
    lines, requests = _run()
    assert requests == ["mv"]
    assert (
        _report(lines)
        == "OK:MELEE_ATTACK|target:UNIT_SPEARMAN at (6,4)|enemy HP:100 -> ?/100|your HP:100 -> ? CS:20|from:5,4"
    )


def test_default_catapult_still_shoots_with_no_note() -> None:
    lines, requests = _run(unit_type=CATAPULT, ranged=True)
    assert requests == ["ra"]
    assert _report(lines).startswith("OK:RANGE_ATTACK|")
    assert "note:" not in _report(lines)


def test_default_dual_unit_still_shoots_and_gets_the_note() -> None:
    lines, requests = _run(unit_type=GDR, ranged=True)
    assert requests == ["ra"]
    assert _report(lines) == (
        "OK:RANGE_ATTACK|target:UNIT_SPEARMAN at (6,4)|pre_hp:100/100|your HP:100|range:3 dist:1|from:5,4"
        + NOTE
    )


def test_dual_unit_preview_gets_the_note_and_requests_nothing() -> None:
    lines, requests = _run(unit_type=GDR, ranged=True, preview=True)
    assert requests == []
    assert (
        "OK:ATTACK_PREVIEW|RANGE_ATTACK|target:UNIT_SPEARMAN at (6,4)|enemy HP:100/100|your HP:100|from:5,4"
        + NOTE
    ) in lines


def test_note_leaves_the_report_fields_readable_by_game_state() -> None:
    lines, _ = _run(unit_type=GDR, ranged=True)
    result = _report(lines)[3:]
    assert _extract_pre_hp(result) == 100
    assert _extract_attacker_hp(result) == 100
    assert _extract_origin(result) == (5, 4)
    assert _extract_city_owner_before(result) is None


# --- melee=true takes the melee path ------------------------------------------------


def test_melee_skips_the_ranged_operation_for_a_dual_unit() -> None:
    lines, requests = _run(unit_type=GDR, ranged=True, melee=True)
    assert requests == ["mv"]
    assert (
        _report(lines)
        == "OK:MELEE_ATTACK|target:UNIT_SPEARMAN at (6,4)|enemy HP:100 -> ?/100|your HP:100 -> ? CS:130|from:5,4"
    )
    assert not any("note:" in line for line in lines)


def test_melee_preview_of_a_dual_unit_requests_nothing_and_has_no_note() -> None:
    lines, requests = _run(unit_type=GDR, ranged=True, preview=True, melee=True)
    assert requests == []
    assert (
        "OK:ATTACK_PREVIEW|MELEE_ATTACK|target:UNIT_SPEARMAN at (6,4)|enemy HP:100/100|your HP:100|from:5,4"
        in lines
    )


def test_melee_still_runs_the_melee_checks() -> None:
    lines, requests = _run(unit_type=GDR, ranged=True, melee=True, moves=0)
    assert requests == []
    assert _has(lines, "ERR:NO_MOVES|")
    lines, requests = _run(unit_type=GDR, ranged=True, melee=True, move_ok=False)
    assert requests == []
    assert _has(lines, "ERR:ATTACK_BLOCKED|")


def test_melee_does_not_change_a_theological_attack() -> None:
    lines, requests = theological_run(
        lambda u, x, y: lq.build_attack_unit(u, x, y, False, True)
    )
    assert requests == ["mv"]
    assert _has(lines, "OK:THEOLOGICAL_ATTACK|")


# --- melee=true refusals ------------------------------------------------------------


def test_melee_on_an_air_unit_is_refused_not_shot() -> None:
    lines, requests = _run(unit_type=BOMBER, air=True, melee=True)
    assert requests == []
    assert _has(lines, "ERR:NO_MELEE|UNIT_BOMBER is an air unit")
    lines, requests = _run(unit_type=BOMBER, air=True, melee=True, preview=True)
    assert requests == []
    assert _has(lines, "ERR:NO_MELEE|UNIT_BOMBER is an air unit")


def test_melee_on_a_unit_with_no_melee_strength_is_refused_not_shot() -> None:
    lines, requests = _run(unit_type=CATAPULT, ranged=True, melee=True)
    assert requests == []
    assert _has(lines, "ERR:NO_MELEE|UNIT_CATAPULT has no melee strength")


# --- the estimate follows the choice -------------------------------------------------

EST_GDR, EST_BOMBER, EST_CATAPULT = 3, 4, 5

EST_UNITS = r"""
GameInfo.Units[3] = {UnitType = "UNIT_GIANT_DEATH_ROBOT", Combat = 130, RangedCombat = 120, Range = 3,
    PromotionClass = "PROMOTION_CLASS_MELEE", Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"}
GameInfo.Units[4] = {UnitType = "UNIT_BOMBER", Combat = 0, RangedCombat = 90, Range = 8,
    PromotionClass = "PROMOTION_CLASS_RANGED", Domain = "DOMAIN_AIR", FormationClass = "FORMATION_CLASS_AIR"}
GameInfo.Units[5] = {UnitType = "UNIT_CATAPULT", Combat = 0, RangedCombat = 0, Range = 2, Bombard = 35,
    PromotionClass = "PROMOTION_CLASS_SIEGE", Domain = "DOMAIN_LAND", FormationClass = "FORMATION_CLASS_LAND_COMBAT"}
"""

CITY_GDR = r"""
GameInfo.Units[5] = {UnitType = "UNIT_GIANT_DEATH_ROBOT", Combat = 130, RangedCombat = 120, Range = 3,
    Domain = "DOMAIN_LAND"}
"""


def _estimate(att_type: int, melee: bool) -> tuple[lq.CombatEstimate | None, list[str]]:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATT_TYPE = att_type
    g.TGT_X = 11
    g.DISTRICT = -1
    g.NO_REQ_TABLES = True
    g.ATT_PROMOS = lua.table_from({})
    g.DEF_PROMOS = lua.table_from({})
    lua.execute(FAKE_GAME)
    lua.execute(EST_UNITS)
    lua.execute(lq.build_combat_estimate_query(1, 11, 10, melee))
    return lq.parse_combat_estimate(lines, 0, 0), lines


def _city_estimate(melee: bool) -> lq.CityCombatEstimate | None:
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    g = lua.globals()
    g.print = lambda *v: lines.append("\t".join(str(x) for x in v))
    g.ATT_TYPE = 5
    g.RAM_TYPE = 1
    g.RAM_ADJ = False
    g.RAM_SAME = False
    g.WALLS_HP, g.WALLS_MAX = 100, 100
    lua.execute(CITY_FAKE)
    lua.execute(CITY_GDR)
    lua.execute(lq.build_combat_estimate_query(1, 11, 10, melee))
    return lq.parse_city_combat_estimate(lines)


def test_melee_estimate_uses_the_melee_strength() -> None:
    est, _ = _estimate(EST_GDR, melee=True)
    assert est is not None
    assert est.is_ranged is False
    assert est.attacker_cs == 130
    text = narrate_combat_estimate(est)
    assert "Combat Estimate (Melee):" in text
    assert "Est damage to attacker" in text


def test_default_estimate_of_a_dual_unit_stays_ranged() -> None:
    est, _ = _estimate(EST_GDR, melee=False)
    assert est is not None
    assert est.is_ranged is True
    assert est.attacker_cs == 120
    assert "Combat Estimate (Ranged):" in narrate_combat_estimate(est)


def test_melee_city_estimate_uses_the_melee_strength() -> None:
    est = _city_estimate(melee=True)
    assert est is not None
    assert est.is_ranged is False
    assert est.attacker_cs == 130
    est = _city_estimate(melee=False)
    assert est is not None
    assert est.is_ranged is True
    assert est.attacker_cs == 120


def test_melee_estimate_refuses_an_air_unit_and_a_zero_combat_unit() -> None:
    est, lines = _estimate(EST_BOMBER, melee=True)
    assert est is None
    assert any(
        line.startswith("ERR:NO_MELEE|UNIT_BOMBER is an air unit") for line in lines
    )
    est, lines = _estimate(EST_CATAPULT, melee=True)
    assert est is None
    assert any(
        line.startswith("ERR:NO_MELEE|UNIT_CATAPULT has no melee strength")
        for line in lines
    )


# --- GameState: the flag reaches both Lua builds -------------------------------------

ESTIMATE_LINE = (
    "ESTIMATE|UNIT_GIANT_DEATH_ROBOT|UNIT_SPEARMAN|130|25|0|none|100|100|20,25,30,20"
)


class _Conn:
    """The estimate is the first write and the attack the second; previews never poll again."""

    def __init__(self, estimate: list[str], attack: list[str]) -> None:
        self.estimate = estimate
        self.attack = attack
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.writes.append(lua)
        return self.estimate if len(self.writes) == 1 else self.attack


def test_attack_unit_melee_reaches_the_estimate_and_the_attack(monkeypatch) -> None:
    conn = _Conn(
        [ESTIMATE_LINE],
        [_report(_run(unit_type=GDR, ranged=True, preview=True, melee=True)[0])],
    )
    gs, _ = _gs(conn, monkeypatch)
    out = asyncio.run(gs.attack_unit(1, 6, 4, preview=True, melee=True))
    assert "local meleeOnly = true" in conn.writes[0]
    assert "local meleeOnly = true" in conn.writes[1]
    assert "Would attack: MELEE_ATTACK|" in out
    assert out.splitlines()[-1] == "PREVIEW|no attack made"


def test_attack_unit_without_melee_sends_the_ranged_flag_off(monkeypatch) -> None:
    conn = _Conn(
        [ESTIMATE_LINE], [_report(_run(unit_type=GDR, ranged=True, preview=True)[0])]
    )
    gs, _ = _gs(conn, monkeypatch)
    out = asyncio.run(gs.attack_unit(1, 6, 4, preview=True))
    assert "local meleeOnly = false" in conn.writes[0]
    assert "local meleeOnly = false" in conn.writes[1]
    assert "Would attack: RANGE_ATTACK|" in out
    assert NOTE.removeprefix("|") in out


def test_attack_unit_melee_refusal_passes_through(monkeypatch) -> None:
    refusal = "ERR:NO_MELEE|UNIT_BOMBER is an air unit with no melee attack."
    conn = _Conn([refusal], [refusal])
    gs, _ = _gs(conn, monkeypatch)
    out = asyncio.run(gs.attack_unit(1, 6, 4, preview=True, melee=True))
    assert out.startswith("Error: NO_MELEE|UNIT_BOMBER is an air unit")
    assert "PREVIEW|no attack made" not in out


# --- server: unit_action forwards melee only when set --------------------------------


def _patch_server(monkeypatch, calls: list, logged: list) -> None:
    class _Game:
        async def attack_unit(
            self, unit_index, target_x, target_y, preview=False, melee=False
        ):
            calls.append(("attack", unit_index, target_x, target_y, preview, melee))
            return "attack result"

        async def move_unit(self, *args, **kwargs):
            calls.append(("move",))
            return "moved"

    class _Camera:
        def push(self, x, y, label):
            pass

    async def _logged(ctx, name, params, run):
        logged.append(dict(params))
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game())
    monkeypatch.setattr(server, "_get_camera", lambda ctx: _Camera())
    monkeypatch.setattr(server, "_logged", _logged)


def test_unit_action_melee_is_forwarded_and_logged(monkeypatch) -> None:
    calls: list = []
    logged: list = []
    _patch_server(monkeypatch, calls, logged)
    out = asyncio.run(
        server.unit_action(None, 65562, "attack", target_x=6, target_y=4, melee=True)
    )
    assert out == "attack result"
    assert calls == [("attack", 26, 6, 4, False, True)]
    assert logged[-1]["melee"] is True


def test_unit_action_melee_with_preview_is_forwarded_as_both(monkeypatch) -> None:
    calls: list = []
    logged: list = []
    _patch_server(monkeypatch, calls, logged)
    asyncio.run(
        server.unit_action(
            None, 65562, "attack", target_x=6, target_y=4, preview=True, melee=True
        )
    )
    assert calls == [("attack", 26, 6, 4, True, True)]
    assert logged[-1]["melee"] is True and logged[-1]["preview"] is True


def test_unit_action_attack_without_melee_keeps_the_old_call(monkeypatch) -> None:
    calls: list = []
    logged: list = []
    _patch_server(monkeypatch, calls, logged)
    asyncio.run(server.unit_action(None, 65562, "attack", target_x=6, target_y=4))
    assert calls == [("attack", 26, 6, 4, False, False)]
    assert "melee" not in logged[-1]


def test_unit_action_melee_on_other_actions_is_refused_and_does_nothing(
    monkeypatch,
) -> None:
    calls: list = []
    logged: list = []
    _patch_server(monkeypatch, calls, logged)
    out = asyncio.run(
        server.unit_action(None, 65562, "move", target_x=6, target_y=4, melee=True)
    )
    assert out == "ERR:MELEE_ATTACK_ONLY|melee only applies to action=attack"
    assert calls == []


def test_cli_melee_true_is_coerced_to_a_bool_for_the_real_tool() -> None:
    tool = next(
        t for t in server.mcp._tool_manager.list_tools() if t.name == "unit_action"
    )
    out = coerce_params(
        tool.fn,
        parse_kv(
            ["unit_id=65562", "action=attack", "target_x=6", "target_y=4", "melee=true"]
        ),
    )
    assert out["melee"] is True
    assert "melee" not in coerce_params(
        tool.fn, parse_kv(["unit_id=1", "action=attack"])
    )
