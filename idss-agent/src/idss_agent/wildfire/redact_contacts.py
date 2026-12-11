"""Remove contact details (phone, email, street address, zip) from public-meeting transcripts.

The meetings were public and posted by their governments, so names are kept (decision 2026-12-10).
Contact details add nothing to the analysis and are removed on this machine, with no language model.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping

VERSION = 1
PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), "[email]"),
    ("phone", re.compile(r"(?:\(\d{3}\)\s*|\b\d{3}[-. ])\d{3}[-. ]\d{4}\b"), "[phone]"),
    (
        "address",
        re.compile(
            r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}"
            r"(?:Street|St|Road|Rd|Drive|Dr|Lane|Ln|Court|Ct|Circle|Cir|Avenue|Ave|Way|Place|Pl|Boulevard|Blvd"
            r"|Trail|Parkway)\b\.?"
        ),
        "[address]",
    ),
    ("zip", re.compile(r"\b80\d{3}\b"), "[zip]"),  # Colorado zip codes
)


def redact_text(text: str) -> tuple[str, Counter[str]]:
    counts: Counter[str] = Counter()
    for kind, pattern, label in PATTERNS:
        text, n = pattern.subn(label, text)
        counts[kind] += n
    return text, counts


def redact_transcript(transcript: Mapping[str, object]) -> tuple[dict[str, object], Counter[str]]:
    """Same shape as the transcription output, minus the local source path, plus a redaction record."""
    text, counts = redact_text(str(transcript.get("text", "")))
    chunks = []
    for chunk in transcript.get("chunks", []) or []:
        piece, _ = redact_text(str(chunk.get("text", "")))
        chunks.append({"timestamp": chunk.get("timestamp"), "text": piece})
    out = {
        "text": text,
        "chunks": chunks,
        "speakers": transcript.get("speakers", []),
        "duration_s": transcript.get("duration_s"),
        "model": transcript.get("model"),
        "redaction": {"version": VERSION, "removed": sorted(k for k, _, _ in PATTERNS), "counts": dict(counts)},
    }
    return out, counts
