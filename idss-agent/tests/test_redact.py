import json

from idss_agent.redact import credential_findings, redact, redact_text

JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.c2lnbmF0dXJl"
TOKEN = "opaque-session-token-0123456789"


def test_known_token_is_removed_from_text():
    assert TOKEN not in redact_text(f"call failed with {TOKEN} attached", TOKEN)


def test_jwt_shaped_strings_are_removed_without_knowing_the_token():
    assert JWT not in redact_text(f"error: token {JWT} rejected")


def test_bearer_and_token_headers_are_removed():
    text = "Authorization: Bearer abc.def-123 and X-Tapis-Token: zzz999 and bearer other_value"
    cleaned = redact_text(text)
    assert "abc.def-123" not in cleaned and "zzz999" not in cleaned and "other_value" not in cleaned


def test_results_errors_traces_and_plans_are_redacted_recursively():
    plan = {"steps": [{"note": f"used {TOKEN}"}], "trace": [f"Bearer {JWT}", {"error": f"401 {JWT}"}], TOKEN: 1}
    cleaned = json.dumps(redact(plan, TOKEN))
    assert TOKEN not in cleaned and JWT not in cleaned


def test_ordinary_text_is_untouched():
    assert redact_text("groundwater__drawdown for the Carrizo-Wilcox") == "groundwater__drawdown for the Carrizo-Wilcox"


def test_credential_findings_names_the_kind_not_the_content():
    found = credential_findings(f"x {JWT} y Bearer abc123 z secretvalue-1234567", ["secretvalue-1234567"])
    assert found == ["JWT-shaped string", "bearer or token header", "environment value"]
    assert credential_findings("nothing here") == []
