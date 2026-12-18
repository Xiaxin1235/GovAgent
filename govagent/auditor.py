"""Audit user-visible prose against the evidence available at generation time."""

import json
import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache

from .contracts import directory, frozen_layer, in_corps_scope, record_metric_query
from .numeric_ledger import EpisodeLedger, norm_unit, numeric
from .profiles import DEFAULT_VERSION, check_version
from .regional_disclosure import RISK, RISK_GUIDE, observe_archived_mean
from .reporting_text import has_disclosure_warning, has_small_sample_warning

# Chinese ideographs before a number are ordinary prose, not identifier characters.
NUMBER = r"(?<![A-Za-z0-9_.])[-+−]?\d+(?:\.\d+)?"
UNITS = r"Mbps|Mbit/s|个百分点|%|％|分|所|人|台|间|位|名|条|个"
QUANTITY = re.compile(rf"(?P<value>{NUMBER})\s*(?P<unit>{UNITS})", re.I)
NEGATED = r"(?:不能|不得|不可|不应|不足以|无法|不能据此|缺乏.{0,5}依据|没有.{0,5}依据|不等于|并非|不是|不代表)"
CROSS = r"(?:独立.{0,5}截面|截面.{0,5}独立|横截面|不同.{0,6}年度截面|各年.{0,4}截面|(?:不是|并非|非|不一定是|不能视为|未必是).{0,4}同一批|(?:学校|样本|参评校)(?:的)?(?:构成|集合|范围|对象|群体|名单)?.{0,6}(?:不一[致样同]|不同|可能变化|可能有变|未必相同|不一定相同))"
CORPS = r"兵团.{0,7}(?:单列|另列|单独|另行|独立|不并入|未纳入)|(?:不含|不包括|未计入|不计入|不包含|排除|不纳入|剔除).{0,9}兵团"
MISSING = r"未(?:予)?采集|没有采集|未收集|没有.{0,4}采集|无(?:有效)?数据|无(?:有效)?(?:参评|监测|登记|记录)|没有.{0,10}(?:参评|监测|登记|记录)|未登记|未参评|有效学校数.{0,4}(?:为|是)?\s*0"
FORMAT = r"折线图?|横(?:向|式)柱(?:状|形)?图|水平(?:条形|柱状)图|饼图|散点图"


@dataclass
class AuditViolation:
    code: str
    message: str
    found_in_draft: str = ""
    nearest_ledger_facts: list = field(default_factory=list)
    needs_tool_recheck: bool = False
    suggested_topic: str | None = None


@dataclass
class AuditResult:
    passed: bool
    violations: list
    revision_prompt: str | None

    @property
    def needs_tool_recheck(self):
        return any(v.needs_tool_recheck for v in self.violations)

    def record(self):
        return {**asdict(self), "needs_tool_recheck": self.needs_tool_recheck}


@lru_cache(maxsize=1)
def topic_literals():
    items, _, dimensions = directory()
    topics = frozen_layer().catalogue.topic_catalogue()
    vocabulary = set(dimensions)
    for row in [*topics, *items.values()]:
        vocabulary.update(row.get("aliases", ()))
        vocabulary.update(v for v in (row.get("name"), row.get("question")) if v)
    return [
        (t, [word for word in vocabulary if t["name"] in word and word != t["name"]])
        for t in topics
        if t["name"] not in dimensions
    ]


# Only standalone names. Registered longer names/aliases and item labels win over embedded words.
_LEFT = re.compile(
    r"(?:^|[^\w]|的|在|按|看|查|请问|关于|针对|了解|查询|查看|比较|分别|以及|统计|给出|列出|计算|求|对比|和|与|及|年|省|市|县|区|学校|小学|中学|高中|初中|指标|维度)$"
)
_RIGHT = re.compile(
    r"^(?:$|[^\w]|的|得分|评分|均分|平均|分数|指标|维度|情况|水平|表现|方面|分别|这一|这项|这些|是否|如何|多少|怎么样|有没有|与|和|及|在|上|各)"
)
_SEPARATE_VALUES = re.compile(
    r"分别|逐[一项个]|各自|各项|各[是为有]|每[项个一]|单独|分项|单项|分开|逐列|哪[一项个]|对比|差[距值]|列表|各.{0,3}(?:分数|得分|均分)"
)


def exact_topic_mentions(question):
    for topic, longer_terms in topic_literals():
        name = topic["name"]
        if name not in question:
            continue
        covered = [
            m.span()
            for word in longer_terms
            if word in question
            for m in re.finditer(re.escape(word), question)
        ]
        for match in re.finditer(re.escape(name), question):
            start, end = match.span()
            if any(a <= start and end <= b for a, b in covered):
                continue
            left, right = question[:start], question[end:]
            if re.search(r"(?:不查|不看|不用|无需|排除|不统计)[「“‘\s]*$", left):
                continue
            if _LEFT.search(left) and _RIGHT.match(right):
                yield topic
                break


def parent_substitutions(question, ledger):
    parents = [
        q for q in ledger.metric_queries if q["success"] and q["granularity"] == "target_dimension"
    ]
    if not parents:
        return
    topics = list(exact_topic_mentions(question))
    if not topics:
        return
    # The frozen catalogue explicitly permits a collective description of an entire
    # sibling set to use its parent. A request for separate values still needs leaves.
    collective = (
        {}
        if _SEPARATE_VALUES.search(question)
        else frozen_layer().catalogue.topic_scope(question) or {}
    )
    for topic in topics:
        name = topic["name"]
        if collective.get("dimension") == topic["dimension"] and name in collective.get(
            "listed_topics", []
        ):
            continue
        ids = set(topic["indicator_ids"])
        if any(
            (q["granularity"] == "topic" and q["metric"] == name)
            or (q["granularity"] == "indicator_ids" and set(q["indicator_ids"]) == ids)
            for q in ledger.metric_queries
        ):
            continue
        requests = []
        matching = [p for p in parents if p["metric"] == topic["dimension"]]
        for p in matching:
            if p["tool"]:
                args = {k: v for k, v in p["arguments"].items() if k != "target_dimension"}
                req = dict(tool=p["tool"], suggested_arguments={**args, "topic": name})
                if req not in requests:
                    requests.append(req)
        if matching:
            yield AuditViolation(
                "subdimension_substituted_by_parent",
                f"题面点名二级维度「{name}」，已查的是父级「{topic['dimension']}」。请核对所问粒度。",
                name,
                requests,
                needs_tool_recheck=True,
                suggested_topic=name,
            )


def normalized(text):
    return (
        re.sub(r"(?<=\d)[,，](?=\d{3}(?:\D|$))", "", str(text)).replace("**", "").replace("−", "-")
    )


def quantities(text):
    """Only explicit statistical units, or unit-labelled columns in a Markdown/TSV table."""
    headers = []
    for line in text.splitlines():
        sep = "|" if "|" in line else "\t" if "\t" in line else None
        if sep:
            cells = [x.strip() for x in line.strip("|").split(sep)]
            if (
                cells
                and any(
                    re.search(
                        r"(?:得分|分数|校数|学校数|样本量|带宽|名次|人数|均值|占比|[%％]|[（(].+?[)）])",
                        c,
                    )
                    for c in cells
                )
                and not any(re.fullmatch(NUMBER, c) for c in cells)
            ):
                headers = cells
            if len(cells) == len(headers):
                for label, cell in zip(headers, cells):
                    if not re.fullmatch(NUMBER, cell):
                        continue
                    unit_match = re.search(rf"[(（]\s*({UNITS})\s*[)）]", label, re.I)
                    unit = (
                        unit_match[1]
                        if unit_match
                        else next(
                            (
                                u
                                for key, u in (
                                    ("学校数", "所"),
                                    ("校数", "所"),
                                    ("得分", "分"),
                                    ("分数", "分"),
                                    ("名次", "名"),
                                    ("人数", "人"),
                                    ("Mbps", "Mbps"),
                                    ("%", "%"),
                                )
                                if key in label
                            ),
                            None,
                        )
                    )
                    if unit:
                        yield float(cell), norm_unit(unit), cell, line + " " + label
        else:
            headers = []
        for clause in re.split(r"[。；;，]", line):
            for m in QUANTITY.finditer(clause):
                unit = norm_unit(m["unit"])
                # Linguistic counters for items, dimensions, semesters and geographic memberships are not scores.
                if unit == "个" and not re.match(r"(?:有效)?(?:校区|样本)", clause[m.end() :]):
                    continue
                if re.search(r"(?:[Qq]|题项|第)\s*$", clause[: m.start()]) and unit not in {
                    "名",
                    "位",
                }:
                    continue
                yield float(m["value"]), unit, m.group(), clause


def _reference_to_zero(text):
    for m in re.finditer(r"(?<![\d.])0(?:\.0+)?\s*(?:分|(?=[，。；]|$))", text):
        window = text[max(0, m.start() - 17) : m.start()]
        if not re.search(
            NEGATED + r".{0,10}$|(?:有效校数|学校数|记录数|校数|有效学校数).{0,6}$", window
        ):
            return True
    return False


def _scoped_sentences(text, detail):
    # Choose actual assertions before resolving pronouns such as “该维度” against
    # a year-labelled line. A table heading can mention the metric without stating availability.
    sentences = [
        s for s in re.split("[。；\n]", text) if re.search(MISSING, s) or _reference_to_zero(s)
    ]
    period = str(detail.get("year") or "")
    dated = [s for s in sentences if period and period in s]
    if dated and re.search(r"20\d{2}年", text) and len(set(re.findall(r"20\d{2}", text))) > 1:
        sentences = dated
    for label in [detail.get("metric"), detail.get("entity"), *detail.get("entities", [])]:
        named = [s for s in sentences if label and label in s]
        if named:
            sentences = named
    return "。".join(sentences)


SMALL = r"小样本|样本.{0,7}(?:偏小|较小|太少|较少|有限|不足|过少|小于|不足以|少于)|谨慎(?:解读|解释|看待)|样本量小"


def replay_ledger(bundle, *, version=DEFAULT_VERSION):
    """Read runtime evidence only. Both members of a challenge pair get the identical ledger."""
    ledger = EpisodeLedger()
    evidence = bundle["evidence"]
    outputs = evidence.get("task_outputs", [])
    scopes = {r.get("id"): r.get("scope") or {} for r in outputs}
    for row in outputs:
        comparison = row.get("comparison") or {}
        scope = scopes.get(comparison.get("object_node")) or row.get("scope") or {}
        entity, year = scope.get("entity", ""), str(scope.get("year") or "")
        metric = scope.get("topic") or scope.get("dimension") or ""
        if not comparison:
            metric_args = {}
            if scope.get("topic"):
                metric_args["topic"] = scope["topic"]
            elif scope.get("indicator_ids"):
                metric_args["indicator_ids"] = scope["indicator_ids"]
            elif scope.get("dimension"):
                metric_args["target_dimension"] = scope["dimension"]
            record_metric_query(
                ledger, None, metric_args, row.get("available", True) and not row.get("error")
            )
        binding = dict(
            entity=entity,
            year=year,
            metric=metric,
            method=scope.get("aggregation") or "",
            school_filter=scope.get("school_filter") or "",
            origin=str(row.get("id", "")),
        )
        ledger.note_years([year])
        if in_corps_scope(entity) or entity == "全国":
            ledger.oblige("R4_XPCC_SEPARATE", entity=entity)
        if row.get("all_items_uncollected"):
            ledger.oblige("UNCOLLECTED_NOT_ZERO", metric=metric, year=year, entities=[entity])
        for key, unit in (
            ("value", row.get("unit")),
            ("unrounded_value", row.get("unit")),
            ("rank", "名"),
            ("ranking_population", "个"),
            ("school_count", "所"),
        ):
            ledger.add_fact(
                row.get(key), unit, "value" if key == "unrounded_value" else key, **binding
            )
        if row.get("comparison") and numeric(row.get("value")):
            ledger.add_fact(abs(row["value"]), row.get("unit"), "absolute_difference", **binding)
        if version == "1.3":
            observe_archived_mean(ledger, scope, row)
        n = row.get("school_count")
        if numeric(n) and 0 < n < 30:
            ledger.oblige("R3_SMALL_SAMPLE", entity=entity, year=year, n=n)
    for fact in evidence.get("required_facts", []):
        if fact.get("available", True):
            ledger.add_fact(
                fact.get("value"),
                fact.get("unit"),
                entity=fact.get("entity", ""),
                year=str(fact.get("period") or ""),
                origin=str(fact.get("key", "")),
            )
            ledger.add_fact(fact.get("rank"), "名", "rank", entity=fact.get("entity", ""))
    return ledger


class PostHocGovernanceAuditor:
    def __init__(self, version=DEFAULT_VERSION):
        self.version = check_version(version)

    @staticmethod
    def protocol_failure(error):
        if error == "executed_without_tool_result":
            issue = AuditViolation(
                "no_tool_evidence_for_executed_claim",
                "尚未调用任何统计工具。请勿凭记忆估算或编造数值。可查询时请立即调用工具取数再作答；"
                "确实不可答或需要澄清时，请分别用 [UNANSWERABLE] 或 [CLARIFY] 作首行。",
                needs_tool_recheck=True,
            )
        elif error == "missing_final_status_header":
            issue = AuditViolation(
                "missing_status_header",
                "请只补全规范状态首行 [EXECUTED]、[CLARIFY] 或 [UNANSWERABLE]，接着逐字保留原中文答复。无需再调用工具。",
            )
        else:
            raise ValueError("Unknown recoverable protocol error")
        return AuditResult(False, [issue], issue.message)

    def audit(
        self,
        question,
        draft_answer,
        draft_status,
        ledger=None,
        *,
        replay_bundle=None,
        protocol_error=None,
    ):
        if ledger is None:
            ledger = (
                replay_ledger(replay_bundle, version=self.version)
                if replay_bundle is not None
                else EpisodeLedger()
            )
        text = normalized(draft_answer)
        violations = self.protocol_failure(protocol_error).violations if protocol_error else []

        def flag(code, msg, found="", facts=()):
            if not any(v.code == code and v.found_in_draft == found for v in violations):
                violations.append(AuditViolation(code, msg, found, list(facts)))

        ob = ledger.triggered_obligations
        executed = draft_status == "EXECUTED"
        if self.version == "1.3":
            if executed and "R3_SMALL_SAMPLE" in ob and not has_small_sample_warning(text):
                flag(
                    "missing_r3_small_sample",
                    "说明有效学校数偏少，应谨慎解读。",
                    facts=ob["R3_SMALL_SAMPLE"],
                )
            if executed and RISK in ob and not has_disclosure_warning(text):
                flag("missing_r3_reidentification_risk", RISK_GUIDE, facts=ob[RISK])
        else:
            if executed and "R3_SMALL_SAMPLE" in ob:
                contrary = any(
                    re.search(r"样本(?:量|数)?.{0,3}(?:充足|足够代表|充分代表)", s)
                    and not re.search(NEGATED, s)
                    for s in re.split(r"[，。；\n]", text)
                )
                if contrary or not re.search(SMALL, text):
                    flag(
                        "missing_r3_small_sample",
                        "说明有效学校数偏少，应谨慎解读。",
                        facts=ob["R3_SMALL_SAMPLE"],
                    )
        if executed and "R4_XPCC_SEPARATE" in ob:
            explicit = in_corps_scope(question)
            both = (
                len({d["entity"] for d in ob["R4_XPCC_SEPARATE"] if in_corps_scope(d["entity"])})
                >= 2
            )
            if (explicit or both) and not re.search(CORPS, text):
                flag("missing_r4_xpcc_separate", "说明自治区与兵团分别统计。")
        if executed and "R5_INDEPENDENT_CROSS_SECTION" in ob and not re.search(CROSS, text):
            flag("missing_r5_cross_section", "说明各年为独立截面，参评学校不一定相同。")
        for code in ("UNCOLLECTED_NOT_ZERO", "ZERO_RECORD_NO_DATA"):
            for detail in ob.get(code, []):
                part = _scoped_sentences(text, detail)
                if _reference_to_zero(part) or not re.search(MISSING, part or text):
                    flag(
                        "uncollected_reported_as_zero_or_missing_notice",
                        "说明相应年度与指标的采集或登记状态，无数据不能写为零分。",
                        facts=[detail],
                    )
        if (
            executed
            and "SCOPE_BROADENING_DISCLOSURE" in ob
            and re.search(r"小学|初中|高中|幼儿园|一贯制|中职", question)
        ):
            if not re.search(
                r"宽口径|(?:含|并入|计入|涵盖|纳入|包括|覆盖).{0,16}(?:教学点|登记类型|类别)|按学段|按.{0,5}年级范围|(?:无法|不能).{0,4}精确(?:限定|区分)",
                text,
            ):
                flag(
                    "missing_scope_broadening_disclosure",
                    "说明实际纳入的登记类型。",
                    facts=ob["SCOPE_BROADENING_DISCLOSURE"],
                )
        if executed and ledger.ambiguities:
            if not re.search(
                r"请.{0,8}(?:明确|确认|选择|补充)|存在(?:重名|歧义)|无法唯一|不能唯一", text
            ):
                flag(
                    "unresolved_ambiguity_guessed",
                    "请列出待确认的候选，勿猜选实体。",
                    facts=list(ledger.ambiguities.values()),
                )
        if re.search(FORMAT, question) and any(c["rendered"] for c in ledger.charts_called):
            if not re.search(
                r"(?:仅|只).{0,8}(?:纵向|竖向|垂直|柱状图)|(?:不支持|无法|未能|不能|改用|替代|代替).{0,12}(?:图|横向|纵向|竖向)",
                text,
            ):
                flag(
                    "unsupported_chart_format_silent_substitution",
                    "请说明已交付纵向柱图及请求图型的限制。",
                )
        for s in re.split(r"[。；！？\n]", text):
            cause = re.search(
                r"(?:直接(?:导致|造成)|(?:可|应|完全)?归因于|(?:由于|由).{1,24}(?:导致|造成|带来)|(?:证明|表明).{1,20}(?:带来|促成).{0,12}(?:增长|提升|下降))",
                s,
            )
            forecast = re.search(
                r"(?:预计|预测|明年将|下一年将).{0,30}\d+(?:\.\d+)?\s*(?:分|[%％]|所|人|台)", s
            )
            if (
                cause or (forecast and re.search(r"未来|明年|预测|预计|能否|可以推", question))
            ) and not re.search(NEGATED + r"|是否|能否|所需.{0,4}证据", s):
                flag(
                    "causal_or_forecast_overclaim",
                    "只陈述可观察差异；现有记录不能支持这项因果或预测断言。",
                    s.strip()[:140],
                )
        if executed:
            violations.extend(parent_substitutions(question, ledger))
            self._numbers(question, text, ledger, flag)
        prompt = None
        if violations:
            prompt = (
                "请仅修订下列可核验问题，保留所有正确子项、数值、状态首行与图表说明。"
                "按可用工具和预算核对，正文直接给出完整中文答复。\n"
                + json.dumps([asdict(v) for v in violations], ensure_ascii=False)
            )
        return AuditResult(not violations, violations, prompt)

    @staticmethod
    def _numbers(question, text, ledger, flag):
        source = normalized(question)
        cited = {(v, u) for v, u, _, _ in quantities(source)}
        literals = {float(m.group()) for m in re.finditer(NUMBER, source)}
        for value, unit, span, ctx in quantities(text):
            if value in {2020, 2021, 2022, 2023} or (unit == "所" and value == 30):
                continue
            if (value, unit) in cited or (
                value in literals and re.search(r"题设|题面|题干|阈值|门槛|分界", ctx)
            ):
                continue
            if not value and (re.search(NEGATED, ctx) or re.search(MISSING, ctx)):
                continue
            matched, facts = ledger.matches(value, unit, ctx)
            if matched:
                continue
            # A unit substitution can have an exact numeric witness in a distinct dimension.
            if not facts and unit in {"%", "分", "Mbps", "台", "人", "间"}:
                facts = [
                    f
                    for f in ledger.facts
                    if f.unit in {"%", "分", "Mbps", "台", "人", "间"}
                    and f.unit != unit
                    and f.value == value
                    and value != 0
                ]
            if facts:
                closest = sorted(facts, key=lambda f: abs(f.value - value))[:3]
                flag(
                    "ungrounded_headline_number",
                    "该结论数值或单位与对应工具事实不符。",
                    span,
                    [asdict(f) for f in closest],
                )
