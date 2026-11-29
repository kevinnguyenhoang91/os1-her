"""The live3 brain server is reachable from the internet (Fish only calls public HTTPS), so it must fail closed."""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def brain_app(monkeypatch):
    def load(brain_token: str, client_token: str) -> TestClient:
        monkeypatch.setenv("OS1_BRAIN_BACKEND", "claude-code")  # no Anthropic client needed at import
        monkeypatch.setenv("OS1_BRAIN_TOKEN", brain_token)
        monkeypatch.setenv("OS1_CLIENT_TOKEN", client_token)
        import os1_voice.brain_server as module

        importlib.reload(module)
        return TestClient(module.app)

    return load


def test_brain_server_fails_closed_without_tokens(brain_app):
    client = brain_app("", "")
    assert client.post("/v1/chat/completions", json={"messages": []}).status_code == 503
    assert client.get("/os1/sessions/s1/poll").status_code == 503
    assert client.get("/os1/sessions/s1/events").status_code == 503


def test_brain_server_checks_each_token(brain_app):
    client = brain_app("brain-token", "client-token")
    wrong = {"Authorization": "Bearer client-token"}
    assert client.post("/v1/chat/completions", json={"messages": []}, headers=wrong).status_code == 401
    assert client.get("/os1/sessions/s1/poll", headers={"Authorization": "Bearer brain-token"}).status_code == 401
    assert client.get("/os1/sessions/s1/poll", headers={"Authorization": "Bearer client-token"}).status_code == 200
