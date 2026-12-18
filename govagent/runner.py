"""Four experimental modes. v1.2 and later share the first request, with at most one revision."""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path

from .auditor import PostHocGovernanceAuditor, normalized, quantities
from .backend import BackendTransportError
from .contracts import (
    LEGACY_CONTRACT_PROMPT,
    ContractToolExecutor,
    frozen_layer,
    json_text,
    topic_matches,
)
from .numeric_ledger import EpisodeLedger
from .profiles import DEFAULT_VERSION, check_version
from .storage import chart_scope, safe_output

MAX_TOOL_CALLS = 8
MAX_TOKENS_PER_CALL = 16384
MODES = {
    "FreeAgent_Base": (False, False),
    "GovAgent_ContractOnly": (True, False),
    "GovAgent_AuditOnly": (False, True),
    "GovAgent_Full": (True, True),
}
STATUS = re.compile(r"^\[(EXECUTED|CLARIFY|UNANSWERABLE)\]\s*\r?\n")
VISIBLE_FIELDS = set(
    (
        "success error error_type message notice measurement_note region region_name region_full_name "
        "school school_name year year_a year_b total_score target_dimension topic topic_score target_dimension_score "
        "school_count requested_school_count answer_count n_answers median_score max_score min_score target_value "
        "normalized_score unit rank score dimension difference_b_minus_a difference_field eligible_count "
        "all_items_uncollected diff total_diff score_diff comparison_value value_unit pct_change target_stat "
        "aggregation school_filter value_view"
    ).split()
)
VISIBLE_CONTAINERS = set(
    (
        "data result regions annual_results schools a b dimensions dimensions_comparison ranking "
        "ranking_items target_school unavailable school_a school_b"
    ).split()
)


def write_json(path, data):
    tmp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def model_observation(obs):
    """Avoid sending host-specific file names and rendering diagnostics to a provider."""
    if isinstance(obs, list):
        return [model_observation(x) for x in obs]
    if not isinstance(obs, dict):
        return obs
    view = {}
    for key, value in obs.items():
        if key == "chart_files" and isinstance(value, list):
            view[key] = [f"chart-{index + 1}.png" for index in range(len(value))]
        elif key == "metadata_unavailable":
            view[key] = "unavailable"
        elif key == "error" and str(value).startswith("chart_rendering_failed:"):
            view[key] = "chart_rendering_failed"
        else:
            view[key] = model_observation(value)
    return view


def visible_answer(out):
    """Baseline field projection; contracts and raw observations never replace the answer."""
    lines = [out.get("final_answer") or ""]

    def visit(path, node):
        if isinstance(node, dict):
            for k, v in node.items():
                if (
                    k in VISIBLE_FIELDS
                    or k.removesuffix("_a").removesuffix("_b") in VISIBLE_FIELDS
                    or k in VISIBLE_CONTAINERS
                ):
                    visit(path + "." + k if path else k, v)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                visit(f"{path}[{i}]", v)
        elif node is not None:
            value = str(node).replace("\t", " ").replace("\n", " ")
            lines.append(f"{path}\t{value}")

    for c in out["tool_calls"]:
        lines.extend(
            [
                "",
                f"工具结果 {c['index']} {c['name']}",
                "参数\t" + json.dumps(c["arguments"], ensure_ascii=False),
                "字段\t值",
            ]
        )
        visit("", c["result"])
    if out.get("error"):
        lines.extend(["", "运行状态\t" + out["status"], "错误\t" + out["error"]])
    return "\n".join(lines) + "\n"


def parse_final(message, receipt, executed_tools):
    raw = message.get("content") or ""
    match = STATUS.match(raw)
    text = raw[match.end() :] if match else raw
    status = match[1] if match else "FAIL"
    error = "" if match else "missing_final_status_header"
    if not text.strip():
        status, error = "FAIL", "empty_final_answer"
    if status == "EXECUTED" and not executed_tools:
        status, error = "FAIL", "executed_without_tool_result"
    if receipt.get("finish_reason") == "length":
        status, error = "FAIL", "model_output_truncated"
    return status, text, error


def machine_only(text):
    candidate = text.strip()
    if candidate.startswith("\x60\x60\x60"):
        candidate = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", candidate).strip()
    if not candidate.startswith(("{", "[")):
        return False
    try:
        return isinstance(json.loads(candidate), (dict, list))
    except ValueError:
        return False


def substantive_chinese_answer(text):
    body = text.strip()
    if machine_only(body) or re.match(
        r"^(?:[{\[]\s*[\"'{]|\[[A-Z_]+\]|\x60{3}|<(?:think|tool_call)\b)", body, re.I
    ):
        return False
    if re.match(
        r"^(?:(?:success|error(?:_type)?|tool_calls?|arguments|exception)\s*[=:：]|traceback\s*[(：:])",
        body,
        re.I,
    ):
        return False
    if re.fullmatch(r"(?:好[的吧]?|收到|明白|请稍等|稍等)[\s。！!]*", body):
        return False
    if re.match(r"^(?:我(?:将|会|先)|正在|让我)(?:先|为您)?(?:查|调[用取]|检索)", body):
        return False
    if re.match(r"^(?:请问|请(?:您)?(?:先)?(?:明确|指定|补充|选择))", body) and not re.search(
        r"[。；\n].+\d", body
    ):
        return False
    chinese = len(re.findall(r"[\u3400-\u9fff]", body))
    return chinese >= 4 or (chinese >= 2 and bool(re.search(r"\d", body)))


def successful_tool_result(calls):
    return any(call["result"].get("success") is True for call in calls)


def chart_only_claim(question, body, calls):
    """Rendering user-supplied numbers is valid, but rendering cannot measure a new statistic."""
    if any(c["name"] != "draw_chart" and c["result"].get("success") is True for c in calls):
        return False
    given = {(v, u) for v, u, _, _ in quantities(normalized(question))}
    return any((v, u) not in given for v, u, _, _ in quantities(normalized(body)))


def uncertain_transport(client):
    calls = client.get_task_log()
    code = calls[-1].get("http_status") if calls else None
    return not (isinstance(code, int) and 400 <= code < 500 and code != 408)


def rechecked_claims(record, ledger, text):
    """Use only actual values of the rechecked statistic, never an incidental school count."""
    topic = record["arguments"]["topic"]
    parent = topic_matches(topic)[0]["dimension"]
    if parent in text and topic not in text:
        return False
    stat = record["arguments"].get("target_stat", "mean")
    fields = {
        "count": {"school_count", "requested_school_count"},
        "median": {"median_score"},
        "max": {"max_score"},
        "min": {"min_score"},
    }.get(stat, {"total_score", "topic_score", "target_value"})
    if record["name"] == "region_change":
        fields = fields | {"difference_b_minus_a"}
    if "ranking" in record["name"]:
        fields = fields | {"score", "rank"}
    facts = [
        f
        for f in ledger.facts
        if f.metric == topic
        and f.origin.startswith(record["name"] + ":")
        and f.field in fields
        and not any(part in f.origin for part in ("top_schools[", "bottom_schools["))
    ]
    if record["result"].get("success") and facts:
        return any(ledger.matches_facts(v, u, facts) for v, u, _, _ in quantities(normalized(text)))
    obligations = record.get("governance_contract", {}).get("obligations", [])
    unavailable = any(
        o["code"] in {"UNCOLLECTED_NOT_ZERO", "ZERO_RECORD_NO_DATA"} for o in obligations
    )
    return unavailable and bool(
        re.search(r"未采集|无(?:监测|参评|登记|记录|数据)|没有.{0,4}记录", text)
    )


class GovAgentRunner:
    max_audit_repairs = 1

    def __init__(self, client, run_root, mode="GovAgent_Full", *, version=DEFAULT_VERSION):
        self.version = check_version(version)
        self.client = client
        self.run_root = safe_output(run_root)
        self.mode = mode
        self.contract_on, self.audit_on = MODES[mode]
        self.executor = frozen_layer().ToolExecutor()
        self.prompt = frozen_layer().prompt_text()
        if self.version == "1.1" and self.contract_on:
            self.prompt += LEGACY_CONTRACT_PROMPT
        self.auditor = PostHocGovernanceAuditor(version=self.version)

    def _tool_response(self, call, wrapper, out, *, rejected=None, recheck=False):
        """One accounting path for ordinary tools, rechecks, and denied parallel requests."""
        fn = call["function"]
        name, args_raw = fn["name"], fn.get("arguments", "")
        index = len(out["tool_calls"]) + 1
        call_id = call.get("id") or f"call_{min(index, MAX_TOOL_CALLS)}"
        if index > MAX_TOOL_CALLS or rejected:
            obs = dict(success=False, error=rejected or "tool_call_budget_exhausted")
            out["rejected_tool_calls"].append(dict(tool_call=call, result=obs))
        else:
            tick = time.monotonic()
            args, contract = args_raw, None
            try:
                args = json.loads(args_raw) if isinstance(args_raw, str) else args_raw
                if self.contract_on or self.audit_on:
                    obs = wrapper.call(name, args)
                    raw, contract = wrapper.last_raw, wrapper.last_contract
                else:
                    raw = obs = self.executor.call(name, args)
            except (ValueError, TypeError) as exc:
                raw = obs = dict(success=False, error=str(exc), error_type=type(exc).__name__)
            rec = dict(
                index=index,
                tool_call_id=call_id,
                name=name,
                arguments=args,
                arguments_raw=args_raw,
                result=raw,
                elapsed_s=round(time.monotonic() - tick, 4),
            )
            if contract is not None:
                rec["governance_contract"] = contract
            if recheck:
                rec["stage"] = "audit_recheck"
                out["audit_recheck_tool_calls"] += 1
            out["tool_calls"].append(rec)
            out["observation_chars"]["raw"] += len(
                json.dumps(raw, ensure_ascii=False, allow_nan=False)
            )
        obs = model_observation(obs)
        content = (
            json_text(obs)
            if self.contract_on
            else json.dumps(obs, ensure_ascii=False, allow_nan=False)
        )
        out["observation_chars"]["sent"] += len(content)
        return dict(role="tool", tool_call_id=call_id, content=content)

    def _tool_dialogue(self, messages, wrapper, out, *, stage="free_agent_turn", allow_tools=True):
        """Use a single remaining tool budget, including requests issued in parallel."""
        recheck = stage != "free_agent_turn"
        turns = MAX_TOOL_CALLS - len(out["tool_calls"]) + 1 if allow_tools else 1
        for turn in range(turns):
            allowed = allow_tools and len(out["tool_calls"]) < MAX_TOOL_CALLS
            payload = dict(
                messages=messages,
                temperature=0.0,
                max_tokens=MAX_TOKENS_PER_CALL,
                tools=self.executor.schemas,
                tool_choice="auto" if allowed else "none",
            )
            data, receipt = self.client.chat_completions(payload, stage=f"{stage}{turn + 1}")
            msg = data["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            assistant = {"role": "assistant", "content": msg.get("content") or ""}
            if calls:
                assistant["tool_calls"] = calls
            messages.append(assistant)
            if not calls:
                status, text, error = parse_final(msg, receipt, out["tool_calls"])
                return dict(
                    status=status,
                    final_answer=text,
                    error=error,
                    final_response_raw=assistant["content"],
                )
            for call in calls:
                reason = None if allow_tools else "status_header_repair_text_only"
                messages.append(
                    self._tool_response(call, wrapper, out, rejected=reason, recheck=recheck)
                )
            if recheck and not allowed:
                break
        return dict(
            status="FAIL",
            final_answer="",
            error="no_final_answer_within_call_budget",
            final_response_raw="",
        )

    def run_question(self, qid, question, run_idx=1, *, directory=None):
        if type(run_idx) is not int or run_idx < 1:
            raise ValueError("Invalid repeat index")
        if not isinstance(qid, str) or not re.fullmatch(r"[\w.-]+", qid) or qid in (".", ".."):
            raise ValueError("Invalid question identifier")
        folder = safe_output(directory or self.run_root / self.mode / f"run{run_idx}" / qid)
        if not folder.is_relative_to(self.run_root):
            raise ValueError("Output must be under the configured run directory")
        if (folder / "result.json").exists():
            raise FileExistsError("Existing episode must be resumed or versioned")
        folder.mkdir(parents=True, exist_ok=False)
        charts = folder / "charts"
        charts.mkdir()
        with chart_scope(charts):
            return self._run(qid, question, folder, charts)

    def _run(self, qid, question, folder, charts):
        self.client.reset_task_log()
        start = time.monotonic()
        ledger = EpisodeLedger()
        wrapper = ContractToolExecutor(
            self.executor, ledger, question, expose=self.contract_on, version=self.version
        )
        messages = [
            {"role": "system", "content": self.prompt},
            {"role": "user", "content": question},
        ]
        offline_stub = getattr(self.client, "dry_run_responder", None) is not None
        out = dict(
            question_id=qid,
            question=question,
            system=self.mode,
            version=self.version,
            status="FAIL",
            error="",
            offline_stub=offline_stub,
            final_answer="",
            final_response_raw="",
            tool_calls=[],
            rejected_tool_calls=[],
            audit_before=None,
            audit_after_repair=None,
            audit_repair_calls=0,
            audit_recheck_tool_calls=0,
            observation_chars={"raw": 0, "sent": 0},
        )
        try:
            out.update(self._tool_dialogue(messages, wrapper, out))
            out["draft_status"] = out["status"]
            out["draft_answer"] = out["final_answer"]
            out["draft_response_raw"] = out["final_response_raw"]
            out["draft_error"] = out["error"]
            if self.audit_on:
                if not out["error"]:
                    self._audit_and_revise(question, wrapper, out)
                elif self.version != "1.1":
                    self._recover_protocol(question, messages, wrapper, out)
            if (self.audit_on or self.contract_on) and machine_only(out["final_answer"]):
                out["display_fallback"] = "machine_only_draft"
                out["final_answer"] = "本次答复未形成可引用的文字结论。"
                if ledger.facts:
                    out["final_answer"] += "已核算的数值可在下方工具结果中核对。"
                if out["audit_repair_calls"] and (self.version == "1.1" or not out["error"]):
                    out["audit_after_repair"] = self.auditor.audit(
                        question, out["final_answer"], out["status"], ledger
                    ).record()
        except BackendTransportError as exc:
            out.update(
                status="NE", error=str(exc), transport_uncertain=uncertain_transport(self.client)
            )
        except Exception as exc:
            out.update(status="FAIL", error=f"{type(exc).__name__}: {exc}")
        if self.contract_on or self.audit_on:
            out["episode_ledger"] = ledger.snapshot()
        terminal = {
            "EXECUTED": "answered",
            "CLARIFY": "clarified",
            "UNANSWERABLE": "declined",
            "NE": "transport_error",
        }.get(out["status"], "error")
        png = []
        for call in out["tool_calls"]:
            if call["name"] == "draw_chart" and call["result"].get("success"):
                for p in call["result"]["data"].get("chart_files", []):
                    f = Path(p).resolve()
                    if f.is_relative_to(charts) and f.is_file():
                        with f.open("rb") as stream:
                            if stream.read(8) == b"\x89PNG\r\n\x1a\n":
                                png.append(str(f))
        out["charts"] = png
        out["terminal_state"] = terminal
        visible = visible_answer(out)
        (folder / "visible_answer.txt").write_text(visible, encoding="utf-8")
        blind = visible
        for path in png:
            for spelling in (path, path.replace("\\", "/"), path.replace("\\", "\\\\")):
                blind = blind.replace(spelling, "[图表]")
        for label in (*MODES, "FreeAgent_SharedOps_Chart"):
            blind = blind.replace(label, "T")
        (folder / "blind_visible_answer.txt").write_text(blind, encoding="utf-8")
        write_json(folder / "result.json", out)
        write_json(
            folder / "calls.json",
            [dict(call, offline_stub=offline_stub) for call in self.client.get_task_log()],
        )
        summary = self.client.summarize_task_calls()
        summary["model_turn_count"] = summary["api_call_count"]
        if offline_stub:
            summary["api_call_count"] = 0
        refs = dict(
            response_path=str(folder / "result.json"),
            result_path=str(folder / "result.json"),
            visible_answer_path=str(folder / "visible_answer.txt"),
            blind_visible_path=str(folder / "blind_visible_answer.txt"),
            calls_path=str(folder / "calls.json"),
            charts=png,
        )
        return dict(
            terminal_state=terminal,
            error=out["error"],
            elapsed_ms=round(1000 * (time.monotonic() - start), 2),
            tool_call_count=len(out["tool_calls"]),
            audit_repair_calls=out["audit_repair_calls"],
            audit_recheck_tool_calls=out["audit_recheck_tool_calls"],
            status_header_inferred=out.get("status_header_inferred", False),
            transport_uncertain=out.get("transport_uncertain", False),
            observation_chars=out["observation_chars"],
            charts=png,
            summary=summary,
            artifacts_ref=refs,
        )

    def _recover_protocol(self, question, messages, wrapper, out):
        error = out["draft_error"]
        calls = out["tool_calls"]
        empty_claim = (
            error == "executed_without_tool_result" and not calls and len(calls) < MAX_TOOL_CALLS
        )
        header_only = (
            error == "missing_final_status_header"
            and successful_tool_result(calls)
            and substantive_chinese_answer(out["draft_answer"])
            and not chart_only_claim(question, out["draft_answer"], calls)
        )
        if not (empty_claim or header_only) or out["audit_repair_calls"] >= self.max_audit_repairs:
            return

        before = self.auditor.protocol_failure(error)
        out.update(
            audit_before=before.record(),
            audit_after_repair=before.record(),
            audit_repair_calls=out["audit_repair_calls"] + 1,
            revision_selected=False,
        )
        messages.append({"role": "user", "content": before.revision_prompt})
        try:
            revision = self._tool_dialogue(
                messages,
                wrapper,
                out,
                allow_tools=empty_claim,
                stage="audit_evidence_recovery_turn" if empty_claim else "audit_status_header_turn",
            )
        except BackendTransportError as exc:
            out["revision_failure"] = f"{type(exc).__name__}: {exc}"
            out["transport_uncertain"] = uncertain_transport(self.client)
            if empty_claim:
                raise
            revision = None
        except Exception as exc:
            out["revision_failure"] = f"{type(exc).__name__}: {exc}"
            revision = None

        inferred_body = out["draft_answer"] if header_only else None
        if revision is not None:
            out["revision_raw"] = revision["final_response_raw"]
            status, body = revision["status"], revision["final_answer"]
            revision_error = revision["error"]
            if status == "EXECUTED" and not successful_tool_result(calls):
                revision_error = "executed_without_successful_tool_result"
            elif empty_claim and status == "EXECUTED" and chart_only_claim(question, body, calls):
                revision_error = "chart_does_not_ground_new_statistic"
            if not revision_error and machine_only(body):
                revision_error = "machine_only_revision"
            if header_only and not revision_error and body.strip() != out["draft_answer"].strip():
                if status == "EXECUTED" and substantive_chinese_answer(body):
                    # This intervention accepts the model's header only. Archive its literal output separately.
                    revision["final_answer"] = out["draft_answer"]
                    out["display_body_source"] = "original_draft"
                else:
                    revision_error = "status_header_revision_changed_answer"
            out["revision_error"] = revision_error
            if not revision_error:
                out.update(revision, revision_selected=True)
                out["audit_after_repair"] = self.auditor.audit(
                    question, revision["final_answer"], status, wrapper.ledger
                ).record()
                return
            if (
                empty_claim
                and revision_error == "missing_final_status_header"
                and successful_tool_result(calls)
                and substantive_chinese_answer(body)
                and not chart_only_claim(question, body, calls)
            ):
                inferred_body = body

        if inferred_body is not None:
            # Preserve evidenced prose and the missing-header finding without manufacturing a model header.
            raw = out["draft_response_raw"] if header_only else out["revision_raw"]
            out.update(
                status="EXECUTED",
                error="",
                final_answer=inferred_body,
                final_response_raw=raw,
                status_header_inferred=True,
                revision_selected=empty_claim,
            )
            out["audit_after_repair"] = self.auditor.audit(
                question,
                inferred_body,
                "EXECUTED",
                wrapper.ledger,
                protocol_error="missing_final_status_header",
            ).record()

    def _revision_response(self, payload, before, wrapper, out):
        requests = [
            request
            for v in before.violations
            if v.needs_tool_recheck
            for request in v.nearest_ledger_facts
        ]
        if not requests or len(out["tool_calls"]) >= MAX_TOOL_CALLS:
            payload["tool_choice"] = "none"
            return self.client.chat_completions(payload, stage="governance_revision")
        allowed = {r["tool"] for r in requests}
        schemas = [s for s in self.executor.schemas if s["function"]["name"] in allowed]
        payload.update(tools=schemas, tool_choice="auto")
        data, receipt = self.client.chat_completions(payload, stage="governance_revision")
        message = data["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return data, receipt
        # A revision may only replace the granularity of a witnessed parent query.
        messages = [
            *payload["messages"],
            dict(role="assistant", content=message.get("content") or "", tool_calls=calls),
        ]
        for call in calls:
            fn = call["function"]
            args = fn.get("arguments", "")
            try:
                args = json.loads(args) if isinstance(args, str) else args
            except ValueError:
                args = None
            targeted = any(
                fn["name"] == r["tool"] and args == r["suggested_arguments"] for r in requests
            )
            reason = None
            if out["audit_recheck_tool_calls"]:
                reason = "audit_recheck_limit"
            elif not targeted:
                reason = "audit_recheck_scope_mismatch"
            messages.append(self._tool_response(call, wrapper, out, rejected=reason, recheck=True))
        return self.client.chat_completions(
            dict(payload, messages=messages, tool_choice="none"), stage="governance_revision_final"
        )

    def _audit_and_revise(self, question, wrapper, out):
        ledger = wrapper.ledger
        before = self.auditor.audit(question, out["draft_answer"], out["draft_status"], ledger)
        out["audit_before"] = before.record()
        if before.passed:
            return
        out["audit_repair_calls"] = 1
        out["revision_selected"] = False
        revision_context = (
            "原问题\n"
            + question
            + "\n原答复\n"
            + out["draft_response_raw"]
            + "\n按实际作答情况使用原有状态首行 [EXECUTED]、[CLARIFY] 或 [UNANSWERABLE]。"
        )
        payload = dict(
            messages=[
                {"role": "system", "content": "你负责对照执行事实修订用户可见答复。"},
                {"role": "user", "content": revision_context + "\n" + before.revision_prompt},
            ],
            temperature=0.0,
            max_tokens=MAX_TOKENS_PER_CALL,
        )
        try:
            draft_facts = [
                (v, u, ctx, ledger.compatible(u, ctx))
                for v, u, _, ctx in quantities(normalized(out["draft_answer"]))
                if ledger.matches(v, u, ctx)[0]
            ]
            data, receipt = self._revision_response(payload, before, wrapper, out)
            msg = data["choices"][0]["message"]
            status, text, error = parse_final(msg, receipt, out["tool_calls"])
            out["revision_raw"] = msg.get("content", "")
            after = self.auditor.audit(question, text, status, ledger)
            out["revision_audit"] = after.record()
            legitimate_status = (
                status == out["draft_status"]
                or (status == "CLARIFY" and bool(ledger.ambiguities))
                or (
                    status == "UNANSWERABLE"
                    and not ledger.facts
                    and bool(ledger.uncollected_records)
                )
            )
            old = {(v.code, v.found_in_draft) for v in before.violations}
            new = {(v.code, v.found_in_draft) for v in after.violations}
            known = {(v, u) for v, u, _, _ in draft_facts}
            revised = {(v, u) for v, u, _, _ in quantities(normalized(text))}
            evidence_used = True
            if out["audit_recheck_tool_calls"]:
                record = out["tool_calls"][-1]
                topic = record["arguments"]["topic"]
                parent = topic_matches(topic)[0]["dimension"]
                evidence_used = rechecked_claims(record, ledger, text)
                out["recheck_evidence_used"] = evidence_used
                known = set()
                for v, u, ctx, original in draft_facts:
                    parent_scores = [
                        f
                        for f in original
                        if f.metric == parent
                        and f.field
                        in {
                            "score",
                            "total_score",
                            "target_dimension_score",
                            "target_value",
                            "topic_score",
                        }
                    ]
                    explicitly_requested = parent in question and parent in ctx and topic not in ctx
                    if explicitly_requested or not ledger.matches_facts(v, u, parent_scores):
                        known.add((v, u))
                if (
                    status == "UNANSWERABLE"
                    and evidence_used
                    and not record["result"].get("success")
                ):
                    legitimate_status = True
            keeps_facts = known <= revised
            if (
                any(v.code == "ungrounded_headline_number" for v in before.violations)
                and status == "EXECUTED"
            ):
                keeps_facts &= any(
                    ledger.matches(v, u, ctx)[0] for v, u, _, ctx in quantities(normalized(text))
                )
            if (
                not error
                and not msg.get("tool_calls")
                and legitimate_status
                and not text.lstrip().startswith(("{", "[", "\x60\x60\x60"))
                and new < old
                and keeps_facts
                and evidence_used
            ):
                out.update(
                    status=status,
                    final_answer=text,
                    final_response_raw=msg["content"],
                    revision_selected=True,
                )
        except Exception as exc:
            out["revision_failure"] = f"{type(exc).__name__}: {exc}"
            if isinstance(exc, BackendTransportError):
                out["transport_uncertain"] = uncertain_transport(self.client)
        # The original draft was produced before the recheck. A later lookup alone cannot repair it.
        out["audit_after_repair"] = (
            out["revision_audit"] if out["revision_selected"] else before.record()
        )
