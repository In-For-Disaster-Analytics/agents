"""Contact-detail removal and phase tests on invented text only."""

from __future__ import annotations

import json
import stat
from datetime import date

import pytest

from idss_agent.wildfire import cli as wildfire_cli
from idss_agent.wildfire.phases import meetings_up_to, phase_of
from idss_agent.wildfire.redact_contacts import redact_text, redact_transcript


def test_contact_details_are_removed_and_names_kept():
    text = "Dana Quill said call 303-555-0199 or (720) 555-0100, dq@example.org, 1234 Sagamore Circle, 80027."
    out, counts = redact_text(text)
    for secret in ("303-555-0199", "555-0100", "example.org", "1234 Sagamore", "80027"):
        assert secret not in out
    assert "Dana Quill" in out
    assert counts == {"email": 1, "phone": 2, "address": 1, "zip": 1}


def test_ordinary_numbers_survive():
    out, counts = redact_text("We had 1,084 homes lost and 2022 budgets of 30000 dollars.")
    assert out == "We had 1,084 homes lost and 2022 budgets of 30000 dollars."
    assert sum(counts.values()) == 0


def test_transcript_shape_kept_and_source_path_dropped():
    t = {
        "text": "call 303-555-0199",
        "chunks": [{"timestamp": [0.0, 2.0], "text": "call 303-555-0199"}],
        "source_file": "/local/path.m4a",
        "duration_s": 2.0,
        "model": "whisper",
        "speakers": [],
    }
    out, _ = redact_transcript(t)
    assert "555" not in json.dumps(out) and "source_file" not in out
    assert out["chunks"][0]["timestamp"] == [0.0, 2.0] and out["redaction"]["counts"]["phone"] == 1


def test_phases_and_no_future_leakage():
    assert phase_of("2022-01-15-x").id == "P1" and phase_of("2022-01-16-x").id == "P2"
    assert phase_of("2023-06-08-x").id == "P4"
    with pytest.raises(ValueError):
        phase_of("2022-12-01-gap")
    meetings = ["2022-03-01-a", "2021-12-30-b", "2022-02-28-c"]
    assert meetings_up_to(meetings, "P2") == ["2021-12-30-b", "2022-02-28-c"]
    assert all(date.fromisoformat(m[:10]) <= date(2022, 2, 28) for m in meetings_up_to(meetings, "P2"))


def test_cli_writes_private_files_and_prints_counts_only(tmp_path, capsys):
    (tmp_path / ".private").mkdir(mode=0o700)
    src = tmp_path / "t"
    src.mkdir()
    (src / "2022-01-01-x.json").write_text(json.dumps({"text": "Dana said call 303-555-0199", "chunks": []}))
    wildfire_cli.wildfire_main(["redact", "--transcripts", str(src)], tmp_path)
    out = capsys.readouterr().out
    assert "Dana" not in out and json.loads(out)["removed"]["phone"] == 1
    written = tmp_path / ".private" / "wildfire" / "redacted" / "2022-01-01-x.json"
    assert stat.S_IMODE(written.stat().st_mode) == 0o600 and "555" not in written.read_text()
    wildfire_cli.wildfire_main(["phases", "--transcripts", str(src)], tmp_path)
    assert json.loads(capsys.readouterr().out)["P1"]["meetings"] == 1


def test_phase_digest_uses_only_meetings_up_to_the_phase():
    from idss_agent.wildfire.formulation import phase_digest, problem_statement_messages

    words = "debris " * 5 + "insurance " * 4
    transcripts = {
        "2022-01-02-briefing": {"text": words, "duration_s": 600},
        "2022-01-10-town-hall": {"text": "shelter " * 6 + words, "duration_s": 1200},
        "2022-03-05-later-meeting": {"text": "rebuild " * 9, "duration_s": 60},
    }
    items = phase_digest(transcripts, "P1")
    assert [i["date"] for i in items] == ["2022-01-02", "2022-01-10"]
    assert "shelter" in items[1]["distinctive_words"]
    prompt = json.dumps(problem_statement_messages(items, "P1"))
    assert "rebuild" not in prompt and "later meeting" not in prompt


def test_freeze_lexicon_keeps_terms_in_two_meetings_once():
    from idss_agent.wildfire.lexicon import freeze_lexicon

    rows = [
        {"group": "Debris", "term": "debris removal", "n_documents": "9"},
        {"group": "Debris", "term": "ash cleanup", "n_documents": "1"},
        {"group": "Response", "term": "Emergency response", "n_documents": "3"},
        {"group": "Rescue", "term": "emergency response", "n_documents": "3"},
        {"group": "Physics", "term": "thermodynamics", "n_documents": "0"},
        {"group": "debris", "term": "hauling", "n_documents": "2"},
    ]
    lex = freeze_lexicon(rows)
    assert lex["groups"] == [
        {"name": "Debris", "terms": ["debris removal", "hauling"]},
        {"name": "Response", "terms": ["emergency response"]},
    ]


def test_count_groups_whole_phrases_only():
    from idss_agent.wildfire.lexicon import count_groups

    lex = {"groups": [{"name": "Debris", "terms": ["debris removal"]}, {"name": "People", "terms": ["residents"]}]}
    text = "Debris removal starts; debris removals later. Residents and non-residents' questions."
    assert count_groups(text, lex) == {"Debris": 1, "People": 1}


def test_new_vocabulary_finds_words_rising_after_baseline():
    from idss_agent.wildfire.lexicon import new_vocabulary

    lex = {"groups": [{"name": "Debris", "terms": ["debris removal"]}]}
    base = "debris removal shelter " * 20
    later = "permit permit rebuild debris " * 20
    words = [w for w, _ in new_vocabulary(later, base, lex, min_count=5)]
    assert words[:2] == ["permit", "rebuild"] and "debris" not in words
