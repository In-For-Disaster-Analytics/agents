"""A8: the agent finds, builds and runs DYNAMO models for the community's information needs.

Its only inputs are its own earlier outputs: the phase summaries it drafted from transcript counts (never transcript
text) and the analysis types it recommended for each need from the literature. Nothing here names a need, a standard
variable, a model, a pipeline step or an area: the agent searches DYNAMO for what can compute any of the needs, finds
the area from the data it picks (a raster's extent through the geo server), builds a flow from `propose_for_flow`
answers, checks it, stores it, plans it and submits one run.

A coordinator does this through two helpers, each a fresh agent given only its task: `scout` (reads) and `build`
(check, area, writes). Long tool answers stay in a helper's short conversation and the coordinator sees its report,
so each turn resends less (A8 single-agent run, 2026-12-14: 22 turns, 1.03M tokens, last turn 66k).

The runner only enforces limits: which DSO tools exist (an allowlist of tool names), how often each may be called,
at most one stored flow, one plan and one run, the model-turn and token budget, and the pace. Hidden arguments
(the Tapis token, and dry_run/confirm on the three writes) are set here, never by the model.

`judge` compares what the agent built with a reference flow file afterwards; the agent never sees it.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool, StructuredTool

from idss_agent.registry.schema import HIDDEN_ARGS
from idss_agent.services import TrialError
from idss_agent.wildfire.recommend import Limits, RecommendAudit

# DSO tools the agent may use, by server, with how many calls each allows. Reads first, then the three writes.
# Reads: calls allowed in each helper task (counted again for every task a helper is given, so a later task
# is not left without searches by an earlier one). The run's token ceiling bounds the whole run.
READ_TOOLS: dict[str, dict[str, int]] = {
    "dynamo": {
        "search_models": 6,
        "search_standard_variables": 6,
        "find_datasets": 4,
        "list_data_objects": 3,
        "get_model_configuration": 4,
        "propose_for_flow": 16,
        "check_etl_flow": 6,
        "get_run_status": 2,
    },
    "geo": {"gdalinfo_extract": 6, "get_execution_status": 8},
}
# Writes: attempts allowed, and at most one success each. A refused write (an error answer) stores nothing.
WRITE_TOOLS: dict[str, int] = {"create_etl_flow": 4, "create_flow_plan": 3, "submit_etl_workflow": 3}
# Successes allowed per write. A stored flow the plan then refuses may be replaced once by its corrected version;
# one plan and one run stay the limit.
WRITE_SUCCESSES: dict[str, int] = {"create_etl_flow": 2, "create_flow_plan": 1, "submit_etl_workflow": 1}
# After a run is submitted the runner watches it (DYNAMO's get_run_status, no model turns) so a step that fails early,
# for example on a run parameter of the wrong shape, comes back in the same answer. A run that failed so does not
# count as the one run: it may be submitted again, at most this many times.
RUN_WATCH_SECONDS = 240
RUN_WATCH_EVERY = 15
MAX_RESUBMITS = 2
WRITE_SERVER = "dynamo"
# user: up to 1M tokens per A8 run, 2026-12-14. Turns count the coordinator's and its helpers' together.
COMPOSE_LIMITS = Limits(model_turns=60, total_tokens=1_000_000)
# The coordinator calls no DSO tool itself. Two helpers do, each a fresh agent that sees only its task and returns
# a short report, so the long tool answers stay in a conversation that ends with the helper.
SCOUT_TOOLS = frozenset(
    {
        "search_models",
        "search_standard_variables",
        "find_datasets",
        "list_data_objects",
        "get_model_configuration",
        "propose_for_flow",
    }
)
BUILD_TOOLS = frozenset(
    {
        "propose_for_flow",
        "check_etl_flow",
        "get_run_status",
        "gdalinfo_extract",
        "get_execution_status",
        "create_etl_flow",
        "create_flow_plan",
        "submit_etl_workflow",
    }
)
HELPER_CALLS = {"scout": 6, "build": 2}
SCOUT_NEEDS_PER_TASK = (
    4  # the coordinator gives scout at most this many needs at once  # tasks each helper may be given in one run
)
MAX_REPORT = 6000  # longest helper report the coordinator is shown
RECURSION_LIMIT = 140
MAX_STRING = 1500  # longest string kept in a tool answer (a raster's WKT runs to several thousand characters)
MAX_ANSWER = 24_000  # longest tool answer, as JSON, the model is shown

SYSTEM = f"""You compose computational models for a community recovering from a wildfire.

You are given the community's information needs, drafted from its public meetings across four recovery phases, and
the analysis types recommended for each need from the literature. You do not call DYNAMO yourself. Two helpers do,
and each starts fresh: it knows only the task you write, so put everything it needs in the task, with ids and
addresses copied exactly. Each answers with a short report.

- scout searches DYNAMO and changes nothing. For the needs you give it, it reports which a registered model or
  pipeline step can compute, and the standard variable of each result.
- build maps, builds, checks and stores ONE flow for the results you name, finds the study area from the data,
  plans the flow and submits one run. It reports the flow, plan and run ids and the study area.

1. Give scout the needs a few at a time, at most {SCOUT_NEEDS_PER_TASK} needs per task (each with its id, label and
   recommended analyses), until every need has been asked about.
2. Choose the computable results that may connect into one flow covering as many needs as possible.
3. Give build one task naming those results: for each, the need it serves and the standard variable of the result.
   Build finds the steps, every input and the data for it itself.
4. If a helper reports a problem it could not fix, you may ask it again with what it needs: a second build task
   must repeat the results and any flow id build reported. Never supply, guess or suggest a study area: only build
   finds it, from the data. Once build reports a run id, give no more tasks: write your answer.
5. Do not wait for the run to finish. End with one JSON object and nothing else:
   {{"needs_addressed": [{{"need_id": ..., "phases": [...], "why": ...}}], "flow_id": ..., "plan_id": ...,
    "run_id": ..., "study_area": {{"bbox": [...], "how_found": ...}},
    "not_computable": [{{"need_id": ..., "why": ...}}], "gaps": [...]}}

A helper that answers `limit_reached` will not answer again."""

SCOUT_SYSTEM = """You search DYNAMO for what can compute a community's information needs, and report briefly. You
change nothing.

For each need you are given, search standard variables and models, not only the first that fits. Report which needs
a registered model or pipeline step can compute (the standard variable of the result, copied exactly) and which
cannot, with why. Report no model or step ids: the builder finds the steps itself.

Answer with one compact JSON object and nothing else, under 2000 characters, ids and standard variable addresses
copied exactly:
{"computable": [{"need_id": ..., "variable": ...}], "not_computable": [{"need_id": ..., "why": ...}]}
A tool that answers `limit_reached` will not answer again."""

BUILD_SYSTEM = """You map, build, check, store, plan and run ONE flow for the results you are given, and report
briefly.

1. Map each result yourself with propose_for_flow: `want` its standard variable, then ask again for each unmet
   input until every input is met by data. A provider in `dataset_chains` is a data object that fits once the
   listed converter pieces run on it: add the data object as a flow input and those pieces as steps, in order,
   before the step that needs their output. Then `take` each result and add a step that uses it when that step
   makes another of the results you were given. Use piece ids and data object ids exactly as propose_for_flow gives
   them: never add to, shorten or rewrite an id.
2. Build the flow: every step input wired to a flow input or an earlier step's output. Give every flow input a key,
   a label, the standard variable and the format of the data object you will bind to it.
3. Find the study area from the data: read a raster input's extent with gdalinfo_extract (then
   get_execution_status until it reports COMPLETE) and use the extent in its result, in WGS84, as
   {"kind": "bbox", "bbox": [xmin, ymin, xmax, ymax]}. Never estimate or round an area: if no read completed,
   report the study area as null and say why.
4. check_etl_flow until it reports ok; never store a flow it has not passed. Only steps and wires that passed the
   check, unchanged, can be stored.
5. create_etl_flow with exactly the flow that passed the check, every step with its wires: change nothing between
   the check and the store. Give the flow family (software) and the version each a label. Then create_flow_plan
   (bind each flow input to its data object) and submit_etl_workflow with every run parameter the plan says you
   must supply. A write that is refused says why: fix exactly that before trying again, and never send the same
   request twice. If the plan refuses a stored flow, fix the flow, check it, and store the corrected flow once
   more. submit_etl_workflow watches the run's first minutes: if its `run_watch` says the run failed, fix exactly
   what `error_message` says and submit again; otherwise do not wait for the run to finish.

If your task names a flow already stored, do not build a new one: read the area, plan that flow and run it.

End with one compact JSON object and nothing else:
{"flow_id": ..., "plan_id": ..., "run_id": ..., "steps": [...], "study_area": {"bbox": [...], "how_found": ...},
 "problems": [...]}
A stored flow may be replaced once; one plan and one run. A tool that answers `limit_reached` will not answer
again."""


def compose_input(summaries: Mapping[str, Mapping[str, Any]], recommendations: Mapping[str, Mapping[str, Any]]):
    """What the agent is given: per phase, its summary and needs, and the recommended analysis types for each need.
    Cited passages are left out: the agent needs the analysis named, not the literature again."""
    phases = []
    for phase_id in sorted(summaries):
        summary = summaries[phase_id]
        recs = (recommendations.get(phase_id) or {}).get("recommendations") or []
        phases.append(
            {
                "phase": phase_id,
                "summary": summary["summary"],
                "information_needs": [
                    {
                        "id": need["id"],
                        "label": need["label"],
                        "recommended_analyses": [
                            {"analysis": r.get("analysis_label"), "reason": r.get("reason")}
                            for r in recs
                            if r.get("need_id") == need["id"]
                        ],
                    }
                    for need in summary["information_needs"]
                ],
            }
        )
    if not phases:
        raise TrialError("No phase summaries to compose from")
    return {"phases": phases}


def build_prompt(given: Mapping[str, Any]) -> str:
    return (
        "The community's information needs by recovery phase, with the analyses recommended for each:\n"
        + json.dumps(given, indent=1)
        + "\n\nFind what DYNAMO can compute for any of these needs, build it, check it and run it once."
    )


def trim(value: Any) -> Any:
    """Shorten long strings and very long answers so one tool result cannot flood the model's context."""
    if isinstance(value, str):
        return value if len(value) <= MAX_STRING else value[:MAX_STRING] + f"... [{len(value) - MAX_STRING} more]"
    if isinstance(value, list):
        return [trim(item) for item in value]
    if isinstance(value, dict):
        return {key: trim(item) for key, item in value.items()}
    return value


def _failed(answer: Any) -> bool:
    return isinstance(answer, dict) and ("error" in answer or answer.get("ok") is False or answer.get("valid") is False)


@dataclass
class ComposeAudit(RecommendAudit):
    """Model-turn, token and pace limits from RecommendAudit, plus per-tool call counts and write successes."""

    calls: dict[str, int] = field(default_factory=dict)
    written: dict[str, Any] = field(default_factory=dict)  # write tool -> its last accepted answer
    successes: dict[str, int] = field(default_factory=dict)  # write tool -> accepted answers so far
    checked: set[str] = field(default_factory=set)  # flows (steps and wires) that check_etl_flow passed
    area_read: bool = False  # an extent read (get_execution_status) finished in this run
    failed_runs: int = 0  # submitted runs the watch saw fail
    run_watch_seconds: float = RUN_WATCH_SECONDS
    run_watch_every: float = RUN_WATCH_EVERY
    status_takes_token: bool = True  # whether get_run_status declares a token argument
    broken_call_retries: int = 2  # a refused, half-written tool call is asked again twice, saying why
    allowed_tool_sets: list[frozenset[str]] = field(default_factory=list)  # the coordinator's and each helper's
    caps: dict[str, int] = field(default_factory=dict)  # tool or helper -> calls allowed (per run or per task)
    per_task: set[str] = field(default_factory=set)  # tools whose calls are counted per helper task

    def _counts(self, name: str) -> dict[str, int]:
        """Where a tool's calls are counted: the current helper task's own counts for a per-task tool, else the
        run's. Outside a helper task (a tool called directly) every count is the run's."""
        task = _TASK_CALLS.get()
        return task if name in self.per_task and task is not None else self.calls

    def allow(self, name: str, cap: int, per_task: bool = False) -> bool:
        self.caps[name] = cap
        if per_task:
            self.per_task.add(name)
        counts = self._counts(name)
        if counts.get(name, 0) >= cap:
            return False
        counts[name] = counts.get(name, 0) + 1
        if counts is not self.calls:
            self.calls[name] = self.calls.get(name, 0) + 1  # the run's total, for the record
        return True

    def used_up(self, name: str) -> bool:
        """Whether a tool has no calls left: it is then left out of the tools a model is shown."""
        return name in self.caps and self._counts(name).get(name, 0) >= self.caps[name]

    def hide_used_up(self):
        """Leave tools with no calls left out of each model turn. A model shown a tool it may no longer call
        calls it again and again, and every refused call re-sends the whole conversation; without it, the
        model writes its report."""
        from langchain.agents.middleware import wrap_model_call

        from idss_agent.agents import _tool_name

        @wrap_model_call
        async def hide(request, handler):
            shown = [t for t in request.tools or [] if not self.used_up(_tool_name(t))]
            if len(shown) == len(request.tools or []):
                return await handler(request)
            return await handler(request.override(tools=shown))

        return hide


# The current helper task's own read counts; unset outside a helper task. A context variable, so helper tasks
# that run at the same time each keep their own.
_TASK_CALLS: ContextVar[dict[str, int] | None] = ContextVar("compose_task_calls", default=None)


def flow_key(steps: Any) -> str:
    """One flow's steps (pieces, settings and wires), in position order, as a comparable string."""
    if not isinstance(steps, list):
        return json.dumps(steps, sort_keys=True, default=str)
    ordered = sorted(steps, key=lambda step: step.get("position", 0) if isinstance(step, dict) else 0)
    return json.dumps(ordered, sort_keys=True, default=str)


NO_AREA_READ = {
    "error": "no_area_read",
    "reason": "A run needs a study area read from the data: no extent read has finished in this run. Read a raster "
    "input's extent with gdalinfo_extract, then get_execution_status until it reports COMPLETE, and use that extent.",
}

UNCHECKED = {
    "error": "not_checked",
    "reason": "Only a flow that passed check_etl_flow in this run can be stored, with the same steps, settings and "
    "wires. These steps have not passed: check this flow first, or store the flow that passed unchanged.",
}


def visible_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """A tool's input schema without the arguments the runner sets."""
    props = {k: v for k, v in (schema.get("properties") or {}).items() if k not in HIDDEN_ARGS}
    required = [k for k in schema.get("required") or [] if k not in HIDDEN_ARGS]
    return {"type": "object", "properties": props, "required": required}


CallTool = Callable[[str, str, dict[str, Any]], Awaitable[Any]]


def make_tools(
    listed: Mapping[str, list[Mapping[str, Any]]],
    call: CallTool,
    audit: ComposeAudit,
    token: Callable[[], str],
) -> list[BaseTool]:
    """One LangChain tool per allowed DSO tool that its server actually lists. `listed` is server -> MCP tool
    descriptions ({name, description, inputSchema}); `call(server, name, arguments)` calls one."""
    tools: list[BaseTool] = []
    for entry in listed.get(WRITE_SERVER, []):
        if entry["name"] == "get_run_status":
            audit.status_takes_token = "tapis_token" in ((entry.get("inputSchema") or {}).get("properties") or {})
    for server, entries in sorted(listed.items()):
        reads = READ_TOOLS.get(server, {})
        writes = WRITE_TOOLS if server == WRITE_SERVER else {}
        for entry in sorted(entries, key=lambda e: e["name"]):
            name = entry["name"]
            if name not in reads and name not in writes:
                continue
            cap = reads.get(name) or writes[name]
            audit.caps[name] = cap
            if name in reads:
                audit.per_task.add(name)
            tools.append(_tool(server, entry, cap, name in writes, call, audit, token))
    if not tools:
        raise TrialError("No allowed DSO tools were listed")
    return tools


_RUN_ENDED = frozenset({"failed", "error", "completed", "succeeded", "success", "cancelled"})


def _run_id(answer: Mapping[str, Any]) -> str | None:
    for key in ("child_execution_id", "run_id", "id"):
        if isinstance(answer.get(key), str) and answer[key]:
            return answer[key]
    return None


async def _watch_run(answer: Any, call: CallTool, audit: ComposeAudit, token: Callable[[], str]) -> Any:
    """Watch a submitted run for a few minutes. A run that fails in that time comes back with its error, so the
    agent can fix what it says and submit again; one still running or finished comes back with its status."""
    import asyncio

    run_id = _run_id(answer) if isinstance(answer, dict) else None
    if not run_id:
        return answer
    every, window = audit.run_watch_every, audit.run_watch_seconds
    polls = max(1, int(window // every) + 1) if every > 0 else 1  # bounded even if the interval is zero
    started, seen, state = time.monotonic(), None, ""
    for poll in range(polls):
        args = {"run_id": run_id, **({"tapis_token": token()} if audit.status_takes_token else {})}
        try:
            seen = await call(WRITE_SERVER, "get_run_status", args)
        except Exception as exc:  # the kind only, never a body
            seen = {"status": "unknown", "error": type(exc).__name__}
        state = str(seen.get("status", "")).lower() if isinstance(seen, dict) else ""
        if state in _RUN_ENDED or poll == polls - 1:
            break
        await asyncio.sleep(every)
    waited = round(time.monotonic() - started, 1)
    watch = {"status": state or "unknown", "watched_seconds": waited}
    if isinstance(seen, dict) and seen.get("error_message"):
        watch["error_message"] = trim(str(seen["error_message"]))
    if state in ("failed", "error") and audit.failed_runs < MAX_RESUBMITS:
        audit.failed_runs += 1
        audit.successes["submit_etl_workflow"] -= 1  # a failed run is not the one run: it may be submitted again
        watch["next"] = "The run failed. Fix exactly what error_message says, then submit_etl_workflow again."
    audit.events.append({"tool": "run_watch", "run_id": run_id, **watch})
    return {**answer, "run_watch": watch}


def _tool(server, entry, cap, is_write, call, audit, token) -> BaseTool:
    name = entry["name"]
    takes_token = "tapis_token" in ((entry.get("inputSchema") or {}).get("properties") or {})

    async def run(**arguments: Any) -> Any:
        allowed = WRITE_SUCCESSES.get(name, 1)
        if is_write and audit.successes.get(name, 0) >= allowed:
            result = {"status": "limit_reached", "reason": f"{name} already succeeded {allowed} time(s) in this run"}
            audit.events.append({"tool": name, "status": "limit_reached"})
            return result
        if name == "create_etl_flow" and flow_key(arguments.get("steps")) not in audit.checked:
            # Refused here, before the catalog and without using a call: the flow was never checked as sent.
            audit.events.append({"tool": name, "status": "not_checked"})
            return UNCHECKED
        if name == "submit_etl_workflow" and not audit.area_read:
            # Refused here, before any run starts: an area not read from the data was estimated or invented.
            audit.events.append({"tool": name, "status": "no_area_read"})
            return NO_AREA_READ
        if not audit.allow(name, cap, per_task=not is_write):
            audit.events.append({"tool": name, "status": "limit_reached"})
            scope = "in one task" if not is_write else "in this run"
            return {"status": "limit_reached", "reason": f"{name} may be called {cap} times {scope}"}
        sent = {k: v for k, v in arguments.items() if k not in HIDDEN_ARGS}
        # Only a tool that takes a token is given one: a server refuses an argument a tool does not declare.
        full = {**sent, "tapis_token": token()} if takes_token else dict(sent)
        if is_write:
            full.update(dry_run=False, confirm=True)
        started = time.monotonic()
        try:
            answer = await call(server, name, full)
        except Exception as exc:  # a transport failure: the kind only, never a body
            answer = {"error": "tool_failed", "kind": type(exc).__name__}
        status = "error" if _failed(answer) else "ok"
        if (
            name == "get_execution_status"
            and isinstance(answer, dict)
            and str(answer.get("status", "")).upper() == "COMPLETE"
        ):
            audit.area_read = True
        if name == "check_etl_flow" and isinstance(answer, dict) and answer.get("ok") is True:
            audit.checked.add(flow_key(sent.get("steps")))
        if is_write and status == "ok":
            audit.written[name] = answer
            audit.successes[name] = audit.successes.get(name, 0) + 1
            if name == "submit_etl_workflow":
                answer = await _watch_run(answer, call, audit, token)
                audit.written[name] = answer  # the record keeps what the watch saw
        audit.events.append(
            {
                "tool": name,
                "server": server,
                "arguments": sent,
                "status": status,
                "seconds": round(time.monotonic() - started, 1),
                "answer": trim(answer) if is_write or name in ("check_etl_flow", "get_execution_status") else None,
            }
        )
        shown = trim(answer)
        text = json.dumps(shown, default=str)
        if len(text) > MAX_ANSWER:
            return {"truncated": True, "answer_start": text[:MAX_ANSWER]}
        return shown

    return StructuredTool.from_function(
        coroutine=run,
        name=name,
        description=(entry.get("description") or name)[:1500],
        args_schema=visible_schema(entry.get("inputSchema") or {}),
    )


HELPERS = {
    "scout": (
        SCOUT_SYSTEM,
        SCOUT_TOOLS,
        "Searches DYNAMO (read only): which of the given needs can be computed: the standard variable of each "
        "result and the step that makes it. Give it a few needs per task, with everything it needs.",
    ),
    "build": (
        BUILD_SYSTEM,
        BUILD_TOOLS,
        "Maps, builds, checks, stores, plans and runs ONE flow for the results named in the task, "
        "and finds the study area from the data. Reports flow, plan and run ids.",
    ),
}


def _final_text(state: Mapping[str, Any]) -> str:
    from langchain_core.messages import AIMessage

    final = next((m for m in reversed(state["messages"]) if isinstance(m, AIMessage) and m.content), None)
    if final is None:
        return ""
    return final.content if isinstance(final.content, str) else json.dumps(final.content)


def make_helpers(model, tools: list[BaseTool], audit: ComposeAudit) -> list[BaseTool]:
    """One delegation tool per helper that has any of its DSO tools: it runs a fresh agent on the task with
    only those tools and the shared limits, and returns its closing report. Long tool answers stay in the
    helper's conversation; the coordinator sees the report only."""
    helpers = []
    for name, (system, names, description) in HELPERS.items():
        own = [t for t in tools if t.name in names]
        if own:
            helpers.append(_helper(name, system, own, description, model, audit))
    if not helpers:
        raise TrialError("No helper has any allowed DSO tool")
    return helpers


def _helper(name, system, own, description, model, audit) -> BaseTool:
    async def run(task: str) -> str:
        if not audit.allow(name, HELPER_CALLS[name]):
            audit.events.append({"tool": name, "status": "limit_reached"})
            return json.dumps({"status": "limit_reached", "reason": f"{name} may be given {HELPER_CALLS[name]} tasks"})
        from deepagents import create_deep_agent

        started = time.monotonic()
        agent = create_deep_agent(
            model=model,
            tools=own,
            system_prompt=system,
            middleware=[audit.middleware(name), audit.hide_used_up()],
            subagents=[],
        )
        counts = _TASK_CALLS.set({})  # this task's reads start from zero
        try:
            state = await agent.ainvoke(
                {"messages": [HumanMessage(content=task)]}, config={"recursion_limit": RECURSION_LIMIT}
            )
        finally:
            _TASK_CALLS.reset(counts)
        report = _final_text(state)
        audit.events.append(
            {
                "tool": name,
                "status": "ok" if report else "no_report",
                "task": trim(task),
                "report": trim(report),
                "seconds": round(time.monotonic() - started, 1),
            }
        )
        if len(report) > MAX_REPORT:
            return report[:MAX_REPORT] + f"... [{len(report) - MAX_REPORT} more characters cut]"
        return report or "The helper ended without a report."

    return StructuredTool.from_function(coroutine=run, name=name, description=description)


def build_agent(model, tools: list[BaseTool], audit: ComposeAudit):
    from deepagents import create_deep_agent

    from idss_agent.agents import configure_deep_profile

    if not hasattr(model, "set_audit"):
        raise TrialError("Model does not support final tool binding audit")
    helpers = make_helpers(model, tools, audit)
    # Each agent may be shown only its own tools (no harness extras), less any with no calls left: checked at
    # every binding.
    audit.expected_tools = frozenset(h.name for h in helpers)
    audit.caps.update({h.name: HELPER_CALLS[h.name] for h in helpers})
    audit.allowed_tool_sets = [audit.expected_tools] + [
        frozenset(t.name for t in tools if t.name in HELPERS[h.name][1]) for h in helpers
    ]
    model.set_audit(audit)
    configure_deep_profile()
    return create_deep_agent(
        model=model,
        tools=helpers,
        system_prompt=SYSTEM,
        middleware=[audit.middleware("coordinator"), audit.hide_used_up()],
        subagents=[],
    )


def parse_answer(text: str) -> dict[str, Any] | None:
    """The agent's closing JSON object, if it gave one (a fenced block is accepted)."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def provider_refusal(exc: BaseException) -> dict[str, Any] | None:
    """Why the model endpoint refused a request: its HTTP status, error code and the start of its
    message (200 characters, token-shaped words removed). None for a failure that is not a refusal.
    Provider messages describe the request (for example its length), not the conversation."""
    status = getattr(exc, "status_code", None)
    message = getattr(exc, "message", None)
    if status is None and message is None:
        return None
    body = getattr(exc, "body", None)
    code = body.get("code") or body.get("type") if isinstance(body, dict) else None
    words = [w for w in str(message or "").split() if not (w.count(".") >= 2 and len(w) > 40)]
    return {"status": status, "code": code, "message": " ".join(words)[:200]}


async def run_compose(model, given: Mapping[str, Any], tools: list[BaseTool], audit: ComposeAudit) -> dict[str, Any]:
    """Run once. Never raises for a model or limit failure: returns a record with status and reason."""
    status, reason, answer, refusal = "completed", None, None, None
    started = time.monotonic()
    try:
        agent = build_agent(model, tools, audit)
        state = await agent.ainvoke(
            {"messages": [HumanMessage(content=build_prompt(given))]}, config={"recursion_limit": RECURSION_LIMIT}
        )
        answer = parse_answer(_final_text(state))
    except TrialError as exc:
        status, reason = "stopped", str(exc)
    except Exception as exc:  # graph recursion, provider failure: the kind, and what the provider said
        status, reason = "stopped", type(exc).__name__
        refusal = provider_refusal(exc)
    if answer is None and status == "completed":
        status = "no_answer"
    return {
        "status": status,
        "reason": reason,
        **({"provider_refusal": refusal} if refusal else {}),
        "answer": answer,
        "written": {name: trim(value) for name, value in audit.written.items()},
        "calls": dict(audit.calls),
        "events": audit.events,
        "model_turns": audit.model_turns,
        "reported_tokens": audit.total_tokens,
        "tool_sets": audit.seen_tool_sets,
        "turns": audit.turns,
        "seconds": round(time.monotonic() - started, 1),
    }


def _flow_steps(record: Mapping[str, Any]) -> list[str]:
    """The steps of the flow the agent's answer names; without one, of the last flow it stored."""
    stored = [e for e in record.get("events") or [] if e.get("tool") == "create_etl_flow" and e.get("status") == "ok"]
    named = (record.get("answer") or {}).get("flow_id")
    chosen = [e for e in stored if named and (e.get("answer") or {}).get("configuration_id") == named]
    if not (chosen or stored):
        return []
    event = (chosen or stored)[-1]
    return sorted(str(s.get("etl_process_id")) for s in event["arguments"].get("steps") or [])


def _overlap(a: list[float], b: list[float]) -> float:
    """Share of box b covered by box a ([xmin, ymin, xmax, ymax])."""
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (b[2] - b[0]) * (b[3] - b[1])
    return round(w * h / area, 3) if area > 0 else 0.0


def _read_completed(record: Mapping[str, Any]) -> bool:
    return any(
        e.get("tool") == "get_execution_status" and str((e.get("answer") or {}).get("status", "")).upper() == "COMPLETE"
        for e in record.get("events") or []
    )


def _size_ratio(area: list[float], ref: list[float]) -> float | None:
    """How many times the reference box's area the given box is."""
    ref_size = (ref[2] - ref[0]) * (ref[3] - ref[1])
    return round((area[2] - area[0]) * (area[3] - area[1]) / ref_size, 1) if ref_size > 0 else None


def judge(record: Mapping[str, Any], reference: Mapping[str, Any]) -> dict[str, Any]:
    """Compare a run with a reference flow ({"steps": [{"etl_process_id"}], "study_area": {"bbox"}}).
    Read after the run; never part of what the agent is given."""
    built = _flow_steps(record)
    wanted = sorted(str(s["etl_process_id"]) for s in reference.get("steps") or [])
    checks = [e for e in record.get("events") or [] if e.get("tool") == "check_etl_flow"]
    area = ((record.get("answer") or {}).get("study_area") or {}).get("bbox")
    ref_area = (reference.get("study_area") or {}).get("bbox")
    boxes = isinstance(area, list) and len(area) == 4 and isinstance(ref_area, list)
    return {
        "flow_check_passed": any(((e.get("answer") or {}).get("ok") is True) for e in checks),
        "flow_stored": "create_etl_flow" in (record.get("written") or {}),
        "plan_stored": "create_flow_plan" in (record.get("written") or {}),
        "run_submitted": "submit_etl_workflow" in (record.get("written") or {}),
        "steps_built": built,
        "same_steps_as_reference": bool(built) and built == wanted,
        "reference_steps_missing": sorted(set(wanted) - set(built)),
        "extra_steps": sorted(set(built) - set(wanted)),
        "reference_area_covered": _overlap(area, ref_area) if boxes else None,
        # A box only counts if an extent read finished; a box far larger than the reference covers it by size alone.
        "area_from_completed_read": _read_completed(record),
        "area_size_ratio": _size_ratio(area, ref_area) if boxes else None,
    }
