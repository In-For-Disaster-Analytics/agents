import json
from pathlib import Path

import pytest
from conftest import OVERLAYS

from idss_agent.registry.build import file_sha256
from idss_agent.registry.schema import directly_callable

ENTRIES = json.loads((OVERLAYS / "side_effects.json").read_text())["entries"]
NEVER_READ_ROUTES = ("/plans", "/readiness", "/objectives/{", "/runs", "/workflows", "/admin")
NEVER_CALLABLE_TOOLS = (
    "mcp:dso-dynamo:check_readiness",
    "mcp:dso-dynamo:plan_model_run",
    "mcp:dso-dynamo:create_adapter_plan",
    "mcp:dso-dynamo:create_run_plan",
    "mcp:dso-dynamo:submit_run_plan",
    "mcp:dso-dynamo:generate_workflow",
    "mcp:dso-dynamo:submit_etl_workflow",
    "mcp:dso-dynamo:get_run_status",
    "mcp:dso-dynamo:cancel_run",
    "mcp:dso-geo:reproject_raster",
    "mcp:dso-geo:convert_to_cog",
    "mcp:dso-geo:clip_raster",
    "mcp:dso-geo:build_overviews",
)


def route_path(route: str) -> str:
    return route.split(" ", 1)[1]


def test_every_read_entry_has_a_complete_citation_to_a_get_or_a_read_only_post():
    reads = {k: v for k, v in ENTRIES.items() if v["side_effect"] == "read"}
    assert reads
    for cap_id, entry in reads.items():
        citation = entry["citation"]
        assert all(citation.get(f) for f in ("file", "line", "method", "statement", "file_sha256")), cap_id
        assert citation["method"] in {"GET", "POST"}, cap_id
        assert "insert, update or delete" in citation["statement"] or "anything" in citation["statement"], cap_id
        if citation["method"] == "POST":
            assert "only reads" in citation["statement"], cap_id
        assert isinstance(entry["argument_template"], list), cap_id


def test_no_read_entry_uses_a_route_that_writes_records():
    for cap_id, entry in ENTRIES.items():
        if entry["side_effect"] == "read" and entry.get("route"):
            path = route_path(entry["route"])
            assert not path.startswith(NEVER_READ_ROUTES) or path.startswith("/plans/discover"), cap_id


def test_known_record_writers_are_classified_as_writes_in_the_overlay():
    assert ENTRIES["mcp:dso-dynamo:check_readiness"]["side_effect"] == "record_write"
    assert ENTRIES["mcp:dso-dynamo:plan_model_run"]["side_effect"] == "record_write"
    assert ENTRIES["mcp:dso-dynamo:create_adapter_plan"]["side_effect"] == "record_write"
    for tool in ("reproject_raster", "convert_to_cog", "clip_raster", "build_overviews"):
        assert ENTRIES[f"mcp:dso-geo:{tool}"]["side_effect"] == "catalog_write"
    assert ENTRIES["mcp:dso-dynamo:delete_etl_function_piece"]["side_effect"] == "delete"


def test_directly_callable_reads_are_exactly_the_cited_reads(registry):
    callable_ids = {i for i, c in registry.items() if directly_callable(c)}
    cited_reads = {i for i, e in ENTRIES.items() if e["side_effect"] == "read"}
    assert callable_ids == cited_reads
    for cap_id in callable_ids:
        assert registry[cap_id].side_effect_source["method"] in {"GET", "POST"}


@pytest.mark.parametrize("cap_id", NEVER_CALLABLE_TOOLS)
def test_writing_tools_are_unreachable_as_direct_reads(registry, cap_id):
    assert not directly_callable(registry[cap_id])


def test_unknown_and_human_capabilities_are_never_directly_callable(registry):
    for cap in registry.values():
        if (
            cap.side_effect in {"unknown", "record_write", "compute", "catalog_write", "delete"}
            or cap.kind == "human_step"
        ):
            assert not directly_callable(cap), cap.id
    assert registry["mcp:dso-dynamo:get_plan"].side_effect == "unknown"


def test_a_downgraded_read_loses_its_argument_template(workspace):
    from conftest import build

    overlays, _ = workspace
    result = build(overlays, None)
    assert all(
        c["judgements"]["argument_template"] is None
        for c in result.snapshot["capabilities"]
        if c["id"].startswith("mcp:")
    )


SOURCE_ROOT = Path(__file__).parents[2].parent / "modflow-suite"


@pytest.mark.skipif(not SOURCE_ROOT.is_dir(), reason="modflow-suite checkout not available")
def test_cited_source_files_still_match_their_recorded_hashes():
    stale = [
        cap_id
        for cap_id, entry in ENTRIES.items()
        if entry["side_effect"] == "read"
        and file_sha256(SOURCE_ROOT / entry["citation"]["file"]) != entry["citation"]["file_sha256"]
    ]
    assert not stale, f"re-read the cited handlers, then refresh the citation hashes for: {stale}"
