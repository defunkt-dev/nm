"""AI provider interface (R-AI-06). Providers return plain dicts validated by the pipeline."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class DocInput:
    kind: str          # physician / hold_response / nurse_note
    title: str
    mime: str          # application/pdf or text/plain
    text: str = ""
    data: bytes | None = None


class AIError(Exception):
    pass


class Provider:
    name = "base"
    model = ""

    def extract_f2f(self, docs: list[DocInput], soc_date: str, visit_type: str) -> dict:
        """Return:
        {
          "readable": bool,
          "signed": bool, "signature_date": "YYYY-MM-DD"|null, "signature_quote": str,
          "f2f_date": "YYYY-MM-DD"|null, "f2f_quote": str, "practitioner": str,
          "primary_diagnosis": str|null, "primary_quote": str,
          "secondary_diagnoses": [{"text": str, "quote": str}],
          "home_care_recommended": bool, "home_care_quote": str,
          "homebound_statement": str
        }
        """
        raise NotImplementedError  # pragma: no cover - interface only

    def suggest_codes(self, docs: list[DocInput], nurse_notes: str, extraction: dict) -> dict:
        """Return:
        {
          "codes": [{"code": "I50.9", "diagnosis": str,
                     "evidence": [{"source": "physician"|"nurse", "quote": str}],
                     "symptom_rating": int|null, "rating_quote": str}],
          "nurse_only_conditions": [{"condition": str, "quote": str}]
        }
        Ordered: first code = primary.
        """
        raise NotImplementedError  # pragma: no cover - interface only


def get_provider() -> Provider:
    from app import config

    if config.AI_PROVIDER == "claude" and config.ANTHROPIC_API_KEY:
        from app.ai.claude import ClaudeProvider

        return ClaudeProvider()
    from app.ai.standin import StandInProvider

    return StandInProvider()
