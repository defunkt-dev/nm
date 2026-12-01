"""QA error counting and score (R-QA-05/06). Score = 100 - 10*primary - 2*secondary, floor 0."""
from __future__ import annotations

from app.codes_ref import undot


def count_errors(coder: list[str], qa: list[str]) -> tuple[int, int]:
    c = [undot(x) for x in coder if x]
    q = [undot(x) for x in qa if x]
    primary = int(bool(c) != bool(q) or (c and q and c[0] != q[0]))
    exclude = {x for x in (c[:1] + q[:1])}
    cs = set(c) - exclude
    qs = set(q) - exclude
    secondary = max(len(cs - qs), len(qs - cs))
    return primary, secondary


def score(primary_errors: int, secondary_errors: int) -> int:
    return max(0, 100 - 10 * primary_errors - 2 * secondary_errors)


def verdicts(coder: list[str], qa: list[str]) -> dict[str, str]:
    """Per coder code: correct / wrong (auto-derived from QA's final list)."""
    q = [undot(x) for x in qa]
    out = {}
    for i, code in enumerate(coder):
        u = undot(code)
        if i == 0:
            out[code] = "correct" if q and q[0] == u else "wrong"
        else:
            out[code] = "correct" if u in q[1:] else "wrong"
    return out
