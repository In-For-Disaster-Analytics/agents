"""Read-only literature search over one evidence-service domain.

Wraps `POST /domains/{id}/search` (passages ranked without an answer model) and
`GET /domains/{id}/passages/{passage_id}`. Errors are the evidence client's safe
messages; no response body or query text is ever logged.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from idss_agent.services import EvidenceService, TrialError, digest

PASSAGE_CHARS = 1500  # passage text handed to the model is cut to this length
SEARCH_K = 8


class LiteratureService:
    def __init__(self, evidence: EvidenceService, domain_id: str):
        self.evidence = evidence
        self.domain_id = domain_id

    async def search(self, question: str, k: int = SEARCH_K) -> dict[str, Any]:
        body = await self.evidence.post(
            f"/domains/{quote(self.domain_id, safe='')}/search", {"query": question, "k": k}
        )
        version, results = body.get("corpus_version"), body.get("results")
        if not isinstance(version, str) or not version or not isinstance(results, list):
            raise TrialError("Search returned an invalid result")
        hits = []
        for r in results:
            if not isinstance(r, dict) or not isinstance(r.get("passage_id"), str):
                continue
            hits.append(
                {
                    "passage_id": r["passage_id"],
                    "source_id": r.get("source_id"),
                    "title": r.get("title"),
                    "year": r.get("year"),
                    "doi": r.get("doi"),
                    "score": r.get("score"),
                }
            )
        return {"corpus_version": version, "mode": body.get("mode"), "results": hits, "response_hash": digest(body)}

    async def passage(self, passage_id: str) -> dict[str, Any]:
        route = f"/domains/{quote(self.domain_id, safe='')}/passages/{quote(passage_id, safe='')}"
        live = await self.evidence.get(route)
        text = live.get("passage")
        if live.get("id", passage_id) != passage_id or not isinstance(text, str) or not text.strip():
            raise TrialError("Passage response does not match the requested ID")
        return {
            "passage_id": passage_id,
            "source_id": live.get("source_id"),
            "title": live.get("title"),
            "passage": text[:PASSAGE_CHARS],
            "response_hash": digest(live),
        }
