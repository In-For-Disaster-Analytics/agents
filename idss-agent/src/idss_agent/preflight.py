"""Deterministic, network-free model preflight for both agent arms."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr

from idss_agent.agents import run_case, tools_allowed
from idss_agent.services import digest


class StubModel(BaseChatModel):
    _bound_names: list[str] = PrivateAttr(default_factory=list)
    _audit: Any = PrivateAttr(default=None)

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(self, tools, **kwargs):
        self._bound_names = [getattr(t, "name", None) or t.get("name") for t in tools]
        if self._audit is None:
            raise RuntimeError("Stub model audit was not configured")
        self._audit.seen_tool_sets.append(sorted(self._bound_names))
        if not tools_allowed(self._audit, frozenset(self._bound_names)):
            raise RuntimeError(f"Stub model saw unexpected tools: {self._bound_names}")
        return self

    def set_audit(self, audit):
        self._audit = audit

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        seen = [m for m in messages if isinstance(m, ToolMessage)]
        if not seen:
            prompt = str(messages[-1].content)
            match = re.search(r"ev-[a-z0-9-]+", prompt)
            evidence_id = match.group(0) if match else "invalid"
            message = AIMessage(
                content="",
                tool_calls=[
                    {"name": "get_evidence", "args": {"evidence_id": evidence_id}, "id": "evidence-1"},
                    {"name": "discover_data", "args": {}, "id": "catalog-1"},
                ],
                usage_metadata={"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
            )
        else:
            evidence = json.loads(seen[0].content)
            catalog = json.loads(seen[1].content)
            found = evidence.get("status") == "ok"
            gaps = []
            if not found:
                gaps.append("evidence_unavailable: synthetic passage was withheld")
            if catalog.get("status") == "unavailable":
                gaps.append("catalog_unavailable: synthetic catalog failure")
            answer = {
                "supported_findings": [
                    {"claim": "Synthetic prerequisite recorded", "evidence_ids": [evidence["evidence_id"]]}
                ]
                if found
                else [],
                "candidate_data": [
                    {"id": i["id"], "caveat": "Suitability unverified"} for i in catalog.get("items", [])
                ],
                "assumptions_and_gaps": gaps,
                "proposed_next_steps": ["Review data suitability"],
            }
            message = AIMessage(
                content=json.dumps(answer), usage_metadata={"input_tokens": 10, "output_tokens": 10, "total_tokens": 20}
            )
        return ChatResult(generations=[ChatGeneration(message=message)])


async def run_preflight() -> list[dict[str, Any]]:
    passages = [
        {
            "id": "ev-fixture-1",
            "source_id": "fixture-1",
            "title": "Synthetic fixture",
            "passage": "Synthetic evidence says a calibration check is needed.",
            "response_hash": digest("passage"),
        }
    ]

    async def fake_catalog():
        return {
            "query": "fixture",
            "items": [{"id": "ckan-fixture-1", "title": "Fixture"}],
            "response_hash": digest("catalog"),
        }

    traces = []
    for case in ("normal", "missing_evidence", "tool_unavailable"):
        for arm in ("deep", "baseline"):
            _, trace = await run_case(
                StubModel(), arm, case, passages, fake_catalog, "What is needed to compare alternatives?"
            )
            traces.append(trace)
    return traces
