"""A8 compose runner: what the agent is given, tool limits and hidden arguments, and the judge. No network or model."""

import asyncio
import json

import pytest
from deepagents import GeneralPurposeSubagentProfile, HarnessProfile, register_harness_profile
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from idss_agent.agents import HIDDEN_TOOLS
from idss_agent.preflight import StubModel
from idss_agent.wildfire.compose import (
    BUILD_SYSTEM,
    BUILD_TOOLS,
    COMPOSE_LIMITS,
    HELPER_CALLS,
    SCOUT_SYSTEM,
    SCOUT_TOOLS,
    SYSTEM,
    ComposeAudit,
    build_prompt,
    compose_input,
    judge,
    make_tools,
    run_compose,
    trim,
)

USAGE = {"input_tokens": 50, "output_tokens": 50, "total_tokens": 100}
SUMMARIES = {
    "P1": {
        "summary": "Officials discuss clearing burned lots.",
        "information_needs": [{"id": "need-a", "label": "Need A"}, {"id": "need-b", "label": "Need B"}],
    },
    "P2": {
        "summary": "Residents ask about returning home.",
        "information_needs": [{"id": "need-a", "label": "Need A"}],
    },
}
RECS = {
    "P1": {
        "recommendations": [
            {
                "need_id": "need-a",
                "analysis_label": "Analysis A",
                "reason": "Because.",
                "evidence": [{"passage": "SECRET"}],
                "analysis_type_id": "unlisted:a",
            }
        ]
    }
}


def _schema(*names, token=True):
    hidden = ("tapis_token", "dry_run", "confirm") if token else ()
    return {"type": "object", "properties": {n: {"type": "string"} for n in (*names, *hidden)}}


LISTED = {
    "dynamo": [
        # Like the real search tools: no token argument.
        {"name": "search_models", "description": "Search models.", "inputSchema": _schema("query", token=False)},
        {"name": "propose_for_flow", "description": "Propose.", "inputSchema": _schema("want")},
        {"name": "check_etl_flow", "description": "Check.", "inputSchema": _schema("steps")},
        {"name": "create_etl_flow", "description": "Store.", "inputSchema": _schema("configuration", "steps")},
        {"name": "create_flow_plan", "description": "Plan.", "inputSchema": _schema("flow_id")},
        {"name": "submit_etl_workflow", "description": "Run.", "inputSchema": _schema("plan_id")},
        {"name": "cancel_run", "description": "Not allowed.", "inputSchema": _schema("run_id")},
    ],
    "geo": [
        {"name": "gdalinfo_extract", "description": "Extent.", "inputSchema": _schema("resource_id")},
        {"name": "get_execution_status", "description": "Status.", "inputSchema": _schema("execution_id")},
        {"name": "convert_to_cog", "description": "Not allowed.", "inputSchema": _schema("resource_id")},
    ],
}


class FakeDSO:
    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    async def __call__(self, server, name, arguments):
        self.calls.append((server, name, arguments))
        queue = self.answers.get(name)
        if isinstance(queue, list):
            return queue.pop(0) if queue else {"ok": True}
        if queue is not None:
            return queue
        if name == "get_execution_status":
            return {"status": "COMPLETE", "result": {"status": "ok"}}
        if name == "get_run_status":
            return {"status": "running"}
        return {"ok": True, "status": "created", "id": f"{name}-1"}


class ComposeModel(StubModel):
    """Plays a fixed list of turns; each entry is a list of tool calls, or a final text."""

    def __init__(self, script, seen=None, **kwargs):
        super().__init__(**kwargs)
        object.__setattr__(self, "_script", list(script))
        object.__setattr__(self, "_turn", 0)
        object.__setattr__(self, "_seen", seen)  # turn -> the message texts that turn was sent

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self._seen is not None:
            self._seen[self._turn] = [m.content if isinstance(m.content, str) else str(m.content) for m in messages]
        step = self._script[min(self._turn, len(self._script) - 1)]
        object.__setattr__(self, "_turn", self._turn + 1)
        if isinstance(step, str):
            message = AIMessage(content=step, usage_metadata=USAGE)
        else:
            calls = [{"name": n, "args": a, "id": f"c{self._turn}-{i}"} for i, (n, a) in enumerate(step)]
            message = AIMessage(content="", tool_calls=calls, usage_metadata=USAGE)
        return ChatResult(generations=[ChatGeneration(message=message)])


register_harness_profile(
    "composemodel",
    HarnessProfile(excluded_tools=HIDDEN_TOOLS, general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False)),
)

FLOW_STEPS = [{"position": 1, "etl_process_id": "piece-x"}, {"position": 2, "etl_process_id": "piece-y"}]
FINAL = json.dumps(
    {
        "needs_addressed": [{"need_id": "need-a", "phases": ["P1"], "why": "x"}],
        "flow_id": "f",
        "plan_id": "p",
        "run_id": "r",
        "study_area": {"bbox": [0, 0, 2, 2], "how_found": "extent"},
        "not_computable": [],
        "gaps": [],
    }
)
SCOUT_REPORT = json.dumps({"computable": [{"need_id": "need-a", "piece": "piece-y"}]})
BUILD_REPORT = json.dumps({"flow_id": "f", "plan_id": "p", "run_id": "r"})


def _scout(*turns, report=SCOUT_REPORT):
    """The coordinator hands scout a task; scout plays `turns` and reports."""
    return [[("scout", {"task": "Which of need-a, need-b can be computed?"})], *turns, report]


def _build(*turns, report=BUILD_REPORT):
    return [[("build", {"task": "Build piece-x then piece-y."})], *turns, report]


CHECK = [("check_etl_flow", {"steps": FLOW_STEPS})]
CREATE = [("create_etl_flow", {"configuration": {"label": "f"}, "steps": FLOW_STEPS})]
AREA = [("gdalinfo_extract", {"resource_id": "r"})]
AREA_DONE = [("get_execution_status", {"execution_id": "e"})]
HAPPY = [
    *_scout([("search_models", {"query": "something"})]),
    *_build(
        AREA,
        AREA_DONE,
        CHECK,
        CREATE,
        [("create_flow_plan", {"flow_id": "f"})],
        [("submit_etl_workflow", {"plan_id": "p"})],
    ),
    FINAL,
]


def _run(script, dso=None, audit=None):
    dso = dso or FakeDSO()
    audit = audit or ComposeAudit(limits=COMPOSE_LIMITS, run_watch_seconds=0)
    tools = make_tools(LISTED, dso, audit, lambda: "TOKEN")
    record = asyncio.run(run_compose(ComposeModel(script), compose_input(SUMMARIES, RECS), tools, audit))
    return record, dso


def test_the_agent_is_given_its_needs_and_analyses_but_no_passages():
    given = compose_input(SUMMARIES, RECS)
    p1 = given["phases"][0]
    assert [p["phase"] for p in given["phases"]] == ["P1", "P2"]
    assert p1["information_needs"][0]["recommended_analyses"] == [{"analysis": "Analysis A", "reason": "Because."}]
    assert p1["information_needs"][1]["recommended_analyses"] == []
    assert "SECRET" not in build_prompt(given)


def test_nothing_in_the_instructions_names_a_need_model_variable_or_step():
    text = (SYSTEM + SCOUT_SYSTEM + BUILD_SYSTEM).lower()
    for word in ("debris", "housing", "dislocation", "census", "elevation", "footprint", "etl/", "dso-", "toolkit"):
        assert word not in text


def test_only_allowed_tools_are_offered_and_hidden_arguments_are_not_shown():
    tools = make_tools(LISTED, FakeDSO(), ComposeAudit(), lambda: "T")
    names = {t.name for t in tools}
    assert "cancel_run" not in names and "convert_to_cog" not in names
    assert {"search_models", "create_etl_flow", "gdalinfo_extract"} <= names
    for tool in tools:
        assert not {"tapis_token", "dry_run", "confirm"} & set(tool.args)


def test_a_run_builds_checks_stores_plans_and_submits_with_the_runner_setting_hidden_arguments():
    record, dso = _run(HAPPY)
    assert record["status"] == "completed" and record["answer"]["run_id"] == "r"
    assert set(record["written"]) == {"create_etl_flow", "create_flow_plan", "submit_etl_workflow"}
    for _server, name, arguments in dso.calls:
        if name != "search_models":
            assert arguments["tapis_token"] == "TOKEN"
        if name in record["written"]:
            assert arguments["dry_run"] is False and arguments["confirm"] is True
        else:
            assert "dry_run" not in arguments
    assert all("TOKEN" not in json.dumps(e) for e in record["events"])


def test_a_flow_may_be_replaced_once_but_a_plan_and_a_run_succeed_only_once():
    plan = [("create_flow_plan", {"flow_id": "f"})]
    record, dso = _run([*_build(CHECK, CREATE, CREATE, CREATE, plan, plan), FINAL])
    names = [n for _, n, _ in dso.calls]
    assert names.count("create_etl_flow") == 2 and names.count("create_flow_plan") == 1
    limited = [e["tool"] for e in record["events"] if e.get("status") == "limit_reached"]
    assert limited == ["create_etl_flow", "create_flow_plan"]


def test_the_judge_reads_the_last_stored_flow():
    first = [("create_etl_flow", {"configuration": {"label": "f"}, "steps": FLOW_STEPS[:1]})]
    check_first = [("check_etl_flow", {"steps": FLOW_STEPS[:1]})]
    record, _ = _run([*_build(check_first, first, CHECK, CREATE), FINAL])
    assert judge(record, {"steps": FLOW_STEPS})["same_steps_as_reference"]


def test_a_refused_write_stores_nothing_and_may_be_tried_again():
    refused, stored = {"error": "backend_error", "status": 422}, {"ok": True, "configuration_id": "f"}
    dso = FakeDSO({"create_etl_flow": [refused, stored]})
    record, dso = _run([*_build(CHECK, CREATE, CREATE), FINAL], dso)
    statuses = [e["status"] for e in record["events"] if e["tool"] == "create_etl_flow"]
    assert statuses == ["error", "ok"] and "create_etl_flow" in record["written"]


def test_a_read_past_its_cap_answers_limit_reached_without_calling():
    record, dso = _run([*_build(*[CHECK] * 7), FINAL])
    assert [n for _, n, _ in dso.calls].count("check_etl_flow") == 6
    assert record["calls"]["check_etl_flow"] == 6
    assert any(e == {"tool": "check_etl_flow", "status": "limit_reached"} for e in record["events"])


def test_long_strings_are_trimmed():
    out = trim({"wkt": "x" * 5000, "items": ["y" * 10]})
    assert len(out["wkt"]) < 1600 and out["items"] == ["y" * 10]


def test_judge_compares_steps_and_area_with_the_reference():
    record, _ = _run(HAPPY, FakeDSO({"check_etl_flow": {"ok": True}}))
    same = judge(record, {"steps": FLOW_STEPS, "study_area": {"bbox": [1, 1, 3, 3]}})
    assert same["same_steps_as_reference"] and same["flow_check_passed"] and same["run_submitted"]
    assert same["reference_area_covered"] == 0.25
    other = judge(record, {"steps": [{"etl_process_id": "piece-x"}, {"etl_process_id": "piece-z"}]})
    assert other["reference_steps_missing"] == ["piece-z"] and other["extra_steps"] == ["piece-y"]


def test_a_tool_that_takes_no_token_is_not_sent_one():
    record, dso = _run([*_scout([("search_models", {"query": "debris"})]), FINAL])
    sent = [arguments for _server, name, arguments in dso.calls if name == "search_models"]
    assert sent == [{"query": "debris"}]
    assert [e["status"] for e in record["events"] if e["tool"] == "search_models"] == ["ok"]


def test_a_provider_refusal_is_recorded_with_its_status_code_and_message_start():
    from idss_agent.wildfire.compose import provider_refusal

    class Refused(Exception):
        status_code = 400
        message = "This model's maximum context length is 131072 tokens. However, you requested 140000 " + "x" * 300
        body = {"code": "context_length_exceeded", "message": "..."}

    got = provider_refusal(Refused())
    assert got["status"] == 400 and got["code"] == "context_length_exceeded"
    assert got["message"].startswith("This model's maximum context length is 131072 tokens.")
    assert len(got["message"]) == 200


def test_a_token_in_a_refusal_message_is_cut_and_a_plain_error_is_not_a_refusal():
    from idss_agent.wildfire.compose import provider_refusal

    class Refused(Exception):
        status_code = 401
        message = "bad key eyJhbGciOiJSUzI1NiJ9." + "a" * 40 + "." + "b" * 40 + " given"
        body = None

    assert provider_refusal(Refused()) == {"status": 401, "code": None, "message": "bad key given"}
    assert provider_refusal(RecursionError("too deep")) is None


def test_a_stopped_run_carries_the_refusal(monkeypatch):
    import idss_agent.wildfire.compose as compose

    class Refused(Exception):
        status_code = 400
        message = "request too long"
        body = {"type": "BadRequestError"}

    def broken(*_a, **_k):
        raise Refused()

    monkeypatch.setattr(compose, "build_agent", broken)
    audit = ComposeAudit()
    record = asyncio.run(run_compose(object(), compose_input(SUMMARIES, RECS), [], audit))
    assert record["status"] == "stopped" and record["reason"] == "Refused"
    assert record["provider_refusal"] == {"status": 400, "code": "BadRequestError", "message": "request too long"}


def test_each_model_turn_records_its_request_size_and_usage_but_no_content():
    record, _ = _run(HAPPY)
    turns = record["turns"]
    assert len(turns) == record["model_turns"] > 1
    assert all(set(t) == {"messages", "chars", "input_tokens", "output_tokens", "agent", "reply"} for t in turns)
    coordinator = [t for t in turns if t["agent"] == "coordinator"]
    assert (
        coordinator[-1]["messages"] > coordinator[0]["messages"] and coordinator[-1]["chars"] > coordinator[0]["chars"]
    )
    assert all(isinstance(v, int) for t in turns for k, v in t.items() if k not in ("agent", "reply"))
    # A reply is described by tool names or a text length, never its content.
    assert all(set(t["reply"]) <= {"tool_calls", "text_chars"} for t in turns)


def test_a_run_stopped_by_its_limits_still_returns_its_record(monkeypatch):
    import idss_agent.wildfire.compose as compose

    def limited(*_a, **_k):
        from idss_agent.services import TrialError

        raise TrialError("Model turn or token limit reached")

    monkeypatch.setattr(compose, "build_agent", limited)
    record = asyncio.run(run_compose(object(), compose_input(SUMMARIES, RECS), [], ComposeAudit()))
    assert record["status"] == "stopped" and record["reason"] == "Model turn or token limit reached"
    assert "provider_refusal" not in record and record["turns"] == []


class _Request:
    """The parts of a model request the audit middleware reads."""

    def __init__(self, messages):
        self.messages = messages

    def override(self, messages):
        return _Request(messages)


class _BrokenCall(Exception):
    status_code = 400
    message = (
        "Error code: 400 - {'error': 'Model started a function call but did not complete it.', "
        "'error_model_output': '<|channel|'}"
    )


class _Budget:
    def __init__(self):
        self.unknown, self.recorded = False, []

    def before_call(self):
        pass

    def record(self, tokens):
        self.recorded.append(tokens)

    def mark_unknown(self):
        self.unknown = True


def _call_through(audit, failures, error=_BrokenCall):
    """Run one model turn through the audit middleware; the endpoint refuses the first `failures` tries."""
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage, HumanMessage

    sent = []

    async def handler(request):
        sent.append(request.messages)
        if len(sent) <= failures:
            raise error()
        return SimpleNamespace(result=[AIMessage(content="ok", usage_metadata=USAGE)])

    middleware = audit.middleware()
    call = getattr(middleware, "awrap_model_call", None) or middleware.wrap_model_call
    result = asyncio.run(call(_Request([HumanMessage(content="start")]), handler))
    return result, sent


def test_a_half_written_tool_call_is_asked_again_with_a_note_saying_what_failed():
    from idss_agent.wildfire.recommend import BROKEN_CALL_NOTE

    audit = ComposeAudit()
    audit.budget = budget = _Budget()
    _, sent = _call_through(audit, failures=1)
    assert len(sent) == 2
    assert [m.content for m in sent[0]] == ["start"]
    assert [m.content for m in sent[1]] == ["start", BROKEN_CALL_NOTE]
    assert audit.model_turns == 1 and audit.turns[0]["broken_calls"] == 1
    assert budget.unknown is False and budget.recorded == [100]


def test_after_two_retries_the_refusal_stops_the_run():
    audit = ComposeAudit()
    audit.budget = budget = _Budget()
    with pytest.raises(_BrokenCall):
        _call_through(audit, failures=3)
    assert audit.turns[0]["broken_calls"] == 2 and budget.unknown is True


def test_any_other_refusal_is_not_retried():
    class Other(Exception):
        status_code = 400
        message = "some other problem"

    audit = ComposeAudit()
    audit.budget = _Budget()
    with pytest.raises(Other):
        _call_through(audit, failures=1, error=Other)
    assert "broken_calls" not in audit.turns[0]


def test_tool_arguments_that_are_not_json_are_asked_again_with_where_they_broke():
    class Unparsable(Exception):
        status_code = 400
        message = (
            "Error code: 400 - {'error': 'Failed to parse tool call from GPT OSS output: Expecting value: "
            "line 18 column 54 (char 1361)', 'error_code': None}"
        )

    audit = ComposeAudit()
    audit.budget = budget = _Budget()
    _, sent = _call_through(audit, failures=1, error=Unparsable)
    note = sent[1][-1].content
    assert "were not valid JSON (Expecting value: line 18 column 54 (char 1361))" in note
    assert audit.turns[0]["broken_calls"] == 1 and budget.unknown is False


def test_the_coordinator_is_shown_only_its_helpers_and_each_helper_only_its_own_tools():
    record, _ = _run(HAPPY)
    sets = {frozenset(t) for t in record["tool_sets"]}
    listed = {e["name"] for entries in LISTED.values() for e in entries}
    assert sets == {frozenset({"scout", "build"}), SCOUT_TOOLS & listed, BUILD_TOOLS & listed}
    assert not ({"create_etl_flow", "create_flow_plan", "submit_etl_workflow", "check_etl_flow"} & SCOUT_TOOLS)


def test_turns_say_which_agent_took_them_and_all_count_against_one_budget():
    record, _ = _run(HAPPY)
    agents = [t["agent"] for t in record["turns"]]
    assert agents == ["coordinator", "scout", "scout", "coordinator", *["build"] * 7, "coordinator"]
    assert record["reported_tokens"] == 100 * len(agents) and record["model_turns"] == len(agents)


def test_a_helper_starts_fresh_and_its_report_is_all_the_coordinator_sees():
    seen = {}
    dso = FakeDSO({"search_models": {"items": ["LONG TOOL ANSWER"]}})
    audit = ComposeAudit(limits=COMPOSE_LIMITS, run_watch_seconds=0)
    tools = make_tools(LISTED, dso, audit, lambda: "TOKEN")
    asyncio.run(run_compose(ComposeModel(HAPPY, seen=seen), compose_input(SUMMARIES, RECS), tools, audit))
    scout_first = " ".join(seen[1])
    assert "Which of need-a, need-b can be computed?" in scout_first and "Officials discuss" not in scout_first
    coordinator_after = " ".join(seen[3])
    assert SCOUT_REPORT in coordinator_after and "LONG TOOL ANSWER" not in coordinator_after
    helper_events = [e for e in audit.events if e["tool"] in ("scout", "build")]
    assert [(e["tool"], e["status"]) for e in helper_events] == [("scout", "ok"), ("build", "ok")]


def test_a_helper_past_its_task_cap_answers_limit_reached():
    script = [*_scout() * (HELPER_CALLS["scout"]), [("scout", {"task": "again"})], FINAL]
    record, _ = _run(script, audit=ComposeAudit(limits=COMPOSE_LIMITS))
    assert record["calls"]["scout"] == HELPER_CALLS["scout"]
    assert {"tool": "scout", "status": "limit_reached"} in record["events"]


def test_a_flow_that_did_not_pass_the_check_is_refused_before_the_catalog():
    rewired = [{**FLOW_STEPS[0]}, {**FLOW_STEPS[1], "wires": [{"from": {"step": 1, "output": 0}, "to": {"input": 0}}]}]
    changed = [("create_etl_flow", {"configuration": {"label": "f"}, "steps": rewired})]
    record, dso = _run([*_build(CREATE, CHECK, changed, CREATE), FINAL])
    stored = [a["steps"] for _, n, a in dso.calls if n == "create_etl_flow"]
    assert stored == [FLOW_STEPS]
    statuses = [e["status"] for e in record["events"] if e["tool"] == "create_etl_flow"]
    assert statuses == ["not_checked", "not_checked", "ok"] and record["calls"]["create_etl_flow"] == 1


def test_a_failed_check_does_not_let_a_flow_be_stored():
    record, dso = _run([*_build(CHECK, CREATE), FINAL], FakeDSO({"check_etl_flow": {"ok": False, "problems": ["x"]}}))
    assert "create_etl_flow" not in [n for _, n, _ in dso.calls]
    assert [e["status"] for e in record["events"] if e["tool"] == "create_etl_flow"] == ["not_checked"]


def test_the_judge_counts_an_area_only_from_a_finished_read_and_reports_its_size():
    record, _ = _run(HAPPY, FakeDSO({"get_execution_status": {"status": "RUNNING"}}))
    got = judge(record, {"steps": FLOW_STEPS, "study_area": {"bbox": [1, 1, 3, 3]}})
    assert got["area_from_completed_read"] is False and got["area_size_ratio"] == 1.0
    assert not got["run_submitted"]  # no finished read, so the run was refused
    record["events"].append({"tool": "get_execution_status", "status": "ok", "answer": {"status": "COMPLETE"}})
    got = judge(record, {"steps": FLOW_STEPS, "study_area": {"bbox": [0, 0, 1, 1]}})
    assert got["area_from_completed_read"] is True and got["area_size_ratio"] == 4.0


def test_a_run_is_refused_until_an_extent_read_has_finished():
    submit = [("submit_etl_workflow", {"plan_id": "p", "study_area": {"kind": "bbox", "bbox": [0, 0, 1, 1]}})]
    dso = FakeDSO({"get_execution_status": [{"status": "RUNNING"}, {"status": "COMPLETE"}]})
    record, dso = _run([*_build(submit, AREA, AREA_DONE, submit, AREA_DONE, submit), FINAL], dso)
    assert [n for _, n, _ in dso.calls].count("submit_etl_workflow") == 1
    statuses = [e["status"] for e in record["events"] if e["tool"] == "submit_etl_workflow"]
    assert statuses == ["no_area_read", "no_area_read", "ok"]


def test_the_judge_reads_the_flow_the_answer_names():
    second = [("create_etl_flow", {"configuration": {"label": "g"}, "steps": FLOW_STEPS[:1]})]
    check_second = [("check_etl_flow", {"steps": FLOW_STEPS[:1]})]
    dso = FakeDSO({"create_etl_flow": [{"ok": True, "configuration_id": "f"}, {"ok": True, "configuration_id": "g"}]})
    record, _ = _run([*_build(CHECK, CREATE, check_second, second), FINAL], dso)
    assert record["answer"]["flow_id"] == "f"
    assert judge(record, {"steps": FLOW_STEPS})["same_steps_as_reference"]


def test_the_instructions_forbid_a_guessed_area_and_rebuilding_a_stored_flow():
    assert "Never supply, guess or suggest a study area" in SYSTEM
    assert "do not build a new one" in BUILD_SYSTEM


def test_a_run_that_fails_early_comes_back_with_its_error_and_may_be_submitted_again():
    submit = [("submit_etl_workflow", {"plan_id": "p", "study_area": "[0, 0, 1, 1]"})]
    failed = {"status": "failed", "error_message": "step-4-geo_toolkit: STUDY_AREA must be a JSON dict"}
    dso = FakeDSO(
        {
            "submit_etl_workflow": [
                {"ok": True, "child_execution_id": "run-1"},
                {"ok": True, "child_execution_id": "run-2"},
            ],
            "get_run_status": [failed, {"status": "running"}],
        }
    )
    audit = ComposeAudit(limits=COMPOSE_LIMITS, run_watch_seconds=30, run_watch_every=0)
    record, dso = _run([*_build(AREA, AREA_DONE, submit, submit, submit), FINAL], dso, audit)
    names = [n for _, n, _ in dso.calls]
    assert names.count("submit_etl_workflow") == 2 and names.count("get_run_status") == 2
    watches = [e for e in record["events"] if e["tool"] == "run_watch"]
    assert watches[0]["status"] == "failed" and "JSON dict" in watches[0]["error_message"] and "next" in watches[0]
    assert watches[1]["status"] == "running"
    assert record["written"]["submit_etl_workflow"]["run_watch"]["status"] == "running"
    assert [e["status"] for e in record["events"] if e["tool"] == "submit_etl_workflow"][-1] == "limit_reached"


def test_a_watched_run_still_running_ends_the_watch_after_its_window():
    record, _ = _run(HAPPY)
    watch = [e for e in record["events"] if e["tool"] == "run_watch"]
    assert len(watch) == 1 and watch[0]["status"] == "running" and "next" not in watch[0]


def test_a_tool_error_in_words_reaches_the_agent_without_tokens():
    from types import SimpleNamespace

    from idss_agent.wildfire.cli import _mcp_answer

    words = "1 validation error for call[get_execution_status]\npoll\n  Unexpected keyword argument"
    jwt = "eyJhbGciOiJSUzI1NiJ9." + "a" * 40 + "." + "b" * 40
    result = SimpleNamespace(
        data=None, structured_content=None, is_error=True, content=[SimpleNamespace(text=f"{words} (token {jwt})")]
    )
    got = _mcp_answer(result)
    assert got["error"] == "tool_error" and "Unexpected keyword argument" in got["message"] and "poll" in got["message"]
    assert jwt not in got["message"] and "<token>" in got["message"]


class _ToolRequest:
    """A model request that carries tools, as the used-up-tool middleware reads it."""

    def __init__(self, tools):
        self.tools = tools

    def override(self, tools):
        return _ToolRequest(tools)


def _shown_tools(audit, names):
    from langchain_core.tools import StructuredTool

    async def noop() -> str:
        return ""

    tools = [StructuredTool.from_function(coroutine=noop, name=n, description=n) for n in names]
    seen = []

    async def handler(request):
        seen.append(sorted(t.name for t in request.tools))
        return "ok"

    middleware = audit.hide_used_up()
    call = getattr(middleware, "awrap_model_call", None) or middleware.wrap_model_call
    asyncio.run(call(_ToolRequest(tools), handler))
    return seen[0]


def test_a_tool_with_no_calls_left_is_no_longer_shown():
    audit = ComposeAudit()
    audit.caps = {"search_models": 2, "propose_for_flow": 5}
    assert _shown_tools(audit, ["propose_for_flow", "search_models"]) == ["propose_for_flow", "search_models"]
    assert audit.allow("search_models", 2) and audit.allow("search_models", 2)
    assert not audit.allow("search_models", 2)
    assert audit.used_up("search_models") and not audit.used_up("propose_for_flow")
    assert _shown_tools(audit, ["propose_for_flow", "search_models"]) == ["propose_for_flow"]


def test_every_tool_gets_its_cap_recorded_before_any_call():
    audit = ComposeAudit(limits=COMPOSE_LIMITS)
    make_tools(LISTED, FakeDSO(), audit, lambda: "tok")
    assert audit.caps and all(not audit.used_up(name) for name in audit.caps)


def test_an_agent_may_be_shown_part_of_its_own_tools_but_nothing_else():
    from idss_agent.agents import tools_allowed

    audit = ComposeAudit()
    audit.allowed_tool_sets = [frozenset({"scout", "build"}), frozenset({"search_models", "propose_for_flow"})]
    assert tools_allowed(audit, frozenset({"scout"}))
    assert tools_allowed(audit, frozenset({"propose_for_flow"}))
    assert not tools_allowed(audit, frozenset({"propose_for_flow", "scout"}))
    assert not tools_allowed(audit, frozenset({"submit_etl_workflow"}))


def test_reads_are_counted_per_helper_task_and_writes_per_run():
    from idss_agent.wildfire.compose import _TASK_CALLS

    audit = ComposeAudit()

    def one_task():
        token = _TASK_CALLS.set({})
        try:
            searches = [audit.allow("search_models", 2, per_task=True) for _ in range(3)]
            hidden = audit.used_up("search_models")
            wrote = audit.allow("create_etl_flow", 1)
            return searches, hidden, wrote
        finally:
            _TASK_CALLS.reset(token)

    assert one_task() == ([True, True, False], True, True)
    # A second task gets its own searches back, but not the write the first task used.
    assert one_task() == ([True, True, False], True, False)
    assert audit.calls == {"search_models": 4, "create_etl_flow": 1}
    # Outside any task the run-wide counts apply: four searches against a cap of two.
    assert audit.used_up("search_models") and audit.used_up("create_etl_flow")


def test_helper_tasks_running_at_the_same_time_keep_their_own_counts():
    from idss_agent.wildfire.compose import _TASK_CALLS

    audit = ComposeAudit()

    async def task(started, other_started):
        _TASK_CALLS.set({})
        first = audit.allow("search_models", 1, per_task=True)
        started.set()
        await other_started.wait()
        return first, audit.allow("search_models", 1, per_task=True)

    async def both():
        a, b = asyncio.Event(), asyncio.Event()
        return await asyncio.gather(task(a, b), task(b, a))

    assert asyncio.run(both()) == [(True, False), (True, False)]
