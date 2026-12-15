"""Registry builder: tools/list from each MCP server, hand-declared routes, the model catalog, then overlays.

The builder never calls `tools/call`. MCP servers are started with an explicit, credential-free environment.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import subprocess
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from idss_agent.redact import credential_findings
from idss_agent.registry.sanitize import sanitize_text
from idss_agent.registry.schema import (
    HIDDEN_ARGS,
    LINK_RELATIONS,
    LINK_STATUSES,
    SCHEMA_VERSION,
    Capability,
    RegistryError,
    normalize_input_schema,
)

PRODUCTION_POD_HOST = "dsomcp.pods.portals.tapis.io"
CKAN_URL = "https://ckan.tacc.utexas.edu"
SVO_ADAPTER_ORIGIN = "https://mintdevsvo.pods.portals.tapis.io"
SEMANTIC_SEARCH_ORIGIN = "https://mintdevsemanticsearch.pods.portals.tapis.io"
MODEL_ID_PREFIX = "https://w3id.org/okn/i/"
FORBIDDEN_ENV_NAME_PARTS = ("TOKEN", "SECRET", "KEY")
CATALOG_WRITES_FLAG = "DYNAMO_ENABLE_CATALOG_WRITES"
OVERLAY_FILES = ("side_effects", "artifact_types", "human_steps", "catalog_findings", "serves")
CITATION_FIELDS = ("file", "line", "method", "statement", "file_sha256")
MIN_SECRET_LENGTH = 16
LIVE_MODEL_QUERIES = (
    "model",
    "transcribe",
    "groundwater",
    "formulation",
    "modflow",
    "debris volume",
    "household dislocation",
)


@dataclass(frozen=True)
class ServerSpec:
    name: str
    project_dir: Path
    command: str
    base_urls: Mapping[str, str] = field(default_factory=dict)


def default_servers(servers_root: Path) -> list[ServerSpec]:
    """The three DSO MCP servers (each a uv project with its own virtualenv and entry point)."""
    return [
        ServerSpec("dso-ckan", servers_root / "ckan", "dso-ckan-mcp", {"CKAN_URL": CKAN_URL}),
        ServerSpec("dso-geo", servers_root / "geo", "dso-geo-mcp", {"CKAN_URL": CKAN_URL}),
        ServerSpec("dso-dynamo", servers_root / "dynamo", "dso-dynamo-mcp", {}),
    ]


# --- child environment -------------------------------------------------------------------------------------------


def check_child_env(env: Mapping[str, str]) -> None:
    """Refuse a child environment that could carry a credential, enable catalog writes or reach the production pod."""
    for name, value in env.items():
        if any(part in name.upper() for part in FORBIDDEN_ENV_NAME_PARTS):
            raise RegistryError(f"Child environment variable name is not allowed: {name}")
        if name == CATALOG_WRITES_FLAG:
            raise RegistryError(f"{CATALOG_WRITES_FLAG} must never be set for the registry build")
        if PRODUCTION_POD_HOST in value:
            raise RegistryError("The production CKAN MCP pod host is refused")


def build_child_env(server: ServerSpec, home: Path, path: str) -> dict[str, str]:
    """PATH, a temporary HOME and non-secret base URLs only. Nothing is inherited from os.environ."""
    env = {"PATH": path, "HOME": str(home), **server.base_urls}
    check_child_env(env)
    return env


# --- tools/list --------------------------------------------------------------------------------------------------


@dataclass
class ListedServer:
    tools: list[dict[str, Any]]
    git_commit: str


class ToolLister(Protocol):
    def list_tools(self, server: ServerSpec) -> ListedServer: ...


def _git_commit(directory: Path, path: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(directory), "rev-parse", "HEAD"], capture_output=True, text=True, env={"PATH": path}
    )
    return done.stdout.strip() if done.returncode == 0 else "unknown"


class StdioToolLister:
    """Start a server over stdio with fastmcp and call only `tools/list`."""

    def __init__(self, path: str):
        self.path = path

    def list_tools(self, server: ServerSpec) -> ListedServer:
        if (server.project_dir / ".env").exists():
            raise RegistryError(f"{server.name} has a .env file that the server would load; remove it first")
        executable = server.project_dir / ".venv" / "bin" / server.command
        if not executable.is_file():
            raise RegistryError(f"{server.name} entry point not found: {executable}")
        with tempfile.TemporaryDirectory(prefix="idss-registry-") as home:
            env = build_child_env(server, Path(home), self.path)
            tools = asyncio.run(_list_over_stdio(str(executable), env, home))
        return ListedServer(tools=tools, git_commit=_git_commit(server.project_dir, self.path))


async def _list_over_stdio(executable: str, env: dict[str, str], cwd: str) -> list[dict[str, Any]]:
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    transport = StdioTransport(command=executable, args=[], env=env, cwd=cwd, keep_alive=False)
    async with Client(transport) as client:
        listed = await client.list_tools()
    return [{"name": t.name, "description": t.description or "", "inputSchema": t.inputSchema} for t in listed]


class FixtureToolLister:
    """Recorded `<server name>.tools.json` files, for offline builds and tests. Starts nothing."""

    def __init__(self, directory: Path):
        self.directory = directory

    def list_tools(self, server: ServerSpec) -> ListedServer:
        tools = json.loads((self.directory / f"{server.name}.tools.json").read_text())
        return ListedServer(tools=tools, git_commit="fixture")


# --- provider facts -> capabilities ------------------------------------------------------------------------------


def _sanitize_schema_text(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: sanitize_text(v) if k == "description" else _sanitize_schema_text(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_sanitize_schema_text(v) for v in node]
    return node


def is_delete_tool(name: str) -> bool:
    return "delete" in name.lower().split("_")


def tool_capability(server: ServerSpec, tool: Mapping[str, Any]) -> Capability:
    raw = tool.get("inputSchema") or {}
    takes_token = "tapis_token" in (raw.get("properties") or {})
    return Capability(
        id=f"mcp:{server.name}:{tool['name']}",
        provider=server.name,
        kind="mcp_tool",
        operation=tool["name"],
        label=tool["name"].replace("_", " "),
        description=sanitize_text(tool.get("description")),
        input_schema=_sanitize_schema_text(normalize_input_schema(raw, hidden_args=HIDDEN_ARGS)),
        auth="tapis_token per call" if takes_token else "anonymous",
    )


def hand_declared_routes() -> list[Capability]:
    """Routes with no MCP tool: the evidence service's GET reads and the SVO adapter's two public reads."""

    def route(provider: str, path: str, label: str, description: str, auth: str) -> Capability:
        return Capability(
            id=f"http:{provider}:GET:{path}",
            provider=provider,
            kind="http_route",
            operation=f"GET {path}",
            label=label,
            description=description,
            auth=auth,
        )

    evidence_auth = "tapis_token and project membership"
    return [
        route(
            "evidence",
            "/domains",
            "List evidence domains",
            "Evidence domains visible to the signed-in user.",
            evidence_auth,
        ),
        route(
            "evidence",
            "/domains/{domain_id}/sources",
            "List evidence sources",
            "Sources registered in one evidence domain.",
            evidence_auth,
        ),
        route(
            "evidence",
            "/domains/{domain_id}/passages/{passage_id}",
            "Read one evidence passage",
            "One reviewed passage with its source record.",
            evidence_auth,
        ),
        route(
            "svo-adapter",
            "/dfc-targets",
            "Adopted DFC targets",
            "Adopted 2021 desired future condition records from a bundled file; filter by gma_id and aquifer. "
            "Source: modflow-suite/monorepo/svo-adapter-service/app/main.py:1055.",
            "none (public)",
        ),
        route(
            "svo-adapter",
            "/objectives",
            "DFC objective specifications",
            "Bundled draft DFC objective specifications. "
            "Source: modflow-suite/monorepo/svo-adapter-service/app/main.py:1089.",
            "none (public)",
        ),
    ]


def model_id_name(raw_id: str) -> str:
    return raw_id.removeprefix(MODEL_ID_PREFIX)


def model_capabilities(payload: Any) -> list[Capability]:
    """Model configurations from recorded or live `search_models` / `list_models` output."""
    items = payload.get("results", []) if isinstance(payload, dict) else payload
    caps = []
    for item in items:
        name = model_id_name(item["id"])
        variables = item.get("standard_variables", [])
        caps.append(
            Capability(
                id=f"model:{name}",
                provider="dynamo",
                kind="model_configuration",
                operation=name,
                label=sanitize_text(item.get("label") or name, 120),
                description=sanitize_text(item.get("description")),
                consumes=sorted({v["id"].rsplit("/", 1)[-1] for v in variables if v.get("role") == "input"}),
                produces=sorted({v["id"].rsplit("/", 1)[-1] for v in variables if v.get("role") == "output"}),
                auth="none (anonymous catalog read)",
            )
        )
    return caps


def etl_capabilities(pieces: Iterable[Mapping[str, Any]]) -> list[Capability]:
    """ETL pieces from an optional input file. Only id, label, method, consumes and produces are kept."""
    return [
        Capability(
            id=f"etl:dynamo:{piece['id']}",
            provider="dynamo",
            kind="etl_piece",
            operation=sanitize_text(piece.get("method"), 40),
            label=sanitize_text(piece.get("label") or piece["id"], 120),
            consumes=sorted(piece.get("consumes", [])),
            produces=sorted(piece.get("produces", [])),
            auth="tapis_token per call",
        )
        for piece in pieces
    ]


def live_model_payload(transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """Anonymous GET reads of the DYNAMO semantic search over model configurations."""
    found: dict[str, Any] = {}
    with httpx.Client(base_url=SEMANTIC_SEARCH_ORIGIN, timeout=30, transport=transport) as client:
        for query in LIVE_MODEL_QUERIES:
            response = client.get("/search", params={"q": query, "target": "model_configuration", "limit": 100})
            response.raise_for_status()
            for item in response.json().get("results", []):
                found[item["id"]] = item
    return {"results": [found[k] for k in sorted(found)]}


# --- overlays ----------------------------------------------------------------------------------------------------


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass
class Overlays:
    data: dict[str, dict[str, Any]]
    hashes: dict[str, str]


def load_overlays(directory: Path) -> Overlays:
    data, hashes = {}, {}
    for name in OVERLAY_FILES:
        path = directory / f"{name}.json"
        if not path.is_file():
            raise RegistryError(f"Overlay file is missing: {path.name}")
        data[name] = json.loads(path.read_text())
        hashes[path.name] = file_sha256(path)
    return Overlays(data, hashes)


def _check_known(overlay: str, ids: Iterable[str], caps: Mapping[str, Capability]) -> None:
    stale = sorted(i for i in ids if i not in caps)
    if stale:
        raise RegistryError(f"{overlay} overlay names capabilities the servers no longer expose: {', '.join(stale)}")


def _verified_read(entry: Mapping[str, Any], source_root: Path | None) -> str | None:
    """Return why a `read` entry cannot be trusted, or None when its citation and source hash hold."""
    citation = entry.get("citation") or {}
    if any(not citation.get(f) for f in CITATION_FIELDS):
        return "read without a complete source citation"
    if source_root is None or not (source_root / citation["file"]).is_file():
        return "cited source file is unavailable, so the read could not be verified"
    if file_sha256(source_root / citation["file"]) != citation["file_sha256"]:
        return "cited source file changed since the citation was recorded"
    return None


def apply_side_effects(caps: dict[str, Capability], entries: Mapping[str, Any], source_root: Path | None) -> set[str]:
    """Set side effects from the overlay. Returns the ids classified `delete`, which the snapshot excludes."""
    _check_known("side_effects", entries, caps)
    deleted = {c.id for c in caps.values() if c.kind == "mcp_tool" and is_delete_tool(c.operation)}
    for cap_id, entry in entries.items():
        cap, kind = caps[cap_id], entry["side_effect"]
        if kind == "delete":
            deleted.add(cap_id)
            continue
        if kind == "read":
            problem = _verified_read(entry, source_root)
            if problem:
                cap.side_effect, cap.drift = "unknown", [*cap.drift, problem]
                continue
            cap.argument_template = list(entry.get("argument_template", []))
            cap.side_effect_source = entry["citation"]
        else:
            cap.side_effect_source = {"basis": entry.get("basis", "")}
        cap.side_effect = kind
    return deleted


def apply_overlays(caps: dict[str, Capability], overlays: Overlays, source_root: Path | None) -> set[str]:
    """Merge the reviewed overlays into the capabilities in place. Fails if an overlay names an unknown capability."""
    data = overlays.data
    for step in data["human_steps"]["steps"]:
        caps[step["id"]] = Capability(
            id=step["id"],
            provider="idss",
            kind="human_step",
            operation=step["id"].split(":", 1)[-1],
            label=step["label"],
            description=step.get("description", ""),
            consumes=list(step.get("consumes", [])),
            produces=list(step.get("produces", [])),
            consumes_artifacts=list(step.get("consumes_artifacts", [])),
            produces_artifacts=list(step.get("produces_artifacts", [])),
            reviews=list(step.get("reviews", [])),
            auth="a named person",
            side_effect="read",
            side_effect_source={"basis": "human step: declared by iDSS, performs no system call"},
        )
    deleted = apply_side_effects(caps, data["side_effects"]["entries"], source_root)
    artifacts = data["artifact_types"]["entries"]
    _check_known("artifact_types", artifacts, caps)
    for cap_id, entry in artifacts.items():
        caps[cap_id].consumes_artifacts = sorted({*caps[cap_id].consumes_artifacts, *entry.get("consumes", [])})
        caps[cap_id].produces_artifacts = sorted({*caps[cap_id].produces_artifacts, *entry.get("produces", [])})
    findings = data["catalog_findings"]["findings"]
    _check_known("catalog_findings", (f["capability"] for f in findings), caps)
    for finding in findings:
        caps[finding["capability"]].findings.append({k: v for k, v in finding.items() if k != "capability"})
    links = data["serves"]["links"]
    _check_known("serves", (link["capability"] for link in links), caps)
    for link in links:
        if link["relation"] not in LINK_RELATIONS or link["status"] not in LINK_STATUSES:
            raise RegistryError(f"serves overlay has an invalid link for {link['capability']}")
        caps[link["capability"]].serves.append({k: v for k, v in link.items() if k != "capability"})
    return deleted


# --- snapshot ----------------------------------------------------------------------------------------------------


@dataclass
class BuildResult:
    snapshot: dict[str, Any]
    manifest: dict[str, Any]


def snapshot_hash(snapshot: Mapping[str, Any]) -> str:
    return digest(snapshot)


def build_registry(
    servers: list[ServerSpec],
    lister: ToolLister,
    overlays_dir: Path,
    *,
    now: datetime,
    source_root: Path | None = None,
    model_payload: Any = None,
    etl_pieces: Iterable[Mapping[str, Any]] | None = None,
) -> BuildResult:
    caps: dict[str, Capability] = {}
    server_records: dict[str, Any] = {}

    def add(cap: Capability) -> None:
        if cap.id in caps:
            raise RegistryError(f"Duplicate capability id: {cap.id}")
        caps[cap.id] = cap

    for server in servers:
        listed = lister.list_tools(server)
        server_records[server.name] = {
            "git_commit": listed.git_commit,
            "tools_hash": digest(listed.tools),
            "tool_count": len(listed.tools),
            "observed_at": now.isoformat(),
        }
        for tool in listed.tools:
            add(tool_capability(server, tool))
    for cap in [*hand_declared_routes(), *(model_capabilities(model_payload) if model_payload else [])]:
        add(cap)
    for cap in etl_capabilities(etl_pieces or []):
        add(cap)
    overlays = load_overlays(overlays_dir)
    deleted = apply_overlays(caps, overlays, source_root)
    kept = [caps[i].to_dict() for i in sorted(caps) if i not in deleted]
    snapshot = {"schema_version": SCHEMA_VERSION, "capabilities": kept, "excluded": sorted(deleted)}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_hash": snapshot_hash(snapshot),
        "observed_at": now.isoformat(),
        "servers": server_records,
        "overlay_hashes": overlays.hashes,
        "source_hashes_verified": source_root is not None,
        "excluded": sorted(deleted),
    }
    return BuildResult(snapshot, manifest)


def scan_for_credentials(*documents: Any, env: Mapping[str, str]) -> None:
    """Fail on a JWT-shaped string, a bearer header or any environment value inside what is about to be written."""
    secrets = [v for v in env.values() if len(v) >= MIN_SECRET_LENGTH]
    for document in documents:
        found = credential_findings(json.dumps(document, sort_keys=True), secrets)
        if found:
            raise RegistryError("Credential scan failed: " + ", ".join(found))


def write_snapshot(out_dir: Path, result: BuildResult, env: Mapping[str, str]) -> Path:
    scan_for_credentials(result.snapshot, result.manifest, env=env)
    stem = f"{result.manifest['observed_at'][:10]}-{result.manifest['snapshot_hash'][:12]}"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{stem}.json"
    path.write_text(json.dumps(result.snapshot, sort_keys=True, indent=2) + "\n")
    (out_dir / f"{stem}.manifest.json").write_text(json.dumps(result.manifest, sort_keys=True, indent=2) + "\n")
    return path


def load_snapshot(path: Path) -> list[Capability]:
    data = json.loads(path.read_text())
    if data.get("schema_version") != SCHEMA_VERSION:
        raise RegistryError("Snapshot schema version is not supported")
    return [Capability.from_dict(c) for c in data["capabilities"]]


def trim_snapshot(
    snapshot: Mapping[str, Any], touched: Iterable[str], distractors: int, seed: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Keep the records a run touched plus `distractors` records drawn by a seeded random choice from the rest."""
    by_id = {c["id"]: c for c in snapshot["capabilities"]}
    touched_ids = sorted(set(touched))
    missing = [i for i in touched_ids if i not in by_id]
    if missing:
        raise RegistryError(f"Run touched capabilities that are not in the snapshot: {', '.join(missing)}")
    rest = sorted(set(by_id) - set(touched_ids))
    drawn = sorted(random.Random(seed).sample(rest, min(distractors, len(rest))))
    kept = sorted({*touched_ids, *drawn})
    trimmed = {**snapshot, "capabilities": [by_id[i] for i in kept]}
    return trimmed, {"seed": seed, "touched": touched_ids, "distractors": drawn}


def review_link(
    serves_path: Path,
    capability: str,
    target: str,
    status: str,
    reviewer: str,
    reviewed_on: str,
    relation: str = "serves",
) -> dict[str, Any]:
    """Record a named reviewer's decision on one serves/realizes link. This is the only writer of serves.json."""
    if status not in LINK_STATUSES or relation not in LINK_RELATIONS:
        raise RegistryError("Invalid link status or relation")
    if not target.startswith("dp:"):
        raise RegistryError("A link target must be a Decision Pathways class or entity such as dp:Objective")
    if status != "candidate" and not reviewer.strip():
        raise RegistryError("A reviewed or rejected link needs a named reviewer")
    document = json.loads(serves_path.read_text())
    link = next(
        (
            x
            for x in document["links"]
            if (x["capability"], x["relation"], x["target"]) == (capability, relation, target)
        ),
        None,
    )
    if link is None:
        link = {"capability": capability, "relation": relation, "target": target}
        document["links"].append(link)
    link.update(
        status=status,
        reviewer=reviewer.strip() if status != "candidate" else None,
        reviewed_on=reviewed_on if status != "candidate" else None,
    )
    serves_path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    return link
