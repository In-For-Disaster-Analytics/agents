"""`idss-trial wildfire ...` commands. They print counts only, never transcript text."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from idss_agent.private import read_private_json, replace_private_json, write_new_private_json
from idss_agent.services import TrialError, digest, validate_tejas_env
from idss_agent.wildfire.formulation import phase_digest, problem_statement_messages
from idss_agent.wildfire.phases import PHASES, phase_of
from idss_agent.wildfire.redact_contacts import redact_transcript

MODEL = "Meta-Llama-3.3-70B-Instruct"
# Models served on TACC's own endpoint (papers may only be read by TACC-hosted models).
GATE_MODELS = (MODEL, "gpt-oss-120b", "Qwen3-235B-A22B-Instruct-2507", "DeepSeek-V3.2")
# Reported tokens, all wildfire work. Spec v0.3: 600,000. User raised it to 1M, then 2M (2026-12-10); 2.2M, 2.4M,
# then 2.45M (2026-12-11) for P2-P4 on the 377-paper corpus; 3.05M, 3.25M, then 3.4M (2026-12-14) for A8 compose
# runs of up to 1M.
TOTAL_CEILING = 4_200_000


def _file_name(name: str) -> str:
    """A bare file name inside a .private folder: no path parts."""
    if not name or "/" in name or name.startswith("."):
        raise TrialError("Expected a file name inside the formulation folder")
    return name


def _transcripts(folder: Path) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))}


def wildfire_main(argv: list[str], root: Path) -> None:
    private_root = root / ".private"
    work = private_root / "wildfire"
    parser = argparse.ArgumentParser(prog="idss-trial wildfire", description="Marshall Fire replay (local steps)")
    commands = parser.add_subparsers(dest="command", required=True)
    red = commands.add_parser("redact", help="Remove contact details into .private/wildfire/redacted/")
    red.add_argument("--transcripts", type=Path, required=True)
    ph = commands.add_parser("phases", help="Count meetings per phase")
    ph.add_argument("--transcripts", type=Path, required=True)
    ds = commands.add_parser("draft-statement", help="Agent drafts the Formulation problem statement (1 Tejas call)")
    ds.add_argument("--transcripts", type=Path, required=True, help="Redacted transcripts folder")
    ds.add_argument("--phase", default="P1")
    ds.add_argument("--tejas-env-file", type=Path, required=True)
    rv = commands.add_parser(
        "revise-lexicon", help="Agent revises the lexicon from the phase's own words (1 Tejas call)"
    )
    rv.add_argument("--transcripts", type=Path, required=True, help="Redacted transcripts folder")
    rv.add_argument("--phase", default="P1")
    rv.add_argument("--tejas-env-file", type=Path, required=True)
    rv.add_argument("--base", default="lexicon_v1.json", help="starting lexicon in .private/wildfire/formulation/")
    rv.add_argument("--out-name", default="lexicon_v2", help="writes <name>_draft.json and <name>_review.csv")
    sm = commands.add_parser(
        "draft-summary", help="Agent drafts a phase summary and its information needs from counts (1 Tejas call)"
    )
    sm.add_argument("--transcripts", type=Path, required=True, help="Redacted transcripts folder (counted locally)")
    sm.add_argument("--phase", required=True)
    sm.add_argument("--previous", type=Path, required=True, help="The previous phase's summary JSON")
    sm.add_argument("--lexicon", required=True, help="This phase's approved lexicon in the formulation folder")
    sm.add_argument("--model", default="gpt-oss-120b", choices=GATE_MODELS)
    sm.add_argument("--tejas-env-file", type=Path, required=True)
    ml = commands.add_parser("merge-lexicon", help="Add-only merge of an agent lexicon draft (no model call)")
    ml.add_argument("--transcripts", type=Path, required=True)
    ml.add_argument("--phase", required=True)
    ml.add_argument("--base", required=True)
    ml.add_argument("--draft", required=True)
    ml.add_argument("--out", required=True)
    dq = commands.add_parser(
        "draft-queries", help="Agent drafts literature queries from a phase's information needs (1 Tejas call)"
    )
    dq.add_argument("--summary", type=Path, required=True, help="Approved phase summary JSON")
    dq.add_argument("--needs", required=True, help="Comma-separated need IDs to draft queries for")
    dq.add_argument("--tejas-env-file", type=Path, required=True)
    dq.add_argument("--lexicon", default="lexicon_v2.json", help="approved lexicon in .private/wildfire/formulation/")
    gt = commands.add_parser("gate", help="Step 0.4: the agent recommends from one summary, N runs (Tejas calls)")
    gt.add_argument("--summary", type=Path, required=True, help="Phase summary JSON: phase, summary, information_needs")
    gt.add_argument("--domain", default="wildfire-recovery", help="Evidence-service domain to search")
    # One run by default: at temperature 0 repeated runs were identical (2026-12-11, P2: three runs, same output).
    gt.add_argument("--runs", type=int, default=1, choices=range(1, 4))
    gt.add_argument("--tejas-env-file", type=Path, required=True)
    gt.add_argument("--by-need", action="store_true", help="one short agent run per information need, joined per phase")
    gt.add_argument("--lexicon", default="lexicon_v2.json", help="approved lexicon in .private/wildfire/formulation/")
    gt.add_argument("--model", default=MODEL, choices=GATE_MODELS, help="TACC-hosted chat model for the agent")
    gt.add_argument("--needs", help="with --by-need: only these comma-separated need IDs (a trial on one or two)")
    cp = commands.add_parser("compose", help="A8: the agent finds, builds and runs DYNAMO models for the needs")
    cp.add_argument("--tejas-env-file", type=Path, required=True)
    cp.add_argument("--model", default=MODEL, choices=GATE_MODELS, help="TACC-hosted chat model for the agent")
    cp.add_argument("--dynamo-server", type=Path, required=True, help="folder of the dso-dynamo MCP server")
    cp.add_argument("--geo-server", type=Path, required=True, help="folder of the dso-geo MCP server")
    cp.add_argument("--geo-actor", required=True, help="Abaco actor id of the geo metadata actor")
    cp.add_argument("--ckan-url", default="https://ckan.tacc.utexas.edu")
    cp.add_argument("--reference", type=Path, help="flow JSON to judge the result against afterwards (never shown)")
    args = parser.parse_args(argv)

    if args.command == "compose":
        try:
            print(json.dumps(asyncio.run(_compose(args, work, private_root))))
        except (TrialError, FileNotFoundError, PermissionError) as exc:
            print(json.dumps({"status": "stopped", "reason": str(exc)}))
            raise SystemExit(1) from None
        return

    if args.command == "gate":
        try:
            print(json.dumps(asyncio.run(_gate(args, root, work, private_root))))
        except (TrialError, FileNotFoundError, PermissionError) as exc:
            # Safe messages only: never a remote body, header or model exception text.
            print(json.dumps({"status": "stopped", "reason": str(exc)}))
            raise SystemExit(1) from None
        return
    if args.command == "merge-lexicon":
        print(json.dumps(_merge_lexicon(args, work, private_root)))
        return
    if args.command == "draft-summary":
        print(json.dumps(_draft_summary(args, work, private_root)))
        return
    if args.command == "draft-queries":
        print(json.dumps(_draft_queries(args, work, private_root)))
        return
    transcripts = _transcripts(args.transcripts)
    if args.command == "redact":
        totals: Counter[str] = Counter()
        for meeting, transcript in transcripts.items():
            out, counts = redact_transcript(transcript)
            replace_private_json(work / "redacted" / f"{meeting}.json", out, private_root)
            totals.update(counts)
        print(json.dumps({"status": "redacted", "meetings": len(transcripts), "removed": dict(totals)}))
    elif args.command == "revise-lexicon":
        print(
            json.dumps(
                _revise_lexicon(
                    transcripts, args.phase, args.tejas_env_file, work, private_root, base=args.base, out=args.out_name
                )
            )
        )
    elif args.command == "draft-statement":
        print(json.dumps(_draft_statement(transcripts, args.phase, args.tejas_env_file, work, private_root)))
    else:
        per = Counter(phase_of(m).id for m in transcripts)
        print(json.dumps({p.id: {"label": p.label, "meetings": per.get(p.id, 0)} for p in PHASES}))


def _draft_statement(transcripts: dict, phase_id: str, env_file: Path, work: Path, private_root: Path) -> dict:
    from openai import OpenAI

    from idss_agent.cli import load_tejas_env_file

    ledger_path = work / "ledger.json"
    ledger = read_private_json(ledger_path, private_root) if ledger_path.exists() else {"reported": 0, "calls": 0}
    max_out = 600
    if ledger["reported"] + 8_000 + max_out > TOTAL_CEILING:
        raise TrialError("Wildfire token ceiling would be exceeded")
    load_tejas_env_file(env_file)
    base_url = validate_tejas_env()
    items = phase_digest(transcripts, phase_id)
    messages = problem_statement_messages(items, phase_id)
    client = OpenAI(base_url=base_url, api_key=os.environ["OPENAI_API_KEY"], timeout=120)
    reply = client.chat.completions.create(model=MODEL, messages=messages, temperature=0, max_tokens=max_out)
    text = (reply.choices[0].message.content or "").strip()
    used = reply.usage.total_tokens if reply.usage else None
    ledger = {"reported": ledger["reported"] + (used or 0), "calls": ledger["calls"] + 1, "unknown": used is None}
    replace_private_json(ledger_path, ledger, private_root)
    record = {
        "phase": phase_id,
        "meetings": len(items),
        "model": MODEL,
        "prompt_hash": digest(json.dumps(messages, sort_keys=True)),
        "digest": items,
        "statement": text,
        "reported_tokens": used,
    }
    replace_private_json(work / "formulation" / f"{phase_id}-problem-statement.json", record, private_root)
    return {"status": "drafted", "phase": phase_id, "meetings": len(items), "tokens": used, "statement": text}


class WildfireLedger:
    """The wildfire token ledger (.private/wildfire/ledger.json) in the shape the agent middleware calls."""

    def __init__(self, path: Path, private_root: Path, ceiling: int = TOTAL_CEILING):
        self.path, self.private_root, self.ceiling = path, private_root, ceiling
        self.data = read_private_json(path, private_root) if path.exists() else {"reported": 0, "calls": 0}

    def _save(self) -> None:
        replace_private_json(self.path, self.data, self.private_root)

    def before_call(self) -> None:
        if self.data.get("unknown"):
            raise TrialError("A previous model response omitted usage; the ledger needs review")
        if self.data["reported"] >= self.ceiling:
            raise TrialError("Wildfire token ceiling reached")

    def record(self, tokens: int) -> None:
        self.data["reported"] += tokens
        self.data["calls"] += 1
        self._save()

    def mark_unknown(self) -> None:
        self.data["unknown"] = True
        self._save()


async def _gate(args, root: Path, work: Path, private_root: Path) -> dict:
    """Run the agent `--runs` times on one summary; write each run and the gate report under .private."""
    from idss_agent.agents import BoundedChatOpenAI
    from idss_agent.cli import load_tejas_env_file
    from idss_agent.literature import LiteratureService
    from idss_agent.services import EvidenceService, checked_token
    from idss_agent.wildfire.recommend import (
        ALLOWED_DEEP,
        NEED_LIMITS,
        PACE,
        PHASE_LIMITS,
        RecommendAudit,
        gate_report,
        load_analysis_types,
        load_summary,
        need_terms,
        run_by_need,
        run_recommend,
    )

    summary = load_summary(args.summary)
    if args.needs:
        wanted = {n.strip() for n in args.needs.split(",") if n.strip()}
        summary = {**summary, "information_needs": [n for n in summary["information_needs"] if n["id"] in wanted]}
        if not summary["information_needs"]:
            raise TrialError("None of the --needs are in the summary")
    lexicon = read_private_json(work / "formulation" / _file_name(args.lexicon), private_root)
    summary = {
        **summary,
        "information_needs": [{**n, "terms": need_terms(n, lexicon)} for n in summary["information_needs"]],
    }
    types = load_analysis_types(root / "registry" / "overlays" / "analysis_types.json")
    ledger = WildfireLedger(work / "ledger.json", private_root)
    per_run = (
        len(summary["information_needs"]) * NEED_LIMITS.total_tokens if args.by_need else PHASE_LIMITS.total_tokens
    )
    if ledger.data["reported"] + args.runs * per_run > TOTAL_CEILING:
        raise TrialError("Wildfire token ceiling would be exceeded by these runs")
    ledger.before_call()
    token, claims = checked_token(private_root / "tapis-token")
    evidence = EvidenceService(token)
    try:
        # Membership and domain checks happen before any model key is loaded.
        me = await evidence.get("/me")
        if not me.get("username") or me["username"] != claims.get("tapis/username"):
            raise TrialError("Signed-in identity does not match the token")
        domains = (await evidence.get("/domains")).get("domains", [])
        # A draft domain is listed only to its project's reviewers and admins, who may search it (the route checks).
        if not any(d.get("id") == args.domain for d in domains):
            raise TrialError("The literature domain is not visible to this user")
        load_tejas_env_file(args.tejas_env_file)
        base_url = validate_tejas_env()
        literature = LiteratureService(evidence, args.domain)
        gate_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
        out = work / "gate" / gate_id
        records = []

        def new_model():
            return BoundedChatOpenAI(
                model=args.model,
                base_url=base_url,
                api_key=os.environ["OPENAI_API_KEY"],
                max_tokens=2000,
                timeout=120,
                max_retries=0,
                temperature=0,
            )

        def new_audit(limits):
            return RecommendAudit(
                expected_tools=ALLOWED_DEEP, pace=PACE, budget=ledger, limits=limits, require_plan=True
            )

        for n in range(1, args.runs + 1):
            if args.by_need:
                record = await run_by_need(
                    new_model,
                    summary,
                    types,
                    literature.search,
                    literature.passage,
                    domain_id=args.domain,
                    new_audit=lambda: new_audit(NEED_LIMITS),
                )
            else:
                record = await run_recommend(
                    new_model(),
                    summary,
                    types,
                    literature.search,
                    literature.passage,
                    domain_id=args.domain,
                    audit=new_audit(PHASE_LIMITS),
                )
            write_new_private_json(out / f"run-{n}.json", record, private_root)
            records.append(record)
            if ledger.data.get("unknown"):
                break
        report = {
            "gate_id": gate_id,
            "model": args.model,
            "summary_hash": digest(summary),
            "domain": args.domain,
            **gate_report(records),
        }
        write_new_private_json(out / "report.json", report, private_root)
        return {"status": "done", **report, "ledger_reported": ledger.data["reported"]}
    finally:
        await evidence.close()


def _mcp_answer(result) -> object:
    """A tool result as data: structured content when the server gave it, else its text parsed as JSON."""
    if getattr(result, "data", None) is not None:
        return result.data
    if getattr(result, "structured_content", None):
        content = result.structured_content
        return content.get("result", content) if isinstance(content, dict) and set(content) == {"result"} else content
    text = "".join(getattr(part, "text", "") for part in result.content or [])
    try:
        return json.loads(text)
    except ValueError:
        if getattr(result, "is_error", False):
            # The server's own words (for example an argument the tool does not take), so the agent can fix the call.
            return {"error": "tool_error", "message": _without_tokens(text)[:800]}
        return {"text": text[:2000]}


def _without_tokens(text: str) -> str:
    """Text with token-shaped words (three dot-separated parts, long) removed."""
    return re.sub(r"\b[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b", "<token>", text)


async def _compose(args, work: Path, private_root: Path) -> dict:
    """One A8 run: the phase summaries and recommendations in, one stored flow, plan and run out (Tejas calls)."""
    from fastmcp import Client

    from idss_agent.agents import BoundedChatOpenAI
    from idss_agent.cli import load_tejas_env_file
    from idss_agent.services import checked_token
    from idss_agent.wildfire.compose import COMPOSE_LIMITS, ComposeAudit, compose_input, judge, make_tools, run_compose
    from idss_agent.wildfire.recommend import PACE

    phases = [p.id for p in PHASES]
    summaries = {p: read_private_json(work / "summaries" / f"{p}.json", private_root) for p in phases}
    recommendations = {p: read_private_json(work / "recommendations" / f"{p}.json", private_root) for p in phases}
    given = compose_input(summaries, recommendations)
    ledger = WildfireLedger(work / "ledger.json", private_root)
    if ledger.data["reported"] + COMPOSE_LIMITS.total_tokens > TOTAL_CEILING:
        raise TrialError("Wildfire token ceiling would be exceeded by this run")
    ledger.before_call()
    token, _claims = checked_token(private_root / "tapis-token")
    load_tejas_env_file(args.tejas_env_file)
    base_url = validate_tejas_env()
    servers = {
        "dynamo": {"command": "uv", "args": ["run", "--directory", str(args.dynamo_server), "dso-dynamo-mcp"],
                   "env": {"DYNAMO_ENABLE_CATALOG_WRITES": "1"}},
        "geo": {"command": "uv", "args": ["--directory", str(args.geo_server), "run", "dso-geo-mcp"],
                "env": {"GEO_ACTOR_ID": args.geo_actor, "CKAN_URL": args.ckan_url}},
    }
    clients = {name: Client({"mcpServers": {name: config}}) for name, config in servers.items()}
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    out = work / "compose" / run_id
    for client in clients.values():
        await client.__aenter__()
    try:
        listed = {
            name: [{"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
                   for t in await client.list_tools()]
            for name, client in clients.items()
        }

        async def call(server: str, name: str, arguments: dict) -> object:
            return _mcp_answer(await clients[server].call_tool(name, arguments, raise_on_error=False))

        audit = ComposeAudit(limits=COMPOSE_LIMITS, pace=PACE, budget=ledger)
        tools = make_tools(listed, call, audit, lambda: token)
        model = BoundedChatOpenAI(model=args.model, base_url=base_url, api_key=os.environ["OPENAI_API_KEY"],
                                  max_tokens=4000, timeout=180, max_retries=0, temperature=0)
        record = {"run_id": run_id, "model": args.model, "given_hash": digest(given),
                  **await run_compose(model, given, tools, audit)}
    finally:
        for client in clients.values():
            await client.__aexit__(None, None, None)
    write_new_private_json(out / "run.json", record, private_root)
    report = {"run_id": run_id, "status": record["status"], "reason": record["reason"],
              "written": sorted(record["written"]), "calls": record["calls"],
              "reported_tokens": record["reported_tokens"], "ledger_reported": ledger.data["reported"]}
    if args.reference:
        report["judge"] = judge(record, json.loads(args.reference.read_text()))
        write_new_private_json(out / "judge.json", report["judge"], private_root)
    return report


def _texts(folder: Path) -> dict[str, str]:
    return {m: str(t.get("text", "")) for m, t in _transcripts(folder).items()}


def _merge_lexicon(args, work: Path, private_root: Path) -> dict:
    """No model call: keep every approved group and term, add the draft's specific new terms; counts only."""
    from idss_agent.wildfire.summaries import merge_lexicon

    form = work / "formulation"
    base = read_private_json(form / _file_name(args.base), private_root)
    draft = read_private_json(form / _file_name(args.draft), private_root)
    texts = {m: t for m, t in _texts(args.transcripts).items() if phase_of(m).id == args.phase}
    low = {m: t.lower() for m, t in texts.items()}
    terms = {t for g in draft.get("groups", []) for t in g["terms"]}
    meetings_with = {
        term: sum(1 for t in low.values() if re.search(r"\b" + re.escape(term) + r"\b", t)) for term in terms
    }
    merged, left = merge_lexicon(base, draft, meetings_with, len(texts))
    merged.update(
        {
            "name": f"marshall_fire_{args.phase.lower()}",
            "rule": f"add-only merge of {args.draft} into {args.base} (earlier groups and terms kept)",
            "left_out": left,
        }
    )
    replace_private_json(form / _file_name(args.out), merged, private_root)
    added = sum(len(g["terms"]) for g in merged["groups"]) - sum(len(g["terms"]) for g in base["groups"])
    return {
        "status": "merged",
        "phase": args.phase,
        "groups": len(merged["groups"]),
        "added": added,
        "left_out": len(left),
    }


def _draft_summary(args, work: Path, private_root: Path) -> dict:
    """One Tejas call; writes .private/wildfire/summaries/<phase>.json marked as an agent draft."""
    from openai import OpenAI

    from idss_agent.cli import load_tejas_env_file
    from idss_agent.wildfire.recommend import load_summary
    from idss_agent.wildfire.summaries import parse_summary, phase_rates, summary_messages

    previous = load_summary(args.previous.resolve())
    lexicon = read_private_json(work / "formulation" / _file_name(args.lexicon), private_root)
    statement = read_private_json(work / "formulation" / f"{args.phase}-problem-statement.json", private_root)
    rates = phase_rates(_texts(args.transcripts), lexicon)
    messages = summary_messages(
        args.phase, statement["statement"], rates, previous["phase"], previous["information_needs"], lexicon
    )
    ledger = WildfireLedger(work / "ledger.json", private_root)
    if ledger.data["reported"] + 12_000 > TOTAL_CEILING:
        raise TrialError("Wildfire token ceiling would be exceeded")
    load_tejas_env_file(args.tejas_env_file)
    client = OpenAI(base_url=validate_tejas_env(), api_key=os.environ["OPENAI_API_KEY"], timeout=300)
    prev_ids = {n["id"] for n in previous["information_needs"]}
    record, problems, used = None, ["not drafted"], 0
    for _attempt in range(2):
        ledger.before_call()
        reply = client.chat.completions.create(model=args.model, messages=messages, max_tokens=6000)
        tokens = reply.usage.total_tokens if reply.usage else 0
        if tokens:
            ledger.record(tokens)
        else:
            ledger.mark_unknown()
        used += tokens
        record, problems = parse_summary(reply.choices[0].message.content or "", prev_ids)
        if not problems:
            break
    now = rates[args.phase]
    out = {
        "phase": args.phase,
        "status": "agent draft, awaiting review" if not problems else "agent draft with problems",
        "problems": problems,
        "source": (
            f"drafted by {args.model} from {args.lexicon} counts, {now['meetings']} meetings, {now['words']:,} words, "
            f"the {args.phase} problem statement and the {previous['phase']} needs; roles only, no transcript text"
        ),
        "prompt_hash": digest(messages),
        "rates": {p: rates[p] for p in (previous["phase"], args.phase)},
        **record,
    }
    replace_private_json(work / "summaries" / f"{args.phase}.json", out, private_root)
    return {
        "status": out["status"],
        "phase": args.phase,
        "needs": [(n["id"], "continues" if n["continues"] else "new") for n in record["information_needs"]],
        "problems": problems,
        "tokens": used,
    }


def _draft_queries(args, work: Path, private_root: Path) -> dict:
    """One Tejas call; writes .private/wildfire/literature/<phase>-queries.json. No transcript text is sent."""
    from openai import OpenAI

    from idss_agent.cli import load_tejas_env_file
    from idss_agent.wildfire.literature_queries import enforce, parse_queries, query_file, query_messages

    summary = read_private_json(args.summary.resolve(), private_root)
    lexicon = read_private_json(work / "formulation" / _file_name(args.lexicon), private_root)
    known = {n["id"] for n in summary["information_needs"]}
    needs = [n.strip() for n in args.needs.split(",") if n.strip()]
    unknown = [n for n in needs if n not in known]
    if not needs or unknown:
        raise SystemExit(f"Unknown need IDs: {unknown or 'none given'}")
    messages = query_messages(summary, lexicon, needs)
    ledger = WildfireLedger(work / "ledger.json", private_root)
    if ledger.data["reported"] + 5_000 > TOTAL_CEILING:
        raise TrialError("Wildfire token ceiling would be exceeded")
    ledger.before_call()
    load_tejas_env_file(args.tejas_env_file)
    client = OpenAI(base_url=validate_tejas_env(), api_key=os.environ["OPENAI_API_KEY"], timeout=180)
    reply = client.chat.completions.create(model=MODEL, messages=messages, temperature=0, max_tokens=1200)
    used = reply.usage.total_tokens if reply.usage else 0
    if used:
        ledger.record(used)
    else:
        ledger.mark_unknown()
    kept, rejected = enforce(parse_queries(reply.choices[0].message.content or ""), needs)
    record = query_file(kept, summary, model=MODEL, prompt_hash=digest(messages))
    record["rejected"] = rejected
    phase = summary.get("phase", "phase")
    replace_private_json(work / "literature" / f"{phase}-queries.json", record, private_root)
    return {
        "status": "drafted",
        "phase": phase,
        "needs_without_queries": [n for n in needs if n not in kept],
        "queries": {n: q for n, q in kept.items()},
        "rejected": len(rejected),
        "tokens": used,
    }


def _revise_lexicon(
    transcripts: dict,
    phase_id: str,
    env_file: Path,
    work: Path,
    private_root: Path,
    *,
    base: str = "lexicon_v1.json",
    out: str = "lexicon_v2",
) -> dict:
    """One Tejas call; writes <out>_draft.json and <out>_review.csv; prints counts only."""
    import csv
    import io

    from openai import OpenAI

    from idss_agent.cli import load_tejas_env_file
    from idss_agent.wildfire.revise import candidate_terms, enforce, parse_groups, review_rows, revise_messages

    form = work / "formulation"
    statement = read_private_json(form / f"{phase_id}-problem-statement.json", private_root)["statement"]
    if "/" in base or "/" in out or base.startswith(".") or out.startswith("."):
        raise TrialError("--base and --out-name are file names inside the formulation folder")
    lexicon = read_private_json(form / base, private_root)
    everything = {m: str(t.get("text", "")) for m, t in transcripts.items()}
    texts = {m: v for m, v in everything.items() if phase_of(m).id == phase_id}
    candidates = candidate_terms(texts, background=everything)
    messages = revise_messages(statement, lexicon, candidates, len(texts))
    ledger = WildfireLedger(work / "ledger.json", private_root)
    if ledger.data["reported"] + 10_000 > TOTAL_CEILING:
        raise TrialError("Wildfire token ceiling would be exceeded")
    ledger.before_call()
    load_tejas_env_file(env_file)
    client = OpenAI(base_url=validate_tejas_env(), api_key=os.environ["OPENAI_API_KEY"], timeout=180)
    reply = client.chat.completions.create(model=MODEL, messages=messages, temperature=0, max_tokens=2500)
    used = reply.usage.total_tokens if reply.usage else 0
    if used:
        ledger.record(used)
    else:
        ledger.mark_unknown()
    draft, rejected = enforce(parse_groups(reply.choices[0].message.content or ""), lexicon, candidates)
    draft.update(
        {
            "name": f"marshall_fire_{phase_id.lower()}_{out}_draft",
            "rule": f"agent-grouped; terms only from {base} or words said in 2+ meetings; awaiting review",
            "prompt_hash": digest(messages),
        }
    )
    replace_private_json(form / f"{out}_draft.json", {**draft, "rejected": rejected}, private_root)
    rows = review_rows(draft, lexicon, texts)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=["group", "term", "source", "times_said", "meetings", "keep"])
    writer.writeheader()
    writer.writerows({**r, "keep": ""} for r in rows)
    path = form / f"{out}_review.csv"
    path.write_text(buffer.getvalue())
    path.chmod(0o600)
    return {
        "status": "drafted",
        "phase": phase_id,
        "meetings": len(texts),
        "candidates": len(candidates),
        "groups": len(draft["groups"]),
        "terms": len(rows),
        "new_terms": sum(r["source"] == "meetings" for r in rows),
        "rejected": len(rejected),
        "tokens": used,
    }
