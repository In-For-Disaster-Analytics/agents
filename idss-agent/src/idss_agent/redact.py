"""Remove credentials from anything that reaches a model or the disk."""

from __future__ import annotations

import re
from typing import Any

PLACEHOLDER = "[redacted]"
JWT_PATTERN = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
HEADER_PATTERN = re.compile(r"(?i)\b(authorization|x-tapis-token)\s*[:=]\s*(?:bearer\s+)?\S+")


def redact_text(text: str, token: str | None = None) -> str:
    """Remove the known token string, JWT-shaped strings and bearer or token headers."""
    if token:
        text = text.replace(token, PLACEHOLDER)
    text = HEADER_PATTERN.sub(lambda m: m.group(1) + ": " + PLACEHOLDER, text)
    text = BEARER_PATTERN.sub("Bearer " + PLACEHOLDER, text)
    return JWT_PATTERN.sub(PLACEHOLDER, text)


def redact(value: Any, token: str | None = None) -> Any:
    """Redact every string inside a result, error, trace, plan or query log (dict keys included)."""
    if isinstance(value, str):
        return redact_text(value, token)
    if isinstance(value, dict):
        return {redact(k, token) if isinstance(k, str) else k: redact(v, token) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v, token) for v in value]
    return value


def credential_findings(text: str, secrets: list[str] | None = None) -> list[str]:
    """Name each kind of credential-shaped content found in `text` (never the content itself)."""
    found = []
    if JWT_PATTERN.search(text):
        found.append("JWT-shaped string")
    if BEARER_PATTERN.search(text) or HEADER_PATTERN.search(text):
        found.append("bearer or token header")
    if any(secret and secret in text for secret in secrets or []):
        found.append("environment value")
    return found
