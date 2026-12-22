"""Marches are checked for a path before moving, "then" fires on arrival, and the digest's new lines."""

from __future__ import annotations

import json
from contextlib import contextmanager

from civ_mcp.scripting import orders


class MarchCiv:
    def __init__(
        self, move_result="OK done", turns=0, pathing_error=False, queries=None
    ):
        self.calls: list[tuple[str, dict]] = []
        self.move_result = move_result
        self.turns = turns
        self.pathing_error = pathing_error
        self.queries = queries or {}

    def tool(self, name, **params):
        self.calls.append((name, params))
        if name == "unit_action" and params.get("action") == "move":
            return self.move_result
        return "OK done"

    def q(self, method, **params):
        if method == "get_pathing_estimates":
            if self.pathing_error:
                raise RuntimeError("daemon down")
            return [{"unit_index": 100, "x": 9, "y": 9, "turns": self.turns}]
        return self.queries.get(method, [])

    def lua(self, code, context="gamecore", readonly=True):
        return ["HOTZONE_OK"]

    @contextmanager
    def chain(self, label):
        yield


def _plan(tmp_path, **kw):
    p = orders.Plan.empty("rome_-5", tmp_path / "plan.json")
    p.builders = "manual"
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def _report(uid=100, x=2, y=2, moves=2):
    return {
        "turn": 12,
        "overview": {},
        "cities": [],
        "units": [{"unit_id": uid, "x": x, "y": y, "moves": moves}],
        "hot_zones": [],
    }


def _march(then=None):
    return {"type": "march", "x": 9, "y": 9, "then": then}


def test_unreachable_target_fails_with_reason_and_keeps_order(tmp_path):
    civ = MarchCiv(turns=-1)
    plan = _plan(tmp_path, unit_orders={"100": _march()})
    lines = orders.apply_standing_orders(civ, plan, report=_report())
    assert not any(c[0] == "unit_action" for c in civ.calls)
    assert any(
        ln.startswith("FAIL march unit 100 -> (9,9): no path to (9,9)") for ln in lines
    )
    assert "100" in plan.unit_orders


def test_pathing_check_is_sent_with_the_unit_index(tmp_path):
    seen = []

    class Spy(MarchCiv):
        def q(self, method, **params):
            seen.append((method, params))
            return super().q(method, **params)

    civ = Spy(move_result="MOVING_TO|9,9|now_at:5,5|STOPPED_MID_PATH (moves exhausted)")
    plan = _plan(tmp_path, unit_orders={"65636": _march()})
    orders.apply_standing_orders(civ, plan, report=_report(uid=65636))
    assert ("get_pathing_estimates", {"pairs": "100:9:9"}) in seen


def test_unknown_pathing_result_still_moves(tmp_path):
    civ = MarchCiv(pathing_error=True)
    plan = _plan(tmp_path, unit_orders={"100": _march()})
    lines = orders.apply_standing_orders(civ, plan, report=_report())
    assert any(c[0] == "unit_action" and c[1]["action"] == "move" for c in civ.calls)
    assert any(ln.startswith("OK march unit 100") for ln in lines)


def test_arrival_this_turn_runs_then_immediately(tmp_path):
    civ = MarchCiv(move_result="MOVING_TO|9,9|from:2,2|now_at:9,9|(moved dx:+7 dy:+7)")
    plan = _plan(tmp_path, unit_orders={"100": _march(then="fortify")})
    lines = orders.apply_standing_orders(civ, plan, report=_report())
    actions = [c[1]["action"] for c in civ.calls if c[0] == "unit_action"]
    assert actions == ["move", "fortify"]
    assert "100" not in plan.unit_orders
    assert any(ln.startswith("OK march unit 100") for ln in lines)
    assert any(ln.startswith("ARRIVED unit 100 at (9,9), fortify") for ln in lines)


def test_arrival_without_then_clears_the_order(tmp_path):
    civ = MarchCiv(move_result="MOVING_TO|9,9|now_at:9,9")
    plan = _plan(tmp_path, unit_orders={"100": _march()})
    orders.apply_standing_orders(civ, plan, report=_report())
    assert [c[1]["action"] for c in civ.calls] == ["move"]
    assert "100" not in plan.unit_orders


def test_stopped_short_keeps_the_order_and_skips_then(tmp_path):
    civ = MarchCiv(
        move_result="MOVING_TO|9,9|from:2,2|now_at:5,5|STOPPED_MID_PATH (moves exhausted)"
    )
    plan = _plan(tmp_path, unit_orders={"100": _march(then="fortify")})
    lines = orders.apply_standing_orders(civ, plan, report=_report())
    assert [c[1]["action"] for c in civ.calls] == ["move"]
    assert "100" in plan.unit_orders
    assert any(ln.startswith("OK march unit 100") for ln in lines)


def test_blocked_move_reports_fail_not_ok(tmp_path):
    civ = MarchCiv(move_result="MOVING_TO|9,9|from:2,2|now_at:2,2|BLOCKED (border)")
    plan = _plan(tmp_path, unit_orders={"100": _march(then="fortify")})
    lines = orders.apply_standing_orders(civ, plan, report=_report())
    assert any(ln.startswith("FAIL march unit 100 -> (9,9)") for ln in lines)
    assert "100" in plan.unit_orders
    assert [c[1]["action"] for c in civ.calls] == ["move"]


def test_unit_already_on_target_still_runs_then(tmp_path):
    civ = MarchCiv()
    plan = _plan(tmp_path, unit_orders={"100": _march(then="fortify")})
    rep = _report(x=9, y=9)
    lines = orders.apply_standing_orders(civ, plan, report=rep)
    assert [c[1]["action"] for c in civ.calls] == ["fortify"]
    assert "100" not in plan.unit_orders and any(
        "ARRIVED unit 100" in ln for ln in lines
    )


def test_plan_load_survives_a_non_dict_commit_window(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"strategy": {"commit_window": "T120 Gaul"}}))
    plan = orders.Plan.load("rome_-5", path)
    assert plan.strategy["commit_window"]["raw"] == "T120 Gaul"
    assert plan.strategy["commit_window"]["from_turn"] is None
    assert "Commit window" not in orders.render_plan(plan)


def test_plan_load_survives_a_non_dict_strategy(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"strategy": ["odd"]}))
    plan = orders.Plan.load("rome_-5", path)
    assert plan.strategy["raw"] == ["odd"]
    assert plan.strategy["review_every"] == 5


def test_plan_load_keeps_a_dict_commit_window(tmp_path):
    path = tmp_path / "plan.json"
    path.write_text(
        json.dumps({"strategy": {"commit_window": {"from_turn": 40, "to_turn": 60}}})
    )
    plan = orders.Plan.load("rome_-5", path)
    assert plan.strategy["commit_window"]["from_turn"] == 40
    assert "raw" not in plan.strategy["commit_window"]


class DigestCiv(MarchCiv):
    def identity(self):
        return {"game_id": "rome_-5", "turn": 72}

    def overview(self):
        return {
            "num_cities": 4,
            "gold": 10,
            "gold_per_turn": 1,
            "science_yield": 1,
            "culture_yield": 1,
            "current_research": "",
            "era_name": "A",
            "era_score": 1,
        }

    def tool(self, name, **params):
        if name == "get_diplomacy":
            return "Diplomacy line"
        return super().tool(name, **params)


def _digest(queries=None, error=False):
    class Failing(DigestCiv):
        def q(self, method, **params):
            if method in (
                "get_citizen_audit",
                "get_tile_swap_audit",
                "get_spies_with_capacity",
            ):
                raise RuntimeError("boom")
            return super().q(method, **params)

    cls = Failing if error else DigestCiv
    civ = cls(queries=queries or {})
    return orders.review_digest(civ, plan=orders.Plan.empty("rome_-5"))


def _line(out: str, prefix: str) -> str:
    return next(ln for ln in out.splitlines() if ln.startswith(prefix))


def test_digest_city_benchmark_line():
    out = _digest()
    assert _line(out, "Cities 4 at T72") == (
        "Cities 4 at T72 (Deity): T50 3-4 ok, T70 5-6 BEHIND, T100 8+ due"
    )


def test_digest_focus_line_lists_cities_missing_food_and_production():
    rows = [
        {"name": "Rome", "favored": ["FOOD", "PRODUCTION"]},
        {"name": "Ostia", "favored": ["FOOD"]},
        {"name": "Antium", "favored": []},
    ]
    out = _digest({"get_citizen_audit": rows})
    assert (
        _line(out, "Focus:") == "Focus: 2 of 3 not on food + production (Ostia, Antium)"
    )


def test_digest_focus_line_when_all_cities_are_set():
    rows = [{"name": "Rome", "favored": ["FOOD", "PRODUCTION"]}]
    assert _line(_digest({"get_citizen_audit": rows}), "Focus:") == (
        "Focus: all 1 cities on food + production"
    )


def test_digest_swap_line_counts_only_confirmed_swaps():
    rows = [
        {"swappable": True},
        {"swappable": False},
        {"swappable": None},
        {"swappable": True},
    ]
    assert _line(_digest({"get_tile_swap_audit": rows}), "Tile swaps:").startswith(
        "Tile swaps: 2 ring-4+ tile(s)"
    )


def test_digest_spy_line_against_capacity():
    out = _digest({"get_spies_with_capacity": [[], [2, 5]]})
    assert _line(out, "Spies:") == "Spies: 2 of 5 capacity, 3 slot(s) empty"


def test_digest_spy_line_when_capacity_unreadable():
    out = _digest({"get_spies_with_capacity": [[], None]})
    assert _line(out, "Spies:") == "Spies: 0 (capacity unreadable)"


def test_digest_new_lines_fail_soft():
    out = _digest(error=True)
    assert _line(out, "Focus:").startswith("Focus: unavailable (boom)")
    assert _line(out, "Tile swaps:").startswith("Tile swaps: unavailable")
    assert _line(out, "Spies:").startswith("Spies: unavailable")
    assert "-- Victory progress --" in out


def _civ_row(**kw):
    row = {"has_met": True, "player_id": 3, "civ_name": "Gaul", "available_actions": []}
    row.update(kw)
    return row


def test_digest_offers_embassy_when_we_hold_a_delegation():
    lines = orders._diplomacy_lines(
        [_civ_row(has_delegation=True, available_actions=["RESIDENT_EMBASSY"])]
    )
    assert lines == ["- send RESIDENT_EMBASSY (50g) to Gaul (player 3)"]


def test_digest_quiet_with_delegation_and_nothing_offered():
    assert orders._diplomacy_lines([_civ_row(has_delegation=True)]) == []


def test_digest_quiet_once_we_hold_an_embassy():
    rows = [
        _civ_row(
            has_delegation=True,
            has_embassy=True,
            available_actions=["RESIDENT_EMBASSY"],
        )
    ]
    assert orders._diplomacy_lines(rows) == []
