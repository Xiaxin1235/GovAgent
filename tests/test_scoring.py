"""Paired denominators, missing judgments, unadjusted and family-wise comparisons."""

import json

import pytest

from govagent.analysis import ANCHOR, holm, paired, summarize


def rows(
    qid="q",
    labels=("PASS", "PASS", "CLARIFY_OK"),
    mode=ANCHOR,
    judge="j",
    version="1.2",
    model="writer",
):
    return [
        json.dumps(
            {
                "id": qid,
                "repeat": i,
                "full_status": label,
                "version": version,
                "judge": judge,
                "model": model,
                "mode": mode,
            }
        )
        for i, label in enumerate(labels, 1)
    ]


def test_complete_triples_and_shared_denominator():
    input_rows = rows("a") + rows("b", ["PASS", "PASS", "NE"]) + rows("c", ["FAIL", "FAIL", "FAIL"])
    input_rows += rows("d", ["PASS", "PASS", "INVALID"]) + rows("e", ["PASS"])
    input_rows += rows("a", ["PASS", "REVIEW", "PASS"], "CRITIC") + rows("c", mode="CRITIC")
    (report,) = summarize(input_rows)
    g = report["systems"][ANCHOR]
    assert g == dict(complete=3, passed=1, all3_full=1 / 3, excluded_ids=["d", "e"])
    (pair,) = report["pairs"]
    assert (
        pair["shared"] == 2
        and pair["only_first"] == pair["only_second"] == 1
        and pair["gap_pp"] == 0
    )
    assert pair["holm_family_size"] == 1 and pair["mcnemar_two_sided"] == pair["holm_p"] == 1


def test_separate_models_versions_and_joint_judge_family():
    raw = []
    for judge in ("A", "B"):
        for method in (ANCHOR, "Self-Refine", "MAC-SQL", "AgentSpec", "CRITIC"):
            raw += rows(mode=method, judge=judge)
    raw += rows(model="other", judge="A") + rows(version="1.3", judge="B")
    reports = summarize(raw)
    assert len(reports) == 4
    comparisons = [pair for report in reports for pair in report["pairs"]]
    assert len(comparisons) == 8 and all(p["holm_family_size"] == 8 for p in comparisons)
    assert all(p["first"] == ANCHOR for p in comparisons)


def test_empty_intersection_and_zero_denominator():
    (report,) = summarize(rows(labels=["PASS"]) + rows("q2", mode="EduTA"))
    assert report["systems"][ANCHOR]["all3_full"] is None
    (pair,) = report["pairs"]
    assert not pair["shared"] and all(
        pair[k] is None for k in ("gap_pp", "individual_95_ci_pp", "mcnemar_two_sided", "holm_p")
    )


@pytest.mark.parametrize(
    "bad",
    [
        [],
        rows() + rows(),
        rows(labels=["unknown"]),
        rows(mode="unregistered"),
        rows(version="2"),
        ['{"id":"q","repeat":true}'],
    ],
)
def test_reject_ambiguous_verdicts(bad):
    with pytest.raises(ValueError):
        summarize(bad)


def test_statistics_have_known_values_and_direction():
    left = dict.fromkeys(range(10), True)
    right = dict.fromkeys(range(10), False)
    report = paired(left, right)
    assert report["gap_pp"] == 100 and report["mcnemar_two_sided"] == 2 / 1024
    assert report["individual_95_ci_pp"] == [60.76, 100.0]
    assert paired(right, left)["individual_95_ci_pp"] == [-100.0, -60.76]
    assert holm([0.01, 0.05, 0.02, 0.99]) == pytest.approx([0.04, 0.1, 0.06, 0.99])
