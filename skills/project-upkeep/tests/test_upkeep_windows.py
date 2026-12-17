# SPDX-License-Identifier: MIT
"""Repeated procedures: windows of signatures seen in enough sessions, clustered."""

from collections.abc import Sequence

from upkeep_evidence import Cluster, Step, clusters

LANE_CLOSE = [
    "cargo xtask",
    "cp",
    "unzip",
    "sha256sum",
    "cp",
    "sha256sum",
    "git merge",
    "git worktree",
]
MERGE = ["cp", "sha256sum", "git merge"]
CHECK = ["unzip", "sha256sum", "cp"]
SOAK = ["pgrep", "cargo nextest", "cargo miri"]
# the two procedures the recall sessions hold: the lane close and the soak run
PROCEDURES = 2


def session(*segments: Sequence[str], date: str = "2026-01-01") -> list[list[Step]]:
    """One session: each segment a list of signatures, every step on one date."""
    return [[Step(sig, date) for sig in segment] for segment in segments]


def sessions(
    prefix: str, count: int, *segments: Sequence[str]
) -> dict[str, list[list[Step]]]:
    """Count sessions of the same segments, named prefix0, prefix1, ..."""
    return {f"{prefix}{n}": session(*segments) for n in range(count)}


def texts(cluster: Cluster) -> list[str]:
    """The cluster's windows as arrow-joined text."""
    return [" → ".join(window) for window in cluster.windows]


def test_three_sessions_make_a_cluster() -> None:
    """AC-P15-4-15: a sequence in 3 sessions is one cluster; one in 2 is none."""
    found = clusters(
        {
            "s1": session(["a", "b", "c", "d"], date="2026-01-03"),
            "s2": session(["a", "b", "c", "d"], date="2026-01-01"),
            "s3": session(["a", "b", "c", "d"], date="2026-01-02"),
            **sessions("t", 2, ["e", "f", "g", "h"]),
        }
    )
    assert found == [
        Cluster(
            windows=(("a", "b", "c", "d"),),
            sessions=3,
            runs=3,
            first="2026-01-01",
            last="2026-01-03",
        )
    ]


def test_repeated_signature_never_kept() -> None:
    """A window holding one signature twice is no procedure; its distinct part is."""
    found = clusters(sessions("s", 3, ["a", "b", "a", "c"]))
    assert [c.windows for c in found] == [(("b", "a", "c"),)]
    assert clusters(sessions("s", 3, ["a", "b", "a"])) == []


def test_consecutive_repeats_collapse() -> None:
    """A step run twice in a row counts once."""
    found = clusters(sessions("s", 3, ["a", "a", "b", "c", "c"]))
    assert [c.windows for c in found] == [(("a", "b", "c"),)]


def test_segment_break_stops_a_window() -> None:
    """No window spans a break where a step of other work was discarded."""
    assert clusters(sessions("s", 3, ["a", "b"], ["c", "d"])) == []


def test_recall_of_measured_procedures() -> None:
    """Both measured procedures are found, each once, with no window doubled."""
    found = clusters(
        {
            **sessions("lane", 5, LANE_CLOSE),
            **sessions("merge", 3, MERGE),
            **sessions("check", 1, CHECK),
            **sessions("soak", 3, SOAK),
        }
    )
    print(f"procedures={PROCEDURES} candidates={len(found)}")  # noqa: T201
    assert len(found) == PROCEDURES
    merge, soak = found
    assert texts(merge) == [
        "cp → sha256sum → git merge",
        "cp → sha256sum → git merge → git worktree",
    ]
    assert (merge.sessions, merge.runs) == (8, 8)
    assert texts(soak) == ["pgrep → cargo nextest → cargo miri"]
    assert (soak.sessions, soak.runs) == (3, 3)
    for cluster in found:
        for window in cluster.windows:
            assert window.count("sha256sum") <= 1


def test_shared_step_without_a_pair_stays_two() -> None:
    """Two procedures sharing one step but no pair, each in its own sessions."""
    found = clusters(
        {
            **sessions("x", 3, ["a", "b", "c"]),
            **sessions("y", 3, ["d", "b", "e"]),
        }
    )
    assert sorted(texts(c)[0] for c in found) == ["a → b → c", "d → b → e"]
