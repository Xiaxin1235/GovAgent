"""Local experiment entry point. Remote traffic requires an explicit --live."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .analysis import summarize
from .backend import ChatClient
from .examples import CASES
from .experiment import new_run, run_episode
from .profiles import DEFAULT_VERSION, VERSIONS
from .runner import MODES, write_json
from .storage import dataset


def load_bank(path):
    seen = set()
    bank = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or set(row) != {"id", "question"}:
            raise ValueError(f"Input line {line_no} must contain just id and question")
        qid = row["id"]
        if (
            not isinstance(qid, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", qid)
            or qid.split(".")[0].upper()
            in {
                "NUL",
                "CON",
                "AUX",
                "PRN",
                *(f"COM{i}" for i in range(10)),
                *(f"LPT{i}" for i in range(10)),
            }
            or qid.casefold() in seen
        ):
            raise ValueError(f"Duplicate or unsafe id at line {line_no}")
        if not isinstance(row["question"], str) or not 1 <= len(row["question"].strip()) <= 4000:
            raise ValueError(f"Invalid question at line {line_no}")
        seen.add(qid.casefold())
        bank.append(row)
    if not bank:
        raise ValueError("No questions supplied")
    return bank


def parser():
    p = argparse.ArgumentParser(
        prog="python -m govagent", description="School statistics with evidence and report checks"
    )
    sub = p.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="real tools with a scripted planner on fictional data")
    group = demo.add_mutually_exclusive_group()
    group.add_argument("--case", choices=CASES, default="small")
    group.add_argument("--suite", action="store_true", help="run all five cases")
    ask = sub.add_parser("ask", help="send one question to your configured endpoint")
    ask.add_argument("question")
    batch = sub.add_parser("batch", help="run independent questions, never answer keys")
    batch.add_argument("input", type=Path)
    batch.add_argument("--repeat", type=int, choices=[1, 2, 3], default=1)
    for s in [ask, batch]:
        s.add_argument(
            "--live", required=True, action="store_true", help="allow model calls and possible cost"
        )
        s.add_argument(
            "--dataset",
            type=Path,
            help="your authorized research_dataset.json; default is synthetic",
        )
    for s in [demo, ask, batch]:
        s.add_argument("--version", choices=VERSIONS, default=DEFAULT_VERSION)
        modes = s.add_mutually_exclusive_group()
        modes.add_argument("--mode", choices=MODES, default="GovAgent_Full")
        modes.add_argument("--all-modes", action="store_true")
    score = sub.add_parser("score", help="summarize supplied Full verdicts offline")
    score.add_argument("input", type=Path)
    return p


def run(args):
    if args.command == "score":
        with args.input.open(encoding="utf-8-sig") as stream:
            print(json.dumps(summarize(stream), ensure_ascii=False, indent=2))
        return 0
    live = args.command != "demo"
    if live:
        ChatClient.from_env()  # fail before creating a run
    if args.command == "demo":
        rows = [{"case": c} for c in (list(CASES) if args.suite else [args.case])]
    elif args.command == "ask":
        rows = [{"question": args.question}]
    else:
        rows = [dict(qid=r["id"], question=r["question"]) for r in load_bank(args.input)]
    modes = list(MODES) if args.all_modes else [args.mode]
    repeats = getattr(args, "repeat", 1)
    records = []
    with dataset(getattr(args, "dataset", None)) as identity:
        path = new_run()
        print("Run directory", path, flush=True)
        manifest = dict(
            version=args.version,
            execution="live" if live else "scripted",
            dataset=identity,
            modes=modes,
            planned=len(modes) * len(rows) * repeats,
            episodes=records,
            state="running",
        )
        filename = path / "run.json"
        write_json(filename, manifest)
        for repeat in range(1, repeats + 1):
            for row in rows:
                for mode in modes:
                    record, data = run_episode(
                        path, mode=mode, version=args.version, live=live, repeat=repeat, **row
                    )
                    records.append(record)
                    print(
                        record["id"],
                        mode,
                        repeat,
                        record["status"],
                        "tools",
                        record["tool_calls"],
                        "repairs",
                        record["revisions"],
                        "audit",
                        record["audit_final"],
                        flush=True,
                    )
                    if manifest["planned"] == 1:
                        print(data["final_answer"], flush=True)
                    if record["transport_uncertain"] or record["status"] in ("NE", "FAIL"):
                        manifest["state"] = "stopped"
                        write_json(filename, manifest)
                        print(
                            "Stopped. Check the local receipts before any further dispatch.",
                            file=sys.stderr,
                        )
                        return 1
                    write_json(filename, manifest)
        manifest["state"] = "completed"
        write_json(filename, manifest)
    return 0


def main():
    try:
        return run(parser().parse_args())
    except (ValueError, OSError, KeyError) as error:
        print(f"Cannot run: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
