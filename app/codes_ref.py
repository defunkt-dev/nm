"""Official ICD-10-CM FY2027 reference data (built by scripts/build_reference_data.py)."""
from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"


@dataclass(frozen=True)
class CodeInfo:
    code: str          # undotted, e.g. I509
    description: str
    billable: bool
    clinical_group: str  # "" = not acceptable as Medicare home-health primary

    @property
    def dotted(self) -> str:
        return dot(self.code)

    @property
    def primary_ok(self) -> bool:
        return bool(self.clinical_group)


def undot(code: str) -> str:
    return (code or "").strip().upper().replace(".", "")


def dot(code: str) -> str:
    c = undot(code)
    return c if len(c) <= 3 else f"{c[:3]}.{c[3:]}"


@lru_cache(maxsize=1)
def _table() -> dict[str, CodeInfo]:
    out = {}
    with gzip.open(DATA / "icd10cm_2027.tsv.gz", "rt", encoding="utf-8") as f:
        for line in f:
            code, desc, billable, group = line.rstrip("\n").split("\t")
            out[code] = CodeInfo(code, desc, billable == "1", group)
    return out


@lru_cache(maxsize=1)
def clinical_group_names() -> dict[str, str]:
    return json.loads((DATA / "clinical_groups.json").read_text())


def lookup(code: str) -> CodeInfo | None:
    """Return info for a billable (codable) code, else None."""
    info = _table().get(undot(code))
    return info if info and info.billable else None


def lookup_any(code: str) -> CodeInfo | None:
    return _table().get(undot(code))


def search(query: str, limit: int = 20, primary_only: bool = False) -> list[CodeInfo]:
    q = (query or "").strip()
    if not q:
        return []
    table = _table()
    results: list[CodeInfo] = []
    qc = undot(q)
    # code-prefix search
    if len(qc) >= 1 and qc[0].isalpha() and (len(qc) == 1 or qc[1].isdigit()):
        for code, info in table.items():
            if info.billable and code.startswith(qc) and (info.primary_ok or not primary_only):
                results.append(info)
                if len(results) >= limit:
                    return results
        if results:
            return results
    words = [w for w in q.lower().split() if w]
    for info in table.values():
        if not info.billable or (primary_only and not info.primary_ok):
            continue
        d = info.description.lower()
        if all(w in d for w in words):
            results.append(info)
            if len(results) >= limit:
                break
    return results
