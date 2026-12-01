"""Deterministic checks on a code list (used for AI output, coder edits and QA edits).

R-STEP3-05/07/08/09/10, R-CODER-04/06/12.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from app import config
from app.codes_ref import dot, lookup, undot, _table


@dataclass
class Finding:
    level: str              # "block" | "warn" | "info"
    kind: str               # machine key
    message: str
    code: str | None = None  # dotted code the finding is about
    fixes: list[dict] = field(default_factory=list)  # e.g. {"action": "make_primary", "code": "I50.9"}

    def as_dict(self) -> dict:
        return {"level": self.level, "kind": self.kind, "message": self.message, "code": self.code, "fixes": self.fixes}


@lru_cache(maxsize=1)
def _excludes1() -> dict[str, list[tuple[list[str], str]]]:
    rules = json.loads((Path(__file__).resolve().parent.parent / "data" / "excludes1.json").read_text())
    idx: dict[str, list[tuple[list[str], str]]] = {}
    for owner, targets, text in rules:
        idx.setdefault(owner, []).append((targets, text))
    return idx


SIDE_PARTS = r"(knee|hip|shoulder|elbow|wrist|ankle|foot|hand|arm|leg|eye|ear|lower leg|upper arm|thigh|forearm|side|lung|breast|kidney|great toe|toe|finger|thumb|heel|buttock|femur|tibia|fibula|humerus|radius|ulna)"
UNSPEC_RE = re.compile(rf"unspecified {SIDE_PARTS}\b", re.I)


def _laterality(code: str, desc: str, notes: str) -> Finding | None:
    m = UNSPEC_RE.search(desc)
    if not m:
        return None
    part = m.group(1).lower()
    text = notes.lower()
    for side in ("right", "left"):
        if re.search(rf"\b{side}\b[^.\n]{{0,40}}\b{re.escape(part)}\b", text) or re.search(
            rf"\b{re.escape(part)}\b[^.\n]{{0,15}}\b{side}\b", text
        ):
            target_desc = desc[: m.start()] + f"{side} {part}" + desc[m.end():]
            fix = next((i for i in _table().values() if i.billable and i.description.lower() == target_desc.lower()), None)
            msg = f"{dot(code)} is an unspecified-side code, but the notes say \"{side} {part}\"."
            fixes = []
            if fix:
                msg += f" Consider {fix.dotted} ({fix.description})."
                fixes.append({"action": "replace", "code": dot(code), "with": fix.dotted})
            return Finding("warn", "laterality", msg, dot(code), fixes)
    return None


def _has(codes: list[str], prefix: str) -> list[str]:
    return [c for c in codes if c.startswith(prefix)]


def _combination(codes: list[str]) -> list[Finding]:
    out: list[Finding] = []
    htn = "I10" in codes
    hf = _has(codes, "I50")
    ckd = _has(codes, "N18")
    dm_unc = [c for c in codes if c in ("E119", "E118", "E1169")]
    if htn and hf and ckd:
        out.append(Finding("warn", "combination",
            "Hypertension, heart failure and chronic kidney disease are coded separately. Guidelines presume a link: "
            "use a combination code from I13 (e.g. I13.0) plus the I50 and N18 codes.", "I10",
            [{"action": "replace", "code": "I10", "with": "I13.0"}]))
    elif htn and hf:
        out.append(Finding("warn", "combination",
            "Hypertension and heart failure are coded separately. Guidelines presume a link: use I11.0 "
            "(Hypertensive heart disease with heart failure) with the I50 code.", "I10",
            [{"action": "replace", "code": "I10", "with": "I11.0"}]))
    elif htn and ckd:
        out.append(Finding("warn", "combination",
            "Hypertension and chronic kidney disease are coded separately. Guidelines presume a link: use I12.9 "
            "(stage 1-4) or I12.0 (stage 5/ESRD) with the N18 code.", "I10",
            [{"action": "replace", "code": "I10", "with": "I12.9"}]))
    if "I110" in codes and ckd:
        out.append(Finding("warn", "combination",
            "I11.0 with chronic kidney disease should be I13.0 (hypertensive heart and chronic kidney disease with heart failure).",
            "I11.0", [{"action": "replace", "code": "I11.0", "with": "I13.0"}]))
    if dm_unc and ckd:
        out.append(Finding("warn", "combination",
            f"Type 2 diabetes ({dot(dm_unc[0])}) and chronic kidney disease are both present. Guidelines presume a link: "
            "use E11.22 (Type 2 diabetes with diabetic CKD) plus the N18 stage code.", dot(dm_unc[0]),
            [{"action": "replace", "code": dot(dm_unc[0]), "with": "E11.22"}]))
    if "E1122" in codes and not ckd:
        out.append(Finding("warn", "combination",
            "E11.22 requires an additional N18 code for the CKD stage.", "E11.22"))
    return out


def _excludes1_findings(codes: list[str]) -> list[Finding]:
    idx = _excludes1()
    out: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    for a in codes:
        owners = [a[:n] for n in range(3, len(a) + 1)]
        for o in owners:
            for targets, text in idx.get(o, []):
                for b in codes:
                    if b == a:
                        continue
                    if any(b.startswith(t) for t in targets) and not b.startswith(o):
                        key = tuple(sorted((a, b)))
                        if key in seen:
                            continue
                        seen.add(key)
                        out.append(Finding("warn", "excludes1",
                            f"{dot(a)} and {dot(b)} should not be coded together (Excludes1 at {dot(o)}: \"{text}\").",
                            dot(b)))
    return out


def evaluate(code_list: list[str], notes_text: str = "") -> list[Finding]:
    """Check an ordered code list (position 0 = primary)."""
    findings: list[Finding] = []
    codes = [undot(c) for c in code_list if c and c.strip()]
    if not codes:
        return [Finding("block", "empty", "Add at least a primary code.")]
    if len(codes) > config.MAX_CODES:
        findings.append(Finding("block", "too_many", f"A chart can have at most {config.MAX_CODES} codes."))

    seen = set()
    for c in codes:
        if c in seen:
            findings.append(Finding("block", "duplicate", f"{dot(c)} is listed more than once.", dot(c)))
        seen.add(c)

    infos = {}
    for c in codes:
        info = lookup(c)
        if info is None:
            findings.append(Finding("block", "invalid", f"{dot(c)} is not a valid billable ICD-10-CM (FY2027) code.", dot(c)))
        else:
            infos[c] = info

    primary = codes[0]
    p = infos.get(primary)
    if p is not None and not p.primary_ok:
        alts = [infos[c] for c in codes[1:] if c in infos and infos[c].primary_ok]
        msg = f"{p.dotted} ({p.description}) can't be the primary diagnosis for Medicare home health."
        if alts:
            msg += " These codes on this chart can:"
        else:
            msg += " Search for a qualifying primary diagnosis."
        findings.append(Finding("block", "unpayable_primary", msg, p.dotted,
            [{"action": "make_primary", "code": a.dotted, "label": a.description} for a in alts]))

    for c, info in infos.items():
        f = _laterality(c, info.description, notes_text)
        if f:
            findings.append(f)
    findings += _combination(codes)
    findings += _excludes1_findings([c for c in codes if c in infos])
    return findings


def blocking(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.level == "block"]
