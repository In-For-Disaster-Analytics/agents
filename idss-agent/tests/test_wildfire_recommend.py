"""Part 3 recommendation runner: tools, limits and citation checks, with no network or model."""

import asyncio
import json

import httpx
import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from idss_agent.literature import LiteratureService
from idss_agent.preflight import StubModel
from idss_agent.services import EvidenceService, TrialError
from idss_agent.wildfire import recommend
from idss_agent.wildfire.recommend import (
    MAX_SEARCHES,
    NEED_LIMITS,
    Limits,
    RecommendAudit,
    check_items,
    gate_report,
    load_summary,
    run_by_need,
    run_recommend,
)

SUMMARY = {
    "phase": "P1",
    "summary": "Residents and officials discuss clearing debris and testing soil before rebuilding.",
    "information_needs": [
        {"id": "need-debris", "label": "How much debris, and where"},
        {"id": "need-soil", "label": "Whether soil is safe"},
    ],
}
USAGE = {"input_tokens": 50, "output_tokens": 50, "total_tokens": 100}


def _item(**over):
    item = {
        "need_id": "need-debris",
        "analysis_type_id": "unlisted:debris-volume-estimation",
        "analysis_label": "Debris volume estimation",
        "citations": ["p1"],
        "reason": "The passage estimates debris volume from building footprints.",
        "assumptions_and_gaps": ["Method suitability for this community is not established."],
    }
    item.update(over)
    return item


class FakeLiterature:
    def __init__(self, fail_search=False):
        self.queries, self.reads, self.fail_search = [], [], fail_search

    async def search(self, question):
        self.queries.append(question)
        if self.fail_search:
            raise TrialError("Evidence service unavailable")
        return {
            "corpus_version": "cv-1",
            "mode": "plain",
            "results": [
                {"passage_id": "p1", "source_id": "s1", "title": "Debris", "year": 2020, "doi": None, "score": 0.9},
                {"passage_id": "p2", "source_id": "s2", "title": "Soil", "year": 2021, "doi": None, "score": 0.8},
            ],
            "response_hash": "h",
        }

    async def passage(self, pid):
        self.reads.append(pid)
        return {
            "passage_id": pid,
            "source_id": "s1",
            "title": "Debris",
            "passage": "Method text.",
            "response_hash": "r",
        }


class ScriptedModel(StubModel):
    """Plays a fixed list of turns; each entry is a list of tool calls, or a final text."""

    def __init__(self, script, **kwargs):
        super().__init__(**kwargs)
        object.__setattr__(self, "_script", list(script))
        object.__setattr__(self, "_turn", 0)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        step = self._script[min(self._turn, len(self._script) - 1)]
        object.__setattr__(self, "_turn", self._turn + 1)
        if isinstance(step, str):
            message = AIMessage(content=step, usage_metadata=USAGE)
        else:
            calls = [{"name": n, "args": a, "id": f"c{self._turn}-{i}"} for i, (n, a) in enumerate(step)]
            message = AIMessage(content="", tool_calls=calls, usage_metadata=USAGE)
        return ChatResult(generations=[ChatGeneration(message=message)])


def _hide_harness_tools_for_scripted_model():
    # The harness picks its hidden-tool profile by model class name (as agents.configure_deep_profile does).
    from deepagents import GeneralPurposeSubagentProfile, HarnessProfile, register_harness_profile

    from idss_agent.agents import HIDDEN_TOOLS

    register_harness_profile(
        "scriptedmodel",
        HarnessProfile(
            excluded_tools=HIDDEN_TOOLS, general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False)
        ),
    )


_hide_harness_tools_for_scripted_model()


def _run(script, literature=None, audit=None, analysis_types=None):
    literature = literature or FakeLiterature()
    audit = audit or RecommendAudit()
    record = asyncio.run(
        run_recommend(
            ScriptedModel(script),
            SUMMARY,
            analysis_types or {},
            literature.search,
            literature.passage,
            domain_id="wildfire-recovery",
            audit=audit,
        )
    )
    return record, literature, audit


HAPPY = [
    [("search_literature", {"question": "debris volume after wildfire"})],
    [("read_passage", {"passage_id": "p1"})],
    [("propose_recommendations", {"items": [_item()]})],
    "DONE",
]


def test_happy_run_builds_evidence_links_and_records_no_query_text():
    record, literature, _ = _run(HAPPY)
    assert record["status"] == "completed"
    assert record["tool_sets"][0] == sorted(recommend.ALLOWED_DEEP)
    [rec] = record["recommendations"]
    assert rec["evidence"] == [
        {
            "service": "scientific-dss-kag",
            "domain": "wildfire-recovery",
            "source_id": "s1",
            "passage_id": "p1",
            "corpus_version": "cv-1",
            "review_status": "unreviewed",
        }
    ]
    assert rec["capability_ids"] == [] and rec["registry"] == "not used" and rec["listed"] is False
    assert literature.queries == ["debris volume after wildfire"]
    assert "debris volume after wildfire" not in json.dumps(record)  # only a hash of the query is kept
    assert record["model_turns"] == 4 and record["reported_tokens"] == 400


def test_citation_returned_but_not_read_is_rejected_then_fixed():
    script = [
        [("search_literature", {"question": "q"})],
        [("propose_recommendations", {"items": [_item()]})],
        [("read_passage", {"passage_id": "p1"})],
        [("propose_recommendations", {"items": [_item()]})],
        "DONE",
    ]
    record, _, _ = _run(script)
    assert record["status"] == "completed" and record["proposals"] == 2
    assert [e["status"] for e in record["tool_events"] if e["tool"] == "propose_recommendations"] == [
        "rejected",
        "accepted",
    ]


def test_read_refuses_passages_not_returned_by_a_search():
    script = [[("read_passage", {"passage_id": "invented"})], "I could not find evidence."]
    record, literature, _ = _run(script)
    assert literature.reads == []
    assert record["status"] == "no_answer" and record["recommendations"] == []


def test_check_items_names_each_problem():
    audit = RecommendAudit()
    audit.returned["p1"] = {"passage_id": "p1", "corpus_version": "cv"}
    audit.read_ids.add("p1")
    needs, listed = {"need-debris"}, {"debris-volume"}
    assert check_items([_item()], audit, needs, listed) == []
    assert check_items([_item(analysis_type_id="debris-volume")], audit, needs, listed) == []
    problems = check_items(
        [_item(need_id="other", analysis_type_id="Free Text", citations=["p9"], reason="")], audit, needs, listed
    )
    assert len(problems) == 4
    assert check_items([], audit, needs, listed) == ["items must be a non-empty list"]


def test_search_limit_answers_instead_of_raising():
    script = [[("search_literature", {"question": f"q{n}"})] for n in range(MAX_SEARCHES + 1)]
    script += [[("read_passage", {"passage_id": "p1"})], [("propose_recommendations", {"items": [_item()]})], "DONE"]
    audit = RecommendAudit()
    record, literature, _ = _run(script, audit=audit)
    assert len(literature.queries) == MAX_SEARCHES
    assert record["searches"] == MAX_SEARCHES
    # 11 turns of tool calls exceed the 10-turn limit: the run stops before it can propose.
    assert record["status"] == "stopped" and "turn" in record["reason"]


def test_failed_search_is_reported_to_the_agent_not_raised():
    script = [[("search_literature", {"question": "q"})], "The literature search is unavailable."]
    record, _, _ = _run(script, literature=FakeLiterature(fail_search=True))
    assert record["status"] == "no_answer"
    assert record["tool_events"][0]["status"] == "unavailable"


def test_token_limit_stops_after_acceptance_is_kept():
    script = HAPPY[:3] + [[("search_literature", {"question": "more"})], "DONE"]
    record, _, _ = _run(script, audit=RecommendAudit(limits=Limits(total_tokens=350)))
    assert record["status"] == "completed_then_stopped"
    assert len(record["recommendations"]) == 1


def test_gate_report_hold_rule():
    def rec(keys, status="completed"):
        return {
            "status": status,
            "recommendations": [{"need_id": n, "analysis_type_id": t} for n, t in keys],
            "reported_tokens": 100,
            "model_turns": 4,
            "searches": 1,
        }

    a, b, c = ("n1", "t1"), ("n1", "t2"), ("n2", "t3")
    report = gate_report([rec([a, b]), rec([a, c]), rec([], status="stopped")])
    assert report["finished"] == 2 and report["passes_finish_gate"] is True
    assert report["held_keys"] == [list(a)]
    assert report["hold_rate"] == round(1 / 3, 3)
    assert gate_report([rec([a], "stopped"), rec([a], "no_answer"), rec([a])])["passes_finish_gate"] is False


def test_load_summary_rejects_duplicate_or_missing_needs(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps(SUMMARY))
    assert load_summary(path)["phase"] == "P1"
    for bad in (
        {**SUMMARY, "information_needs": []},
        {**SUMMARY, "information_needs": [SUMMARY["information_needs"][0]] * 2},
        {**SUMMARY, "summary": " "},
    ):
        path.write_text(json.dumps(bad))
        with pytest.raises(TrialError):
            load_summary(path)


def test_literature_service_posts_search_and_reads_passage():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.raw_path.decode(), request.content))
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "corpus_version": "cv-9",
                    "mode": "plain",
                    "results": [
                        {
                            "passage_id": "a/b",
                            "source_id": "s",
                            "title": "T",
                            "year": 2019,
                            "doi": "d",
                            "score": 1.0,
                            "layer": "x",
                            "support": "full_text",
                        },
                        "junk",
                    ],
                },
            )
        return httpx.Response(200, json={"id": "a/b", "source_id": "s", "title": "T", "passage": "x" * 5000})

    async def exercise():
        evidence = EvidenceService("t", transport=httpx.MockTransport(handler))
        try:
            lit = LiteratureService(evidence, "wildfire-recovery")
            return await lit.search("debris"), await lit.passage("a/b")
        finally:
            await evidence.close()

    found, passage = asyncio.run(exercise())
    assert seen[0][:2] == ("POST", "/domains/wildfire-recovery/search")
    assert json.loads(seen[0][2]) == {"query": "debris", "k": 8}
    assert seen[1][:2] == ("GET", "/domains/wildfire-recovery/passages/a%2Fb")
    assert [h["passage_id"] for h in found["results"]] == ["a/b"] and found["corpus_version"] == "cv-9"
    assert len(passage["passage"]) == 1500


@pytest.mark.parametrize("status,message", [(429, "daily limit"), (503, "unexpected"), (403, "unauthorized")])
def test_search_errors_are_safe_messages(status, message):
    def handler(request):
        return httpx.Response(status, json={"detail": "secret body"})

    async def exercise():
        evidence = EvidenceService("t", transport=httpx.MockTransport(handler))
        try:
            await LiteratureService(evidence, "d").search("q")
        finally:
            await evidence.close()

    with pytest.raises(TrialError, match=message) as info:
        asyncio.run(exercise())
    assert "secret" not in str(info.value)


def test_tool_messages_never_carry_the_summary_text():
    """The summary is the only private-derived input; it goes in the prompt, never into a tool result."""
    _, _, audit = _run(HAPPY)
    assert SUMMARY["summary"] not in json.dumps(audit.events)


def test_per_audit_limits_replace_the_phase_limits():
    script = [[("search_literature", {"question": f"q{n}"})] for n in range(NEED_LIMITS.searches + 1)]
    script += [[("read_passage", {"passage_id": "p1"})], [("propose_recommendations", {"items": [_item()]})], "DONE"]
    record, literature, _ = _run(script, audit=RecommendAudit(limits=Limits(model_turns=20, searches=3)))
    assert len(literature.queries) == 3 and record["status"] == "completed"


THOROUGH = [
    [("search_literature", {"question": "debris volume after wildfire"})],
    [("search_literature", {"question": "estimating structure debris quantities"})],
    [("read_passage", {"passage_id": "p1"})],
    [("read_passage", {"passage_id": "p2"})],
    [("propose_recommendations", {"items": [_item()]})],
    "DONE",
]


def test_an_early_proposal_is_refused_without_using_up_a_proposal():
    script = [
        [("search_literature", {"question": "debris volume"})],
        [("read_passage", {"passage_id": "p1"})],
        [("propose_recommendations", {"items": [_item()]})],
    ] + THOROUGH[1:]
    record, _, audit = _run(script, audit=RecommendAudit(limits=NEED_LIMITS))
    assert record["status"] == "completed" and record["proposals"] == 1
    assert [e["status"] for e in record["tool_events"] if e["tool"] == "propose_recommendations"] == [
        "too_early",
        "accepted",
    ]


def test_by_need_runs_each_need_alone_and_joins_the_answers(monkeypatch):
    seen = []
    build = recommend.build_prompt

    def seeing(summary, types):
        seen.append(build(summary, types))
        return seen[-1]

    monkeypatch.setattr(recommend, "build_prompt", seeing)
    scripts = iter([THOROUGH, ["I could not find anything."]])
    literature = FakeLiterature()
    record = asyncio.run(
        run_by_need(
            lambda: ScriptedModel(next(scripts)),
            SUMMARY,
            {},
            literature.search,
            literature.passage,
            domain_id="wildfire-recovery",
            new_audit=lambda: RecommendAudit(limits=NEED_LIMITS),
        )
    )
    assert record["status"] == "completed" and record["mode"] == "by_need"
    assert [r["need_id"] for r in record["need_runs"]] == ["need-debris", "need-soil"]
    assert record["needs_without_answer"] == ["need-soil"]
    assert len(record["recommendations"]) == 1
    assert record["reported_tokens"] == sum(r["reported_tokens"] for r in record["need_runs"])
    assert len(seen) == 2 and not any("need-debris" in t and "need-soil" in t for t in seen)
    report = gate_report([record])
    assert report["finished"] == 1 and report["recommendations_per_run"] == [1]


def test_search_waits_longer_than_other_evidence_calls():
    from idss_agent import services

    timeouts = {}

    def handler(request):
        timeouts[request.method] = request.extensions["timeout"]["read"]
        return httpx.Response(200, json={"ok": True})

    async def go():
        evidence = EvidenceService("t", transport=httpx.MockTransport(handler))
        await evidence.get("/me")
        await evidence.post("/domains/d/search", {"query": "q"})
        await evidence.close()

    asyncio.run(go())
    assert timeouts == {"GET": 15, "POST": services.SEARCH_TIMEOUT} and services.SEARCH_TIMEOUT >= 30


LEXICON = {
    "groups": [
        {"name": "FireResponse", "terms": ["fire response", "firefighting"]},
        {"name": "DebrisRemoval", "terms": ["debris removal", "cleanup"]},
        {"name": "HealthAndSafety", "terms": ["hazardous materials", "ash"]},
        {"name": "Utilities", "terms": ["gas", "power"]},
    ]
}


def test_need_terms_take_named_groups_and_the_best_overlap_not_generic_fire_words():
    debris = {"id": "need-debris", "label": "How much fire debris there is and how to clear its hazardous materials"}
    assert recommend.need_terms(debris, LEXICON) == ["debris removal", "cleanup", "hazardous materials", "ash"]
    utilities = {"id": "need-utilities", "label": "When to restore gas and power to burned areas"}
    assert recommend.need_terms(utilities, LEXICON) == ["gas", "power"]
    assert recommend.need_terms({"id": "x", "label": "Something else entirely"}, LEXICON) == []


def test_search_waits_for_a_plan_when_required_and_the_plan_is_recorded():
    script = [
        [("search_literature", {"question": "debris"})],
        [("plan_searches", {"meaning": "m", "phrasings": ["a"], "avoid": []})],
        [
            (
                "plan_searches",
                {
                    "meaning": "Clearing burned-building debris",
                    "phrasings": ["structure debris volume", "debris removal operations", "disaster waste"],
                    "avoid": ["debris flows"],
                },
            )
        ],
    ] + THOROUGH
    record, literature, _ = _run(script, audit=RecommendAudit(limits=NEED_LIMITS, require_plan=True))
    assert record["status"] == "completed"
    assert len(literature.queries) == 2  # the search before the plan was refused
    assert record["search_plan"]["avoid"] == ["debris flows"] and len(record["search_plan"]["phrasings"]) == 3
    statuses = [e["status"] for e in record["tool_events"] if e["tool"] == "plan_searches"]
    assert statuses == ["ok"]


def test_prompt_lists_the_communitys_words_when_given():
    summary = {
        **SUMMARY,
        "information_needs": [{**SUMMARY["information_needs"][0], "terms": ["debris removal", "ash"]}],
    }
    assert "community's words: debris removal, ash" in recommend.build_prompt(summary, {})


def test_a_run_that_reads_but_ends_in_prose_gets_one_reminder():
    script = THOROUGH[:4] + ["Here is what I found about debris."] + THOROUGH[4:]
    record, _, _ = _run(script, audit=RecommendAudit(limits=NEED_LIMITS))
    assert record["status"] == "completed"
    assert [e["tool"] for e in record["tool_events"]].count("reminder") == 1


def test_a_run_that_read_nothing_gets_no_reminder():
    record, _, _ = _run(["I could not find anything."])
    assert record["status"] == "no_answer"
    assert not [e for e in record["tool_events"] if e["tool"] == "reminder"]


LISTED_DEBRIS = {
    "debris-volume-estimation": {
        "id": "debris-volume-estimation",
        "label": "Debris volume estimation",
        "status": "reviewed",
        "capability_ids": ["model:mint/post-fire-debris-volume-cfg"],
    }
}


def test_a_listed_type_carries_the_reviewed_lists_model_ids_not_the_agents():
    script = [
        [("search_literature", {"question": "debris volume after wildfire"})],
        [("read_passage", {"passage_id": "p1"})],
        [("propose_recommendations", {"items": [_item(analysis_type_id="debris-volume-estimation")]})],
        "DONE",
    ]
    record, _, _ = _run(script, analysis_types=LISTED_DEBRIS)
    [rec] = record["recommendations"]
    assert rec["listed"] is True
    assert rec["capability_ids"] == ["model:mint/post-fire-debris-volume-cfg"]
    assert rec["registry"] == "reviewed analysis type"


def test_an_unlisted_type_gets_no_model_ids_even_when_listed_types_have_them():
    record, _, _ = _run(HAPPY, analysis_types=LISTED_DEBRIS)
    [rec] = record["recommendations"]
    assert rec["capability_ids"] == [] and rec["registry"] == "not used" and rec["listed"] is False


def test_prompt_says_which_listed_types_have_a_model():
    prompt = recommend.build_prompt(SUMMARY, LISTED_DEBRIS)
    assert "- debris-volume-estimation: Debris volume estimation (a model for it can be run)" in prompt


def test_candidate_types_are_not_listed(tmp_path):
    path = tmp_path / "analysis_types.json"
    entry = {**LISTED_DEBRIS["debris-volume-estimation"], "status": "candidate"}
    path.write_text(json.dumps({"analysis_types": [entry]}))
    assert recommend.load_analysis_types(path) == {}


def test_shipped_analysis_types_name_registry_model_ids():
    from pathlib import Path

    path = Path(__file__).parents[1] / "registry" / "overlays" / "analysis_types.json"
    entries = json.loads(path.read_text())["analysis_types"]
    assert len({e["id"] for e in entries}) == len(entries)
    for entry in entries:
        assert recommend.UNLISTED.match(f"unlisted:{entry['id']}")
        assert entry["status"] in {"candidate", "reviewed"}
        assert entry["capability_ids"] and all(c.startswith("model:mint/") for c in entry["capability_ids"])


def test_turns_record_what_each_reply_did_without_its_content():
    record, _, _ = _run(HAPPY)
    replies = [t["reply"] for t in record["turns"]]
    assert replies[0] == {"tool_calls": ["search_literature"]}
    assert replies[-1] == {"text_chars": len("DONE")}
    assert "debris volume after wildfire" not in json.dumps(record["turns"])


def test_the_stop_reason_names_the_limit_that_fired():
    script = [[("search_literature", {"question": f"q{i}"})] for i in range(3)]
    record, _, _ = _run(script, audit=RecommendAudit(limits=Limits(model_turns=2)))
    assert record["status"] == "stopped" and record["reason"] == "Model turn limit reached (2 turns)"
    record, _, _ = _run(script, audit=RecommendAudit(limits=Limits(total_tokens=150)))
    assert record["reason"] == "Token limit reached (150 tokens)"


def test_need_runs_allow_sixteen_turns_and_sixty_thousand_tokens():
    assert NEED_LIMITS.model_turns == 16 and NEED_LIMITS.total_tokens == 60_000


def test_refused_reads_are_logged():
    script = [
        [("search_literature", {"question": "debris volume after wildfire"})],
        [("read_passage", {"passage_id": "p1"})],
        [("read_passage", {"passage_id": "p1"})],
        [("read_passage", {"passage_id": "nope"})],
        "DONE",
    ]
    record, _, _ = _run(script)
    reads = [e["status"] for e in record["tool_events"] if e["tool"] == "read_passage"]
    assert reads[-2:] == ["already_read", "invalid"]
