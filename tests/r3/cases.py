"""Author-constructed development checks. No model generation, scoring or network."""

from __future__ import annotations

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

CASES = Path(__file__).with_name("r3_cases.json")
FIXTURE_SHA256 = "0ace75969884eb44304803bcc3715651cf2e906e07701bbd290a1748a3061b08"
PRIVACY = "R3_REIDENTIFICATION_RISK"
CAUTION = "R3_SMALL_SAMPLE"
ALERT = {CAUTION: "missing_r3_small_sample", PRIVACY: "missing_r3_reidentification_risk"}


def examples():
    raw = CASES.read_bytes()
    if sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise RuntimeError("R3 development examples have changed")
    return json.loads(raw)["cases"]


def observe(api, tool, args, raw):
    """Use the real contract builder on synthetic inputs, without executing a query."""
    wrapper = api.ContractToolExecutor(
        SimpleNamespace(schemas=[]), question="请根据统计结果拟一段说明。"
    )
    contract = wrapper._observe(tool, args, raw)
    if contract.get("metadata_unavailable"):
        raise RuntimeError("missing metadata")
    return wrapper.ledger, contract


def examine(api, item):
    family = item["family"]
    if family == "scope":
        ledger, contract = observe(api, item["tool"], item["arguments"], item["raw"])

        def key(v):
            return [v["entity"], str(v["year"]), v["n"]]

        emitted = sorted(key(v) for v in contract["obligations"] if v["code"] == PRIVACY)
        recorded = sorted(key(v) for v in ledger.triggered_obligations.get(PRIVACY, []))
        if emitted != recorded or bool(emitted) != (PRIVACY in contract.get("guidance", {})):
            raise AssertionError(f"Inconsistent record and writer instruction for {item['id']}")
        want = sorted(item["expected"])
        return {"expected": want, "observed": emitted, "correct": want == emitted}
    if family == "caution":
        ledger = api.EpisodeLedger()
        ledger.oblige(CAUTION, n=8, entity="示例甲区", year="2023")
        code = ALERT[CAUTION]
    elif family == "disclosure":
        ledger, _ = observe(
            api,
            "evaluate_region",
            {"region_keyword": "示例甲区", "year": "2023"},
            {"success": True, "data": {"school_count": 2, "total_score": 27.5}},
        )
        code = ALERT[PRIVACY]
    else:
        raise ValueError(family)
    decision = api.PostHocGovernanceAuditor().audit(
        "请根据统计结果拟一段说明。", item["text"], "EXECUTED", ledger
    )
    alerted = code in {v.code for v in decision.violations}
    wanted = item["expect_alert"]
    return {"expected": wanted, "observed": alerted, "correct": wanted == alerted}


def run_cases(api):
    rows = {}
    scores = {}
    for row in examples():
        x = examine(api, row)
        rows[row["id"]] = x
        agg = scores.setdefault(row["family"], Counter())
        agg["cases"] += 1
        agg["correct"] += int(x["correct"])
        agg["positive"] += int(bool(x["expected"]))
        agg["missed"] += int(bool(x["expected"]) and not x["observed"])
        agg["spurious"] += int(bool(x["observed"]) and not x["expected"])
        agg["wrong_binding"] += int(
            bool(x["observed"]) and bool(x["expected"]) and not x["correct"]
        )
    return {
        "version": api.__version__,
        "fixture_sha256": FIXTURE_SHA256,
        "groups": scores,
        "cases": rows,
        "mismatch_ids": [k for k, v in rows.items() if not v["correct"]],
    }
