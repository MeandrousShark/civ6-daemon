"""unit_action attack with preview=true: the attack builder runs every pre-check and the estimate
path, then stops before RequestOperation. Melee, ranged, air and theological all stop there.
Other actions refuse preview, the rails treat only a preview attack as read-only, and the CLI
coerces preview=true to a bool."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp import server  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402
from civ_mcp.scripting.cli import parse_kv  # noqa: E402
from civ_mcp.scripting.daemon import ConnState, Dispatcher, coerce_params  # noqa: E402
from civ_mcp.scripting.rails import is_preview_attack  # noqa: E402
from test_attack_theological import _run as theological_run  # noqa: E402
import test_attack_empty_city as empty_city  # noqa: E402
from test_scripting_fakes import FakeApp, req  # noqa: E402

WARRIOR, ARCHER, BOMBER = 0, 2, 3

WORLD = r"""
Game = {GetLocalPlayer = function() return 0 end}
GameInfo = {
    Units = {
        [0] = {UnitType = "UNIT_WARRIOR", Combat = 20, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = false},
        [1] = {UnitType = "UNIT_SPEARMAN", Combat = 25, RangedCombat = 0, Range = 0, Domain = "DOMAIN_LAND", ZoneOfControl = false},
        [2] = {UnitType = "UNIT_ARCHER", Combat = 5, RangedCombat = 30, Range = 2, Domain = "DOMAIN_LAND", ZoneOfControl = false},
        [3] = {UnitType = "UNIT_BOMBER", Combat = 0, RangedCombat = 90, Range = 8, Domain = "DOMAIN_AIR", ZoneOfControl = false},
    },
    Districts = {DISTRICT_CITY_CENTER = {Index = 5}},
    Features = {},
}
UnitOperationTypes = {PARAM_X = "x", PARAM_Y = "y", PARAM_MODIFIERS = "m",
                      RANGE_ATTACK = "ra", AIR_ATTACK = "aa", MOVE_TO = "mv"}
UnitOperationMoveModifiers = {ATTACK = 1}
DefenseTypes = {DISTRICT_OUTER = "outer", DISTRICT_GARRISON = "garrison"}
Locale = {Lookup = function(s) return s end}
PlayerConfigurations = {}
local unit = {
    GetX = function() return 5 end, GetY = function() return 4 end,
    GetType = function() return UNIT_TYPE end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetMovesRemaining = function() return MOVES end,
    HasMovedIntoZOC = function() return false end,
}
local enemy = {
    GetOwner = function() return 63 end,
    GetType = function() return 1 end,
    GetMaxDamage = function() return 100 end, GetDamage = function() return 0 end,
    GetX = function() return 6 end, GetY = function() return 4 end,
    GetID = function() return 77 end,
    GetComponentID = function() return 1234 end,
}
UnitManager = {
    GetUnit = function() return unit end,
    CanStartOperation = function(_, op)
        if op == "ra" then return RANGED_OK end
        if op == "aa" then return AIR_OK end
        if op == "mv" then return MOVE_OK end
        return false
    end,
    GetMoveToPath = function() return {} end,
    RequestOperation = function(_, op) REQ[#REQ + 1] = op end,
}
PlayersVisibility = {[0] = {IsVisible = function() return true end}}
Players = {
    [0] = {GetDiplomacy = function()
        return {IsAtWarWith = function(_, o) return o == 63 end}
    end},
    [63] = {
        IsAlive = function() return true end,
        GetUnits = function()
            return {Members = function() return ipairs({enemy}) end}
        end,
    },
}
local function plotAt(x, y)
    return {
        GetX = function() return x end, GetY = function() return y end,
        GetIndex = function() return y * 100 + x end,
        IsWater = function() return false end,
        IsMountain = function() return false end,
        IsHills = function() return false end,
        IsCity = function() return false end,
        GetFeatureType = function() return -1 end,
        GetRouteType = function() return -1 end,
        IsRiverCrossingToPlot = function() return false end,
        GetOwner = function() return -1 end,
    }
end
Map = {
    GetPlotDistance = function(x1, y1, x2, y2)
        return math.max(math.abs(x1 - x2), math.abs(y1 - y2))
    end,
    GetUnitsAt = function(x, y)
        if not (x == 6 and y == 4) then return nil end
        return {Units = function()
            local done = false
            return function()
                if done then return nil end
                done = true
                return enemy
            end
        end}
    end,
    GetPlot = plotAt,
    GetPlotByIndex = function(i) return plotAt(i % 100, math.floor(i / 100)) end,
    GetAdjacentPlot = function(x, y, d)
        local dx = {1, 0, -1, -1, 0, 1}
        local dy = {0, 1, 1, 0, -1, -1}
        return plotAt(x + dx[d + 1], y + dy[d + 1])
    end,
}
"""


def _run(
    *,
    unit_type: int = WARRIOR,
    ranged: bool = False,
    air: bool = False,
    move_ok: bool = True,
    moves: int = 2,
    preview: bool = False,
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
    lua.execute(lq.build_attack_unit(1, 6, 4, preview))
    req_list = lua.globals().REQ
    return lines, [req_list[i] for i in range(1, len(req_list) + 1)]


def _has(lines: list[str], prefix: str) -> bool:
    return any(line.startswith(prefix) for line in lines)


def test_melee_preview_returns_the_target_and_requests_nothing() -> None:
    lines, requests = _run(preview=True)
    assert requests == []
    assert (
        "OK:ATTACK_PREVIEW|MELEE_ATTACK|target:UNIT_SPEARMAN at (6,4)|enemy HP:100/100|your HP:100|from:5,4"
        in lines
    )


def test_melee_attack_without_preview_still_requests_the_move_attack() -> None:
    lines, requests = _run()
    assert requests == ["mv"]
    assert _has(lines, "OK:MELEE_ATTACK|")


def test_ranged_preview_returns_the_target_and_requests_nothing() -> None:
    lines, requests = _run(unit_type=ARCHER, ranged=True, preview=True)
    assert requests == []
    assert (
        "OK:ATTACK_PREVIEW|RANGE_ATTACK|target:UNIT_SPEARMAN at (6,4)|enemy HP:100/100|your HP:100|from:5,4"
        in lines
    )


def test_ranged_attack_without_preview_still_requests_the_ranged_operation() -> None:
    lines, requests = _run(unit_type=ARCHER, ranged=True)
    assert requests == ["ra"]
    assert _has(lines, "OK:RANGE_ATTACK|")


def test_air_preview_returns_the_target_and_requests_nothing() -> None:
    lines, requests = _run(unit_type=BOMBER, air=True, preview=True)
    assert requests == []
    assert _has(lines, "OK:ATTACK_PREVIEW|AIR_ATTACK|target:UNIT_SPEARMAN at (6,4)")


def test_air_attack_without_preview_still_requests_the_air_operation() -> None:
    lines, requests = _run(unit_type=BOMBER, air=True)
    assert requests == ["aa"]
    assert _has(lines, "OK:AIR_ATTACK|")


def test_preview_still_runs_the_pre_checks_and_refuses_as_the_attack_would() -> None:
    lines, requests = _run(move_ok=False, preview=True)
    assert requests == []
    assert _has(lines, "ERR:ATTACK_BLOCKED|")
    assert not _has(lines, "OK:ATTACK_PREVIEW|")
    lines, requests = _run(unit_type=ARCHER, ranged=True, moves=0, preview=True)
    assert requests == []
    assert _has(lines, "ERR:NO_MOVES|")


def test_theological_preview_requests_nothing() -> None:
    lines, requests = theological_run(
        lambda u, x, y: lq.build_attack_unit(u, x, y, True)
    )
    assert requests == []
    assert _has(
        lines, "OK:ATTACK_PREVIEW|THEOLOGICAL_ATTACK|target:UNIT_APOSTLE at (6,4)"
    )


def _preview_builder(monkeypatch) -> None:
    real = lq.build_attack_unit
    monkeypatch.setattr(lq, "build_attack_unit", lambda u, x, y: real(u, x, y, True))


def test_melee_preview_on_an_empty_enemy_city_requests_nothing(monkeypatch) -> None:
    _preview_builder(monkeypatch)
    lines, requests = empty_city._run((5, 4), empty_city.MAN_AT_ARMS)
    assert requests == []
    preview = next(l for l in lines if l.startswith("OK:ATTACK_PREVIEW|"))
    assert preview.startswith(
        "OK:ATTACK_PREVIEW|MELEE_ATTACK|target:CITY_CENTER (TARSUS) at (6,4)|enemy HP:150/200"
    )
    assert preview.endswith("|city_owner:2")


def test_ranged_preview_on_an_empty_enemy_city_requests_nothing(monkeypatch) -> None:
    _preview_builder(monkeypatch)
    lines, requests = empty_city._run((4, 4), empty_city.ARCHER, can_range=True)
    assert requests == []
    preview = next(l for l in lines if l.startswith("OK:ATTACK_PREVIEW|"))
    assert preview.startswith(
        "OK:ATTACK_PREVIEW|RANGE_ATTACK|target:CITY_CENTER (TARSUS) at (6,4)|enemy HP:150/200"
    )


# --- GameState: estimate plus the preview line --------------------------------------

ESTIMATE_LINE = "ESTIMATE|UNIT_WARRIOR|UNIT_SPEARMAN|20|25|0|none|100|100|20,25,30,20"
PREVIEW_LINE = "OK:ATTACK_PREVIEW|MELEE_ATTACK|target:UNIT_SPEARMAN at (6,4)|enemy HP:100/100|your HP:100|from:5,4"


class _Conn:
    def __init__(self, attack_lines: list[str]) -> None:
        self.attack_lines = attack_lines
        self.writes: list[str] = []

    async def execute_write(self, lua: str, timeout: float = 5.0) -> list[str]:
        self.writes.append(lua)
        if "ESTIMATE|" in lua:
            return [ESTIMATE_LINE]
        return self.attack_lines


def _gs(conn: _Conn, monkeypatch: pytest.MonkeyPatch) -> tuple[GameState, list[str]]:
    gs = GameState(conn)  # type: ignore[arg-type]
    gs._local_player_id = 0
    popups: list[str] = []

    async def fake_dismiss(*a, **k):
        popups.append("dismissed")
        return ""

    monkeypatch.setattr(gs, "dismiss_popup", fake_dismiss)
    return gs, popups


def test_attack_unit_preview_shows_the_estimate_and_ends_with_the_marker(
    monkeypatch,
) -> None:
    conn = _Conn([PREVIEW_LINE])
    gs, popups = _gs(conn, monkeypatch)
    out = asyncio.run(gs.attack_unit(1, 6, 4, preview=True))
    assert "Combat Estimate (Melee):" in out
    assert "Engine sim: CS 20 vs 25" in out
    assert "Would attack: MELEE_ATTACK|target:UNIT_SPEARMAN at (6,4)" in out
    assert out.splitlines()[-1] == "PREVIEW|no attack made"
    assert popups == []
    assert len(conn.writes) == 2 and "local previewOnly = true" in conn.writes[1]


def test_attack_unit_without_preview_dismisses_popups_and_sends_a_real_attack(
    monkeypatch,
) -> None:
    conn = _Conn(["ERR:NO_ENEMY|No hostile unit at (6,4)"])
    gs, popups = _gs(conn, monkeypatch)
    out = asyncio.run(gs.attack_unit(1, 6, 4))
    assert popups == ["dismissed"]
    assert "local previewOnly = false" in conn.writes[1]
    assert "PREVIEW" not in out


def test_attack_unit_preview_refusal_passes_through_without_the_marker(
    monkeypatch,
) -> None:
    conn = _Conn(["ERR:ATTACK_BLOCKED|Cannot attack UNIT_SPEARMAN at (6,4)."])
    gs, _ = _gs(conn, monkeypatch)
    out = asyncio.run(gs.attack_unit(1, 6, 4, preview=True))
    assert out.endswith("Error: ATTACK_BLOCKED|Cannot attack UNIT_SPEARMAN at (6,4).")
    assert "PREVIEW|no attack made" not in out


# --- server: unit_action routing and refusals ---------------------------------------


def _patch_server(monkeypatch, calls: list, pushes: list) -> None:
    class _Game:
        async def attack_unit(self, unit_index, target_x, target_y, preview=False):
            calls.append(("attack", unit_index, target_x, target_y, preview))
            return "attack result"

        async def move_unit(self, *args, **kwargs):
            calls.append(("move",))
            return "moved"

    class _Camera:
        def push(self, x, y, label):
            pushes.append(label)

    async def _logged(ctx, name, params, run):
        return await run()

    monkeypatch.setattr(server, "_get_game", lambda ctx: _Game())
    monkeypatch.setattr(server, "_get_camera", lambda ctx: _Camera())
    monkeypatch.setattr(server, "_logged", _logged)


def test_unit_action_preview_attack_is_passed_to_the_game_without_camera_push(
    monkeypatch,
) -> None:
    calls: list = []
    pushes: list = []
    _patch_server(monkeypatch, calls, pushes)
    out = asyncio.run(
        server.unit_action(None, 65562, "attack", target_x=6, target_y=4, preview=True)
    )
    assert out == "attack result"
    assert calls == [("attack", 26, 6, 4, True)]
    assert pushes == []


def test_unit_action_attack_without_preview_is_a_real_attack(monkeypatch) -> None:
    calls: list = []
    pushes: list = []
    _patch_server(monkeypatch, calls, pushes)
    asyncio.run(server.unit_action(None, 65562, "attack", target_x=6, target_y=4))
    assert calls == [("attack", 26, 6, 4, False)]
    assert pushes == ["attack→(6,4)"]


def test_unit_action_preview_on_move_is_refused_and_moves_nothing(monkeypatch) -> None:
    calls: list = []
    pushes: list = []
    _patch_server(monkeypatch, calls, pushes)
    out = asyncio.run(
        server.unit_action(None, 65562, "move", target_x=6, target_y=4, preview=True)
    )
    assert out == "ERR:PREVIEW_ATTACK_ONLY|preview only applies to action=attack"
    assert calls == [] and pushes == []


# --- CLI coercion and rails ---------------------------------------------------------


def test_cli_preview_true_is_coerced_to_a_bool_for_the_real_tool() -> None:
    tool = next(
        t for t in server.mcp._tool_manager.list_tools() if t.name == "unit_action"
    )
    raw = parse_kv(
        ["unit_id=65562", "action=attack", "target_x=6", "target_y=4", "preview=true"]
    )
    out = coerce_params(tool.fn, raw)
    assert out["preview"] is True and out["target_x"] == 6
    off = coerce_params(
        tool.fn, parse_kv(["unit_id=1", "action=attack", "preview=false"])
    )
    assert off["preview"] is False
    assert "preview" not in coerce_params(
        tool.fn, parse_kv(["unit_id=1", "action=attack"])
    )


@pytest.mark.parametrize(
    "name,params,expected",
    [
        ("unit_action", {"action": "attack", "preview": True}, True),
        ("unit_action", {"action": "ATTACK", "preview": True}, True),
        ("unit_action", {"action": "attack"}, False),
        ("unit_action", {"action": "attack", "preview": False}, False),
        ("unit_action", {"action": "move", "preview": True}, False),
        ("city_action", {"action": "attack", "preview": True}, False),
    ],
)
def test_is_preview_attack(name, params, expected) -> None:
    assert is_preview_attack(name, params) is expected


def _preview_tools(calls: list) -> list[SimpleNamespace]:
    async def unit_action(
        ctx,
        unit_id: int,
        action: str,
        target_x: int | None = None,
        target_y: int | None = None,
        preview: bool = False,
    ) -> str:
        calls.append((action, preview))
        return f"ran {action} preview={preview}"

    return [SimpleNamespace(name="unit_action", fn=unit_action, annotations=None)]


def test_dry_run_runs_a_preview_attack_and_still_records_the_rest(tmp_path) -> None:
    app = FakeApp()
    calls: list = []
    disp = Dispatcher(
        app,
        _preview_tools(calls),
        calls_file=tmp_path / "calls.jsonl",
        heartbeat_module=app.heartbeat,
    )
    st = ConnState()

    def tool(name: str, **params) -> dict:
        return asyncio.run(disp.handle(req("tool", name=name, params=params), st))

    asyncio.run(disp.handle(req("begin_script", run_id="t", dry_run=True), st))
    preview = tool(
        "unit_action", unit_id=5, action="attack", target_x=6, target_y=4, preview=True
    )
    attack = tool("unit_action", unit_id=5, action="attack", target_x=6, target_y=4)
    move = tool(
        "unit_action", unit_id=5, action="move", target_x=6, target_y=4, preview=True
    )
    assert preview["result"] == "ran attack preview=True"
    assert attack["result"].startswith("DRY-RUN: would call unit_action(")
    assert move["result"].startswith("DRY-RUN: would call unit_action(")
    assert calls == [("attack", True)]
    summary = asyncio.run(disp.handle(req("end_script"), st))["result"]
    assert [c["params"]["action"] for c in summary["dry_run_calls"]] == [
        "attack",
        "move",
    ]
