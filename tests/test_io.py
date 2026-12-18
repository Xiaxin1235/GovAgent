"""No provider account is used. Live transport tests use a loopback HTTP fixture."""

import asyncio
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from govagent import __main__ as cli
from govagent.backend import ChatClient
from govagent.examples import CASES, demo_client, reply
from govagent.experiment import new_run, run_episode
from govagent.web import create_app
from packages.core.local_browser_security import SESSION_PATH, TOKEN_HEADER


def env(monkeypatch, url="https://unit.invalid/v1"):
    monkeypatch.setenv("GOVAGENT_BASE_URL", url)
    monkeypatch.setenv("GOVAGENT_MODEL", "local-test")
    monkeypatch.setenv("GOVAGENT_API_KEY", "fictional-token")


@pytest.mark.parametrize(
    "url",
    [
        "http://unit.invalid/v1",
        "https://user:passwd@localhost/v1",
        "https://unit.invalid/v1?key=value",
        "https://unit.invalid/v1#fragment",
        "",
    ],
)
def test_provider_configuration(url, monkeypatch):
    env(monkeypatch, url)
    with pytest.raises(ValueError):
        ChatClient.from_env()


def test_explicit_dispatch(monkeypatch):
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["ask", "hello"])
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["batch", "bank.jsonl"])
    with pytest.raises(ValueError):
        ChatClient.from_env()
    env(monkeypatch)
    monkeypatch.delenv("GOVAGENT_API_KEY")
    with pytest.raises(ValueError):
        ChatClient.from_env()
    monkeypatch.setenv("GOVAGENT_BASE_URL", "http://127.0.0.1:9900/v1")
    assert ChatClient.from_env().url.endswith("/v1/chat/completions")


@pytest.mark.parametrize(
    "fault,uncertain",
    [
        (401, False),
        (408, True),
        (429, False),
        (500, True),
        (307, True),
        ("timeout", True),
        ("garbled", True),
        ("bad_call", True),
    ],
)
def test_failures_no_retry_no_secret(tmp_path, monkeypatch, fault, uncertain):
    seen = []

    def respond(req):
        seen.append(req)
        if fault == "timeout":
            raise httpx.ReadTimeout("private request detail", request=req)
        if fault == "garbled":
            return httpx.Response(200, content=b"private request detail")
        if fault == "bad_call":
            return httpx.Response(200, json=reply("", [{"function": {}}]))
        return httpx.Response(
            fault, text="private request detail", headers={"location": "https://unit.invalid/other"}
        )

    client = ChatClient(
        model="local-test",
        key="fictional-token",
        endpoint="https://unit.invalid/v1",
        transport=httpx.MockTransport(respond),
    )
    monkeypatch.setattr(ChatClient, "from_env", lambda: client)
    rec, result = run_episode(tmp_path, live=True, question="示例问题")
    assert rec["status"] == "NE" and rec["transport_uncertain"] is uncertain
    assert rec["api_calls"] == len(seen) == 1
    assert seen[0].headers["Authorization"] == "Bearer fictional-token"
    assert result["terminal_state"] == "transport_error"
    for file in tmp_path.rglob("*"):
        if file.is_file():
            body = file.read_bytes()
            assert b"fictional-token" not in body and b"private request detail" not in body


def test_batch_stops_before_second_question_on_uncertain_dispatch(tmp_path, monkeypatch):
    def timeout(req):
        raise httpx.ReadTimeout("timeout", request=req)

    client = ChatClient(
        model="stub",
        key="none",
        endpoint="https://unit.invalid/v1",
        transport=httpx.MockTransport(timeout),
    )
    monkeypatch.setattr(ChatClient, "from_env", lambda: client)
    monkeypatch.setattr(cli, "new_run", lambda: new_run(tmp_path))
    path = tmp_path / "bank.jsonl"
    path.write_text('{"id":"one","question":"Q1"}\n{"id":"two","question":"Q2"}', encoding="utf-8")
    opts = cli.parser().parse_args(["batch", str(path), "--live", "--repeat", "3", "--all-modes"])
    assert cli.run(opts) == 1
    state = json.loads(next(tmp_path.rglob("run.json")).read_bytes())
    assert state["planned"] == 24 and len(state["episodes"]) == 1 and state["state"] == "stopped"
    assert state["episodes"][0]["transport_uncertain"] and state["episodes"][0]["id"] == "one"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        '{"id":"a","question":"q","answer":2}',
        '{"id":"../out","question":"q"}',
        '{"id":"a","question":"q"}\n{"id":"A","question":"q"}',
        '{"id":"aux","question":"q"}',
        '{"id":"a","question":"   "}',
        '{"id":"a","question":true}',
        "[]",
    ],
)
def test_bank_rejects_non_questions(tmp_path, bad):
    p = tmp_path / "bad.jsonl"
    p.write_text(bad, encoding="utf-8")
    with pytest.raises(ValueError):
        cli.load_bank(p)


def test_in_process_live_http_roundtrip(tmp_path, monkeypatch):
    seen = []
    scripted = demo_client("small").dry_run_responder

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers["Authorization"], request))
            stage = "governance_revision" if len(seen) == 3 else "agent"
            message = scripted(request, stage)
            message["usage"] = dict(prompt_tokens=5, completion_tokens=2)
            body = json.dumps(message, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env(monkeypatch, f"http://127.0.0.1:{server.server_port}/v1/")
            monkeypatch.setattr(cli, "new_run", lambda: new_run(tmp_path))
            assert cli.run(cli.parser().parse_args(["ask", CASES["small"][1], "--live"])) == 0
        finally:
            server.shutdown()
            thread.join(timeout=5)
    run = json.loads(next(tmp_path.rglob("run.json")).read_bytes())
    rec = run["episodes"][0]
    assert run["state"] == "completed" and rec["execution"] == "live" and rec["audit_final"]
    assert len(seen) == rec["api_calls"] == 3 and rec["tokens_in"] == 15 and rec["tokens_out"] == 6
    for path, auth, request in seen:
        assert path == "/v1/chat/completions" and auth == "Bearer fictional-token"
        assert request["model"] == "local-test" and request["stream"] is False
        assert "fictional-token" not in json.dumps(request)
    assert "57.0" in seen[1][2]["messages"][-1]["content"]


ORIGIN = "http://127.0.0.1:8600"


@contextmanager
def browser(app):
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50123))
    client = httpx.AsyncClient(base_url=ORIGIN, transport=transport)
    with asyncio.Runner() as loop:

        class Browser:
            def get(self, url, **kwargs):
                return loop.run(client.get(url, **kwargs))

            def post(self, url, **kwargs):
                return loop.run(client.post(url, **kwargs))

        try:
            yield Browser()
        finally:
            loop.run(client.aclose())


def login(client):
    session = client.get(SESSION_PATH)
    assert session.status_code == 200
    return {"origin": ORIGIN, TOKEN_HEADER: session.json()["csrf_token"]}


def test_browser_boundaries_and_offline_view(tmp_path):
    with browser(create_app(output=tmp_path)) as client:
        assert client.get("/").status_code == 200
        assert "text/javascript" in client.get("/static/main.js").headers["content-type"]
        assert client.get("/static/unknown.txt").status_code == 404
        assert client.get("/api/config").status_code == 403
        headers = login(client)
        result = client.get("/api/config", headers=headers)
        assert result.json()["live"] is False
        assert result.headers["cache-control"] == "no-store"
        assert (
            client.post(
                "/api/episodes",
                json={"case": "small"},
                headers={**headers, "origin": "https://unit.invalid"},
            ).status_code
            == 403
        )
        for payload in [
            {"case": "small", "confirm_live": True},
            {"question": "custom"},
            {"case": "missing"},
            {"case": "small", "key": "unexpected"},
            {"case": "small", "version": "0"},
        ]:
            assert client.post("/api/episodes", headers=headers, json=payload).status_code == 422
        assert not list(tmp_path.iterdir())
        r = client.post("/api/episodes", headers=headers, json={"case": "small"})
        assert r.status_code == 200 and r.json()["receipt"]["audit_final"]
        assert len(r.json()["issues"]) == 2 and r.json()["facts"]
        assert str(tmp_path) not in str(r.json())


def test_live_ui_requires_confirmation(tmp_path, monkeypatch):
    env(monkeypatch, "http://127.0.0.1:9900/v1")
    with browser(create_app(live=True, output=tmp_path)) as client:
        headers = login(client)
        cfg = client.get("/api/config", headers=headers)
        assert cfg.json()["live"] and not cfg.json()["cases"]
        assert "fictional-token" not in cfg.text
        for payload in [
            {"question": "自定义问题"},
            {"case": "small", "confirm_live": True},
            {"confirm_live": True, "question": " "},
        ]:
            assert client.post("/api/episodes", headers=headers, json=payload).status_code == 422
        assert not list(Path(tmp_path).iterdir())
