"""Entry point for the local and authenticated trial."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

from idss_agent.agents import ALLOWED_BASELINE, ALLOWED_DEEP, BoundedChatOpenAI, RunAudit, run_case
from idss_agent.budget import UsageLedger
from idss_agent.preflight import run_preflight
from idss_agent.private import ensure_private_directory, write_new_private_json
from idss_agent.registry.build import (
    FixtureToolLister,
    StdioToolLister,
    build_registry,
    default_servers,
    live_model_payload,
    review_link,
    snapshot_hash,
    trim_snapshot,
    write_snapshot,
)
from idss_agent.registry.schema import RegistryError
from idss_agent.services import CatalogService, EvidenceService, TrialError, checked_token, digest, validate_tejas_env

APPROVED_CEILING = 120_000
HISTORICAL_RESERVE = 60_000

QUESTIONS = {
    "groundwater-subsidence": (
        "For a pumping management decision, what evidence and candidate data are needed to compare alternatives?"
    ),
    "vbd": (
        "For an Aedes aegypti surveillance allocation study, what evidence and candidate data are needed to compare "
        "a presence-background habitat model with delaying modeling until sampling gaps are resolved?"
    ),
}


def load_tejas_env_file(path: Path) -> None:
    """Import only the two approved inference settings from an explicitly named local env file."""
    if path.is_symlink() or not path.is_file():
        raise TrialError("Tejas env file must be a regular file")
    values = {}
    for line in path.read_text().splitlines():
        key, _, value = line.partition("=")
        key = key.removeprefix("export ").strip()
        if key in {"OPENAI_BASE_URL", "OPENAI_API_KEY"}:
            values[key] = value.strip().strip('"').strip("'")
    for key, value in values.items():
        if not os.environ.get(key):
            os.environ[key] = value


async def live(root: Path, tejas_env_file: Path | None = None) -> dict:
    private_root = root / ".private"
    token_path = private_root / "tapis-token"
    if not token_path.exists():
        raise TrialError("Fresh Tapis token file is missing")
    token, claims = checked_token(token_path)
    await run_preflight()
    if tejas_env_file is not None:
        load_tejas_env_file(tejas_env_file)
    base_url = validate_tejas_env()
    corpus_root = root.parent.parent / "scientific-dss-kag"
    service = EvidenceService(token)
    completed = False
    try:
        domain, passages, identity = await service.preflight(corpus_root, claims)
        catalog = CatalogService("subsidence" if domain == "groundwater-subsidence" else "vector borne disease")
        frozen_catalog = await catalog.search()
        runs_root = private_root / "runs"
        ensure_private_directory(private_root, runs_root)
        has_older_attempt = any(runs_root.iterdir())
        budget = UsageLedger.open(
            private_root / "usage-ledger.json",
            private_root,
            ceiling=APPROVED_CEILING,
            prior_reserved=HISTORICAL_RESERVE if has_older_attempt else 0,
        )
        # No model object or key is supplied until service membership and every candidate ID have passed.
        model = BoundedChatOpenAI(
            model="Meta-Llama-3.3-70B-Instruct",
            base_url=base_url,
            api_key=os.environ["OPENAI_API_KEY"],
            max_tokens=2000,
            timeout=60,
            max_retries=0,
        )
        run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
        run_dir = runs_root / run_id
        write_new_private_json(
            run_dir / "snapshot.json", {"domain": domain, "passages": passages, "identity": identity}, private_root
        )
        results = []
        total_tokens = 0
        stopped = False

        async def replay_catalog():
            return frozen_catalog

        async def live_catalog():
            result = await catalog.search()
            if result["response_hash"] != frozen_catalog["response_hash"]:
                raise TrialError("CKAN result changed after preflight")
            return result

        for case in ("normal", "missing_evidence", "tool_unavailable"):
            for arm in ("deep", "baseline"):
                audit = RunAudit(arm, ALLOWED_DEEP if arm == "deep" else ALLOWED_BASELINE, budget)
                try:
                    answer, trace = await run_case(
                        model,
                        arm,
                        case,
                        passages,
                        live_catalog if case == "normal" else replay_catalog,
                        QUESTIONS[domain],
                        evidence_fetch=(lambda evidence_id: service.get(f"/domains/{domain}/passages/{evidence_id}"))
                        if case == "normal"
                        else None,
                        audit=audit,
                    )
                    if trace["reported_tokens"] <= 0:
                        raise TrialError("Inference provider did not report token usage")
                    write_new_private_json(run_dir / f"{case}-{arm}-answer.json", answer, private_root)
                    results.append(trace)
                    total_tokens += trace["reported_tokens"]
                except TrialError as exc:
                    total_tokens += audit.total_tokens
                    results.append(
                        {
                            "case": case,
                            "arm": arm,
                            "error": str(exc),
                            "model_turns": audit.model_turns,
                            "domain_calls": audit.domain_calls,
                            "reported_tokens": audit.total_tokens,
                            "tool_sets": audit.seen_tool_sets,
                            "attempted_tools": audit.attempted_tools,
                            "tool_events": audit.events,
                        }
                    )
                    stopped = True
                    break
                except Exception:
                    total_tokens += audit.total_tokens
                    results.append(
                        {
                            "case": case,
                            "arm": arm,
                            "error": "Provider or runner failed; details withheld",
                            "model_turns": audit.model_turns,
                            "domain_calls": audit.domain_calls,
                            "reported_tokens": audit.total_tokens,
                            "tool_sets": audit.seen_tool_sets,
                            "attempted_tools": audit.attempted_tools,
                            "tool_events": audit.events,
                        }
                    )
                    stopped = True
                    break
            if stopped:
                break
        write_new_private_json(
            run_dir / "trace.json",
            {
                "domain": domain,
                "domain_status": identity["domain_status"],
                "results": results,
                "corpus_hash": identity["corpus_hash"],
                "budget": budget.snapshot(),
                "model": "Meta-Llama-3.3-70B-Instruct",
                "model_origin": base_url,
                "prompt_hash": digest(QUESTIONS[domain]),
                "human_claim_review": "pending",
                "versions": {
                    name: version(name)
                    for name in ("idss-agent-trial", "deepagents", "langchain", "langgraph", "langchain-openai")
                },
            },
            private_root,
        )
        completed = not stopped and len(results) == 6
        return {
            "status": "completed" if completed else "stopped",
            "domain": domain,
            "domain_status": identity["domain_status"],
            "cases": len(results),
            "reported_tokens": total_tokens,
            "budget": budget.snapshot(),
            "private_results": str(run_dir),
        }
    finally:
        await service.close()
        if completed:
            token_path.unlink(missing_ok=True)


def registry_main(argv: list[str], root: Path) -> None:
    parser = argparse.ArgumentParser(prog="idss-trial registry", description="Capability registry")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="Build a snapshot from tools/list and the model catalog (no tools/call)")
    build.add_argument("--offline-fixtures", type=Path, help="Directory of recorded tools/list and model catalog files")
    build.add_argument("--live-models", action="store_true", help="Read the DYNAMO model catalog (anonymous GETs)")
    build.add_argument("--etl-pieces", type=Path, help="Optional JSON file of ETL pieces (id, label, method, ...)")
    build.add_argument(
        "--servers-root", type=Path, default=root.parent.parent / "modflow-suite" / "mcp-suite" / "servers"
    )
    build.add_argument("--source-root", type=Path, default=root.parent.parent / "modflow-suite")
    build.add_argument("--overlays", type=Path, default=root / "registry" / "overlays")
    build.add_argument("--out", type=Path, default=root / "registry" / "snapshots")
    review = commands.add_parser("review", help="Record a reviewer's decision on a serves or realizes link")
    review.add_argument("--capability", required=True)
    review.add_argument("--class", dest="target", required=True, help="Decision Pathways class, e.g. dp:Objective")
    review.add_argument("--status", required=True, choices=("candidate", "reviewed", "rejected"))
    review.add_argument("--reviewer", required=True)
    review.add_argument("--relation", default="serves", choices=("serves", "realizes"))
    review.add_argument("--overlays", type=Path, default=root / "registry" / "overlays")
    trim = commands.add_parser("trim", help="Trim a snapshot to the records a run touched plus seeded distractors")
    trim.add_argument("--snapshot", type=Path, required=True)
    trim.add_argument("--trim-from", type=Path, required=True, help="JSON list of capability ids the run touched")
    trim.add_argument("--seed", type=int, required=True)
    trim.add_argument("--distractors", type=int, default=10)
    trim.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            servers = default_servers(args.servers_root)
            if args.offline_fixtures:
                lister = FixtureToolLister(args.offline_fixtures)
                models_file = args.offline_fixtures / "dynamo-models.json"
                models = json.loads(models_file.read_text()) if models_file.is_file() else None
            else:
                lister = StdioToolLister(os.environ.get("PATH", "/usr/bin:/bin"))
                models = live_model_payload() if args.live_models else None
            etl = json.loads(args.etl_pieces.read_text()) if args.etl_pieces else None
            result = build_registry(
                servers,
                lister,
                args.overlays,
                now=datetime.now(UTC),
                source_root=args.source_root if args.source_root.is_dir() else None,
                model_payload=models,
                etl_pieces=etl,
            )
            path = write_snapshot(args.out, result, dict(os.environ))
            print(
                json.dumps(
                    {"status": "built", "snapshot": str(path), "capabilities": len(result.snapshot["capabilities"])}
                )
            )
        elif args.command == "review":
            link = review_link(
                args.overlays / "serves.json",
                args.capability,
                args.target,
                args.status,
                args.reviewer,
                datetime.now(UTC).date().isoformat(),
                args.relation,
            )
            print(json.dumps(link))
        else:
            trimmed, record = trim_snapshot(
                json.loads(args.snapshot.read_text()),
                json.loads(args.trim_from.read_text()),
                args.distractors,
                args.seed,
            )
            args.out.write_text(json.dumps(trimmed, sort_keys=True, indent=2) + "\n")
            print(json.dumps({"status": "trimmed", "snapshot_hash": snapshot_hash(trimmed), **record}))
    except (RegistryError, FileNotFoundError, KeyError, ValueError) as exc:
        print(json.dumps({"status": "stopped", "reason": str(exc)}))
        raise SystemExit(1) from None


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "registry":
        registry_main(sys.argv[2:], Path(__file__).resolve().parents[2])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "wildfire":
        from idss_agent.wildfire.cli import wildfire_main

        wildfire_main(sys.argv[2:], Path(__file__).resolve().parents[2])
        return
    parser = argparse.ArgumentParser(description="Bounded read-only iDSS trial")
    parser.add_argument("mode", choices=("preflight", "live"))
    parser.add_argument("--tejas-env-file", type=Path)
    args = parser.parse_args()
    try:
        if args.mode == "preflight":
            traces = asyncio.run(run_preflight())
            print(
                json.dumps({"preflight": "passed", "cases": len(traces), "tool_sets": [t["tool_sets"] for t in traces]})
            )
        else:
            summary = asyncio.run(live(Path(__file__).resolve().parents[2], args.tejas_env_file))
            print(json.dumps(summary))
            if summary["status"] != "completed":
                raise SystemExit(1)
    except (TrialError, FileNotFoundError, PermissionError) as exc:
        # Never print a remote error body, request headers or a model exception.
        print(json.dumps({"status": "stopped", "reason": str(exc)}))
        raise SystemExit(1) from None
    except Exception:
        print(json.dumps({"status": "stopped", "reason": "Unexpected runner or provider failure; no details released"}))
        raise SystemExit(1) from None
