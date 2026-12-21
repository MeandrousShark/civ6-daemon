"""set_policies re-sends every slot, moves cards between listed slots and refuses the rest."""

from __future__ import annotations

import pytest

import civ_mcp.lua as lq

lupa = pytest.importorskip("lupa.lua51")

# Hashes are 1000 + index. Slots: 0 economic (holds A), 1 military (holds M), 2 economic (holds B).
# CanSlotPolicy refuses a card that is already slotted, as the engine does.
FAKE = r"""
Locale = {Lookup = function(s) return s end}
Game = {GetLocalPlayer = function() return 0 end}
POL = {}
local function policy(i, t, slot)
    local p = {Index = i, Hash = 1000 + i, PolicyType = t, Name = t,
               Description = t, GovernmentSlotType = slot}
    POL[i] = p; POL[t] = p
end
policy(0, "POLICY_A", "SLOT_ECONOMIC")
policy(1, "POLICY_B", "SLOT_ECONOMIC")
policy(2, "POLICY_C", "SLOT_ECONOMIC")
policy(3, "POLICY_M", "SLOT_MILITARY")
policy(4, "POLICY_N", "SLOT_MILITARY")
GameInfo = {
    Policies = POL,
    ObsoletePolicies = function() return function() return nil end end,
    Governments = {[0] = {GovernmentType = "GOVERNMENT_MONARCHY", Name = "Monarchy"}},
}
SLOTS = {[0] = 0, [1] = 3, [2] = 1}
SLOTTYPE = {[0] = 0, [1] = 1, [2] = 0}
OBSOLETE = {}
DENY = {}
REQ = {}
CHANGE = ""
local function slotOf(idx)
    for s, c in pairs(SLOTS) do if c == idx then return s end end
    return nil
end
local culture = {
    GetCurrentGovernment = function() return 0 end,
    GetNumPolicySlots = function() return 3 end,
    GetSlotType = function(_, s) return SLOTTYPE[s] end,
    GetSlotPolicy = function(_, s) return SLOTS[s] or -1 end,
    IsPolicyUnlocked = function() return true end,
    IsPolicyObsolete = function(_, h) return OBSOLETE[h] == true end,
    CanSlotPolicy = function(_, idx) return slotOf(idx) == nil and not DENY[idx] end,
    RequestPolicyChanges = function(_, clear, add)
        local c, a = {}, {}
        for _, s in ipairs(clear) do c[#c + 1] = s end
        for s, h in pairs(add) do a[#a + 1] = s .. "=" .. h end
        table.sort(c)
        table.sort(a)
        CHANGE = "clear=" .. table.concat(c, ",") .. " add=" .. table.concat(a, ",")
        REQ[#REQ + 1] = "change"
    end,
}
Players = {[0] = {GetCulture = function() return culture end}}
UI = {RequestPlayerOperation = function() REQ[#REQ + 1] = "unlock" end}
PlayerOperations = {UNLOCK_POLICIES = 1}
"""


def _apply(assignments, setup=""):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE)
    if setup:
        lua.execute(setup)
    lua.execute(lq.build_set_policies(assignments))
    return lua, lines


def _requests(lua):
    return list(lua.eval("REQ").values())


def test_unlisted_slots_are_resent():
    lua, lines = _apply({0: "POLICY_C"})
    assert lines[0].startswith("OK:POLICIES_SET")
    assert lua.eval("CHANGE") == "clear=0,1,2 add=0=1002,1=1003,2=1001"


def test_empty_unlisted_slot_stays_empty():
    lua, _ = _apply({0: "POLICY_C"}, setup="SLOTS = {[0] = 0, [1] = 3, [2] = -1}")
    assert lua.eval("CHANGE") == "clear=0,1,2 add=0=1002,1=1003"


def test_none_clears_the_slot_and_resends_the_rest():
    lua, _ = _apply({1: "NONE"})
    assert lua.eval("CHANGE") == "clear=0,1,2 add=0=1000,2=1001"


def test_two_nones_are_not_duplicates():
    lua, lines = _apply({0: "NONE", 2: "NONE"})
    assert lines[0].startswith("OK:POLICIES_SET")
    assert lua.eval("CHANGE") == "clear=0,1,2 add=1=1003"


def test_card_moves_between_listed_slots():
    lua, lines = _apply({0: "POLICY_B", 2: "POLICY_A"})  # swap the two economic cards
    assert lines[0].startswith("OK:POLICIES_SET")
    assert lua.eval("CHANGE") == "clear=0,1,2 add=0=1001,1=1003,2=1000"


def test_listed_card_moves_into_a_slot_cleared_in_the_same_request():
    lua, lines = _apply({2: "POLICY_A", 0: "NONE"})
    assert lines[0].startswith("OK:POLICIES_SET")
    assert lua.eval("CHANGE") == "clear=0,1,2 add=1=1003,2=1000"


def test_move_from_unlisted_slot_is_refused():
    # A sits in slot 0, which is not in the request
    lua, lines = _apply({2: "POLICY_A"})
    assert lines == [
        "ERR:CANNOT_SLOT|POLICY_A is already in slot 0, which is not in this request. "
        "List slot 0 too (0=NONE or another card) to move it",
        "---END---",
    ]
    assert _requests(lua) == []


def test_duplicate_card_is_refused():
    with pytest.raises(ValueError, match="POLICY_A is listed for slots 0 and 2"):
        lq.build_set_policies({0: "POLICY_A", 2: "POLICY_A"})


def test_slot_type_check_still_refuses():
    lua, lines = _apply({1: "POLICY_C"})  # economic card into the military slot
    assert lines[0] == (
        "ERR:SLOT_MISMATCH|POLICY_C (SLOT_ECONOMIC) cannot go in slot 1 (Military)"
    )
    assert _requests(lua) == []


def test_engine_refusal_for_an_unslotted_card_is_kept():
    lua, lines = _apply({0: "POLICY_C"}, setup="DENY[2] = true")
    assert (
        lines[0]
        == "ERR:CANNOT_SLOT|POLICY_C (SLOT_ECONOMIC) rejected for slot 0 (Economic)"
    )
    assert _requests(lua) == []


def test_obsolete_unlisted_card_is_kept_without_refusal():
    lua, lines = _apply({0: "POLICY_C"}, setup="OBSOLETE[1003] = true")  # M in slot 1
    assert lines[0].startswith("OK:POLICIES_SET")
    assert lua.eval("CHANGE") == "clear=0,1,2 add=0=1002,1=1003,2=1001"


def test_slots_are_read_before_unlock():
    # The unlock request empties the slots here; the change must still carry them.
    setup = "UI.RequestPlayerOperation = function() REQ[#REQ + 1] = 'unlock'; SLOTS = {} end"
    lua, _ = _apply({0: "POLICY_C"}, setup=setup)
    assert _requests(lua) == ["unlock", "change"]
    assert lua.eval("CHANGE") == "clear=0,1,2 add=0=1002,1=1003,2=1001"


@pytest.mark.parametrize(
    "assignments",
    [
        {0: "POLICY_C"},
        {1: "NONE"},
        {2: "POLICY_A", 0: "NONE"},
        {0: "POLICY_B", 2: "POLICY_A"},
    ],
)
def test_generated_lua_has_no_percent_sign(assignments):
    assert "%" not in lq.build_set_policies(assignments)
