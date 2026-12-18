"""One independent question per episode, with the same entry point for CLI and UI."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .backend import ChatClient
from .examples import CASES, demo_client
from .profiles import DEFAULT_VERSION, check_version
from .runner import MODES, GovAgentRunner, write_json
from .storage import OUTPUT, safe_output


def new_run(parent=OUTPUT):
    name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:12]
    root = safe_output(Path(parent) / name)
    root.mkdir(parents=True, exist_ok=False)
    return root


def run_episode(
    root,
    *,
    mode="GovAgent_Full",
    version=DEFAULT_VERSION,
    case=None,
    question=None,
    qid=None,
    repeat=1,
    live=False,
):
    if mode not in MODES:
        raise ValueError("Unknown experimental mode")
    check_version(version)
    if live:
        if (
            not isinstance(question, str)
            or not 1 <= len(question.strip()) <= 4000
            or case is not None
        ):
            raise ValueError("Provide a question of 1–4000 characters")
        client = ChatClient.from_env()
    else:
        if case not in CASES or question is not None:
            raise ValueError("Only the five fixed examples can use scripted planning")
        question = CASES[case][1]
        client = demo_client(case)
    qid = qid or case or "query"
    runner = GovAgentRunner(client, root, mode, version=version)
    receipt = runner.run_question(qid, question, run_idx=repeat)
    folder = Path(receipt["artifacts_ref"]["result_path"]).parent
    data = json.loads((folder / "result.json").read_bytes())
    calls = client.get_task_log()
    manifest = {
        "version": version,
        "mode": mode,
        "id": qid,
        "repeat": repeat,
        "execution": "live" if live else "scripted",
        "status": data["status"],
        "terminal_state": data["terminal_state"],
        "model": client.model,
        "api_calls": receipt["summary"]["api_call_count"],
        "model_turns": receipt["summary"]["model_turn_count"],
        "tokens_in": receipt["summary"]["prompt_tokens"],
        "tokens_out": receipt["summary"]["completion_tokens"],
        "first_request_sha256": calls[0]["request_sha256"] if calls else None,
        "tool_calls": receipt["tool_call_count"],
        "revisions": receipt["audit_repair_calls"],
        "revision_selected": data.get("revision_selected", False),
        "transport_uncertain": receipt.get("transport_uncertain", False),
        "observation_chars": receipt["observation_chars"],
        "audit_before": (data["audit_before"] or {}).get("passed"),
        "audit_final": (data["audit_after_repair"] or data["audit_before"] or {}).get("passed"),
        "artifacts": str(folder.relative_to(root).as_posix()),
        "content_sha256": {
            p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*"))
            if p.is_file()
        },
    }
    write_json(folder / "receipt.json", manifest)
    return manifest, data
