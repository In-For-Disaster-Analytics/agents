"""The live CKAN write runs only when the request carries approval == REGISTER.

Regression: the graph's approval → apply edge is unconditional. When the approval
pause was resumed with anything else (a client forwarding the user's next chat
message, e.g. "no, cancel"), the approval node returned "approval_missing" and the
apply node still wrote to CKAN. The apply node now checks approval itself, as
geo-apply already does.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.agents.ckan_registration import graph as graph_module
from app.agents.ckan_registration import nodes
from app.agents.ckan_registration.graph import CkanRegistrationRunner
from app.agents.ckan_registration.schemas import CkanResumeRequest, CkanRunRequest
from app.settings import Settings


@pytest.fixture(autouse=True)
def _no_langsmith_feedback(monkeypatch: Any) -> None:
    # The runner posts evaluator feedback to LangSmith after each run; tests stay offline.
    monkeypatch.setattr(graph_module, "post_feedback_async", lambda *args, **kwargs: None)


def _runner_after_dry_run(monkeypatch: Any, tmp_path: Path, writes: list[str]) -> tuple[CkanRegistrationRunner, str]:
    class FakeLegacyWorker:
        def __init__(self, settings: Settings) -> None:
            pass

        def run(self, command: str, request: dict[str, Any]) -> dict[str, Any]:
            writes.append(command)
            return {
                "ok": True,
                "command": "apply",
                "status": "applied",
                "dataset_name": "demo-dataset",
                "dataset_url": "https://ckan.example/dataset/demo-dataset",
                "resource_count": 1,
                "resource_created": 1,
                "resource_updated": 0,
                "resource_removed": 0,
            }

    class FakeCkanClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def resolve_organization_id(self, organization: str) -> dict[str, str]:
            return {"id": "org-id", "name": "dso-institute", "title": "DSO-Institute", "matched_by": "test"}

    monkeypatch.setattr(nodes, "LegacyCkanWorker", FakeLegacyWorker)
    monkeypatch.setattr(nodes, "CkanClient", FakeCkanClient)
    data_file = tmp_path / "folium_mapping.txt"
    data_file.write_text("# Folium Mapping\n\ncontent", encoding="utf-8")
    runner = CkanRegistrationRunner(Settings(state_dir=tmp_path / "state", checkpoint_db=tmp_path / "checkpoints.sqlite"))
    created = runner.invoke(CkanRunRequest(message="Create metadata for a new dataset.", files=[str(data_file)]))
    state_path = Path(created.result["state_path"])
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    saved["status"] = "dry_run"
    state_path.write_text(json.dumps(saved), encoding="utf-8")
    return runner, created.thread_id


def test_resuming_the_approval_pause_with_anything_else_does_not_write(monkeypatch: Any, tmp_path: Path) -> None:
    writes: list[str] = []
    runner, thread = _runner_after_dry_run(monkeypatch, tmp_path, writes)

    paused = runner.invoke(CkanRunRequest(session_id=thread, action="apply"))
    assert paused.requires_action and paused.requires_action["type"] == "ckan_apply_approval_required"
    assert writes == []

    out = runner.resume(thread, CkanResumeRequest(message="no, cancel"))
    assert writes == []
    assert out.status == "approval_missing"
    assert out.ok is False


def test_resuming_the_approval_pause_with_register_writes(monkeypatch: Any, tmp_path: Path) -> None:
    writes: list[str] = []
    runner, thread = _runner_after_dry_run(monkeypatch, tmp_path, writes)

    runner.invoke(CkanRunRequest(session_id=thread, action="apply"))
    out = runner.resume(thread, CkanResumeRequest(approval="REGISTER"))
    assert writes == ["apply"]
    assert out.status == "applied"


def test_an_apply_request_that_carries_the_approval_writes(monkeypatch: Any, tmp_path: Path) -> None:
    # The form WebODM's Confirm & Publish sends.
    writes: list[str] = []
    runner, thread = _runner_after_dry_run(monkeypatch, tmp_path, writes)

    out = runner.invoke(CkanRunRequest(session_id=thread, action="apply", approval="REGISTER"))
    assert writes == ["apply"]
    assert out.status == "applied"


def test_the_mcp_write_path_is_gated_too(monkeypatch: Any, tmp_path: Path) -> None:
    # Production uses the MCP path (CKAN_MCP_ENABLED=1).
    settings = Settings(state_dir=tmp_path / "state", checkpoint_db=tmp_path / "c.sqlite", mcp_enabled=True)
    state_path = nodes._state_path(settings, "t1")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"status": "dry_run"}), encoding="utf-8")
    writes: list[str] = []
    monkeypatch.setattr(nodes, "_mcp_apply", lambda settings, request: writes.append("mcp") or {"ok": True})
    monkeypatch.setattr(nodes, "_resolve_owner_org_in_saved_state", lambda settings, request: None)
    apply = nodes.make_safe_apply_node(settings)

    out = apply({"thread_id": "t1", "request": {"session_id": "t1", "message": "no, cancel"}})
    assert writes == []
    assert out["status"] == "approval_missing"
