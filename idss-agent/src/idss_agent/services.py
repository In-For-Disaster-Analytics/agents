"""Fixed, read-only DSO adapters for the M1a trial."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import time
from pathlib import Path
from typing import Any

import httpx

EVIDENCE_ORIGIN = "https://dsskagapi.pods.portals.tapis.io"
CKAN_ORIGIN = "https://ckan.tacc.utexas.edu"
TEJAS_ORIGIN = "https://ai.tejas.tacc.utexas.edu"
TOPICS = {"groundwater-subsidence": "subsidence", "vector-borne-disease": "vector borne disease"}
DOMAIN_IDS = {"groundwater-subsidence": "groundwater-subsidence", "vector-borne-disease": "vbd"}


class TrialError(RuntimeError):
    """A safe-to-print trial failure with no remote response body or credentials."""


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def checked_token(path: Path) -> tuple[str, dict[str, Any]]:
    """Read a one-use JWT without trusting its claims as proof of identity."""
    if path.parent.is_symlink():
        raise TrialError("Token directory must not be a symlink")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise TrialError("Token file must be a regular 0600 file, not a symlink")
    if stat.S_IMODE(path.parent.stat().st_mode) != 0o700:
        raise TrialError("Token directory must have mode 0700")
    token = path.read_text().strip()
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        expiry = claims["exp"]
    except (IndexError, KeyError, ValueError, TypeError):
        raise TrialError("Token file does not contain a valid JWT payload") from None
    if not isinstance(expiry, (int, float)) or expiry <= time.time() + 120:
        raise TrialError("Tapis token is expired or expires within two minutes")
    return token, claims


def validate_tejas_env() -> str:
    base = os.environ.get("OPENAI_BASE_URL", "").rstrip("/")
    if base not in {TEJAS_ORIGIN, TEJAS_ORIGIN + "/v1"}:
        raise TrialError("OPENAI_BASE_URL must be the approved Tejas origin, optionally with /v1")
    if not os.environ.get("OPENAI_API_KEY", "").strip():
        raise TrialError("OPENAI_API_KEY is missing")
    return base + ("" if base.endswith("/v1") else "/v1")


def corpus_candidates(corpus_root: Path, name: str) -> tuple[list[dict[str, str]], str]:
    path = corpus_root / "domains" / name / "corpus.json"
    data = json.loads(path.read_text())
    if data.get("synthetic") is not True:
        raise TrialError("Trial corpus must be explicitly synthetic")
    sources = {s["id"]: s for s in data["sources"]}
    candidates = [
        {"id": e["id"], "source_id": e["source_id"], "title": sources[e["source_id"]]["title"]}
        for e in data["evidence"]
        if e.get("review_status") == "reviewed"
    ][:3]
    if not candidates:
        raise TrialError("No reviewed candidate IDs in local synthetic corpus")
    return candidates, hashlib.sha256(path.read_bytes()).hexdigest()


SEARCH_TIMEOUT = 60  # seconds; search embeds the query and reranks 64 candidates (14-17 s on 36k passages, 2026-12-10)


class EvidenceService:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self.client = httpx.AsyncClient(
            base_url=EVIDENCE_ORIGIN,
            headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
            timeout=15,
            follow_redirects=False,
            transport=transport,
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def get(self, route: str) -> dict[str, Any]:
        try:
            response = await self.client.get(route)
        except httpx.HTTPError:
            raise TrialError("Evidence service unavailable") from None
        return self._checked(response)

    async def post(self, route: str, body: dict[str, Any]) -> dict[str, Any]:
        """One read-only POST (the search route); the same safe errors as `get`, never a response body."""
        try:
            response = await self.client.post(route, json=body, timeout=SEARCH_TIMEOUT)
        except httpx.HTTPError:
            raise TrialError("Evidence service unavailable") from None
        return self._checked(response)

    @staticmethod
    def _checked(response: httpx.Response) -> dict[str, Any]:
        if response.status_code in {401, 403}:
            raise TrialError("Evidence access unauthorized")
        if response.status_code == 404:
            raise TrialError("Evidence record not found")
        if response.status_code == 429:
            raise TrialError("Evidence daily limit reached")
        if response.status_code != 200 or response.is_redirect:
            raise TrialError("Evidence service returned an unexpected status")
        try:
            body = response.json()
        except ValueError:
            raise TrialError("Evidence service returned invalid JSON") from None
        if not isinstance(body, dict):
            raise TrialError("Evidence service returned an invalid record")
        return body

    async def preflight(
        self, corpus_root: Path, claims: dict[str, Any]
    ) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
        me = await self.get("/me")
        if not me.get("username") or me["username"] != claims.get("tapis/username"):
            raise TrialError("Signed-in identity does not match the token")
        domains = (await self.get("/domains")).get("domains", [])
        for local_name, domain_id in DOMAIN_IDS.items():
            visible = next(
                (
                    d
                    for d in domains
                    if d.get("id") == domain_id
                    and (d.get("status") == "published" or domain_id == "vbd" and d.get("status") == "draft")
                ),
                None,
            )
            if visible is None:
                continue
            candidates, corpus_hash = corpus_candidates(corpus_root, local_name)
            sources = (await self.get(f"/domains/{domain_id}/sources")).get("sources", [])
            source_map = {s.get("id"): s for s in sources}
            if any(source_map.get(c["source_id"], {}).get("title") != c["title"] for c in candidates):
                continue
            passages = []
            for c in candidates:
                live = await self.get(f"/domains/{domain_id}/passages/{c['id']}")
                if (
                    live.get("id") != c["id"]
                    or live.get("source_id") != c["source_id"]
                    or live.get("title") != c["title"]
                ):
                    raise TrialError("Candidate passage does not match the local source and ID")
                if not isinstance(live.get("passage"), str) or not live["passage"].strip():
                    raise TrialError("Candidate passage is empty")
                passages.append(
                    {
                        "id": c["id"],
                        "source_id": c["source_id"],
                        "title": c["title"],
                        "passage": live["passage"],
                        "response_hash": digest(live),
                    }
                )
            return (
                domain_id,
                passages,
                {
                    "corpus_hash": corpus_hash,
                    "domain_status": visible["status"],
                    "project_id": visible["project_id"],
                    "username": me["username"],
                    "local_domain": local_name,
                },
            )
        raise TrialError("No published visible domain matches the local synthetic candidate IDs")


class CatalogService:
    """Call exactly one public CKAN Action API route with a runner-selected query."""

    def __init__(self, query: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self.query = query
        self.transport = transport

    async def search(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                base_url=CKAN_ORIGIN, timeout=20, follow_redirects=False, transport=self.transport
            ) as client:
                response = await client.get("/api/3/action/package_search", params={"q": self.query, "rows": 5})
        except httpx.HTTPError:
            raise TrialError("Public CKAN search unavailable") from None
        if response.status_code in {401, 403}:
            raise TrialError("Public CKAN search unauthorized")
        if response.status_code != 200 or response.is_redirect:
            raise TrialError("Public CKAN search unavailable")
        try:
            body = response.json()
        except ValueError:
            raise TrialError("Public CKAN returned invalid JSON") from None
        if not isinstance(body, dict) or body.get("success") is not True or not isinstance(body.get("result"), dict):
            raise TrialError("Public CKAN returned an invalid search result")
        raw = body["result"]
        hits = raw.get("results", [])
        if not isinstance(hits, list):
            raise TrialError("Public CKAN returned an invalid hit list")
        items = []
        for hit in hits[:5]:
            if not isinstance(hit, dict) or hit.get("private") is True:
                continue
            items.append(
                {
                    "id": hit.get("id"),
                    "title": hit.get("title"),
                    "name": hit.get("name"),
                    "type": hit.get("type") or hit.get("dataset_type"),
                    "private": hit.get("private"),
                    "resources": [
                        {"id": r.get("id"), "name": r.get("name"), "format": r.get("format")}
                        for r in hit.get("resources", [])[:10]
                        if isinstance(r, dict)
                    ],
                }
            )
        return {"query": self.query, "items": items, "response_hash": digest(raw)}
