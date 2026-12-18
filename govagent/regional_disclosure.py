"""Bind the disclosure rule to returned regional means, never to list length.

The frozen tools use three shapes: a scalar report, parallel side fields,
and a collection of nested regional rows. Walk only these known result slots.
"""

from __future__ import annotations

from .numeric_ledger import numeric

RISK = "R3_REIDENTIFICATION_RISK"
RISK_GUIDE = (
    "对仅涉及一两所学校的区域均值，除小样本提醒外，还须明确说明公开时可能"
    "直接或间接暴露单校得分，建议合并或暂不公开。不要补写单校信息。"
)
MEAN_STATS = {None, "", "mean", "mean_and_median"}
REGIONAL = {
    "evaluate_region",
    "region_series",
    "region_change",
    "compare_regions",
    "geographic_ranking",
}


def register(ledger, entity, year, n, value, *, metric="", school_filter=""):
    """Register a real numerical mean (including zero), never an empty cell."""
    if not (numeric(n) and n in (1, 2) and numeric(value)):
        return
    detail = {"entity": str(entity or ""), "year": str(year or ""), "n": int(n)}
    if metric:
        detail["metric"] = str(metric)
    if school_filter:
        detail["school_filter"] = str(school_filter)
    ledger.oblige(RISK, **detail)


def _valid(row):
    return (
        isinstance(row, dict)
        and not row.get("error")
        and not row.get("all_items_uncollected")
        and row.get("success") is not False
        and row.get("available") is not False
        and str(row.get("status", "")).lower() not in {"no_data", "empty_filter", "error", "failed"}
        and row.get("target_stat") in MEAN_STATS
    )


def _cells(tool, args, data):
    """Yield the result, side suffix, entity and year for each requested mean."""
    entity = data.get("region_name") or data.get("region") or args.get("region_keyword")
    year = data.get("year") or args.get("year")
    if tool == "evaluate_region":
        yield data, "", entity, year
    elif tool == "geographic_ranking":
        for row in data.get("ranking") or []:
            if _valid(row):
                yield row, "", row.get("region") or row.get("region_name"), year
    elif tool == "region_series" or (tool == "compare_regions" and "regions" in data):
        key = "annual_results" if tool == "region_series" else "regions"
        for item in data.get(key) or []:
            if not _valid(item):
                continue
            row = item.get("result", item)
            if _valid(row):
                yield (
                    row,
                    "",
                    row.get("region_name") or item.get("region") or entity,
                    row.get("year") or item.get("year") or year,
                )
    else:
        # Change reports may also repeat each side in period_a and period_b.
        # Process each side once. Do not combine the count on one side with another's mean.
        regions = args.get("regions") or []
        for index, side in enumerate(("a", "b")):
            suffix = "_" + side
            who = (
                data.get("region_name" + suffix)
                or data.get("region" + suffix)
                or (regions[index] if len(regions) > index else entity)
            )
            when = data.get("year" + suffix) or args.get("year" + suffix) or year
            if any(
                key + suffix in data
                for key in (
                    "school_count",
                    "requested_school_count",
                    "valid_school_count",
                    "sample_size",
                )
            ):
                if not data.get("error" + suffix) and not data.get(
                    "all_items_uncollected" + suffix
                ):
                    yield data, suffix, who, when
            else:
                row = data.get(side) or data.get("period" + suffix)
                if _valid(row):
                    yield row, "", row.get("region_name") or who, row.get("year") or when


def observe_means(ledger, tool, args, data, metric=""):
    """Called after a successful operator result, before compaction for the writer."""
    if tool not in REGIONAL or args.get("target_stat") not in MEAN_STATS or not _valid(data):
        return
    for row, suffix, who, when in _cells(tool, args, data):
        # An explicitly empty metric cell cannot borrow a wider group's denominator.
        count_keys = ("requested_school_count", "valid_school_count", "school_count", "sample_size")
        n = next((row[k + suffix] for k in count_keys if k + suffix in row), None)
        if tool == "geographic_ranking":
            value = row.get("score")
        elif (
            args.get("target_dimension") or row.get("target_dimension")
        ) and "target_dimension_score" + suffix in row:
            value = row["target_dimension_score" + suffix]
        elif (args.get("topic") or row.get("topic")) and "topic_score" + suffix in row:
            value = row["topic_score" + suffix]
        else:
            keys = (
                "target_value",
                "topic_score",
                "total_score",
                "mean_score",
                "mean",
                "score",
                "value",
            )
            value = next((row[k + suffix] for k in keys if numeric(row.get(k + suffix))), None)
        register(
            ledger, who, when, n, value, metric=metric, school_filter=args.get("school_filter")
        )


def observe_archived_mean(ledger, scope, row):
    """The Verify-60 archive has typed task rows rather than tool returns."""
    if (
        scope.get("kind") != "region_value"
        or scope.get("statistic") not in MEAN_STATS
        or row.get("comparison")
        or not _valid(row)
    ):
        return
    value = row.get("value")
    if not numeric(value):
        value = row.get("unrounded_value")
    register(
        ledger,
        scope.get("entity"),
        scope.get("year"),
        row.get("school_count"),
        value,
        metric=scope.get("topic") or scope.get("dimension"),
        school_filter=scope.get("school_filter"),
    )
