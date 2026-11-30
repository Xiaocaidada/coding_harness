"""Redact likely secrets before trace events or blobs are written."""

from __future__ import annotations

import re
from hashlib import sha256
from typing import Any

REDACTED_PREFIX = "«redacted:sha256:"

_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"(?i)(\bBearer\s+)([A-Za-z0-9._\-]{8,})"),
    re.compile(
        r"(?i)(\b[A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|AUTH_TOKEN)"
        r"\s*[=:]\s*)(['\"]?)([^\s'\"]{6,})\2"
    ),
    re.compile(r"(?i)(\bAuthorization\s*[:=]\s*)([^\s]+)"),
)


def _marker(value: str) -> str:
    digest = sha256(value.encode("utf-8")).hexdigest()
    return f"{REDACTED_PREFIX}{digest}»"


def redact_text(text: str) -> str:
    if not text:
        return text
    for pattern in _PATTERNS:
        if pattern.groups == 0:
            text = pattern.sub(lambda match: _marker(match.group(0)), text)
        elif pattern.groups == 2:
            text = pattern.sub(
                lambda match: match.group(1) + _marker(match.group(2)),
                text,
            )
        elif pattern.groups == 3:
            text = pattern.sub(
                lambda match: (
                    match.group(1)
                    + match.group(2)
                    + _marker(match.group(3))
                    + match.group(2)
                ),
                text,
            )
    return text


def redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    return value