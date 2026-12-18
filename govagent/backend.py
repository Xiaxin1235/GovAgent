"""Minimal OpenAI-compatible transport with redacted, append-only-in-memory receipts."""

from __future__ import annotations

import hashlib
import json
import os
import time
from urllib.parse import urlsplit

import httpx


class BackendTransportError(Exception):
    """The provider request or response could not be used. Never retry implicitly."""


class ChatClient:
    def __init__(self, *, responder=None, model="", endpoint="", key="", transport=None):
        self.dry_run_responder = responder
        self.model = "scripted" if responder else model
        self._key = key
        self._transport = transport
        self.reset_task_log()
        if responder is None:
            address = urlsplit(endpoint)
            local = address.hostname in {"127.0.0.1", "localhost", "::1"}
            if (
                not address.hostname
                or address.username
                or address.password
                or address.query
                or address.fragment
                or not (address.scheme == "https" or (local and address.scheme == "http"))
            ):
                raise ValueError("Use an HTTPS provider or a loopback endpoint")
            if not model.strip() or (not key.strip() and not local):
                raise ValueError("Configure GOVAGENT_MODEL and GOVAGENT_API_KEY for the provider")
            self.url = endpoint.rstrip("/") + "/chat/completions"

    @classmethod
    def from_env(cls):
        return cls(
            model=os.environ.get("GOVAGENT_MODEL", ""),
            key=os.environ.get("GOVAGENT_API_KEY", ""),
            endpoint=os.environ.get("GOVAGENT_BASE_URL", ""),
        )

    def reset_task_log(self):
        self.log = []

    def get_task_log(self):
        return [dict(row) for row in self.log]

    def summarize_task_calls(self):
        return {
            key: sum(row[key] for row in self.log) for key in ("prompt_tokens", "completion_tokens")
        } | {
            "api_call_count": len(self.log),
            "model": self.model,
        }

    def chat_completions(self, payload, *, stage):
        """Return the message and a receipt. Do not persist headers, raw prompts or secrets."""
        request = {**payload, "model": self.model, "stream": False}
        encoded = json.dumps(request, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
        receipt = dict(
            stage=stage,
            request_sha256=hashlib.sha256(encoded).hexdigest(),
            http_status=None,
            finish_reason=None,
            prompt_tokens=0,
            completion_tokens=0,
        )
        self.log.append(receipt)
        start = time.monotonic()
        try:
            if self.dry_run_responder is not None:
                data = self.dry_run_responder(payload, stage)
            else:
                headers = {"Content-Type": "application/json"}
                if self._key:
                    headers["Authorization"] = "Bearer " + self._key
                # Never follow a redirect with model inputs. A timeout is an uncertain dispatch.
                with httpx.Client(
                    transport=self._transport,
                    timeout=120.0,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    resp = client.post(self.url, content=encoded, headers=headers)
                    receipt["http_status"] = resp.status_code
                    resp.raise_for_status()
                    data = resp.json()
            # A partially decoded provider message must not reach the tool layer or break receipts.
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
            choice = data["choices"][0]
            message = choice["message"]
            if not isinstance(message, dict) or (
                message.get("content") is not None and not isinstance(message["content"], str)
            ):
                raise ValueError("Invalid assistant response")
            if message.get("tool_calls") is not None and not isinstance(
                message["tool_calls"], list
            ):
                raise ValueError("Invalid tool calls")
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                    raise ValueError("Malformed tool call")
                if not isinstance(call["function"].get("arguments"), (str, dict)):
                    raise ValueError("Malformed tool arguments")
                if not isinstance(call["function"]["name"], str):
                    raise ValueError("Malformed function name")
            receipt["finish_reason"] = choice.get("finish_reason")
            usage = data.get("usage") or {}
            for name in ("prompt_tokens", "completion_tokens"):
                receipt[name] = int(usage.get(name) or 0)
            return data, dict(receipt)
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
        ) as error:
            if self.dry_run_responder is not None:
                raise
            code = receipt["http_status"]
            kind = "provider response" if code is not None else "transport"
            raise BackendTransportError(f"{kind} failed ({code or type(error).__name__})") from None
        finally:
            receipt["elapsed_ms"] = round(1000 * (time.monotonic() - start), 2)
