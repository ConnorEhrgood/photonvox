"""Sending email through Postmark (ARCHITECTURE §14; Photon is on the paid tier). One function, so tests and staging can swap it.

Alert email (app/alerts.py, the monitor's outbox, the worker's watchdog) goes through `alert`, on its own message stream (ALERT_MAIL_STREAM,
the house pattern: photonguard's ALERT_EMAIL_STREAM), so a burst of alerts never costs other mail its reputation. In development
MAIL_SINK=file:<folder> writes every email to a file there instead (production refuses it: config.production_safe)."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import httpx

from app.config import settings

Sender = Callable[[str, str, str], Optional[str]]


def _sink(to: str, subject: str, body: str, stream: str) -> str:
    """MAIL_SINK=file:<folder>: the email as a file there (development, staging's S5); its name is the reference."""
    folder = Path(settings.mail_sink[len("file:"):])
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}.eml"
    (folder / name).write_text(f"To: {to}\nSubject: {subject}\nX-PM-Message-Stream: {stream}\n\n{body}", encoding="utf-8")
    return f"file:{name}"


def send(to: str, subject: str, body: str, stream: str = "outbound") -> Optional[str]:
    """Send a plain-text email; returns Postmark's message id, or None when no token is configured (nothing sent)."""
    if settings.mail_sink.startswith("file:"):
        return _sink(to, subject, body, stream)
    if not settings.postmark_token:
        return None
    r = httpx.post("https://api.postmarkapp.com/email", timeout=15, headers={"X-Postmark-Server-Token": settings.postmark_token,
                   "Accept": "application/json"}, json={"From": settings.mail_from, "To": to, "Subject": _line(subject), "TextBody": body,
                                                         "MessageStream": stream, "TrackOpens": False, "TrackLinks": "None"})
    r.raise_for_status()
    return r.json().get("MessageID")


def alert(to: str, subject: str, body: str) -> Optional[str]:
    """An alert email, on the alert stream."""
    return send(to, subject, body, stream=settings.alert_mail_stream or "outbound")


def _line(text: str) -> str:
    """One line: a subject never carries a line break or a control character."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()
