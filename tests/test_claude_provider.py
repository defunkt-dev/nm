"""Claude provider with a faked Anthropic client (no network), plus pipeline behaviour when the AI fails."""
import base64
import json
from datetime import date
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest

from app.ai.base import AIError, DocInput, Provider
from app.ai.claude import CODE_SYSTEM, CODES_SCHEMA, DATA_NOTE, F2F_SCHEMA, ClaudeProvider, _doc_blocks
from app.pipeline import run_ai

F2F_OK = {"readable": True, "signed": True, "signature_date": "2026-11-20", "signature_quote": "Signed",
          "f2f_date": "2026-11-18", "f2f_quote": "F2F 11/18", "practitioner": "Dr X",
          "primary_diagnosis": "Heart failure", "primary_quote": "Primary: HF",
          "secondary_diagnoses": [{"text": "HTN", "quote": "HTN"}], "home_care_recommended": True,
          "home_care_quote": "home health", "homebound_statement": "homebound"}
CODES_OK = {"codes": [{"code": "I50.9", "diagnosis": "Heart failure", "evidence": [{"source": "physician", "quote": "HF"}],
                       "symptom_rating": None, "rating_quote": ""}], "nurse_only_conditions": []}


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def resp(payload=None, stop="end_turn", text=None):
    body = text if text is not None else json.dumps(payload)
    return NS(stop_reason=stop, content=[NS(type="thinking", thinking=""), NS(type="text", text=body)])


def provider(*responses):
    p = ClaudeProvider.__new__(ClaudeProvider)
    p.model = "claude-opus-5-5"
    fake = FakeMessages(responses)
    p.client = NS(beta=NS(messages=fake))
    return p, fake


DOCS = [DocInput(kind="physician", title="F2F", mime="application/pdf", data=b"%PDF-1.4 fake"),
        DocInput(kind="hold_response", title="Response", mime="text/plain", text="Signed copy")]


def test_request_shape_and_parse():
    p, fake = provider(resp(F2F_OK))
    out = p.extract_f2f(DOCS, "2026-11-20", "SOC")
    assert out == F2F_OK
    kw = fake.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": F2F_SCHEMA}
    assert kw["output_config"]["effort"] == "medium"
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert DATA_NOTE in kw["system"]
    assert "2026-11-20" in kw["messages"][0]["content"][-1]["text"]


def test_coding_request_uses_high_effort_and_nurse_notes():
    p, fake = provider(resp(CODES_OK))
    out = p.suggest_codes(DOCS, "pt short of breath", F2F_OK)
    assert out == CODES_OK
    kw = fake.calls[0]
    assert kw["system"] == CODE_SYSTEM and kw["output_config"]["effort"] == "high"
    assert kw["output_config"]["format"]["schema"] == CODES_SCHEMA
    texts = " ".join(b.get("text", "") for b in kw["messages"][0]["content"])
    assert "pt short of breath" in texts and "Heart failure" in texts


def test_doc_blocks_pdf_and_text():
    blocks = _doc_blocks(DOCS)
    pdf = next(b for b in blocks if b["type"] == "document")
    assert pdf["source"]["media_type"] == "application/pdf"
    assert base64.b64decode(pdf["source"]["data"]) == b"%PDF-1.4 fake"
    assert any("response to a hold" in b.get("text", "") and "Signed copy" in b.get("text", "") for b in blocks)
    labels = [b["text"] for b in blocks if b["type"] == "text"]
    assert labels[0].startswith("Document 1") and labels[1].startswith("Document 2")


@pytest.mark.parametrize("r,msg", [
    (resp(stop="refusal", text="{}"), "declined"),
    (resp(stop="max_tokens", text="{"), "cut off"),
    (resp(text="not json"), "invalid JSON"),
    (NS(stop_reason="end_turn", content=[]), "no text"),
])
def test_bad_responses_raise_aierror(r, msg):
    p, _ = provider(r)
    with pytest.raises(AIError, match=msg):
        p.extract_f2f(DOCS, "2026-11-20", "SOC")


def test_api_errors_become_aierror():
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    status_err = anthropic.InternalServerError("boom", response=httpx2.Response(500, request=req), body=None)
    conn_err = anthropic.APIConnectionError(request=req)
    for err in (status_err, conn_err):
        p, _ = provider(err)
        with pytest.raises(AIError):
            p.extract_f2f(DOCS, "2026-11-20", "SOC")


# ---------------------------------------------------------------- pipeline with a failing / flaky provider
class Flaky(Provider):
    name, model = "flaky", "x"

    def __init__(self, f2f_failures=0, code_failures=0):
        self.f2f_failures, self.code_failures, self.calls = f2f_failures, code_failures, []

    def extract_f2f(self, docs, soc, vtype):
        self.calls.append("f2f")
        if self.f2f_failures:
            self.f2f_failures -= 1
            raise AIError("down")
        return F2F_OK

    def suggest_codes(self, docs, nurse, ex):
        self.calls.append("codes")
        if self.code_failures:
            self.code_failures -= 1
            raise AIError("down")
        return CODES_OK


PHYS = [DocInput(kind="physician", title="F2F", mime="text/plain", text="note")]


def test_one_failure_is_retried():
    p = Flaky(f2f_failures=1, code_failures=1)
    b = run_ai(p, PHYS, "nurse", date(2026, 11, 20), "SOC")
    assert b["step2"] == F2F_OK and b["step3"] == CODES_OK
    assert b["step2_attempts"] == 2 and b["step3_attempts"] == 2


def test_two_failures_give_errors_not_exceptions():
    p = Flaky(f2f_failures=2, code_failures=2)
    b = run_ai(p, PHYS, "nurse", date(2026, 11, 20), "SOC")
    assert b["step2"] is None and "down" in b["step2_error"]
    assert b["step3"] is None and "down" in b["step3_error"]
    assert p.calls == ["f2f", "f2f", "codes", "codes"]


def test_no_physician_doc_skips_ai():
    p = Flaky()
    b = run_ai(p, [], "nurse", date(2026, 11, 20), "SOC")
    assert p.calls == [] and b["has_physician_doc"] is False


def test_exactly_two_attempts_end_to_end(monkeypatch):
    """R-AI-05: SDK retries are off and the pipeline retries once → each step is attempted exactly twice."""
    from app.ai.claude import ClaudeProvider
    from app import config
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "x")
    p = ClaudeProvider()
    assert p.client.max_retries == 0
    calls = {"n": 0}
    def boom(**kw):
        calls["n"] += 1
        raise anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    p.client = NS(beta=NS(messages=NS(create=boom)))
    b = run_ai(p, PHYS, "nurse", date(2026, 11, 20), "SOC")
    assert calls["n"] == 4 and b["step2_attempts"] == 2 and b["step3_attempts"] == 2   # 2 for F2F + 2 for coding


def test_schemas_require_a_document_for_every_quote():
    """R-STEP2-02 / R-STEP3-01: each extracted fact and each piece of evidence names its source document."""
    req = set(F2F_SCHEMA["required"])
    for fact in ("signature", "f2f", "primary", "home_care"):
        assert {f"{fact}_quote", f"{fact}_doc"} <= req
    assert {"homebound_statement", "homebound_doc"} <= req
    assert F2F_SCHEMA["properties"]["secondary_diagnoses"]["items"]["required"] == ["text", "quote", "doc"]
    ev = CODES_SCHEMA["properties"]["codes"]["items"]["properties"]["evidence"]["items"]
    assert ev["required"] == ["source", "document", "quote"]


def test_retry_waits_before_second_attempt_only(monkeypatch):
    import app.pipeline as pipeline
    from app import config
    monkeypatch.setattr(config, "AI_RETRY_DELAY_SECONDS", 2.0)
    sleeps = []
    monkeypatch.setattr(pipeline.time, "sleep", lambda s: sleeps.append(s))
    p = Flaky(f2f_failures=1)
    b = run_ai(p, PHYS, "nurse", date(2026, 11, 20), "SOC")
    assert b["step2_attempts"] == 2 and sleeps == [2.0]          # one pause, before the retry; none before attempt 1
