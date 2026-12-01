"""Deterministic stand-in AI (R-AI-06): keyword/regex based. Used without an API key and in tests."""
from __future__ import annotations

import re
from datetime import datetime

from app.ai.base import DocInput, Provider
from app.pdfutil import extract_text, is_pdf

# phrase (regex, lowercase) -> code. Order matters: more specific first.
LEXICON: list[tuple[str, str]] = [
    (r"type 2 diabetes[^.\n]*(polyneuropathy|neuropathy)", "E11.42"),
    (r"type 2 diabetes[^.\n]*(chronic kidney|ckd)", "E11.22"),
    (r"type 2 diabetes", "E11.9"),
    (r"chronic diastolic[^.\n]*heart failure|diastolic heart failure", "I50.32"),
    (r"chronic systolic[^.\n]*heart failure|systolic heart failure", "I50.22"),
    (r"heart failure", "I50.9"),
    (r"copd[^.\n]*exacerbation|chronic obstructive pulmonary disease with[^.\n]*exacerbation", "J44.1"),
    (r"\bcopd\b|chronic obstructive pulmonary disease", "J44.9"),
    (r"chronic kidney disease[^.\n]*stage 3a|ckd stage 3a", "N18.31"),
    (r"chronic kidney disease[^.\n]*stage 3|ckd stage 3", "N18.30"),
    (r"stage 3 pressure (ulcer|injury)[^.\n]*sacr|pressure (ulcer|injury) of sacral region, stage 3", "L89.153"),
    (r"pressure (ulcer|injury)[^.\n]*sacr", "L89.159"),
    (r"(essential )?hypertension", "I10"),
    (r"hyperlipidemia", "E78.5"),
    (r"atrial fibrillation", "I48.91"),
    (r"(long[- ]term|daily)( \(current\))? (use of )?insulin|insulin dependent", "Z79.4"),
    (r"osteoarthritis[^.\n]*right knee", "M17.11"),
    (r"osteoarthritis[^.\n]*left knee", "M17.12"),
    (r"osteoarthritis[^.\n]*knee", "M17.10"),
    (r"difficulty (in )?walking|gait abnormalit", "R26.89"),
    (r"dementia", "F03.90"),
]

NURSE_CONDITIONS = [
    ("COPD", r"\bcopd\b|albuterol|chronic obstructive"),
    ("Atrial fibrillation", r"atrial fibrillation|\bafib\b|a-fib"),
    ("Depression", r"depress"),
    ("Hypertension", r"hypertension|high blood pressure"),
    ("Dementia", r"dementia"),
]

DATE_RE = r"(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})"


def _iso(s: str | None) -> str | None:
    if not s:
        return None
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _text(d: DocInput) -> str:
    if d.text:
        return d.text
    if d.data and is_pdf(d.data):
        return extract_text(d.data)
    return ""


def _line(text: str, pattern: str) -> str:
    m = re.search(rf"^.*{pattern}.*$", text, re.I | re.M)
    return m.group(0).strip() if m else ""


class StandInProvider(Provider):
    name = "standin"
    model = "stand-in"

    def extract_f2f(self, docs: list[DocInput], soc_date: str, visit_type: str) -> dict:
        texts = [_text(d) for d in docs if d.kind in ("physician", "hold_response")]
        text = "\n\n".join(t for t in texts if t.strip())

        def doc_of(quote: str):
            """1-based number of the last document containing the quote (later documents supersede)."""
            hits = [i for i, t in enumerate(texts, 1) if quote and quote in t]
            return hits[-1] if hits else None
        out = {
            "readable": bool(text.strip()), "signed": False, "signature_date": None, "signature_quote": "",
            "f2f_date": None, "f2f_quote": "", "practitioner": "",
            "primary_diagnosis": None, "primary_quote": "", "secondary_diagnoses": [],
            "home_care_recommended": False, "home_care_quote": "", "homebound_statement": "",
            "signature_doc": None, "f2f_doc": None, "primary_doc": None, "home_care_doc": None, "homebound_doc": None,
        }
        if not out["readable"]:
            return out
        # signature: last signature line wins (a later signed copy overrides an unsigned one)
        sig_lines = re.findall(r"^.*(?:electronically signed|signed by|physician signature).*$", text, re.I | re.M)
        for sl in sig_lines:
            blank = re.search(r"_{3,}|not signed|unsigned", sl, re.I)
            d = re.search(DATE_RE, sl)
            out["signed"] = not blank
            out["signature_date"] = _iso(d.group(1)) if (d and not blank) else None
            out["signature_quote"] = sl.strip()
        f2f = _line(text, r"face[- ]to[- ]face[^\n]*" + DATE_RE)
        if f2f:
            out["f2f_quote"] = f2f
            out["f2f_date"] = _iso(re.search(DATE_RE, f2f).group(1))
        m = re.search(r"^\s*(?:physician|attending|ordering physician)\s*:\s*(.+)$", text, re.I | re.M)
        out["practitioner"] = m.group(1).strip() if m else ""
        m = re.search(r"^\s*primary diagnosis\s*:\s*(.+)$", text, re.I | re.M)
        if m:
            out["primary_diagnosis"] = m.group(1).strip()
            out["primary_quote"] = m.group(0).strip()
        sec = re.search(r"secondary diagnos[ie]s\s*:\s*(.*?)(?:\n\s*\n|\Z)", text, re.I | re.S)
        if sec:
            for ln in sec.group(1).splitlines():
                t = ln.strip(" -•*\t")
                if t and t.lower() not in ("none", "none listed", "n/a"):
                    out["secondary_diagnoses"].append({"text": t, "quote": ln.strip()})
        hc = _line(text, r"home health")
        if hc and not re.search(r"not (recommended|indicated|necessary)", hc, re.I):
            out["home_care_recommended"] = True
            out["home_care_quote"] = hc
        out["homebound_statement"] = _line(text, r"homebound")
        for f in ("signature", "f2f", "primary", "home_care"):
            out[f"{f}_doc"] = doc_of(out[f"{f}_quote"])
        out["homebound_doc"] = doc_of(out["homebound_statement"])
        for sd in out["secondary_diagnoses"]:
            sd["doc"] = doc_of(sd["quote"])
        return out

    def suggest_codes(self, docs: list[DocInput], nurse_notes: str, extraction: dict) -> dict:
        dx_texts, dx_doc = [], {}
        if extraction.get("primary_diagnosis"):
            dx_texts.append(extraction["primary_diagnosis"])
            dx_doc[extraction["primary_diagnosis"]] = extraction.get("primary_doc")
        for sd in extraction.get("secondary_diagnoses", []):
            dx_texts.append(sd["text"])
            dx_doc[sd["text"]] = sd.get("doc")
        codes, seen = [], set()
        nurse_l = nurse_notes.lower()
        for dx in dx_texts:
            for pat, code in LEXICON:
                if re.search(pat, dx.lower()):
                    if code not in seen:
                        seen.add(code)
                        ev = [{"source": "physician", "document": dx_doc.get(dx), "quote": dx}]
                        key = re.sub(r"[^a-z ]", "", dx.lower()).split()
                        nurse_line = next((ln.strip() for ln in nurse_notes.splitlines()
                                           if any(w in ln.lower() for w in key if len(w) > 5)), "")
                        if nurse_line:
                            ev.append({"source": "nurse", "document": None, "quote": nurse_line})
                        codes.append({"code": code, "diagnosis": dx, "evidence": ev,
                                      "symptom_rating": None, "rating_quote": ""})
                    break
        physician_l = " ".join(dx_texts).lower()
        nurse_only = []
        for name, pat in NURSE_CONDITIONS:
            if re.search(pat, nurse_l) and not re.search(pat, physician_l):
                q = next((ln.strip() for ln in nurse_notes.splitlines() if re.search(pat, ln.lower())), "")
                nurse_only.append({"condition": name, "quote": q})
        return {"codes": codes, "nurse_only_conditions": nurse_only}
