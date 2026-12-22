"""Regular World Congress sessions: a free yes on each non-hostile proposal, and how it's labelled."""

from __future__ import annotations

import asyncio

import pytest

lupa = pytest.importorskip("lupa.lua51")

import civ_mcp.lua as lq  # noqa: E402
from civ_mcp import narrate as nr  # noqa: E402
from civ_mcp.end_turn import _cast_wc_votes_if_in_session  # noqa: E402
from civ_mcp.game_state import GameState  # noqa: E402

# Stand-in proposal rows; the TypeName values are placeholders, not game data.
COMPETITION = (
    '{TypeName = "WC_COMPETITION", Name = "Worlds Fair", Description = "Prove it", '
    "Sender = 1, Target = 0, Type = 4}"
)
AID = (
    '{TypeName = "WC_EMERGENCY_REQUEST_AID", Name = "Aid", Description = "Help", '
    "Sender = 3, Target = 4, EmergencyType = 8, Type = 5}"
)
NUKE = (
    '{TypeName = "WC_EMERGENCY_NUCLEAR", Name = "Nuke", Description = "Stop them", '
    "Sender = 1, Target = 2, EmergencyType = 7, Type = 4}"
)
NUKE_SAME_PAIR = (
    '{TypeName = "WC_EMERGENCY_NUCLEAR", Name = "Nuke", Description = "Stop us", '
    "Sender = 1, Target = 0, EmergencyType = 7, Type = 4}"
)
MYSTERY = (
    '{TypeName = "WC_EMERGENCY_MYSTERY", Name = "Mystery", Description = "?", '
    "Sender = 5, Target = 6, EmergencyType = 9, Type = 4}"
)
NO_UP = (
    '{TypeName = "WC_COMPETITION", Name = "Games", Description = "No up", '
    'Sender = 7, Target = 0, VotingRestriction = "NO_UP", Type = 4}'
)


def _props(*items: str) -> str:
    cats = ", ".join(
        "[%d] = {ProposalsOfType = {%s}}" % (1000 + i, item)
        for i, item in enumerate(items)
    )
    return "PROPS = {Proposals = {%s}}" % cats


ALL_PROPS = _props(COMPETITION, AID, NUKE, MYSTERY, NO_UP)

FAKE = r"""
OPS = {}
ACTIONS = {}
HANDLERS = {}
TURN = 207
SEGMENT = "H:TURNSEG_WORLDCONGRESS_1"
FAVOR = 500
PROPS = nil
DB = {MakeHash = function(s) return "H:" .. s end}
ActionTypes = {ACTION_ENDTURN = "ENDTURN"}
Events = {WorldCongressStage1 = {
    Add = function(h) HANDLERS[#HANDLERS + 1] = h end,
    Remove = function(h)
        for i, x in ipairs(HANDLERS) do if x == h then table.remove(HANDLERS, i) end end
    end,
}}
PlayerOperations = {
    WORLD_CONGRESS_RESOLUTION_VOTE = "VOTE", WORLD_CONGRESS_DISCUSSION_VOTE = "DVOTE",
    WORLD_CONGRESS_SUBMIT_TURN = "SUBMIT",
    PARAM_RESOLUTION_TYPE = "type", PARAM_WORLD_CONGRESS_VOTES = "votes",
    PARAM_RESOLUTION_OPTION = "option", PARAM_RESOLUTION_SELECTION = "sel",
    PARAM_PLAYER_ONE = "p1", PARAM_PLAYER_TWO = "p2",
}
UI = {
    RequestPlayerOperation = function(_, op, p)
        OPS[#OPS + 1] = {op = op, type = p.type, votes = p.votes, option = p.option,
                         sel = p.sel, p1 = p.p1, p2 = p.p2}
    end,
    RequestAction = function(a) ACTIONS[#ACTIONS + 1] = a end,
}
GameInfo = {
    Resolutions = function() return function() return nil end end,
    VotingBlockers = {NO_UP = {NoUpvote = true}},
    EmergencyAlliances = {[7] = {EmergencyType = "EMERGENCY_NUCLEAR"},
                          [8] = {EmergencyType = "EMERGENCY_SEND_AID"}},
    Emergencies_XP2 = {EMERGENCY_NUCLEAR = {Hostile = true}, EMERGENCY_SEND_AID = {Hostile = false}},
}
Locale = {Lookup = function(s) return s end}
Game = {
    GetLocalPlayer = function() return 0 end,
    GetCurrentGameTurn = function() return TURN end,
    GetCurrentTurnSegment = function() return SEGMENT end,
    GetWorldCongress = function()
        return {
            IsInSession = function() return true end,
            -- cumulative cost of 1..5 total votes
            GetVotesandFavorCost = function()
                return {MaxVotes = 5, [0] = 0, [1] = 10, [2] = 30, [3] = 60, [4] = 100}
            end,
            GetResolutions = function()
                return {{Type = 111, IsNew = true, TargetType = "PlayerType", PossibleTargets = {0, 2}}}
            end,
            GetProposals = function() return PROPS end,
        }
    end,
}
Players = {[0] = {GetFavor = function() return FAVOR end}}
"""


def _run(votes, props: str = ALL_PROPS, fire: bool = False):
    """Queue votes, then cast them (or fire the Stage1 handler). Returns (lines, ops, actions)."""
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lines: list[str] = []
    lua.globals().print = lambda *v: lines.append("\t".join(str(x) for x in v))
    lua.execute(FAKE)
    lua.execute(props)
    lua.execute(lq.build_register_wc_voter(votes))
    assert "OK:WC_VOTER_REGISTERED" in lines
    lines.clear()
    if fire:
        lua.execute("for _, h in ipairs(HANDLERS) do h() end")
    else:
        lua.execute(lq.build_cast_wc_votes_now())
    ops = [dict(lua.eval("OPS")[i]) for i in range(1, len(lua.eval("OPS")) + 1)]
    actions = [lua.eval("ACTIONS")[i] for i in range(1, len(lua.eval("ACTIONS")) + 1)]
    return lines, ops, actions


def _dvotes(ops) -> list[dict]:
    return [o for o in ops if o["op"] == "DVOTE"]


RESOLUTION = [{"hash": 111, "option": 2, "target": 2, "votes": 3}]


def test_competition_and_aid_get_a_free_yes_before_submit() -> None:
    lines, ops, actions = _run(RESOLUTION)
    assert lines[0] == "OK:WC_VOTES_CAST|1|30|proposals_yes:2"
    # Competition (1 -> 0) and aid (3 -> 4), one free vote each, then submit
    assert [o["op"] for o in ops] == ["VOTE", "DVOTE", "DVOTE", "SUBMIT"]
    assert sorted((o["p1"], o["p2"], o["votes"]) for o in _dvotes(ops)) == [
        (1, 0, 1),
        (3, 4, 1),
    ]
    assert actions == ["ENDTURN"]


def test_hostile_emergency_gets_no_vote() -> None:
    lines, ops, _ = _run(RESOLUTION, props=_props(NUKE))
    assert lines[0] == "OK:WC_VOTES_CAST|1|30|proposals_yes:0"
    assert _dvotes(ops) == []


def test_unreadable_emergency_terms_get_no_vote() -> None:
    lines, ops, _ = _run(RESOLUTION, props=_props(MYSTERY))
    assert lines[0].endswith("proposals_yes:0")
    assert _dvotes(ops) == []


def test_blocked_up_vote_gets_no_vote() -> None:
    lines, ops, _ = _run(RESOLUTION, props=_props(NO_UP))
    assert lines[0].endswith("proposals_yes:0")
    assert _dvotes(ops) == []


def test_pair_with_a_hostile_proposal_is_left_unvoted() -> None:
    # Votes are keyed by sender and target, so a shared pair can't be split
    lines, ops, _ = _run(RESOLUTION, props=_props(COMPETITION, NUKE_SAME_PAIR))
    assert lines[0].endswith("proposals_yes:0")
    assert _dvotes(ops) == []


def test_resolution_votes_are_unchanged_by_proposals() -> None:
    _, with_props, _ = _run(RESOLUTION, props=ALL_PROPS)
    _, without, _ = _run(RESOLUTION, props="PROPS = nil")

    def resolution_ops(ops):
        return [o for o in ops if o["op"] == "VOTE"]

    assert resolution_ops(with_props) == resolution_ops(without) != []
    assert with_props[-1]["op"] == without[-1]["op"] == "SUBMIT"


def test_no_proposal_list_keeps_the_old_result_text() -> None:
    lines, ops, _ = _run(RESOLUTION, props="PROPS = nil")
    assert lines[0] == "OK:WC_VOTES_CAST|1|30"
    assert _dvotes(ops) == []


def test_handler_path_also_votes_the_proposals_before_submit() -> None:
    _, ops, _ = _run(None, fire=True)
    names = [o["op"] for o in ops]
    assert names.count("DVOTE") == 2
    assert names[-1] == "SUBMIT" and "DVOTE" in names[:-1]


def test_nothing_matching_casts_no_proposal_votes() -> None:
    lines, ops, actions = _run([{"hash": 999, "votes": 2}])
    assert lines[0] == "WC_NO_MATCH"
    assert ops == [] and actions == []


# --- labels in get_world_congress -------------------------------------------


def test_regular_session_agenda_labels_each_proposal() -> None:
    def prop(**kw) -> lq.CongressProposal:
        base = dict(
            sender_id=1,
            sender_name="Rome",
            target_id=0,
            target_name="India",
            proposal_type=4,
            description="Prove it",
        )
        base.update(kw)
        return lq.CongressProposal(**base)

    status = lq.WorldCongressStatus(
        is_in_session=True,
        turns_until_next=0,
        favor=10,
        max_votes=5,
        favor_costs=[],
        resolutions=[],
        proposals=[
            prop(description="Competition"),
            prop(description="Nuke", hostile=True),
            prop(description="Mystery", hostile_unknown=True),
            prop(description="Blocked", can_upvote=False),
        ],
    )
    text = nr.narrate_world_congress(status)
    assert "Rome -> India: Competition (auto YES)" in text
    assert "Rome -> India: Nuke (not auto-voted: hostile)" in text
    assert "Rome -> India: Mystery (not auto-voted: could not confirm terms" in text
    assert "Rome -> India: Blocked (not auto-voted: up vote blocked)" in text


# --- result text through the Python wrappers --------------------------------


class _Conn:
    def __init__(self, reply: list[str]):
        self.reply = reply

    async def execute_write(self, lua: str, timeout: float = 5.0):
        return self.reply


def test_wrapper_passes_the_proposal_count_through() -> None:
    gs = GameState(_Conn(["OK:WC_VOTES_CAST|3|30|proposals_yes:2"]))  # type: ignore[arg-type]
    assert asyncio.run(gs.cast_wc_votes_now()) == "WC_VOTES_CAST|3|30|proposals_yes:2"


def test_end_turn_message_reports_the_proposal_count() -> None:
    gs = GameState(_Conn(["OK:WC_VOTES_CAST|3|30|proposals_yes:2"]))  # type: ignore[arg-type]
    msg, voted = asyncio.run(_cast_wc_votes_if_in_session(gs))
    assert (
        voted
        and "cast queued votes on 3 resolution(s) (30 favor), voted yes on 2 proposal(s),"
        in msg
    )


def test_end_turn_message_is_unchanged_without_a_proposal_count() -> None:
    gs = GameState(_Conn(["OK:WC_VOTES_CAST|3|30"]))  # type: ignore[arg-type]
    msg, voted = asyncio.run(_cast_wc_votes_if_in_session(gs))
    assert (
        voted
        and "cast queued votes on 3 resolution(s) (30 favor) and submitted." in msg
    )
