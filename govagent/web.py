"""Loopback-only viewer for the same GovAgent episodes produced from the CLI."""

from __future__ import annotations

import argparse
import threading
import webbrowser
from base64 import b64encode
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from packages.core.local_browser_security import LocalBrowserSecurityMiddleware

from .backend import ChatClient
from .examples import CASES
from .experiment import new_run, run_episode
from .profiles import DEFAULT_VERSION, VERSIONS
from .runner import MODES
from .storage import OUTPUT, ROOT, dataset

STATIC = ROOT / "apps" / "govagent"


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    case: str | None = None
    question: str | None = Field(default=None, max_length=4000)
    mode: str = "GovAgent_Full"
    version: str = DEFAULT_VERSION
    confirm_live: bool = False


def view(root, receipt, result):
    """Send just the display evidence. The browser cannot request arbitrary disk paths."""
    charts = []
    directory = (root / receipt["artifacts"] / "charts").resolve()
    for path in result["charts"]:
        f = Path(path).resolve()
        if f.is_relative_to(directory) and f.stat().st_size <= 8 * 1024 * 1024:
            charts.append(b64encode(f.read_bytes()).decode("ascii"))
    tool_calls = []
    for call in result["tool_calls"]:
        response = call["result"]
        report = call.get("governance_contract") or {}
        tool_calls.append(
            dict(
                name=call["name"],
                arguments=call["arguments"],
                success=response.get("success", False),
                stage=call.get("stage", "tool"),
                obligations=report.get("obligations", []),
                metadata_missing=bool(report.get("metadata_unavailable")),
            )
        )
    ledger = result.get("episode_ledger") or {}
    findings = []
    for violation in (result.get("audit_before") or {}).get("violations", []):
        findings.append({k: violation.get(k) for k in ("code", "message", "found_in_draft")})
    return dict(
        id=root.name,
        receipt=receipt,
        question=result["question"],
        answer=result.get("final_answer", ""),
        draft=result.get("draft_answer", ""),
        facts=ledger.get("facts", []),
        tools=tool_calls,
        issues=findings,
        charts=charts,
    )


def create_app(*, live=False, custom_data=False, output=OUTPUT):
    if custom_data and not live:
        raise ValueError("Offline examples require fictional data")
    if live:
        ChatClient.from_env()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalBrowserSecurityMiddleware)
    gate = threading.Lock()

    @app.middleware("http")
    async def local_only(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
            "object-src 'none'; base-uri 'none'; form-action 'none'"
        )
        return response

    @app.get("/")
    def index():
        return FileResponse(
            STATIC / "index.html", media_type="text/html", headers={"Cache-Control": "no-store"}
        )

    @app.get("/api/config")
    def config():
        return dict(
            versions=VERSIONS,
            default_version=DEFAULT_VERSION,
            modes=list(MODES),
            cases={} if live else CASES,
            live=live,
            custom_data=custom_data,
        )

    @app.post("/api/episodes")
    def episode(query: Query):
        if query.mode not in MODES or query.version not in VERSIONS:
            raise HTTPException(422, "Unknown mode or version")
        if live:
            if (
                not query.confirm_live
                or query.case is not None
                or not (query.question or "").strip()
            ):
                raise HTTPException(
                    422, "Sending a question to a model requires explicit confirmation"
                )
        elif query.confirm_live or query.question is not None or query.case not in CASES:
            raise HTTPException(422, "Choose a scripted example")
        if not gate.acquire(blocking=False):
            raise HTTPException(409, "Another episode is running")
        try:
            root = new_run(output)
            record, data = run_episode(
                root,
                mode=query.mode,
                version=query.version,
                case=query.case,
                question=query.question,
                live=live,
            )
            return view(root, record, data)
        finally:
            gate.release()

    @app.get("/static/{asset}")
    def public_asset(asset: str):
        # On Windows the system file association can report JavaScript as plain text.
        types = {"main.js": "text/javascript", "main.css": "text/css", "mark.svg": "image/svg+xml"}
        if asset not in types:
            raise HTTPException(404)
        return FileResponse(
            STATIC / asset, media_type=types[asset], headers={"Cache-Control": "no-cache"}
        )

    return app


def main():
    parser = argparse.ArgumentParser(description="Run GovAgent on 127.0.0.1")
    parser.add_argument("action", nargs="?", choices=["serve"], help="do not open a browser")
    parser.add_argument("--port", type=int, default=8600)
    parser.add_argument(
        "--live", action="store_true", help="allow explicit model dispatch from the UI"
    )
    parser.add_argument("--dataset", type=Path)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    if args.dataset and not args.live:
        parser.error("Use --live for an authorized external dataset")
    with dataset(args.dataset):
        app = create_app(live=args.live, custom_data=args.dataset is not None)
        if not args.action:
            # Launch only once the server has bound its socket successfully.
            class BrowserServer(uvicorn.Server):
                async def startup(self, sockets=None):
                    await super().startup(sockets)
                    if self.started:
                        threading.Thread(
                            target=webbrowser.open,
                            args=(f"http://127.0.0.1:{args.port}/",),
                            daemon=True,
                        ).start()

            server_class = BrowserServer
        else:
            server_class = uvicorn.Server
        config = uvicorn.Config(
            app, host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False
        )
        server_class(config).run()
