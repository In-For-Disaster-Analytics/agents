import socket

from idss_agent.registry.schema import Capability
from idss_agent.registry.search import MAX_RESULTS, find_capabilities


def cap(cap_id, label, serves=None, **kwargs):
    return Capability(
        id=cap_id, provider="p", kind="http_route", operation="o", label=label, serves=serves or [], **kwargs
    )


def test_audio_to_text_need_finds_the_transcription_capability(registry, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "socket", refuse)
    found = find_capabilities(registry.values(), "convert meeting audio recordings to text")
    assert found[0]["id"] == "model:mint/transcribe-only"
    assert len(found) <= MAX_RESULTS


def test_exact_variable_match_ranks_first(registry):
    found = find_capabilities(registry.values(), "", produces=["lexicon__term_set"])
    assert {r["id"] for r in found[:2]} == {"model:mint/a84f4f5e-fixture", "model:mint/f4cb9cba-fixture"}


def test_reviewed_links_change_ranking_and_candidate_links_do_not():
    reviewed = [{"relation": "serves", "target": "dp:Objective", "status": "reviewed", "reviewer": "R"}]
    candidate = [{"relation": "serves", "target": "dp:Objective", "status": "candidate", "reviewer": None}]
    caps = [cap("a:one", "adopted targets", candidate), cap("b:two", "adopted targets", reviewed)]
    assert [r["id"] for r in find_capabilities(caps, "adopted targets", serves="dp:Objective")] == ["b:two", "a:one"]
    caps = [cap("a:one", "adopted targets", candidate), cap("b:two", "adopted targets", candidate)]
    assert [r["id"] for r in find_capabilities(caps, "adopted targets", serves="dp:Objective")] == ["a:one", "b:two"]


def test_results_are_capped_short_and_flag_callability(registry):
    found = find_capabilities(registry.values(), "create list get find model data variable", limit=50)
    assert len(found) <= MAX_RESULTS
    assert all(len(r["provider_text"]) <= 120 for r in found)
    by_id = {r["id"]: r for r in find_capabilities(registry.values(), "package search show datasets", limit=50)}
    assert by_id["mcp:dso-ckan:package_search"]["directly_callable"] is True
