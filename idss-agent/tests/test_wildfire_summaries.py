import json

from idss_agent.wildfire.summaries import merge_lexicon, parse_summary, phase_rates, summary_messages

LEX = {
    "groups": [{"name": "Debris", "terms": ["debris removal", "ash"]}, {"name": "Insurance", "terms": ["insurance"]}]
}


def test_phase_rates_count_per_phase_and_meetings_using_each_group():
    texts = {
        "2022-01-05-a": "debris removal and insurance " * 2,
        "2022-01-10-b": "nothing here at all",
        "2022-02-01-c": "insurance insurance",
    }
    rates = phase_rates(texts, LEX)
    assert rates["P1"]["meetings"] == 2 and rates["P2"]["meetings"] == 1
    assert rates["P1"]["groups"]["Debris"]["meetings_with"] == 1
    assert rates["P2"]["groups"]["Insurance"]["per_10k"] == 10000.0


def test_summary_messages_carry_counts_statement_and_previous_needs_but_no_text():
    texts = {"2022-01-05-a": "SECRET RESIDENT WORDS debris removal", "2022-02-01-c": "insurance"}
    rates = phase_rates(texts, LEX)
    messages = summary_messages("P2", "Officials decide.", rates, "P1", [{"id": "need-debris", "label": "x"}], LEX)
    text = " ".join(m["content"] for m in messages)
    assert "need-debris" in text and "Officials decide." in text and "per 10,000 words" in text
    assert "SECRET" not in text


def test_parse_summary_marks_continuing_needs_and_rejects_bad_ids():
    reply = json.dumps(
        {
            "summary": "Rebuilding rose.",
            "information_needs": [
                {"id": "need-debris", "label": "How much debris remains"},
                {"id": "need-zoning", "label": "Which setbacks apply"},
                {"id": "Need Bad", "label": "x"},
                {"id": "need-zoning", "label": "duplicate"},
                {"id": "need-permits", "label": "How long permits take"},
                {"id": "need-fire-resistant", "label": "What fire-resistant building costs"},
            ],
        }
    )
    record, problems = parse_summary("```json\n" + reply + "\n```", {"need-debris"})
    assert [n["id"] for n in record["information_needs"]] == [
        "need-debris",
        "need-zoning",
        "need-permits",
        "need-fire-resistant",
    ]
    assert record["information_needs"][0]["continues"] and not record["information_needs"][1]["continues"]
    assert problems == ["bad need: Need Bad", "bad need: need-zoning"]
    _, problems = parse_summary("not json", set())
    assert "no summary" in problems


def test_merge_keeps_every_earlier_term_and_adds_only_specific_new_ones():
    draft = {
        "groups": [
            {"name": "DebrisCleanup", "terms": ["debris removal", "removal", "hazard trees"]},
            {"name": "Zoning", "terms": ["setbacks", "code", "rare word"]},
        ]
    }
    meetings_with = {"removal": 3, "hazard trees": 2, "setbacks": 2, "code": 9, "rare word": 1}
    merged, left = merge_lexicon(LEX, draft, meetings_with, phase_meetings=10)
    names = [g["name"] for g in merged["groups"]]
    assert names[:2] == ["Debris", "Insurance"] and merged["groups"][0]["terms"] == ["debris removal", "ash"]
    added = {g["name"]: g["terms"] for g in merged["groups"][2:]}
    assert added == {"DebrisCleanup": ["hazard trees"], "Zoning": ["setbacks"]}
    reasons = {x["term"]: x["reason"] for x in left}
    assert reasons["removal"].startswith("would double-count")
    assert reasons["code"].startswith("generic")
    assert reasons["rare word"].startswith("said in fewer")


def test_shifts_find_rising_and_faded_topics():
    from idss_agent.wildfire.summaries import shifts

    rates = {
        "P1": {"groups": {"Zoning": {"per_10k": 1.7}, "Shelter": {"per_10k": 4.1}, "Debris": {"per_10k": 34.6}}},
        "P2": {"groups": {"Zoning": {"per_10k": 13.5}, "Shelter": {"per_10k": 0.3}, "Debris": {"per_10k": 30.0}}},
    }
    assert shifts(rates, "P2", "P1") == {"rose": ["Zoning (1.7 -> 13.5)"], "faded": ["Shelter (4.1 -> 0.3)"]}
