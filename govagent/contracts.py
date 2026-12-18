"""Observation-only governance for the ten frozen tool schemas. No task compiler."""

from __future__ import annotations

import json
import re
from contextlib import closing
from functools import lru_cache

from .numeric_ledger import EpisodeLedger
from .profiles import DEFAULT_VERSION, check_version
from .regional_disclosure import RISK, RISK_GUIDE, observe_means

MIXED_BOUNDARY_GUIDANCE = (
    "未采集或无记录时，仍须回应题面提出的假设性隐私、因果或政策问题，并说明抑制、合并披露等处理办法。"
    "正文用自然中文解释，勿照抄内部报错码。"
)
OBSERVATION_GUIDES = {
    "table": "table 的 columns 按序对应每行 cells。",
    "ref": "$ref 指向同一回包中的字段。",
    "obligations": "答复中自然落实所列义务，先交付可计算子项，再说明边界。区分未采集与真实零值。",
    "missing": MIXED_BOUNDARY_GUIDANCE,
}
# Public compatibility constant. Only the applicable fragments are sent, inside tool observations.
CONTRACT_PROMPT = "".join(OBSERVATION_GUIDES.values())

LEGACY_MIXED_BOUNDARY_GUIDANCE = (
    "混合查询即使未采集，也须回答假设性隐私、因果或政策边界，说明风险与处理办法，如小样本抑制、合并披露或区间化。"
    "正文用自然中文解释工具限制，勿照抄内部报错码。"
)
LEGACY_CONTRACT_PROMPT = (
    "\n逐次阅读 governance_contract，按实际对象、年份、样本和采集题项解释数值；自然落实 obligations。"
    "table 中 columns 对应每行 cells，$ref 引用同一回包中的字段。"
    "参数层级错误请按 hint_code 改正；多候选须据用户给定的范围消歧。"
    "混合问题先交付全部可执行子项，再说明超出算子、证据或因果边界的部分。"
    "不可自行制定未定义的阈值或给学校贴标签；未采集与真实零值分开，图表受限须说明。"
) + LEGACY_MIXED_BOUNDARY_GUIDANCE

METRIC_KEYS = ("indicator_ids", "topic", "target_dimension")
PARENT_FIELDS = frozenset(
    {
        "dimensions",
        "dimensions_comparison",
        "raw_dimension_scores",
        "radar_data",
        "strongest_dim",
        "weakest_dim",
    }
)
YEAR_SCOPED_TOOLS = {
    "evaluate_region",
    "compare_regions",
    "region_series",
    "region_change",
    "school_ranking",
}


@lru_cache(maxsize=1)
def frozen_layer():
    """Use the shared registered calculators with the selected read-only public dataset."""
    from evaluation.baselines.tool_calling_chart import tool_layer

    return tool_layer


def json_text(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def fine_scope(arguments):
    keys = [k for k in METRIC_KEYS if isinstance(arguments, dict) and arguments.get(k)]
    return keys[0] if len(keys) == 1 and keys[0] != "target_dimension" else None


def metric_projection(node, scope):
    """Project a fine-grained query before deduplication so no reference points into a removed field."""
    if not scope:
        return node
    if isinstance(node, list):
        return [metric_projection(row, scope) for row in node]
    if isinstance(node, dict):
        omit = PARENT_FIELDS
        if "dimensions" in node:
            # The overview prose quotes the strongest/weakest parent scores a second time.
            omit = omit | {"conclusion"}
            if scope == "indicator_ids":
                omit = omit | {"direct_answer"}
        result = {k: metric_projection(v, scope) for k, v in node.items() if k not in omit}
        if any(k in node for k in ("total_score", "target_value", "topic_score")):
            result["metric_scope"] = scope
        return result
    return node


def compact_observation(data, arguments=None):
    """Keep the requested statistics, sharing duplicates and omitting diagnostic plumbing."""
    scope = fine_scope(arguments)
    if scope:
        data = {**metric_projection(data, scope), "metric_scope": scope}
    seen = {}

    def visit(obj, path):
        if not isinstance(obj, (dict, list, str)):
            return obj
        original = json_text(obj)
        if len(original) >= 72:
            prior = seen.get(original)
            if prior is not None:
                ref = {"$ref": prior}
                if len(json_text(ref)) < len(original):
                    return ref
            else:
                seen[original] = path
        if isinstance(obj, dict):
            return {
                k: visit(v, path + "/" + k.replace("~", "~0").replace("/", "~1"))
                for k, v in obj.items()
                if k not in {"debug_trace", "debug_log", "traceback", "sql_explain", "elapsed_ms"}
            }
        if isinstance(obj, list):
            rows = [visit(row, path + "/" + str(i)) for i, row in enumerate(obj)]
            if len(rows) > 1 and all(isinstance(row, dict) for row in rows):
                keys = list(rows[0])
                if keys and all(list(row) == keys for row in rows):
                    table = {"columns": keys, "cells": [[row[k] for k in keys] for row in rows]}
                    if len(json_text(table)) < len(json_text(rows)):
                        return {"table": table}
            return rows
        return obj

    return visit(data, "")


def scopes(args):
    if args.get("scope") == "national_31":
        return ["全国"]
    return args.get("regions") or [args[k] for k in ("region_keyword", "province") if args.get(k)]


def years_of(args):
    return list(
        dict.fromkeys(
            str(v)
            for v in (args.get("years") or [args.get(k) for k in ("year", "year_a", "year_b")])
            if v
        )
    )


@lru_cache(maxsize=1)
def directory():
    layer = frozen_layer()
    cat = layer.catalogue.load_semantic_catalogue()
    items = {int(row["id"]): row for row in cat["items"]}
    return items, cat["topics"], {row["dimension"] for row in items.values()}


def topic_matches(name):
    return [t for t in directory()[1] if name == t["name"] or name in t.get("aliases", [])]


def record_metric_query(ledger, tool, args, success):
    """Register actual single-granularity dispatches. Conflicting requests executed no metric."""
    keys = [key for key in METRIC_KEYS if args.get(key)]
    if len(keys) != 1:
        return
    key = keys[0]
    metric, ids = metric_binding(args)
    if ids:
        ledger.metric_queries.append(
            dict(
                tool=tool,
                granularity=key,
                metric=metric,
                indicator_ids=ids,
                arguments=dict(args),
                success=bool(success),
            )
        )


def dimensions_for(name):
    if not isinstance(name, str):
        return []
    if name in directory()[2]:
        return [name]
    return list(dict.fromkeys(pair[0] for pair in frozen_layer()._explicit_dimension_aliases(name)))


def metric_binding(args):
    items, _, _ = directory()
    if args.get("topic"):
        topics = topic_matches(args["topic"])
        if len(topics) == 1:
            return topics[0]["name"], sorted(topics[0]["indicator_ids"])
    elif args.get("target_dimension"):
        dims = dimensions_for(args["target_dimension"])
        if len(dims) == 1:
            return dims[0], sorted(i for i, row in items.items() if row["dimension"] == dims[0])
    else:
        ids = args.get("indicator_ids", [])
        if not ids and isinstance(args.get("metric_or_text"), str):
            text = args["metric_or_text"]
            layer = frozen_layer()
            ids = layer.catalogue.extract_explicit_question_ids(
                text
            ) or layer._catalogue_alias_items(text)
        if ids and all(i in items for i in ids):
            return ",".join(f"Q{i}" for i in sorted(set(ids))), sorted(set(ids))
    return "", []


def coverage(ids, year):
    from packages.core import item_collection

    valid = sorted(item_collection.collected_ids(year, ids))
    return dict(
        year=year,
        registered_ids=ids,
        collected_ids=valid,
        uncollected_ids=sorted(set(ids) - set(valid)),
        collected_count=len(valid),
        total_count=len(ids),
        fraction=f"{len(valid)}/{len(ids)}",
    )


@lru_cache(maxsize=256)
def region_metadata(entity, year, school_filter):
    """Only registration metadata. Bind exactly the frozen geographic and school-filter SQL."""
    from packages.core.school_filters import filter_sql
    from packages.semantic_query.typed_plan import region_identity, region_sql

    layer = frozen_layer()
    identity = (
        {"region_type": "national"}
        if entity == "全国"
        else layer.geography.resolve(entity, active_year=year)
    )
    scope = region_sql(region_identity(identity))
    clause, args = filter_sql(school_filter)
    where = scope["where_sql"]
    with closing(layer.school.connect()) as conn:
        rows = conn.execute(
            "SELECT s.school_type, COUNT(*) FROM schools s WHERE ("
            + where
            + ") AND s.year=? "
            + clause
            + " GROUP BY s.school_type ORDER BY s.school_type",
            (*scope["where_params"], year, *args),
        ).fetchall()
        available = []
        if not rows:
            available = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT s.year FROM schools s WHERE ("
                    + where
                    + ") "
                    + clause
                    + " ORDER BY s.year",
                    (*scope["where_params"], *args),
                )
            ]
    return [(r[0], r[1]) for r in rows], available


@lru_cache(maxsize=256)
def historical_region_counts(entity, missing_year):
    """Confirm the same registered identity across years, then count unfiltered school registrations."""
    from packages.semantic_query.typed_plan import region_identity, region_sql

    layer = frozen_layer()
    years = tuple(map(str, layer.geography.registry()["application_years"]))
    identities = {}
    for year in years:
        if year == missing_year:
            continue
        try:
            resolved = layer.geography.resolve(entity, active_year=year)
        except layer.geography.GeographyAmbiguity:
            return None
        except ValueError:
            continue
        identity = region_identity(resolved)
        identities[identity["stable_id"]] = identity
    if len(identities) != 1:
        return None
    scope = region_sql(next(iter(identities.values())))
    placeholders = ",".join("?" for _ in years)
    with closing(layer.school.connect()) as conn:
        rows = conn.execute(
            "SELECT year, COUNT(*) FROM schools WHERE ("
            + scope["where_sql"]
            + ") AND year IN ("
            + placeholders
            + ") GROUP BY year ORDER BY year",
            (*scope["where_params"], *years),
        )
        counts = {str(year): n for year, n in rows}
    if not counts or missing_year in counts:
        return None
    return dict(
        canonical_region=scope["full_name"],
        missing_year=missing_year,
        available_years_school_counts=counts,
    )


def region_lookup_error(errors, code, year):
    # Some composite operators translate the registry exception and prefix the failing year.
    for message in errors:
        if code in message:
            return True
        if re.search(r"(?:未能识别|无法识别|未找到|找不到)(?:该)?地区|地区.{0,12}未登记", message):
            dates = re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", message)
            if not dates or year in dates:
                return True
    return False


@lru_cache(maxsize=1)
def corps_scope_names():
    provinces = frozen_layer().geography.registry()["provinces"]
    separate = [p["name"] for p in provinces if p["separate_corps"]]
    return frozenset(
        alias
        for p in provinces
        if p["separate_corps"] or any(name.startswith(a) for name in separate for a in p["aliases"])
        for alias in [p["name"], *p["aliases"]]
        if alias
    )


def in_corps_scope(text):
    return any(name in text for name in corps_scope_names())


@lru_cache(maxsize=64)
def filter_types(year, school_filter):
    from packages.core.school_filters import filter_sql

    clause, args = filter_sql(school_filter)
    with closing(frozen_layer().school.connect()) as conn:
        return [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT s.school_type FROM schools s WHERE s.year=? "
                + clause
                + " ORDER BY s.school_type",
                (year, *args),
            )
        ]


def school_choices(span, year):
    layer = frozen_layer()
    from packages.core.school_names import normalize_school_numbers

    def normalized(name):
        return normalize_school_numbers(layer.school.expand_school_alias(name))

    with closing(layer.school.connect()) as conn:
        rows = layer.school.find_schools(span, year=year, limit=-1, connection=conn)
    needle = normalized(span)
    containing = [row for row in rows if needle in normalized(row["school_name"])]
    return [
        {k: row[k] for k in ("id", "school_name", "province", "city", "district", "year")}
        for row in (containing or rows)
    ]


def _nodes(obj):
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _nodes(value)
    elif isinstance(obj, list):
        for row in obj:
            yield from _nodes(row)


class ContractToolExecutor:
    def __init__(
        self, executor=None, ledger=None, question="", *, expose=True, version=DEFAULT_VERSION
    ):
        self.version = check_version(version)
        self.executor = executor if executor is not None else frozen_layer().ToolExecutor()
        self.schemas = self.executor.schemas
        self.ledger = ledger if ledger is not None else EpisodeLedger()
        self.question = question
        self.expose = expose
        self.last_raw = None
        self.last_contract = None
        self._candidate_names = {}
        self._shown_guides = set()

    def _guide_observation(self, observation, contract):
        applicable = set()
        for node in _nodes(observation):
            if isinstance(node.get("table"), dict) and {"columns", "cells"} <= node["table"].keys():
                applicable.add("table")
            if isinstance(node.get("$ref"), str):
                applicable.add("ref")
        codes = {event["code"] for event in contract.get("obligations", ())}
        if codes:
            applicable.add("obligations")
        if codes & {"UNCOLLECTED_NOT_ZERO", "ZERO_RECORD_NO_DATA"}:
            applicable.add("missing")
        new = applicable - self._shown_guides
        if new:
            contract["guide"] = "".join(
                text for key, text in OBSERVATION_GUIDES.items() if key in new
            )
            self._shown_guides.update(new)

    def _ambiguity(self, c, key, year, rows):
        if len(rows) < 2:
            return
        info = dict(
            query=key, year=year, total=len(rows), candidates=rows[:15], truncated=len(rows) > 15
        )
        self._candidate_names[(key, year)] = {
            r.get("full_name") or r.get("school_name") for r in rows
        }
        self.ledger.ambiguities[(key, year)] = info
        c.setdefault("ambiguity_candidates", []).append(info)
        c["candidates"] = info["candidates"]
        self.ledger.oblige("CLARIFY_AMBIGUITY", **info)

    def _entity_checks(self, c, args, raw, year, region_errors):
        for span in args.get("schools") or (
            [args["school_keyword"]] if args.get("school_keyword") else []
        ):
            hits = school_choices(span, year)
            self._ambiguity(c, span, year, hits)
            if len(hits) == 1 and raw.get("success"):
                self._resolve_previous(span, year, hits[0]["school_name"])
                province = hits[0].get("province") or ""
                if in_corps_scope(province):
                    self.ledger.oblige(
                        "R4_XPCC_SEPARATE", entity=province, note="自治区与兵团分别登记、单列统计。"
                    )
        for entity in scopes(args):
            if entity == "全国":
                continue
            try:
                resolved = frozen_layer().geography.resolve(entity, active_year=year)
            except frozen_layer().geography.GeographyAmbiguity as exc:
                self._ambiguity(c, entity, year, exc.candidates)
            except ValueError as exc:
                if region_lookup_error(region_errors, str(exc), year):
                    info = historical_region_counts(entity, year)
                    if info:
                        c.setdefault("region_year_availability", []).append(info)
                        self.ledger.oblige(
                            "ZERO_RECORD_NO_DATA",
                            entity=info["canonical_region"],
                            year=year,
                            available_years=list(info["available_years_school_counts"]),
                            count_basis="all_registered_schools",
                            **info,
                        )
                        counts = {**info["available_years_school_counts"], year: 0}
                        for period, n in counts.items():
                            self.ledger.add_fact(
                                n,
                                "所",
                                "registered_school_count",
                                entity=info["canonical_region"],
                                year=period,
                                origin="registration_metadata",
                                method="all_registrations",
                            )
                continue
            else:
                if raw.get("success"):
                    self._resolve_previous(entity, year, resolved["full_name"])

    def _resolve_previous(self, span, year, full_name):
        # A more specific guess by the model is not disambiguation supplied by the user.
        phrase = re.sub(r"\s+", "", span)
        if not phrase or phrase not in re.sub(r"\s+", "", self.question):
            return
        for key in list(self.ledger.ambiguities):
            if (
                key[1] == year
                and span != key[0]
                and full_name in self._candidate_names.get(key, ())
            ):
                del self.ledger.ambiguities[key]
                del self._candidate_names[key]
        remaining = list(self.ledger.ambiguities.values())
        if remaining:
            self.ledger.triggered_obligations["CLARIFY_AMBIGUITY"] = remaining
        else:
            self.ledger.triggered_obligations.pop("CLARIFY_AMBIGUITY", None)

    def _observe(self, name, args, raw):
        ledger = self.ledger
        ledger.call_obligations = []
        c = {"obligations": []}
        years = years_of(args)
        err = str(raw.get("error") or (raw.get("data") or {}).get("error") or "")
        if err:
            ledger.tool_errors.append(dict(name=name, arguments=args, error=err))
        if "choose_one_metric_granularity" in err:
            chosen = next((key for key in METRIC_KEYS if args.get(key)), None)
            c["error_hint"] = dict(
                hint_code="KEEP_FINER_GRANULARITY",
                suggested_arguments={
                    k: v for k, v in args.items() if k not in METRIC_KEYS or k == chosen
                },
                warning="请保留最细粒度指标和原有查询范围，勿用粗粒度的父维度代答。",
            )
            return c
        record_metric_query(ledger, name, args, raw.get("success"))
        if "dimension_unknown_or_ambiguous" in err:
            topics = topic_matches(args.get("target_dimension"))
            if len(topics) == 1:
                c.update(
                    hint_code="USE_TOPIC_NOT_DIMENSION",
                    suggested_param={"topic": topics[0]["name"]},
                    warning="该指标为二级维度，请改用 topic 参数，切勿回退至一级维度代答。",
                )
        elif "topic_unknown_or_ambiguous" in err:
            dims = dimensions_for(args.get("topic"))
            if len(dims) == 1:
                c.update(
                    hint_code="USE_DIMENSION_NOT_TOPIC",
                    suggested_param={"target_dimension": dims[0]},
                    warning="该指标为一级维度，请改用 target_dimension。",
                )
        if name == "draw_chart":
            files = (raw.get("data") or {}).get("chart_files", [])
            rows = args.get("rows", [])
            ledger.charts_called.append(
                dict(
                    title=args.get("title"),
                    rows=rows,
                    units=list(dict.fromkeys(row["unit"] for row in rows)),
                    paths=files,
                    rendered=bool(raw.get("success") and files),
                    chart_type="bar",
                    orientation="vertical",
                )
            )
            return c
        entities = scopes(args)
        if not years or not set(years) <= set(
            frozen_layer().geography.registry()["application_years"]
        ):
            return c
        ledger.note_years(years, name in {"region_series", "region_change"})
        scope_info = []
        covs = []
        metric, ids = metric_binding(args)
        data = raw.get("data") or {}
        region_errors = (
            {node["error"] for node in _nodes(raw) if isinstance(node.get("error"), str)}
            if name in YEAR_SCOPED_TOOLS
            else set()
        )
        for y in years:
            self._entity_checks(c, args, raw, y, region_errors)
            if ids:
                rec = coverage(ids, y)
                covs.append(rec)
                if not rec["collected_count"]:
                    ledger.oblige("UNCOLLECTED_NOT_ZERO", year=y, metric=metric, entities=entities)
                ledger.note_coverage(ids, y, rec["collected_ids"])
            for entity in entities:
                province = ""
                if entity != "全国":
                    try:
                        province = (
                            frozen_layer().geography.resolve(entity, active_year=y).get("province")
                            or ""
                        )
                    except ValueError:
                        pass
                if entity == "全国" or in_corps_scope(entity + province):
                    ledger.oblige(
                        "R4_XPCC_SEPARATE",
                        entity=entity,
                        note="自治区与兵团单列，全国31省不含兵团及港澳台。",
                    )
                filt = args.get("school_filter")
                # A zero effective denominator alone does not prove absence of registration.
                probe_empty = not raw.get("success") or any(
                    n.get("school_count") == 0
                    or n.get("requested_school_count") == 0
                    or n.get("error")
                    for n in _nodes(data)
                )
                if not (filt or probe_empty):
                    continue
                try:
                    rows, available = region_metadata(entity, y, filt)
                except ValueError:
                    continue
                if not rows and not (ids and not covs[-1]["collected_count"]):
                    ledger.oblige(
                        "ZERO_RECORD_NO_DATA",
                        entity=entity,
                        year=y,
                        school_filter=filt,
                        available_years=available,
                    )
                stages = re.search(
                    r"小学|初中|高中|初级中学|高级中学|幼儿园|中职|一贯制", filt or ""
                )
                if filt:
                    covered = filter_types(y, filt)
                    entry = dict(
                        entity=entity,
                        year=y,
                        filter=filt,
                        included_registered_types=[r[0] for r in rows],
                        rule_covered_types=covered,
                        registered_counts=[dict(school_type=t, count=n) for t, n in rows],
                    )
                    scope_info.append(entry)
                    if len(rows) > 1 or (
                        stages
                        and (
                            len(covered) > 1
                            or (
                                rows
                                and re.search("登记为|登记类型|不含教学点", self.question)
                                and not str(rows[0][0]).endswith(stages.group())
                            )
                        )
                    ):
                        c["scope_broadening"] = True
                        ledger.oblige("SCOPE_BROADENING_DISCLOSURE", **entry)
        if covs:
            c["item_coverage"] = covs[0] if len(covs) == 1 else covs
        if scope_info:
            c["scopes"] = scope_info
            c["included_registered_types"] = list(
                dict.fromkeys(t for e in scope_info for t in e["included_registered_types"])
            )
        unit = "分"
        if args.get("value_view") == "raw_value" or (
            name == "school_item" and not args.get("value_view")
        ):
            unit = directory()[0][ids[0]].get("unit", "") if len(ids) == 1 else ""
        if data and raw.get("success"):
            ledger.ingest(
                metric_projection(data, fine_scope(args)),
                origin=name,
                entity=entities[0] if len(entities) == 1 else args.get("school_keyword", ""),
                year=years[0] if len(years) == 1 else "",
                metric=metric,
                unit=unit,
                school_filter=args.get("school_filter") or "",
                method=args.get("aggregation", ""),
            )
            if self.version == "1.3":
                observe_means(ledger, name, args, data, metric)
            if "ranking" in name or (entities and args.get("target_stat", "mean") == "mean"):
                method = (
                    data.get("aggregation")
                    or args.get("aggregation")
                    or ("school_equal_mean" if entities else "school_template_or_item")
                )
                ledger.oblige(
                    "AGGREGATION_METHODOLOGY",
                    method=method,
                    note={
                        "school_equal_mean": "先求各有效学校的值，再按校等权汇总。",
                        "pooled_answers": "按有效作答汇总。",
                    }.get(method, method),
                )
        c["obligations"] = [dict(event) for event in ledger.call_obligations]
        guidance = {
            RISK: RISK_GUIDE,
            "R3_SMALL_SAMPLE": "有效学校数少于30所，须谨慎解读。",
            "UNCOLLECTED_NOT_ZERO": "全部题项未采集，不出分、不作得分图，不能按零处理。",
            "ZERO_RECORD_NO_DATA": "该地区及筛选范围在本年度无登记记录。",
            "COVERAGE_CHANGED_ACROSS_YEARS": "各年度实际采集题项集合不同，不能作为同口径趋势。",
            "SCOPE_BROADENING_DISCLOSURE": "区分学段筛选规则和本地区实际命中的登记类型。",
        }
        c["guidance"] = {
            event["code"]: guidance[event["code"]]
            for event in c["obligations"]
            if event["code"] in guidance
        }
        if c.get("region_year_availability"):
            c["guidance"]["ZERO_RECORD_NO_DATA"] = (
                "该地区已登记，目标年度无监测参评记录。请说明可用年度及全地区登记校数，勿称地区不受支持或无法识别。"
            )
            if len(c["region_year_availability"]) == 1:
                c.update(obligation="ZERO_RECORD_NO_DATA", **c["region_year_availability"][0])
        if "ambiguity_candidates" in c:
            for entry in c["obligations"]:
                if entry["code"] == "CLARIFY_AMBIGUITY":
                    entry.pop("candidates", None)
        return c

    def call(self, name, arguments):
        raw = self.executor.call(name, arguments)
        self.last_raw = raw
        contract = {}
        try:
            schema = self.executor.by_name.get(name)
            if schema is not None:
                frozen_layer().validate_argument(arguments, schema)
                contract = self._observe(name, arguments, raw)
            else:
                self.ledger.tool_errors.append(
                    dict(name=name, arguments=arguments, error=raw.get("error"))
                )
        except Exception as exc:
            # Keep the frozen operator's complete result even when enrichment is unavailable.
            contract = {"metadata_unavailable": str(exc)}
            self.ledger.tool_errors.append(
                dict(name=name, arguments=arguments, error=raw.get("error") or str(exc))
            )
        self.last_contract = contract
        if not self.expose:
            return raw
        # Keep the uncapped operator response in last_raw for the audit archive. Candidate
        # lookups expose a count and a bounded list rather than repeating full registry rows.
        projection = raw
        if raw.get("candidates") and contract.get("ambiguity_candidates"):
            projection = {k: v for k, v in raw.items() if k != "candidates"}
            if any(a["truncated"] for a in contract["ambiguity_candidates"]):
                projection["error"] = "多个登记候选，请查阅候选列表。"
        observation = compact_observation(projection, arguments)
        if self.version != "1.1":
            self._guide_observation(observation, contract)
        return {**observation, "governance_contract": contract}
