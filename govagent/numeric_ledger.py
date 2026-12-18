"""Typed, episode-local evidence. Rendering inputs and identifiers cannot validate a claim."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from itertools import combinations


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def norm_unit(unit):
    return {
        "％": "%",
        "百分比": "%",
        "百分制分": "分",
        "Mbps": "Mbps",
        "mbps": "Mbps",
        "Mbit/s": "Mbps",
        "所学校": "所",
        "名学校": "所",
    }.get(unit, unit or "")


@dataclass(frozen=True)
class Fact:
    value: float
    unit: str
    field: str
    entity: str = ""
    year: str = ""
    metric: str = ""
    method: str = ""
    school_filter: str = ""
    origin: str = ""

    @property
    def basis(self):
        # Opposite sides of one comparison may differ in entity OR year.
        return (
            self.unit,
            self.field.removeprefix("raw_"),
            self.metric,
            self.method,
            self.school_filter,
        )


def forms(value, unit):
    variants = {value, round(value, 2), round(value, 1), round(value)}
    if unit == "ratio":
        variants.update((value * 100, round(value * 100, 2), round(value * 100, 1)))
    return variants


def field_unit(key, node, inherited):
    if key.endswith("school_count") or key in {
        "sample_size",
        "total_unfiltered_count",
        "returned_school_count",
    }:
        return "所"
    if key in {"rank", "national_rank", "position"}:
        return "名"
    if key in {"answer_count", "requested_answer_count", "n_answers"}:
        return "条"
    if key == "eligible_count":
        return "个"
    if key in {"pct_change", "percentage", "percent"}:
        return "%"
    if key in {"ratio", "data_coverage"}:
        return "ratio"
    if key in {
        "value",
        "target_value",
        "difference_b_minus_a",
        "diff",
        "difference",
        "comparison_value",
    }:
        return norm_unit(node.get("unit") or node.get("value_unit") or inherited)
    if "score" in key and not key.endswith("count"):
        return norm_unit(inherited or "分")
    return ""


class EpisodeLedger:
    def __init__(self):
        self.facts = []
        self._fact_keys = set()
        self.raw_numbers = set()
        self.triggered_obligations = {}
        self.charts_called = []
        self.tool_errors = []
        self.metric_queries = []
        self.uncollected_records = []
        self.years = set()
        self.coverage_history = {}
        self.ambiguities = {}
        self.call_obligations = []

    def add_fact(self, value, unit, field="value", **binding):
        if not numeric(value):
            return
        self.raw_numbers.add(value)
        if not unit:
            return
        fact = Fact(value, norm_unit(unit), field, **binding)
        if fact not in self._fact_keys:
            self._fact_keys.add(fact)
            self.facts.append(fact)

    def oblige(self, code, **detail):
        entries = self.triggered_obligations.setdefault(code, [])
        if detail not in entries:
            entries.append(detail)
        if code == "UNCOLLECTED_NOT_ZERO" and detail not in self.uncollected_records:
            self.uncollected_records.append(detail)
        event = {"code": code, **detail}
        if event not in self.call_obligations:
            self.call_obligations.append(event)
        return event

    def note_years(self, years, multi=False):
        self.years.update(str(y) for y in years if y)
        if len(self.years) > 1 or multi:
            self.triggered_obligations.pop("R5_INDEPENDENT_CROSS_SECTION", None)
            return self.oblige(
                "R5_INDEPENDENT_CROSS_SECTION",
                years=sorted(self.years),
                note="各年为独立登记截面，参评学校不一定相同。",
            )

    def note_coverage(self, ids, year, collected):
        history = self.coverage_history.setdefault(tuple(ids), {})
        history[str(year)] = tuple(collected)
        if len(set(history.values())) > 1:
            return self.oblige(
                "COVERAGE_CHANGED_ACROSS_YEARS",
                registered_ids=list(ids),
                collected_by_year={y: list(v) for y, v in history.items()},
            )

    def ingest(
        self,
        node,
        *,
        origin="",
        entity="",
        year="",
        metric="",
        method="",
        school_filter="",
        unit="",
        path="",
    ):
        """Walk actual frozen responses, inheriting labels on nested comparison/ranking rows."""
        if isinstance(node, list):
            for i, row in enumerate(node):
                self.ingest(
                    row,
                    origin=origin,
                    entity=entity,
                    year=year,
                    metric=metric,
                    method=method,
                    school_filter=school_filter,
                    unit=unit,
                    path=f"{path}[{i}]",
                )
            return
        if not isinstance(node, dict):
            if numeric(node):
                self.raw_numbers.add(node)
            return
        entity = str(
            node.get("region_name")
            or node.get("school_name")
            or node.get("entity")
            or (node.get("region") if isinstance(node.get("region"), str) else "")
            or entity
        )
        year = str(node.get("year") or year)
        metric = str(
            node.get("topic") or node.get("target_dimension") or node.get("dimension") or metric
        )
        method = str(node.get("aggregation") or method)
        unit = norm_unit(node.get("value_unit") or node.get("unit") or unit)
        binding = dict(
            entity=entity, year=year, metric=metric, method=method, school_filter=school_filter
        )
        for key, value in node.items():
            loc = f"{path}.{key}" if path else key
            side = key[-1] if key.endswith(("_a", "_b")) else ""
            field = key[:-2] if side else key
            bound = binding
            if side:
                bound = dict(binding)
                bound["entity"] = str(
                    node.get("region_name_" + side) or node.get("region_" + side) or entity
                )
                bound["year"] = str(node.get("year_" + side) or year)
            if numeric(value):
                display_unit = field_unit(field, node, unit)
                self.add_fact(value, display_unit, field, origin=origin + ":" + loc, **bound)
                if (
                    field
                    in {
                        "school_count",
                        "overall_school_count",
                        "requested_school_count",
                        "eligible_school_count",
                        "valid_school_count",
                        "sample_size",
                    }
                    and 0 < value < 30
                ):
                    self.oblige(
                        "R3_SMALL_SAMPLE", entity=bound["entity"], year=bound["year"], n=value
                    )
            elif key in {"radar_data", "raw_dimension_scores"} and isinstance(value, dict):
                for dimension, score in value.items():
                    self.add_fact(
                        score,
                        "分",
                        "score",
                        **dict(binding, metric=dimension),
                        origin=origin + ":" + loc,
                    )
            elif isinstance(value, str) and value.endswith(("%", "％")):
                try:
                    self.add_fact(float(value[:-1]), "%", field, origin=origin + ":" + loc, **bound)
                except ValueError:
                    pass
            elif isinstance(value, (dict, list)):
                child_unit = "分" if key in {"dimensions", "dimensions_comparison"} else unit
                self.ingest(value, origin=origin, unit=child_unit, path=loc, **bound)

    @staticmethod
    def _pairs(facts):
        groups = defaultdict(set)
        for fact in facts:
            if fact.unit in {"名", "位"}:
                continue
            # Independent numeric values only. The same duplicated tool row is not a second operand.
            groups[fact.basis].add((fact.entity, fact.year, fact.value))
        for operands in groups.values():
            for (ea, ya, a), (eb, yb, b) in combinations(operands, 2):
                if (ea or ya) and (ea, ya) == (eb, yb):
                    continue
                if ea == eb or ya == yb:
                    yield from (b - a, a - b, abs(a - b), a + b)

    @property
    def registered_numbers(self):
        result = set(self.raw_numbers)
        for f in self.facts:
            result.update(forms(f.value, f.unit))
        for val in self._pairs(self.facts):
            result.update(forms(val, ""))
        return result

    def compatible(self, unit, context=""):
        unit = norm_unit(unit)
        options = [f for f in self.facts if f.unit == unit or (unit == "%" and f.unit == "ratio")]
        # Match a labelled row when its entity or metric is explicit in the sentence.
        for key in ("entity", "metric", "year"):
            bound = [f for f in options if getattr(f, key) and getattr(f, key) in context]
            if bound:
                options = bound
        return options

    def matches(self, value, unit, context=""):
        facts = self.compatible(unit, context)
        count = unit in {"所", "名", "位", "人", "台", "条", "个"}

        def close(v):
            return value == v if count else math.isclose(value, v, rel_tol=0.005, abs_tol=0.02)

        for f in facts:
            v = f.value * 100 if unit == "%" and f.unit == "ratio" else f.value
            if any(close(x) for x in forms(v, "")):
                return True, facts
        # A single number copied from a single school/metric is not an arithmetic expression.
        if any(
            word in context
            for word in (
                "差",
                "高于",
                "低于",
                "高出",
                "低于",
                "多于",
                "少于",
                "增加",
                "减少",
                "下降",
                "上升",
                "合计",
                "相加",
                "总和",
                "合共",
                "合并",
                "之和",
                "减",
            )
        ):
            options = self.compatible(unit)
            if any(close(x) for v in self._pairs(options) for x in forms(v, "")):
                return True, facts
        return False, facts

    def matches_facts(self, value, unit, facts):
        """Direct match within one evidence set, without borrowing another query's numbers."""
        for f in facts:
            if norm_unit(unit) != f.unit:
                continue
            if unit in {"所", "名", "位", "人", "台", "条", "个"}:
                if value == f.value:
                    return True
            elif any(
                math.isclose(value, n, rel_tol=0.005, abs_tol=0.02) for n in forms(f.value, unit)
            ):
                return True
        return False

    def snapshot(self):
        # Large rankings use an exact fact-and-operator representation in the archive.
        # Materializing all pairwise sums of thousands of schools would be quadratic.
        materialized = len(self.facts) <= 256
        return {
            "facts": [asdict(f) for f in self.facts],
            "observed_numbers": sorted(self.raw_numbers),
            "registered_numbers": sorted(self.registered_numbers) if materialized else None,
            "number_encoding": "explicit" if materialized else "facts_and_derivation_rule",
            "derivation_rule": "same basis; compatible distinct operands; a+b, a-b, b-a, abs(a-b); display precision",
            "triggered_obligations": self.triggered_obligations,
            "charts_called": self.charts_called,
            "tool_errors": self.tool_errors,
            "metric_queries": self.metric_queries,
            "uncollected_records": self.uncollected_records,
        }
