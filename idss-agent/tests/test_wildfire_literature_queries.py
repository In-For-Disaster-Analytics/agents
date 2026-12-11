from idss_agent.wildfire.literature_queries import enforce, parse_queries, query_file, query_messages

SUMMARY = {
    "phase": "P1",
    "summary": "SUMMARY TEXT THE MODEL MUST NOT SEE",
    "information_needs": [
        {"id": "need-debris", "label": "How much fire debris there is"},
        {"id": "need-utilities", "label": "When to restore gas, power and water"},
        {"id": "need-health", "label": "Health risks from smoke"},
    ],
}
LEXICON = {"groups": [{"name": "DebrisRemoval", "terms": ["debris removal", "ash"]}]}


def test_messages_carry_only_requested_needs_and_terms():
    messages = query_messages(SUMMARY, LEXICON, ["need-debris", "need-utilities"])
    text = " ".join(m["content"] for m in messages)
    assert "need-debris" in text and "need-utilities" in text
    assert "need-health" not in text
    assert "debris removal, ash" in text
    assert "SUMMARY TEXT" not in text


def test_parse_reads_fenced_json_and_ignores_junk():
    reply = '```json\n{"need-debris": ["wildfire debris volume estimation"], "x": "not a list"}\n```'
    assert parse_queries(reply) == {"need-debris": ["wildfire debris volume estimation"]}
    assert parse_queries("no json here") == {}
    assert parse_queries('["a list"]') == {}


def test_enforce_rules():
    drafted = {
        "need-debris": [
            "Estimating structure  debris volume after wildfire",
            "marshall fire debris cleanup",
            "debris",
            "post disaster debris removal cost model for burned homes in wildland urban interface areas",
            "estimating structure debris volume after wildfire",
            "hazardous ash testing after wildfire",
            "debris removal logistics optimization model after disasters",
            "survey debris locations quickly",
        ],
        "need-other": ["some query about something"],
    }
    kept, rejected = enforce(drafted, ["need-debris", "need-utilities"])
    assert kept == {
        "need-debris": [
            "estimating structure debris volume after wildfire",
            "hazardous ash testing after wildfire",
            "debris removal logistics optimization model after disasters",
        ]
    }
    reasons = sorted(r["reason"] for r in rejected)
    assert reasons == sorted(
        ["names a place or this fire", "too short", "too long", "duplicate", "no event type", "not a requested need"]
    )


def test_enforce_caps_per_need():
    drafted = {"need-debris": [f"wildfire debris volume estimate method {i}" for i in range(5)]}
    kept, rejected = enforce(drafted, ["need-debris"])
    assert len(kept["need-debris"]) == 3
    assert [r["reason"] for r in rejected] == ["over the per-need limit"] * 2


def test_query_file_shape():
    kept = {"need-debris": ["estimating debris volume after wildfire", "ash hazard testing after fire"]}
    out = query_file(kept, SUMMARY, model="m", prompt_hash="h", per_query=20)
    assert out["filters"]["per_query"] == 20
    assert [q["id"] for q in out["queries"]] == ["need-debris-1", "need-debris-2"]
    assert out["queries"][0]["theme"] == "How much fire debris there is"
    assert out["queries"][0]["phases"] == ["P1"]
