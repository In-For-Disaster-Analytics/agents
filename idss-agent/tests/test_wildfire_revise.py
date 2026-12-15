import json

from idss_agent.wildfire.revise import candidate_terms, enforce, parse_groups, review_rows

TEXTS = {
    "m1": "Insurance adjusters came. The insurance claim and debris removal. Insurance again, insurance, insurance. Sarah",  # noqa: E501
    "m2": "Debris removal and insurance. Insurance claim filed. Insurance insurance. debris removal debris removal",
    "m3": "Debris removal starts. Insurance claim. Sarah spoke.",
}
V1 = {"groups": [{"name": "Debris Removal", "terms": ["debris removal"]}]}


def test_candidates_are_counts_of_said_words_without_names():
    found = {c["term"]: c for c in candidate_terms(TEXTS, min_count=2, max_share=1.01)}
    assert found["insurance"]["count"] == 10 and found["insurance"]["meetings"] == 3
    assert found["insurance claim"]["meetings"] == 3
    assert "sarah" not in found


def test_enforce_drops_invented_and_duplicate_terms():
    cands = candidate_terms(TEXTS, min_count=2, max_share=1.01)
    reply = json.dumps(
        {
            "groups": [
                {
                    "name": "Insurance",
                    "description": "claims",
                    "terms": ["Insurance", "insurance claim", "coverage gaps"],
                },
                {"name": "Debris", "terms": ["debris removal", "insurance"]},
                {"name": "Empty", "terms": ["made up"]},
            ]
        }
    )
    draft, rejected = enforce(parse_groups("Here:\n" + reply), V1, cands)
    assert [g["name"] for g in draft["groups"]] == ["Insurance", "Debris"]
    assert draft["groups"][0]["terms"] == ["insurance", "insurance claim"]
    assert {(r["term"], r["reason"]) for r in rejected} == {
        ("coverage gaps", "not in the lists"),
        ("insurance", "already in another group"),
        ("made up", "not in the lists"),
    }
    rows = {r["term"]: r for r in review_rows(draft, V1, TEXTS)}
    assert rows["debris removal"]["source"] == "version 1" and rows["insurance"]["source"] == "meetings"


def test_words_in_nearly_every_meeting_are_dropped_and_meeting_talk_ignored():
    background = {**TEXTS, **{f"b{n}": "insurance panelist please" for n in range(20)}}
    terms = {c["term"] for c in candidate_terms(TEXTS, background=background, min_count=2)}
    assert "insurance" not in terms and "debris removal" in terms and "panelist" not in terms
