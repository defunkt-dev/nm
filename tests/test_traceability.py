"""Fails if any requirement in requirements.md is not traced to a test (or explicitly marked manual / deferred),
or if the trace points at a test that doesn't exist."""
import re
from pathlib import Path

from tests.traceability import DEFERRED, MANUAL, TRACE

ROOT = Path(__file__).resolve().parent.parent


def _requirement_ids() -> set[str]:
    return set(re.findall(r"\*\*(R-[A-Z0-9]+-\d+)\*\*", (ROOT / "requirements.md").read_text()))


def _test_names() -> set[str]:
    names = set()
    for f in (ROOT / "tests").rglob("test_*.py"):
        names |= set(re.findall(r"^def (test_\w+)", f.read_text(), re.M))
    return names


def test_every_requirement_is_traced():
    ids = _requirement_ids()
    assert len(ids) >= 170
    buckets = [set(TRACE), set(MANUAL), set(DEFERRED)]
    assert not (buckets[0] & buckets[1] or buckets[0] & buckets[2] or buckets[1] & buckets[2]), "ID in two buckets"
    untraced = ids - set().union(*buckets)
    assert not untraced, f"requirements with no test: {sorted(untraced)}"
    unknown = set().union(*buckets) - ids
    assert not unknown, f"traceability lists IDs not in requirements.md: {sorted(unknown)}"


def test_traced_tests_exist():
    names = _test_names()
    missing = {rid: [t for t in tests if t not in names] for rid, tests in TRACE.items()}
    missing = {k: v for k, v in missing.items() if v}
    assert not missing, f"traceability points at tests that don't exist: {missing}"
    assert all(TRACE.values()), "every traced requirement needs at least one test"
