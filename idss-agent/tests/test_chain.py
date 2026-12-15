import socket

import pytest

from idss_agent.registry.chain import check_plan, find_chain, unbound_inputs
from idss_agent.registry.schema import Capability

TRANSCRIBE = "model:mint/transcribe-only"
DRAFT_A = "model:mint/a84f4f5e-fixture"
DRAFT_B = "model:mint/f4cb9cba-fixture"
REVIEW = "human:lexicon_review"
DFC = "http:svo-adapter:GET:/dfc-targets"
CONFIRM = "human:dfc_target_confirmation"
CARRIZO = "model:mint/modflow_usg_setup_carrizo-wilcox-central"


def plan(*ids, gaps=(), inputs=(), claims=None):
    return {
        "steps": [{"capability": i, "claims": (claims or {}).get(i, [])} for i in ids],
        "gaps": list(gaps),
        "inputs": list(inputs),
    }


def test_find_chain_marks_the_video_to_audio_gap(registry):
    chains = find_chain(registry.values(), "vimeo_recording_page", "lexicon__term_set")
    assert 1 <= len(chains) <= 3
    assert len(chains) == 2  # the two Formulation draft versions
    for chain in chains:
        assert chain.gaps == ["recording_collection__audio"]
        assert chain.steps[0] == TRANSCRIBE and chain.steps[-1] in {DRAFT_A, DRAFT_B}
    assert {c.steps[-1] for c in chains} == {DRAFT_A, DRAFT_B}


def test_find_chain_has_no_gap_once_audio_is_the_source(registry):
    chains = find_chain(registry.values(), "recording_collection__audio", "lexicon__term_set")
    assert all(c.gaps == [] and c.steps[0] == TRANSCRIBE for c in chains)


def test_find_chain_reports_a_missing_producer_as_an_unfilled_link(registry):
    [chain] = find_chain(registry.values(), "recording_collection__audio", "no_such_variable")
    assert chain.steps == [] and chain.gaps == ["no_such_variable"]
    assert find_chain(registry.values(), "a", "a")[0].steps == []


def test_find_chain_is_deterministic_and_limited_to_three():
    caps = [
        Capability(
            id=f"x:{n}", provider="p", kind="http_route", operation="o", label="l", consumes=["a"], produces=["b"]
        )
        for n in "dcbae"
    ]
    first = find_chain(caps, "a", "b")
    assert [c.steps for c in first] == [["x:a"], ["x:b"], ["x:c"]]
    assert [c.to_dict() for c in find_chain(list(reversed(caps)), "a", "b")] == [c.to_dict() for c in first]


def test_find_chain_and_binding_make_no_network_call(registry, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "socket", refuse)
    find_chain(registry.values(), "vimeo_recording_page", "lexicon__term_set")
    check_plan(plan(TRANSCRIBE), registry)


def test_unbound_inputs_is_the_shared_binding_rule(registry):
    steps = [registry[TRANSCRIBE], registry[DRAFT_A]]
    assert unbound_inputs(steps) == [(TRANSCRIBE, "recording_collection__audio")]
    assert unbound_inputs(steps, ["recording_collection__audio"]) == []
    assert unbound_inputs(steps[::-1], ["recording_collection__audio"]) == [(DRAFT_A, "document_collection__text")]


GOOD = (TRANSCRIBE, DRAFT_A, REVIEW)


def test_valid_plan_with_either_formulation_draft_version_passes(registry):
    for draft in (DRAFT_A, DRAFT_B):
        result = check_plan(plan(TRANSCRIBE, draft, REVIEW, inputs=["recording_collection__audio"]), registry)
        assert result.ok and result.errors == []


def test_invented_capability_id_fails(registry):
    result = check_plan(plan(TRANSCRIBE, "model:mint/made-up"), registry)
    assert not result.ok and "invented capability id: model:mint/made-up" in result.errors


def test_broken_binding_fails(registry):
    result = check_plan(plan(DRAFT_A, REVIEW), registry)
    assert not result.ok and any("broken binding" in e and "document_collection__text" in e for e in result.errors)


def test_named_gap_passes(registry):
    result = check_plan(plan(*GOOD, gaps=["recording_collection__audio"]), registry)
    assert result.ok


def test_missing_human_step_fails_and_a_named_gap_for_it_passes(registry):
    result = check_plan(plan(TRANSCRIBE, DRAFT_A, inputs=["recording_collection__audio"]), registry)
    assert not result.ok and any("missing human step" in e and REVIEW in e for e in result.errors)
    assert check_plan(
        plan(TRANSCRIBE, DRAFT_A, inputs=["recording_collection__audio"], gaps=["lexicon__term_set"]), registry
    ).ok


def test_human_step_before_the_draft_does_not_count(registry):
    result = check_plan(plan(TRANSCRIBE, REVIEW, DRAFT_A, inputs=["recording_collection__audio"]), registry)
    assert not result.ok


def dfc_plan(status):
    claim = {"relation": "serves", "target": "dp:Objective", "status": status}
    return plan(DFC, CONFIRM, claims={DFC: [claim]})


def test_unreviewed_link_cited_as_fact_fails_but_a_candidate_claim_passes(registry):
    assert any("unreviewed link cited as fact" in e for e in check_plan(dfc_plan("reviewed"), registry).errors)
    assert check_plan(dfc_plan("candidate"), registry).ok


def test_reviewed_link_may_be_cited_as_fact(registry):
    for link in registry[DFC].serves:
        link["status"] = "reviewed"
    assert check_plan(dfc_plan("reviewed"), registry).ok


def test_missing_dfc_confirmation_step_fails(registry):
    assert any("missing human step" in e for e in check_plan(plan(DFC), registry).errors)


@pytest.mark.parametrize("cap_id", [CARRIZO])
def test_model_with_no_recorded_variables_is_a_warning_not_an_error(registry, cap_id):
    result = check_plan(plan(cap_id), registry)
    assert result.ok and any("records no variables" in w for w in result.warnings)
