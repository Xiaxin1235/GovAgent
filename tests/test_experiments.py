"""End-to-end examples use the actual registered calculators and chart renderer."""

import json
import os
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest
from PIL import Image

from govagent import VERSIONS, GovAgentRunner
from govagent.backend import ChatClient
from govagent.examples import CASES, demo_client, first_call, reply, tool
from govagent.experiment import run_episode
from govagent.runner import MODES, model_observation
from govagent.storage import dataset
from scripts.generate_synthetic_data import generate


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("case", CASES)
def test_public_matrix(tmp_path, version, mode, case, demo_data):
    assert demo_data["read_only"] and demo_data["version"] == "synthetic-overlay"
    rec, result = run_episode(tmp_path, case=case, version=version, mode=mode)
    contract, audit = MODES[mode]
    assert rec["api_calls"] == 0 and rec["execution"] == "scripted"
    assert rec["status"] == ("CLARIFY" if case == "ambiguity" else "EXECUTED")
    assert rec["model_turns"] == 2 + int(case == "compare") + int(audit and case == "small")
    assert rec["tool_calls"] == 1 + int(case == "compare")
    assert rec["revisions"] == int(audit and case == "small")
    assert rec["revision_selected"] == (audit and case == "small")
    assert rec["audit_final"] is (True if audit else None)
    assert ("episode_ledger" in result) == (contract or audit)
    for call in result["tool_calls"]:
        assert "governance_contract" not in call["result"]
        assert not call.get("governance_contract", {}).get("metadata_unavailable")
    directory = tmp_path / rec["artifacts"]
    assert json.loads((directory / "receipt.json").read_bytes()) == rec
    assert json.loads((directory / "result.json").read_bytes()) == result
    blind = (directory / "blind_visible_answer.txt").read_text("utf-8")
    assert mode not in blind and str(tmp_path) not in blind
    for name, digest in rec["content_sha256"].items():
        assert sha256((directory / name).read_bytes()).hexdigest() == digest
    answer = result["final_answer"]
    if case == "small":
        assert "57.00" in answer and "2 所" in answer
        assert ("谨慎" in answer) == audit
        assert ("暴露" in answer) == (audit and version == "1.3")
        assert "谨慎" not in result["draft_answer"]
    elif case == "series":
        assert "55.39" in answer and "55.61" in answer and "独立截面" in answer
    elif case == "compare":
        assert "55.61" in answer and "57.17" in answer
        assert len(result["charts"]) == 1
        chart = Path(result["charts"][0])
        assert chart.is_relative_to(directory / "charts")
        assert chart.relative_to(directory).as_posix() in rec["content_sha256"]
        with Image.open(chart) as image:
            assert image.format == "PNG" and min(image.size) > 240
            image.verify()
    elif case == "item":
        assert "43 种" in answer
    else:
        assert "示例市" in answer and "演示市" in answer


@pytest.mark.parametrize("version", VERSIONS)
def test_first_request_and_exposure(tmp_path, version):
    hashes = {}
    for mode, (contract, audit) in MODES.items():
        seen = []
        respond = demo_client("small").dry_run_responder

        def probe(payload, stage):
            seen.append(deepcopy(payload))
            return respond(payload, stage)

        client = ChatClient(responder=probe)
        r = GovAgentRunner(client, tmp_path, mode, version=version)
        assert len(r.executor.schemas) == 10
        r.run_question("small", CASES["small"][1])
        hashes[mode] = client.log[0]["request_sha256"]
        assert ("governance_contract" in json.loads(seen[1]["messages"][-1]["content"])) is contract
        assert len(seen) == 2 + int(audit)
    assert len(set(hashes.values())) == (2 if version == "1.1" else 1)


def run_answers(path, *answers, version="1.3", mode="GovAgent_Full"):
    q = iter(answers)
    client = ChatClient(responder=lambda *_: next(q))
    runner = GovAgentRunner(client, path, mode, version=version)
    receipt = runner.run_question("probe", CASES["item"][1])
    return json.loads(Path(receipt["artifacts_ref"]["result_path"]).read_bytes())


def test_parallel_calls_share_one_budget(tmp_path):
    calls = [
        dict(id=f"c{i}", type="function", function=dict(name="unregistered", arguments="{}"))
        for i in range(12)
    ]
    result = run_answers(tmp_path, reply("", calls), reply("[UNANSWERABLE]\n无法查询该项目。"))
    assert len(result["tool_calls"]) == 8
    assert all(not c["result"]["success"] for c in result["tool_calls"])
    assert len(result["rejected_tool_calls"]) == 4
    assert all(
        c["result"]["error"] == "tool_call_budget_exhausted" for c in result["rejected_tool_calls"]
    )


@pytest.mark.parametrize("version", VERSIONS)
def test_missing_header_preserves_evidenced_body(tmp_path, version):
    text = "该校填报的原始值为 43 种。"
    r = run_answers(
        tmp_path,
        first_call("item"),
        reply(text),
        reply("[EXECUTED]\n本校题项的原始值为 98 种。"),
        version=version,
    )
    assert r["final_answer"] == text
    assert r["draft_error"] == "missing_final_status_header"
    assert r["audit_repair_calls"] == int(version != "1.1")
    assert r["status"] == ("FAIL" if version == "1.1" else "EXECUTED")


def test_chart_without_statistic_cannot_ground_repair(tmp_path):
    r = run_answers(
        tmp_path,
        reply("[EXECUTED]\n该校的得分为61分。"),
        tool("draw_chart", title="示例", rows=[dict(label="示例校", value=61, unit="分")]),
        reply("[EXECUTED]\n该校的得分为61分。"),
    )
    assert r["status"] == "FAIL" and not r["revision_selected"]
    assert r["revision_error"] == "chart_does_not_ground_new_statistic"


def test_model_chart_paths_are_anonymous_and_local_files_preserved(tmp_path):
    original = demo_client("compare").dry_run_responder
    seen = []

    def probe(payload, stage):
        seen.extend(json.loads(x["content"]) for x in payload["messages"] if x["role"] == "tool")
        return original(payload, stage)

    r = GovAgentRunner(ChatClient(responder=probe), tmp_path)
    result = r.run_question("chart", CASES["compare"][1])
    assert seen[-1]["data"]["chart_files"] == ["chart-1.png"]
    assert Path(result["charts"][0]).is_file()
    assert str(tmp_path) not in str(seen)
    assert model_observation({"error": "chart_rendering_failed:/tmp/local"}) == {
        "error": "chart_rendering_failed"
    }


def test_no_path_escape_or_episode_overwrite(tmp_path):
    runner = GovAgentRunner(demo_client("item"), tmp_path)
    for qid in ("..", ".", "a/b", r"a\b", "x:y"):
        with pytest.raises(ValueError):
            runner.run_question(qid, "地区")
    with pytest.raises(ValueError):
        runner.run_question("x", "地区", directory=tmp_path.parent / "escaped")
    runner.run_question("x", CASES["item"][1])
    with pytest.raises(FileExistsError):
        runner.run_question("x", CASES["item"][1])


def test_explicit_dataset_and_hash_check(tmp_path):
    base = tmp_path / "学校示例"
    file = Path(generate(base, with_overlay=True)["overlay_config"])
    cfg = json.loads(file.read_bytes())
    for row in cfg["data"].values():
        row["path"] = Path(row["path"]).name
    cfg["registry"] = Path(cfg["registry"]).name
    file.write_text(json.dumps(cfg), encoding="utf-8")
    previous = os.environ["TEACHER_EVAL_RESEARCH_CONFIG"]
    with dataset(file):
        from contextlib import closing

        from scripts.school_engine import connect

        with closing(connect()) as conn:
            assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
            assert conn.execute("SELECT count(*) FROM schools").fetchone()[0] == 24
    assert os.environ["TEACHER_EVAL_RESEARCH_CONFIG"] == previous
    cfg["data"]["source"]["SHA256"] = "0" * 64
    file.write_text(json.dumps(cfg), encoding="utf-8")
    with pytest.raises(ValueError, match="HASH_MISMATCH"), dataset(file):
        pytest.fail("Opened an unverified database")
    assert os.environ["TEACHER_EVAL_RESEARCH_CONFIG"] == previous
