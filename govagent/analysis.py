"""Score independent Full verdicts. Submit one benchmark panel per input file."""

from __future__ import annotations

import json
from collections import defaultdict
from math import comb, copysign, sqrt

from .profiles import check_version
from .runner import MODES

VALID = {"PASS", "CLARIFY_OK", "FAIL", "REVIEW", "NE"}
PASS = {"PASS", "CLARIFY_OK"}
# The systems below are input labels only. They are not executable modes.
EXTERNAL = {"AgentSpec", "CRITIC", "Self-Refine", "MAC-SQL", "EduTA"}
ANCHOR = "GovAgent_Full"


def _wilson(k, n):
    z = 1.959963984540054
    p = k / n
    scale = 1 + z**2 / n
    mid = (p + z**2 / (2 * n)) / scale
    radius = z * sqrt((p * (1 - p) + z**2 / (4 * n)) / n) / scale
    # Match the research analysis which stored Wilson bounds to 0.01 percentage points.
    return round(max(0, mid - radius) * 100, 2) / 100, round(min(1, mid + radius) * 100, 2) / 100


def paired_interval(both, left, right, neither):
    """Individual 95% Newcombe interval for matched proportions, in percentage points."""
    n = both + left + right + neither
    if not n:
        return None
    a, b = both + left, both + right
    p, q = a / n, b / n
    al, au = _wilson(a, n)
    bl, bu = _wilson(b, n)
    determinant = both * neither - left * right
    scale = sqrt(a * (n - a) * b * (n - b))
    phi = copysign(max(0, abs(determinant) - n / 2), determinant) / scale if scale else 0

    def width(x, y):
        return sqrt(max(0, x * x - 2 * phi * x * y + y * y))

    return [
        round(100 * (p - q - width(p - al, bu - q)), 2),
        round(100 * (p - q + width(au - p, q - bl)), 2),
    ]


def paired(a, b):
    ids = a.keys() & b.keys()
    both = sum(a[i] and b[i] for i in ids)
    left = sum(a[i] and not b[i] for i in ids)
    right = sum(b[i] and not a[i] for i in ids)
    neither = len(ids) - both - left - right
    n = left + right
    exact = min(1.0, (2 * sum(comb(n, k) for k in range(min(left, right) + 1))) / (1 << n))
    return {
        "shared": len(ids),
        "both": both,
        "only_first": left,
        "only_second": right,
        "neither": neither,
        "gap_pp": 100 * (left - right) / len(ids) if ids else None,
        "individual_95_ci_pp": paired_interval(both, left, right, neither),
        "mcnemar_two_sided": exact if ids else None,
    }


def holm(p_values):
    adjusted = [None] * len(p_values)
    largest = 0.0
    for rank, index in enumerate(sorted(range(len(p_values)), key=p_values.__getitem__)):
        largest = max(largest, min(1.0, (len(p_values) - rank) * p_values[index]))
        adjusted[index] = largest
    return adjusted


def summarize(lines):
    """One Full verdict per cell. Keep incomplete and non-passing cases distinct."""
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    columns = {"version", "model", "judge", "mode", "id", "repeat", "full_status"}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if (
            not isinstance(row, dict)
            or set(row) != columns
            or not all(
                isinstance(row[k], str) and row[k].strip() == row[k] and row[k]
                for k in columns - {"repeat"}
            )
            or (row["mode"] not in MODES and row["mode"] not in EXTERNAL)
            or type(row["repeat"]) is not int
            or row["repeat"] not in (1, 2, 3)
            or row["full_status"] not in VALID | {"INVALID"}
        ):
            raise ValueError(f"Bad verdict at line {number}")
        key = (check_version(row["version"]), row["model"], row["judge"])
        runs = groups[key][row["mode"]][row["id"]]
        if row["repeat"] in runs:
            raise ValueError(f"Duplicate verdict at line {number}")
        runs[row["repeat"]] = row["full_status"]
    if not groups:
        raise ValueError("No verdicts supplied")

    reports = []
    families = defaultdict(list)
    for (version, model, judge), systems in sorted(groups.items()):
        observed = set().union(*(d.keys() for d in systems.values()))
        scores = {}
        report = {
            "version": version,
            "model": model,
            "judge": judge,
            "observed_ids": len(observed),
            "systems": {},
            "pairs": [],
        }
        for system, questions in sorted(systems.items()):
            full = {
                qid: all(v in PASS for v in runs.values())
                for qid, runs in questions.items()
                if len(runs) == 3 and all(v in VALID for v in runs.values())
            }
            scores[system] = full
            report["systems"][system] = {
                "complete": len(full),
                "passed": sum(full.values()),
                "all3_full": sum(full.values()) / len(full) if full else None,
                "excluded_ids": sorted(observed - full.keys()),
            }
        if ANCHOR in scores:
            for other in sorted(scores.keys() - {ANCHOR}):
                comparison = dict(
                    first=ANCHOR, second=other, **paired(scores[ANCHOR], scores[other])
                )
                report["pairs"].append(comparison)
                families[version, model].append(comparison)
        reports.append(report)
    for family in families.values():
        # A supplied comparison with no overlap still occupies a slot in its test family.
        raw = [r["mcnemar_two_sided"] if r["shared"] else 1.0 for r in family]
        for row, p in zip(family, holm(raw)):
            row["holm_family_size"] = len(family)
            row["holm_p"] = p if row["shared"] else None
    return reports
