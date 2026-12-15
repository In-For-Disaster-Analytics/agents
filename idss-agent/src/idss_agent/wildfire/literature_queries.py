"""The agent drafts literature queries from a phase's information needs (needs-driven corpus building).

Part 1 says what the community is asking about; the papers say which analyses answer it. So the needs decide which
literature to collect. The agent sees, with no transcript text:
- the phase's information needs (ID and label, from the approved phase summary),
- the approved lexicon's groups and terms.
It returns 2-3 search queries per need, aimed at methods (estimation, assessment, modeling, survey) rather than
the event. Code enforces the rules that matter and records every rejection; a person reviews the query file and the
candidate list before anything is downloaded.

The output has the shape of scientific-dss-kag's experiments/wildfire/queries.json, with a `theme` per query (the
need label) that the screening step uses instead of the query text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

MAX_PER_NEED = 3
MIN_WORDS, MAX_WORDS = 4, 12
_WORD = re.compile(r"[A-Za-z0-9'-]+")
# Place and event words that would pull papers about this fire, or tie a query to one community.
# Every query must say what kind of event it is about, or it pulls general papers ("survey housing demand").
_DISASTER = re.compile(
    r"\b(wildfires?|fires?|post-fire|burn(ed|t)?|disasters?|post-disaster|floods?|hurricanes?|earthquakes?)\b"
)
_BANNED = re.compile(r"\b(marshall|boulder|superior|louisville|colorado)\b", re.I)


def query_messages(summary: Mapping[str, Any], lexicon: Mapping[str, Any], need_ids: Sequence[str]) -> list[dict]:
    needs = [n for n in summary["information_needs"] if n["id"] in set(need_ids)]
    groups = "\n".join(f"- {g['name']}: {', '.join(g['terms'])}" for g in lexicon["groups"])
    listing = "\n".join(f"- {n['id']}: {n['label']}" for n in needs)
    system = (
        "You help build a library of peer-reviewed research for a community recovering from a wildfire that "
        "destroyed homes. For each information need, write 2 or 3 search queries for a scholarly database "
        "(OpenAlex). Each query should find papers that estimate, assess, model, survey or measure something "
        "that answers the need, after a wildfire or a similar disaster (flood, hurricane, earthquake). "
        "Rules: plain lowercase words, 4 to 10 words each; every query must name the event type (wildfire, "
        "fire, disaster, flood, hurricane or earthquake); no place names, no names of fires or people; "
        "prefer method words (estimate, assessment, model, survey, prediction, analysis). "
        'Good: "estimating structure debris volume after wildfire". Too vague: "assess debris removal". '
        'Reply with only JSON: {"<need id>": ["query", ...], ...}'
    )
    user = (
        f"Phase: {summary.get('phase', '')}\n\nInformation needs:\n{listing}\n\n"
        f"Terms the community used, by group (for vocabulary only):\n{groups}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def parse_queries(reply: str) -> dict[str, list[str]]:
    """{need id: [query, ...]} from the reply; an unreadable reply gives {}."""
    text = re.sub(r"^```(?:json)?|```$", "", reply.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start : end + 1]) if 0 <= start < end else {}
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): [str(q) for q in v] for k, v in data.items() if isinstance(v, list)}


def enforce(drafted: Mapping[str, list[str]], need_ids: Sequence[str]) -> tuple[dict[str, list[str]], list[dict]]:
    """Keep at most MAX_PER_NEED clean queries per requested need; return (kept, rejected with reasons)."""
    kept: dict[str, list[str]] = {}
    rejected: list[dict] = []
    seen: set[str] = set()
    for need, queries in drafted.items():
        if need not in need_ids:
            rejected += [{"need": need, "query": q, "reason": "not a requested need"} for q in queries]
            continue
        for raw in queries:
            query = " ".join(raw.split()).lower()
            words = _WORD.findall(query)
            reason = (
                "names a place or this fire"
                if _BANNED.search(query)
                else "too short"
                if len(words) < MIN_WORDS
                else "no event type"
                if not _DISASTER.search(query)
                else "too long"
                if len(words) > MAX_WORDS
                else "duplicate"
                if query in seen
                else "over the per-need limit"
                if len(kept.get(need, [])) >= MAX_PER_NEED
                else ""
            )
            if reason:
                rejected.append({"need": need, "query": query, "reason": reason})
                continue
            seen.add(query)
            kept.setdefault(need, []).append(query)
    return kept, rejected


def query_file(
    kept: Mapping[str, list[str]], summary: Mapping[str, Any], *, model: str, prompt_hash: str, per_query: int = 20
) -> dict[str, Any]:
    """The queries.json shape the scientific-dss-kag seed and screen scripts read."""
    labels = {n["id"]: n["label"] for n in summary["information_needs"]}
    phase = summary.get("phase", "")
    return {
        "version": 2,
        "created": datetime.now(UTC).date().isoformat(),
        "status": "draft for the user's review",
        "source": f"agent-drafted ({model}) from the {phase} information needs and the approved lexicon",
        "prompt_hash": prompt_hash,
        "filters": {"types": ["article", "review"], "has_abstract": True, "language": "en", "per_query": per_query},
        "queries": [
            {
                "id": f"{need}-{i}",
                "query": q,
                "theme": labels[need],
                "need": need,
                "phases": [phase],
                "from": f"agent, need {need}",
            }
            for need, queries in kept.items()
            for i, q in enumerate(queries, 1)
        ],
    }
