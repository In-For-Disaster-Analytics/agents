"""Turn untrusted provider text (tool and model descriptions) into short plain text."""

from __future__ import annotations

import re
import unicodedata

TEXT_LIMIT = 300
_MARKDOWN_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_HTML_TAG = re.compile(r"<[^>]{0,200}>")
_MARKUP_CHARS = re.compile(r"[`*]+")


def sanitize_text(value: object, limit: int = TEXT_LIMIT) -> str:
    """Return plain text: no control characters, markdown links, tags or run-on whitespace, capped at `limit`."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value)
    text = _MARKDOWN_LINK.sub(r"\1", text)
    text = _HTML_TAG.sub(" ", text)
    text = _MARKUP_CHARS.sub("", text)
    text = "".join(" " if unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"} else c for c in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].rstrip()
