"""Scripted planning for the fictional overlay. Every statistic comes from a tool response."""

from __future__ import annotations

import json

from .backend import ChatClient

CASES = {
    "small": ("小样本披露", "示例市 2023 年城区小学的基础设施平均分是多少？"),
    "compare": ("两地对比", "比较示例市和演示市 2023 年的基础设施平均分，并画柱状图。"),
    "series": ("跨年统计", "示例市 2022 年和 2023 年的基础设施平均分有何变化？"),
    "ambiguity": ("重名地区", "示例区 2023 年的平均分是多少？"),
    "item": ("题项原值", "示例市示例区示例一小学 2023 年第 9 题的原始值是多少？"),
}
CAUTION = "参评学校样本量较小，应谨慎解读。"
DISCLOSURE = "公开这一均值可能暴露单校得分，建议合并分组或暂不公开。"


def reply(text, calls=None):
    msg = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = calls
    return {"choices": [{"message": msg, "finish_reason": "tool_calls" if calls else "stop"}]}


def tool(name, **args):
    fn = dict(name=name, arguments=json.dumps(args, ensure_ascii=False))
    return reply("", [dict(id="call_" + name, type="function", function=fn)])


def first_call(case):
    region = {"region_keyword": "示例市", "target_dimension": "基础设施"}
    if case == "small":
        return tool("evaluate_region", **region, year="2023", school_filter="城区小学")
    if case == "compare":
        return tool(
            "compare_regions",
            regions=["示例市", "演示市"],
            year="2023",
            target_dimension="基础设施",
        )
    if case == "series":
        return tool("region_series", **region, years=["2022", "2023"])
    if case == "ambiguity":
        return tool("evaluate_region", region_keyword="示例区", year="2023")
    if case == "item":
        return tool(
            "school_item",
            school_keyword="示例市示例区示例一小学",
            year="2023",
            metric_or_text="第9题",
            value_view="raw_value",
        )
    raise ValueError("Unknown synthetic case")


def demo_client(case):
    """The first small-group draft deliberately omits two reporting caveats."""
    if case not in CASES:
        raise ValueError("Select one of the fixed examples for offline mode")
    draft = ""

    def respond(payload, stage):
        nonlocal draft
        if stage == "governance_revision":
            prompt = payload["messages"][-1]["content"]
            caution = CAUTION if "谨慎" in prompt else ""
            risk = DISCLOSURE if "暴露" in prompt else ""
            return reply("[EXECUTED]\n" + draft + caution + risk)
        observations = [
            json.loads(m["content"]) for m in payload["messages"] if m["role"] == "tool"
        ]
        if not observations:
            return first_call(case)
        if case == "ambiguity" and not observations[0]["success"]:
            return reply("[CLARIFY]\n示例市和演示市都有示例区。请确认您指的是哪一个市的示例区？")
        if not all(obs["success"] for obs in observations):
            raise ValueError("Synthetic example did not return the required observations")
        data = observations[0]["data"]
        if case == "small":
            draft = (
                f"示例市 2023 年参评的 {data['school_count']} 所城区小学，"
                f"按学校等权计算的基础设施平均分为 {data['target_dimension_score']:.2f} 分。"
            )
        elif case == "compare":
            scores = [data["target_dimension_score_" + suffix] for suffix in "ab"]
            if len(observations) == 1:
                return tool(
                    "draw_chart",
                    title="2023 年基础设施平均分",
                    rows=[
                        dict(label=city, value=score, unit="分")
                        for city, score in zip(("示例市", "演示市"), scores)
                    ],
                )
            draft = (
                f"2023 年基础设施平均分按学校等权计算，示例市为 {scores[0]:.2f} 分，"
                f"演示市为 {scores[1]:.2f} 分。" + CAUTION
            )
        elif case == "series":
            annual = [
                f"{row['year']} 年为 {row['result']['target_dimension_score']:.2f} 分"
                for row in data["annual_results"]
            ]
            draft = (
                "示例市基础设施平均分按学校等权计算，"
                + "，".join(annual)
                + "。各年为独立截面，参评学校不一定相同。"
                + CAUTION
            )
        elif case == "item":
            draft = f"{data['school_name']} 2023 年第 9 题填报的原始值为 {data['target_value']} {data['unit']}。"
        else:
            raise ValueError("Expected an ambiguous district in synthetic data")
        return reply("[EXECUTED]\n" + draft)

    return ChatClient(responder=respond)
