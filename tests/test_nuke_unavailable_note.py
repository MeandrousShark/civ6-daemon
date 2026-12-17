"""The "nuke watch unavailable" note names the step that failed.

A post-turn snapshot that raises before the fallout scan runs leaves no scan at
all. That used to read as "fallout scan failed" (the units query was the one
failing), so the note now says which of the two it was.
"""

from __future__ import annotations

from civ_mcp.end_turn import _nuke_report
from tests.test_nuke_watch import _watch, _ring


def test_failed_snapshot_is_named_as_such():
    good = _watch(fallout=_ring(6, 5, 1), turns=10)
    banner, events = _nuke_report(good, None, snapshot_failed=True)
    assert banner == ""
    assert [e.message for e in events] == [
        "Nuke watch unavailable this turn (post-turn snapshot failed)"
    ]


def test_failed_scan_with_a_snapshot_keeps_the_scan_wording():
    good = _watch(fallout=_ring(6, 5, 1), turns=10)
    _, events = _nuke_report(good, None, snapshot_failed=False)
    assert [e.message for e in events] == [
        "Nuke watch unavailable this turn (fallout scan failed)"
    ]
