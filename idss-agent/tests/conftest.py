import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from idss_agent.registry.build import FixtureToolLister, build_registry, default_servers, file_sha256
from idss_agent.registry.schema import Capability

FIXTURES = Path(__file__).parent / "fixtures" / "registry"
OVERLAYS = Path(__file__).parents[1] / "registry" / "overlays"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def prepare_overlays(tmp_path: Path) -> tuple[Path, Path]:
    """Copy the shipped overlays and point each read citation at a stand-in source file with a matching hash."""
    overlays, source_root = tmp_path / "overlays", tmp_path / "source"
    shutil.copytree(OVERLAYS, overlays)
    path = overlays / "side_effects.json"
    document = json.loads(path.read_text())
    for entry in document["entries"].values():
        citation = entry.get("citation")
        if citation:
            target = source_root / citation["file"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("stand-in for " + citation["file"])
            citation["file_sha256"] = file_sha256(target)
    path.write_text(json.dumps(document, indent=2, sort_keys=True))
    return overlays, source_root


def build(overlays: Path, source_root: Path | None, models=True, now=NOW):
    payload = json.loads((FIXTURES / "dynamo-models.json").read_text()) if models else None
    return build_registry(
        default_servers(Path("/not/used")),
        FixtureToolLister(FIXTURES),
        overlays,
        now=now,
        source_root=source_root,
        model_payload=payload,
    )


@pytest.fixture
def workspace(tmp_path):
    overlays, source_root = prepare_overlays(tmp_path)
    return overlays, source_root


@pytest.fixture
def built(workspace):
    overlays, source_root = workspace
    return build(overlays, source_root)


@pytest.fixture
def registry(built) -> dict[str, Capability]:
    return {c["id"]: Capability.from_dict(c) for c in built.snapshot["capabilities"]}
