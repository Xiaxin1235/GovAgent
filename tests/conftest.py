"""The suite never uses a user's private overlay or model configuration."""

import socket

import pytest

from govagent.storage import dataset


@pytest.fixture(scope="session", autouse=True)
def demo_data():
    with dataset() as identity:
        yield identity


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    original = socket.socket.connect

    def guarded(sock, address):
        if not isinstance(address, tuple) or address[0] not in {"127.0.0.1", "::1"}:
            pytest.fail("External network access is forbidden during tests")
        return original(sock, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    for name in ("GOVAGENT_BASE_URL", "GOVAGENT_API_KEY", "GOVAGENT_MODEL"):
        monkeypatch.delenv(name, raising=False)
