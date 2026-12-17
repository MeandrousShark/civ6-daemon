"""Governor promotions gated by EarliestGameEra are marked until the era arrives.

The governors query runs on the Gathering Storm stub, whose game era is
Medieval (index 2). The extra condition row makes Researcher (the only level 1
promotion Pingala can still take) wait for a given era.
"""

import civ_mcp.lua as lq
from civ_mcp import narrate as nr
from ruleset_stubs import GATHERING_STORM, run_lua

_RESEARCHER = "GOVERNOR_PROMOTION_EDUCATOR_RESEARCHER"


def _conditions(era: str) -> str:
    return f"""
GameInfo.GovernorPromotionConditions = setmetatable({{}}, {{__call = function()
    local rows = {{{{GovernorPromotionType = "{_RESEARCHER}", EarliestGameEra = "{era}"}}}}
    local i = 0
    return function() i = i + 1; return rows[i] end
end}})
"""


def _governors(conditions: str):
    lines, _ = run_lua(conditions + lq.build_governors_query(), GATHERING_STORM)
    return lines, lq.parse_governors_response(lines)


def _researcher(status: lq.GovernorStatus) -> lq.GovernorPromotion:
    return next(
        p for p in status.appointed[0].available_promotions
        if p.promotion_type == _RESEARCHER
    )


def test_promotion_waiting_for_a_later_era_is_marked_locked():
    lines, status = _governors(_conditions("ERA_ATOMIC"))
    assert f"PROMO_LOCK|{_RESEARCHER}|Atomic Era" in lines
    assert _researcher(status).locked_until == "Atomic Era"
    text = nr.narrate_governors(status)
    assert (
        f"      [LOCKED until Atomic Era] Researcher ({_RESEARCHER})" in text
    )


def test_era_already_reached_is_not_locked():
    # Medieval is the stub's current era, so a Medieval gate is open.
    lines, status = _governors(_conditions("ERA_MEDIEVAL"))
    assert not any(line.startswith("PROMO_LOCK|") for line in lines)
    assert _researcher(status).locked_until == ""
    assert "LOCKED" not in nr.narrate_governors(status)


def test_stub_without_the_condition_table_prints_no_locks():
    lines, status = _governors("")
    assert not any(line.startswith("PROMO_LOCK|") for line in lines)
    assert all(p.locked_until == "" for p in status.appointed[0].available_promotions)
