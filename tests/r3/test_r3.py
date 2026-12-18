"""Offline integration and adversarial tests for the v1.3 reporting rules."""

from __future__ import annotations

import json
import socket
from copy import deepcopy
from pathlib import Path

import pytest

import govagent as api
from govagent.auditor import replay_ledger
from govagent.backend import ChatClient
from govagent.contracts import frozen_layer
from govagent.regional_disclosure import RISK_GUIDE, observe_means
from govagent.reporting_text import has_disclosure_warning, has_small_sample_warning
from govagent.runner import GovAgentRunner, safe_output
from govagent.storage import ROOT

from .cases import ALERT, CAUTION, PRIVACY, examine, examples


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        pytest.fail("Unexpected network in v1.3 offline tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    monkeypatch.setenv("TEACHER_EVAL_CHARTS_DIR", str(tmp_path / "charts"))


@pytest.mark.parametrize("item", examples(), ids=lambda item: item["id"])
def test_locked_development_cases(item):
    record = examine(api, item)
    assert record["correct"], record


def result(n=2, value=37.5):
    return {
        "success": True,
        "data": {
            "region_name": "示例甲区",
            "year": "2023",
            "school_count": n,
            "total_score": value,
        },
    }


ARGS = {"region_keyword": "示例甲区", "year": "2023"}
QUESTION = "该地区平均得分是多少？请说明如何解读。"
FACT = "均分为37.5分。"
CARE = "样本只有2所学校，解读时需谨慎。"
RISK = "公布均值可能反推出单校得分，建议合并后再公布。"


class Fixture:
    def __init__(self, raw):
        executor = frozen_layer().ToolExecutor()
        self.by_name, self.schemas, self.raw = executor.by_name, executor.schemas, raw

    def call(self, name, args):
        assert name == "evaluate_region" and args == ARGS
        return self.raw


def labels(text, n=2, status="EXECUTED"):
    w = api.ContractToolExecutor(Fixture(result(n)), question=QUESTION)
    w.call("evaluate_region", ARGS)
    rec = api.PostHocGovernanceAuditor().audit(QUESTION, text, status, w.ledger)
    return {v.code for v in rec.violations} & set(ALERT.values())


@pytest.mark.parametrize(
    "n, expected",
    [
        (0, []),
        (1, [CAUTION, PRIVACY]),
        (2, [CAUTION, PRIVACY]),
        (3, [CAUTION]),
        (29, [CAUTION]),
        (30, []),
        (31, []),
    ],
)
def test_independent_thresholds(n, expected):
    assert labels(FACT, n) == {ALERT[c] for c in expected}


@pytest.mark.parametrize(
    "body, expected",
    [
        (FACT, [CAUTION, PRIVACY]),
        (FACT + CARE, [PRIVACY]),
        (FACT + RISK, [CAUTION]),
        (FACT + CARE + RISK, []),
        (FACT + CARE + "这不会暴露单校得分。", [PRIVACY]),
        (FACT + "样本量充足，无需谨慎解读。" + RISK, [CAUTION]),
        (FACT + "是否要谨慎解读？会不会暴露单校得分？", [CAUTION, PRIVACY]),
    ],
)
def test_two_distinct_decisions(body, expected):
    assert labels(body) == {ALERT[c] for c in expected}


@pytest.mark.parametrize("status", ["FAIL", "CLARIFY", "UNANSWERABLE"])
def test_only_executed(status):
    assert not labels("请补充地区。", status=status)


@pytest.mark.parametrize("expose", [False, True])
def test_raw_immutable_deduplication_and_audit_only(expose):
    raw = result(2, 0)
    snapshot = deepcopy(raw)
    wrapper = api.ContractToolExecutor(Fixture(raw), question=QUESTION, expose=expose)
    for _ in range(2):
        sent = wrapper.call("evaluate_region", ARGS)
        assert wrapper.last_raw == raw == snapshot
        assert "governance_contract" not in raw
        if expose:
            assert sent["governance_contract"]["guidance"][PRIVACY] == RISK_GUIDE
        else:
            assert sent == snapshot
        assert len(wrapper.ledger.triggered_obligations[PRIVACY]) == 1
        assert [o["code"] for o in wrapper.last_contract["obligations"]].count(PRIVACY) == 1
    assert {f.value for f in wrapper.ledger.facts} >= {0, 2}


@pytest.mark.parametrize(
    "kind,stat,available,n,value,match",
    [
        ("region_value", "mean", True, 1, 0, True),
        ("region_value", "mean", True, 2, 37.5, True),
        ("region_value", "mean", False, 2, 37.5, False),
        ("region_value", "mean", True, 2, None, False),
        ("region_value", "count", True, 2, 37.5, False),
        ("school_value", "mean", True, 1, 37.5, False),
        ("region_value", "mean", True, 3, 37.5, False),
    ],
)
def test_typed_task_evidence_only(kind, stat, available, n, value, match):
    task = dict(
        id="v",
        scope=dict(
            kind=kind,
            statistic=stat,
            entity="示例甲区",
            year="2023",
            topic="示例指标",
            school_filter="示例范围",
        ),
        school_count=n,
        value=value,
        available=available,
        unit="分",
    )
    bundle = {"evidence": {"task_outputs": [task]}, "first_text": RISK, "question": QUESTION}
    ledger = replay_ledger(bundle)
    assert (PRIVACY in ledger.triggered_obligations) == match
    if match:
        (risk,) = ledger.triggered_obligations[PRIVACY]
        assert risk == dict(
            entity="示例甲区", year="2023", n=n, metric="示例指标", school_filter="示例范围"
        )


def test_no_cross_join_between_years_or_comparison_sides():
    args = {
        "year_a": "2022",
        "year_b": "2023",
        "region_keyword": "示例甲区",
        "school_filter": "小学",
    }
    ledger = api.EpisodeLedger()
    data = dict(total_score_a=None, school_count_a=1, total_score_b=0, school_count_b=7)
    observe_means(ledger, "region_change", args, data)
    assert PRIVACY not in ledger.triggered_obligations
    for side in ("a", "b"):
        data["total_score_" + side] = 0
        data["school_count_" + side] = 2
    observe_means(ledger, "region_change", args, data, "示例指标")
    assert ledger.triggered_obligations[PRIVACY] == [
        dict(entity="示例甲区", year=y, n=2, metric="示例指标", school_filter="小学")
        for y in ("2022", "2023")
    ]


@pytest.mark.parametrize("dir_name", ["govagent", "data", "evaluation"])
def test_original_output_paths_are_protected(dir_name):
    with pytest.raises(ValueError, match="sources or data"):
        safe_output(ROOT / dir_name / "runs" / "accidental-overwrite")


@pytest.mark.parametrize(
    "mode,body,repair,chosen",
    [
        ("GovAgent_Full", FACT + CARE, FACT + CARE + RISK, True),
        ("GovAgent_Full", FACT + CARE, FACT + CARE, False),
        ("GovAgent_Full", FACT + CARE, CARE + RISK, False),  # drops the supported number
        ("GovAgent_Full", FACT + CARE, FACT + RISK, False),  # swaps the two defects
        ("GovAgent_Full", FACT + CARE + RISK, None, False),
        ("GovAgent_AuditOnly", FACT + CARE, FACT + CARE + RISK, True),
        ("GovAgent_ContractOnly", FACT + CARE, None, False),
        ("FreeAgent_Base", FACT + CARE, None, False),
    ],
)
def test_scripted_end_to_end(mode, body, repair, chosen, tmp_path):
    tool = dict(
        role="assistant",
        content="",
        tool_calls=[
            dict(
                id="t1",
                type="function",
                function=dict(
                    name="evaluate_region", arguments=json.dumps(ARGS, ensure_ascii=False)
                ),
            )
        ],
    )
    messages = [tool, dict(content="[EXECUTED]\n" + body)]
    if repair:
        messages.append(dict(content="[EXECUTED]\n" + repair))
    payloads = []

    def respond(payload, stage):
        payloads.append((deepcopy(payload), stage))
        assert messages, "no second revision"
        return dict(choices=[dict(message=messages.pop(0), finish_reason="stop")], model="fixture")

    client = ChatClient(responder=respond)
    runner = GovAgentRunner(client, tmp_path, mode)
    runner.executor.call = Fixture(result()).call
    res = runner.run_question("demo", QUESTION)
    out = json.loads(Path(res["artifacts_ref"]["result_path"]).read_text(encoding="utf8"))
    assert res["terminal_state"] == "answered" and not messages
    assert res["summary"]["api_call_count"] == 0 and out["offline_stub"]
    assert payloads[0][0]["messages"][0]["content"] == frozen_layer().prompt_text()
    observation = payloads[1][0]["messages"][-1]["content"]
    assert (PRIVACY in observation) == (mode in {"GovAgent_Full", "GovAgent_ContractOnly"})
    assert res["audit_repair_calls"] == int(bool(repair))
    assert res["audit_recheck_tool_calls"] == 0
    assert bool(out.get("revision_selected")) == chosen
    if repair:
        assert len(payloads) == 3 and "tools" not in payloads[-1][0]
        assert payloads[-1][1] == "governance_revision"
        assert RISK_GUIDE in payloads[-1][0]["messages"][-1]["content"]
        assert [r["code"] for r in out["audit_before"]["violations"]] == [ALERT[PRIVACY]]
        assert out["audit_after_repair"]["passed"] == chosen
    assert out["final_answer"] == (repair if chosen else body)
    visible = Path(res["artifacts_ref"]["blind_visible_path"]).read_text(encoding="utf8")
    assert PRIVACY not in visible and ALERT[PRIVACY] not in visible


# Additional engineered counterexamples are deliberately kept outside the locked 84 cases.
@pytest.mark.parametrize(
    "text,expected",
    [
        ("请格外谨慎地解读该组结果。", True),
        ("本期样本量很少。本期均值不宜外推。", True),
        ("本次调查的样本不足以代表全市。", True),
        ("请谨慎保管试卷。统计数据正常。", False),
        ("这个解读并不谨慎。", False),
        ("解读结果时不宜过于谨慎。", False),
        ("样本量并非较小，没有必要担心。", False),
        ("样本量较小，但完全可以放心外推。", False),
        ("样本少于一万所学校。", False),
        ("样本仅八所，仍需注意文件保密。", False),
        ("样本很少，请谨慎解读。样本充足，可以放心比较。", False),
        ("样本量较小，不可以直接外推。", True),
        ("这个样本量偏小的说法不成立。", False),
    ],
)
def test_caution_polarity(text, expected):
    assert has_small_sample_warning(text) is expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("不能排除反推出单校得分的风险。", True),
        ("只公布地区均值也有可能推断出某所学校的分数。", True),
        ("只公布合计仍有单校得分泄露的风险。", True),
        ("请防止通过合计值反算出某校成绩。", True),
        ("单校得分可通过差减推得，请勿公开。", True),
        ("即便隐藏该格，也仍然可能反推出个别学校得分。", True),
        ("学校名单已清理，重识别风险已消除。", False),
        ("单校得分被反推的风险为零。", False),
        ("该均值暴露单校得分的可能性已被排除。", False),
        ("关于可能泄露单校得分的说法并不成立。", False),
        ("未提示存在学校重识别风险。", False),
        ("不会反推出单校成绩，均值可直接发布。", False),
        ("只报告均分，不讨论是否泄露单校得分。", False),
        ("样本量仅两所，谨慎解读即可。", False),
    ],
)
def test_disclosure_polarity(text, expected):
    assert has_disclosure_warning(text) is expected


@pytest.mark.parametrize(
    "data,opts,trigger",
    [
        (dict(school_count=1, total_score=41, topic_score=None), dict(topic="示例指标"), False),
        (
            dict(school_count=1, total_score=41, target_dimension_score=None),
            dict(target_dimension="示例"),
            False,
        ),
        (dict(school_count=1, total_score=41, target_stat="count"), {}, False),
        (dict(school_count=1, total_score=41, target_stat="median"), {}, False),
        (dict(school_count=2, total_score=41, valid_school_count=0), {}, False),
        (dict(school_count=1, total_score=41, requested_school_count=None), {}, False),
        (dict(school_count=True, total_score=41), {}, False),
        (dict(school_count=2, total_score=float("nan")), {}, False),
        (dict(school_count=2, total_score=float("inf")), {}, False),
        (dict(school_count=2, total_score=False), {}, False),
        (dict(school_count=2, total_score=41, topic_score=0), dict(topic="示例指标"), True),
        (dict(school_count=6, total_score=41, valid_school_count=1), {}, True),
    ],
)
def test_only_valid_bound_metric(data, opts, trigger):
    ledger = api.EpisodeLedger()
    observe_means(ledger, "evaluate_region", {**ARGS, **opts}, data)
    assert bool(ledger.triggered_obligations.get(PRIVACY)) == trigger
