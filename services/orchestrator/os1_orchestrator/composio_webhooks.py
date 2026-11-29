"""Composio webhook deliveries: signature verification and trigger-event normalization.

Composio signs every delivery Standard-Webhooks style: headers `webhook-id`, `webhook-timestamp` (unix
seconds) and `webhook-signature` = `v1,<base64 HMAC-SHA256>` over `{webhook-id}.{webhook-timestamp}.{raw body}`
with the subscription secret. Retries resend the same `webhook-id`.
https://docs.composio.dev/docs/setting-up-triggers/subscribing-to-events#verifying-signatures
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from collections.abc import Mapping
from typing import Any

TOLERANCE_S = 300  # Composio SDK default replay window
TRIGGER_MESSAGE = "composio.trigger.message"
_DETAIL_CHARS = 280


class InvalidSignature(Exception):
    pass


def verify(secret: str, headers: Mapping[str, str], body: bytes, *, now: float | None = None) -> str:
    """Return the delivery's `webhook-id`, or raise InvalidSignature."""
    msg_id = headers.get("webhook-id", "")
    timestamp = headers.get("webhook-timestamp", "")
    signatures = headers.get("webhook-signature", "")
    if not (msg_id and timestamp and signatures):
        raise InvalidSignature("missing webhook-id / webhook-timestamp / webhook-signature")
    try:
        sent = int(timestamp)
    except ValueError as exc:
        raise InvalidSignature("bad webhook-timestamp") from exc
    if abs((time.time() if now is None else now) - sent) > TOLERANCE_S:
        raise InvalidSignature("webhook-timestamp outside the replay window")
    digest = hmac.new(secret.encode(), f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode()
    # The header may carry several space-separated signatures (secret rotation).
    for candidate in signatures.split():
        version, _, value = candidate.partition(",")
        if version == "v1" and hmac.compare_digest(value, expected):
            return msg_id
    raise InvalidSignature("signature mismatch")


def trigger_event(payload: dict[str, Any]) -> dict[str, Any] | None:
    """A trigger delivery (V3, or legacy V2/V1) as the fields triage and the UI use; None for other
    project events (e.g. connection expiry), which arrive at the same URL."""
    if payload.get("type") == TRIGGER_MESSAGE:  # V3
        meta = payload.get("metadata") or {}
        slug, toolkit, data = str(meta.get("trigger_slug") or ""), str(meta.get("toolkit_slug") or ""), payload.get("data")
    elif "trigger_name" in payload:  # V1
        slug, toolkit, data = str(payload["trigger_name"]), "", payload.get("payload")
    elif isinstance(payload.get("data"), dict) and payload.get("type") and not str(payload["type"]).startswith("composio."):
        slug, toolkit, data = str(payload["type"]), "", payload["data"]  # V2
    else:
        return None
    data = data if isinstance(data, dict) else {}
    kind = _kind(slug, toolkit)
    return {
        "kind": kind,
        "title": _first(data, "subject", "summary", "event_summary") or kind,
        "sender": _first(data, "sender", "organizer_email", "creator_email", "attendee_email"),
        "summary": _detail(data),
        "toolkit": toolkit or slug.split("_", 1)[0].lower(),
        "trigger_slug": slug,
    }


def _kind(slug: str, toolkit: str) -> str:
    """GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER -> "Event starting soon"."""
    words = slug.upper()
    prefix = (toolkit or slug.split("_", 1)[0]).upper() + "_"
    words = words.removeprefix(prefix).removesuffix("_TRIGGER")
    return words.replace("_", " ").strip().capitalize() or "Incoming update"


def _first(data: Mapping[str, Any], *keys: str) -> str:
    return next((str(data[k]).strip() for k in keys if isinstance(data.get(k), str) and data[k].strip()), "")


def _detail(data: Mapping[str, Any]) -> str:
    preview = data.get("preview")
    text = (preview.get("body") if isinstance(preview, dict) else None) or _first(data, "message_text", "description")
    minutes = data.get("minutes_until_start")
    if isinstance(minutes, (int, float)):
        when = f"starts in {round(minutes)} min"
    else:
        when = f"at {data['start_time']}" if isinstance(data.get("start_time"), str) and data["start_time"] else ""
    rsvp = f"RSVP {data['response_status']}" if isinstance(data.get("response_status"), str) else ""
    snippet = " ".join(str(text or "").split())[:_DETAIL_CHARS]
    return " · ".join(p for p in (when, rsvp, snippet) if p)
