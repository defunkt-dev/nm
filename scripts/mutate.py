"""Small mutation-testing harness for the core logic (no extra dependencies).

Plants one bug at a time in a COPY of the project (comparison / arithmetic / boolean / constant changes), runs the fast
unit tests, and reports mutants the tests did NOT catch ("survivors"). A survivor means a test isn't checking that
behaviour precisely.

    .venv/bin/python scripts/mutate.py [--modules app/rules/qa.py ...] [--workdir /tmp/x]
"""
from __future__ import annotations

import argparse
import ast
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODULES = ["app/rules/step2.py", "app/rules/qa.py", "app/rules/codes.py", "app/tat.py", "app/workflow.py"]
FAST_TESTS = [
    "tests/test_rules.py",
    "tests/test_paths.py::test_business_seconds_reversed_range_is_zero",
    "tests/test_paths.py::test_clock_labels_every_state",
    "tests/test_paths.py::test_clock_stop_while_paused_and_ignores_out_of_order_events",
    "tests/test_paths.py::test_breakdown_not_started",
    "tests/test_paths.py::test_more_code_rule_paths",
    "tests/test_paths.py::test_step2_bad_dates_treated_as_missing",
    "tests/test_paths.py::test_laterality_warning_without_exact_replacement",
    "tests/test_requirements.py::test_status_list_and_allowed_transitions",
    "tests/test_requirements.py::test_disallowed_transitions_rejected",
    "tests/test_requirements.py::test_max_25_codes",
    "tests/test_requirements.py::test_qa_verdicts",
    "tests/test_flows.py::test_stale_version_rejected",
    "tests/test_claude_provider.py",
    "tests/test_strict.py::test_due_soon_and_overdue_exact_boundaries",
    "tests/test_strict.py::test_wrong_primary_replaced_counts_as_one_primary_error",
    "tests/test_strict.py::test_make_primary_fixes_list_only_acceptable_primaries",
    "tests/test_strict.py::test_combination_rules_suggest_exact_code",
    "tests/test_strict.py::test_c1_c2_messages_and_checks_for_every_visit_type",
    "tests/test_mutation_targets.py",
]

CMP_SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
            ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
BIN_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult, ast.FloorDiv: ast.Mult}


def mutation_sites(tree: ast.AST):
    """Yield (description, lineno, apply_fn) for every mutable node."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for i, op in enumerate(node.ops):
                if type(op) in CMP_SWAP:
                    def f(n=node, i=i, op=op): n.ops[i] = CMP_SWAP[type(op)]()
                    yield f"{type(op).__name__} → {CMP_SWAP[type(op)].__name__}", node.lineno, f
        elif isinstance(node, ast.BinOp) and type(node.op) in BIN_SWAP:
            def f(n=node): n.op = BIN_SWAP[type(n.op)]()
            yield f"{type(node.op).__name__} → {BIN_SWAP[type(node.op)].__name__}", node.lineno, f
        elif isinstance(node, ast.BoolOp):
            def f(n=node): n.op = ast.Or() if isinstance(n.op, ast.And) else ast.And()
            yield f"{type(node.op).__name__} → swapped", node.lineno, f
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            yield "remove not", node.lineno, ("unwrap", node)
        elif isinstance(node, ast.Constant) and type(node.value) is bool:
            def f(n=node): n.value = not n.value
            yield f"{node.value} → {not node.value}", node.lineno, f
        elif isinstance(node, ast.Constant) and type(node.value) in (int, float) and node.value not in (0, 1):
            def f(n=node): n.value = n.value + 1
            yield f"{node.value} → {node.value + 1}", node.lineno, f


class Unwrap(ast.NodeTransformer):
    def __init__(self, target):
        self.target = target

    def visit_UnaryOp(self, node):
        if node is self.target:
            return node.operand
        return self.generic_visit(node)


def run_tests(work: Path) -> bool:
    """True if the tests FAIL (mutant killed)."""
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "-p", "no:warnings",
                            *FAST_TESTS], cwd=work, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return True                                   # mutant caused a hang: the tests did not pass → killed
    return r.returncode != 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--modules", nargs="*", default=DEFAULT_MODULES)
    ap.add_argument("--workdir")
    args = ap.parse_args()
    work = Path(args.workdir or tempfile.mkdtemp(prefix="nm-mutate-"))
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".venv", "node_modules", ".git", "zips", "*.db*",
                                                              "__pycache__", "test-results", ".pytest_cache"))
    assert not run_tests(work), "fast tests must pass on the unmutated code"
    total = killed = 0
    survivors = []
    t0 = time.time()
    for mod in args.modules:
        path = work / mod
        original = path.read_text()
        sites = list(mutation_sites(ast.parse(original)))
        for idx in range(len(sites)):
            tree = ast.parse(original)
            desc, line, action = list(mutation_sites(tree))[idx]
            if isinstance(action, tuple):
                tree = Unwrap(action[1]).visit(tree)
            else:
                action()
            try:
                path.write_text(ast.unparse(ast.fix_missing_locations(tree)))
                total += 1
                if run_tests(work):
                    killed += 1
                else:
                    survivors.append((mod, line, desc))
            finally:
                path.write_text(original)
        print(f"{mod}: {len(sites)} mutants", flush=True)
    print(f"\n{killed}/{total} mutants killed ({100 * killed / max(total, 1):.0f}%) in {time.time() - t0:.0f}s")
    for mod, line, desc in survivors:
        src = (ROOT / mod).read_text().splitlines()[line - 1].strip()
        print(f"  SURVIVED {mod}:{line}  [{desc}]  {src[:100]}")
    return 0 if not survivors else 1


if __name__ == "__main__":
    sys.exit(main())

# Known equivalent mutants (cannot change behaviour, so no test can kill them):
#   app/rules/step2.py  `delta < 0` → `<= 0` in the out-of-window branch: delta == 0 is never out of window.
#   app/tat.py          `end <= start` → `<`: when end == start the loop doesn't run and 0.0 is returned either way.
