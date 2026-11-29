from __future__ import annotations

import importlib
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OS1_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("LIVEKIT_URL", "wss://example.livekit.cloud")
    monkeypatch.setenv("LIVEKIT_API_KEY", "devkey")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "devsecret-devsecret-devsecret-devsecret")
    monkeypatch.setenv("OS1_CLIENT_TOKEN", "test-token")
    monkeypatch.setenv("JEV_TRANSPORT", "mock")
    monkeypatch.setenv("HERMES_API_URL", "")
    import os1_orchestrator.app as app_module

    importlib.reload(app_module)
    return TestClient(app_module.app, headers={"Authorization": "Bearer test-token"})


def test_memory_ledger_and_two_step_forget(client):
    created = client.post(
        "/os1/memories",
        json={"category": "places", "summary": "Watched the sunset at Ocean Beach", "detail": "Cold wind, warm coffee"},
    ).json()
    assert created["id"].startswith("mem_")
    assert len(client.get("/os1/memories").json()["items"]) == 1

    # Unconfirmed forget opens a high-stakes read-back PendingAction
    step1 = client.post("/os1/memories/forget", json={"query": "Ocean Beach"}).json()
    assert step1["requires_confirmation"] is True
    pa = step1["pending_action"]
    assert pa["stakes"] == "forget"

    # Speaking "Yes, forget it" resolves the PendingAction via zero-LLM pill matcher and truly deletes it
    res = client.post("/os1/actions", json={"phrase": "Yes, forget it", "source": "voice"}).json()
    assert res["matched"] is True
    assert client.get("/os1/memories").json()["items"] == []


def test_generative_ui_canvas_validation_and_pill_match(client):
    resp = client.post(
        "/os1/canvas",
        json={
            "title": "Two ferries to Sausalito",
            "cards": [
                {
                    "kind": "ChoicePairCard",
                    "id": "ferry",
                    "prompt": "Which boat works better?",
                    "left": {"title": "10:30 AM", "detail": "Sunny deck", "speakablePhrase": "The 10:30"},
                    "right": {"title": "1:45 PM", "detail": "After lunch", "speakablePhrase": "The 1:45"},
                }
            ],
        },
    )
    assert resp.status_code == 200
    state = client.get("/os1/state").json()
    assert state["activeSurface"] == "made_just_now"
    assert "The 1:45" in state["visiblePhrases"]

    hit = client.post("/os1/actions", json={"phrase": "yeah, the 1:45", "source": "voice"}).json()
    assert hit["matched"] is True
    assert hit["target"] == "canvas"
    assert hit["phrase"] == "The 1:45"


def test_director_hysteresis_and_mood(client):
    # High-need turn opens surface immediately
    t1 = client.post("/os1/director/tick", json={"latest": "Can you show me my inbox?"}).json()
    assert t1["activeSurface"] == "inbox_cascade"
    assert t1["surfaceChanged"] is True

    # First low-need turn holds surface (anti-flicker hysteresis needs 2 consecutive low ticks)
    t2 = client.post("/os1/director/tick", json={"latest": "Hmm yeah I like rainy days"}).json()
    assert t2["activeSurface"] == "inbox_cascade"

    # Second consecutive low-need turn dismisses cleanly back to calm conversation
    t3 = client.post("/os1/director/tick", json={"latest": "Tell me a joke"}).json()
    assert t3["activeSurface"] == "conversation"


def test_inbox_scoring_trash_and_60s_undo(client):
    synced = client.post(
        "/os1/inbox/sync",
        json={
            "items": [
                {"sender": "Mom", "subject": "Dinner this Sunday?", "snippet": "Love to see you"},
                {"sender": "Deals Newsletter", "subject": "50% off sale — unsubscribe", "snippet": "Promo"},
            ]
        },
    ).json()
    assert synced["count"] == 2
    items = synced["items"]
    assert items[0]["keeper_score"] > items[1]["keeper_score"]

    # Switch to inbox and voice-archive #2
    client.post("/os1/actions", json={"target": "surface", "action": "inbox_cascade"})
    r = client.post("/os1/actions", json={"phrase": "archive number two", "source": "voice"}).json()
    assert r["matched"] is True
    assert len(client.get("/os1/inbox").json()["items"]) == 1

    # Say "undo that" within 60 seconds → restores #2
    u = client.post("/os1/actions", json={"phrase": "undo that", "source": "voice"}).json()
    assert u["matched"] is True
    assert len(client.get("/os1/inbox").json()["items"]) == 2


def _composio_delivery(secret: str, payload: dict, *, msg_id: str = "msg_1", sent: int | None = None) -> dict:
    import base64
    import hashlib
    import hmac
    import time

    body = json.dumps(payload).encode()
    ts = str(int(time.time()) if sent is None else sent)
    sig = base64.b64encode(hmac.new(secret.encode(), f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest())
    headers = {"Content-Type": "application/json", "webhook-id": msg_id, "webhook-timestamp": ts,
               "webhook-signature": f"v1,{sig.decode()}"}
    return {"content": body, "headers": headers}


GMAIL_FROM_MOM = {
    "id": "msg_1",
    "type": "composio.trigger.message",
    "timestamp": "2026-11-29T10:30:00Z",
    "metadata": {"trigger_slug": "GMAIL_NEW_GMAIL_MESSAGE", "toolkit_slug": "gmail", "trigger_id": "ti_1",
                 "connected_account_id": "ca_1", "auth_config_id": "ac_1", "log_id": "log_1", "user_id": "u"},
    "data": {"subject": "Urgent: call me", "sender": "Mom <mom@example.com>",
             "message_text": "Flight moved up 2 hours,\n\ncall when you can"},
}


def test_connectors_policies_and_webhook_triage(client, monkeypatch):
    updated = client.patch("/os1/connectors/gmail", json={"connected": True, "policy": "read_only"}).json()
    assert updated["connected"] is True
    assert updated["spoken_status"] == "Mail · read only"

    # Without COMPOSIO_WEBHOOK_SECRET, webhook MUST fail closed (503).
    monkeypatch.delenv("COMPOSIO_WEBHOOK_SECRET", raising=False)
    unsigned = {"content": json.dumps(GMAIL_FROM_MOM).encode(), "headers": {"Content-Type": "application/json"}}
    assert client.post("/os1/webhooks/composio", **unsigned).status_code == 503

    # Composio's signature (v1, base64 HMAC over id.timestamp.body): a high-urgency email opens "can I interrupt?".
    monkeypatch.setenv("COMPOSIO_WEBHOOK_SECRET", "whsec_test_123")
    wh = client.post("/os1/webhooks/composio", **_composio_delivery("whsec_test_123", GMAIL_FROM_MOM)).json()
    assert wh["urgency"] == "high"
    pa = client.get("/os1/state").json()["pendingAction"]
    assert pa is not None and "interrupt" in pa["title"].lower()
    assert pa["summaryLines"] == ["Urgent: call me", "Flight moved up 2 hours, call when you can"]

    # A retry of the same delivery is acknowledged but not triaged twice.
    again = client.post("/os1/webhooks/composio", **_composio_delivery("whsec_test_123", GMAIL_FROM_MOM)).json()
    assert again == {"ok": True, "duplicate": "msg_1"}


def test_composio_webhook_rejects_forged_stale_and_legacy_signatures(client, monkeypatch):
    import hashlib
    import hmac
    import time

    monkeypatch.setenv("COMPOSIO_WEBHOOK_SECRET", "whsec_test_123")
    url = "/os1/webhooks/composio"
    assert client.post(url, **_composio_delivery("wrong-secret", GMAIL_FROM_MOM)).status_code == 401
    stale = _composio_delivery("whsec_test_123", GMAIL_FROM_MOM, sent=int(time.time()) - 3600)
    assert client.post(url, **stale).status_code == 401
    body = json.dumps(GMAIL_FROM_MOM).encode()
    legacy = hmac.new(b"whsec_test_123", body, hashlib.sha256).hexdigest()
    assert client.post(url, content=body, headers={"x-composio-signature": f"sha256={legacy}"}).status_code == 401
    assert client.get("/os1/state").json()["pendingAction"] is None


def test_composio_non_trigger_events_are_acknowledged_and_ignored(client, monkeypatch):
    monkeypatch.setenv("COMPOSIO_WEBHOOK_SECRET", "whsec_test_123")
    expiry = {"id": "msg_2", "type": "composio.connected_account.expired", "data": {"id": "ca_1"}}
    resp = client.post("/os1/webhooks/composio", **_composio_delivery("whsec_test_123", expiry, msg_id="msg_2"))
    assert resp.json() == {"ok": True, "ignored": "composio.connected_account.expired"}


def test_calendar_starting_soon_is_high_urgency_without_jev(client, monkeypatch):
    monkeypatch.setenv("COMPOSIO_WEBHOOK_SECRET", "whsec_test_123")
    event = {
        "id": "msg_3",
        "type": "composio.trigger.message",
        "metadata": {"trigger_slug": "GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER", "toolkit_slug": "googlecalendar"},
        "data": {"summary": "Design review", "minutes_until_start": 8, "organizer_email": "lee@example.com"},
    }
    wh = client.post("/os1/webhooks/composio", **_composio_delivery("whsec_test_123", event, msg_id="msg_3")).json()
    assert wh["urgency"] == "high"
    assert client.get("/os1/state").json()["pendingAction"]["summaryLines"] == ["Design review", "starts in 8 min"]


def test_ws_events_and_cua_tunnel_revoke(client):
    with client.websocket_connect("/os1/events?token=test-token") as ws:
        snap = json.loads(ws.receive_text())
        assert snap["type"] == "snapshot"
        assert "connectors" in snap

    with client.websocket_connect("/os1/your-computer/tunnel?token=test-token") as cua_ws:
        assert client.get("/os1/your-computer/status").json()["connected"] is True
        rev = client.post("/os1/actions", json={"phrase": "let me drive", "source": "voice"}).json()
        assert rev["matched"] is True
        msg = json.loads(cua_ws.receive_text())
        assert msg["type"] == "revoke"
