"""Run the real Claude pipeline on the demo visits and check each lands on its intended flow (plan task 8.5).

Usage:
  .venv/bin/python scripts/eval_claude.py [--runs 3] [--save]
--save writes app/seed/precomputed.json from the last run of v1-v3 (task 8.6).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ai.base import DocInput  # noqa: E402
from app.ai.claude import ClaudeProvider  # noqa: E402
from app.models import utcnow  # noqa: E402
from app.pdfutil import make_pdf  # noqa: E402
from app.pipeline import run_ai  # noqa: E402
from app.rules import step2  # noqa: E402
from app.rules.codes import evaluate  # noqa: E402
from app.seed import content  # noqa: E402
from app.seed.seed import PRECOMPUTED, fill, local_today, sample_signed_f2f, visit_dates  # noqa: E402

EXPECT = {
    "v1": {"stops": set(), "warns": set(), "primary": "E11.42", "nurse_only": False},
    "v2": {"stops": set(), "warns": {"C7"}, "primary": "L89.153", "nurse_only": True},
    "v3": {"stops": {"C5"}, "warns": set(), "primary": None, "nurse_only": False},
    "v3_signed": {"stops": set(), "warns": set(), "primary": "J44.1", "nurse_only": False},
    "v4_live": {"stops": set(), "warns": set(), "primary": None, "nurse_only": False},
}


def cases():
    today = local_today(utcnow())
    for spec in content.VISITS:
        soc, f2f, signed = visit_dates(spec, today)
        text = fill(spec["physician_doc"], soc, f2f, signed, today)
        doc = DocInput(kind="physician", title="Physician order & F2F", mime="application/pdf", text="",
                       data=make_pdf(text))
        if spec["key"] == "v4":
            yield "v4_live", spec, soc, [doc], content.V4_NURSE_SAMPLE
            continue
        yield spec["key"], spec, soc, [doc], spec["nurse_notes"]
        if spec["key"] == "v3":
            _, pdf = sample_signed_f2f()
            yield "v3_signed", spec, soc, [doc, DocInput(kind="hold_response", title="Hold response: signed-f2f.pdf",
                                                        mime="application/pdf", data=pdf)], spec["nurse_notes"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()
    p = ClaudeProvider()
    saved, failures = {}, 0
    for run in range(1, args.runs + 1):
        for key, spec, soc, docs, nurse in cases():
            t0 = time.monotonic()
            bundle = run_ai(p, docs, nurse, soc, "SOC")
            secs = time.monotonic() - t0
            checks = step2.run_checks(bundle["step2"], True, soc, "SOC") if bundle["step2"] else []
            stops = {c.code for c in checks if c.outcome == "stop"}
            warns = {c.code for c in checks if c.outcome == "warn"}
            codes = [c["code"] for c in (bundle["step3"] or {}).get("codes", [])]
            nurse_only = [n["condition"] for n in (bundle["step3"] or {}).get("nurse_only_conditions", [])]
            findings = [f"{f.level}:{f.kind}" for f in evaluate(codes, nurse)] if codes else []
            n_docs = len(docs)
            ex2 = bundle["step2"] or {}
            bad_refs = [f for f in ("signature", "f2f", "primary", "home_care")
                        if ex2.get(f"{f}_quote") and not (isinstance(ex2.get(f"{f}_doc"), int) and 1 <= ex2[f"{f}_doc"] <= n_docs)]
            for c in (bundle["step3"] or {}).get("codes", []):
                for e in c.get("evidence", []):
                    if e.get("source") == "physician" and not (isinstance(e.get("document"), int) and 1 <= e["document"] <= n_docs):
                        bad_refs.append(f"{c['code']} evidence")
            if key == "v3_signed" and ex2.get("signature_doc") != 2:
                bad_refs.append("signature should come from the signed copy (Document 2)")
            exp = EXPECT[key]
            ok = (stops == exp["stops"] and warns == exp["warns"]
                  and (exp["primary"] is None or (codes and codes[0] == exp["primary"]))
                  and (not exp["nurse_only"] or nurse_only)
                  and not any(f.startswith("block") for f in findings) and not bad_refs)
            failures += not ok
            print(f"[run {run}] {key:10s} {'OK ' if ok else 'BAD'} {secs:5.1f}s  stops={sorted(stops)} warns={sorted(warns)} "
                  f"codes={codes} nurse_only={nurse_only} findings={findings} "
                  f"bad_doc_refs={bad_refs} errors={[bundle['step2_error'][:80], bundle['step3_error'][:80]]}")
            if key in ("v1", "v2", "v3"):
                saved[key] = bundle
    if args.save:
        PRECOMPUTED.write_text(json.dumps(saved, indent=1))
        print(f"saved {PRECOMPUTED}")
    print(f"failures: {failures}")


if __name__ == "__main__":
    main()
