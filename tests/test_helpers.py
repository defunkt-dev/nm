"""PDF helper, reference data lookups/search, and the reference-data build script."""
from pathlib import Path

import pytest

from app import codes_ref
from app.pdfutil import extract_text, is_pdf, make_pdf
from scripts import build_reference_data as build

ZIPS = Path(__file__).resolve().parent.parent / "zips"


# ---------------------------------------------------------------- PDF helper
def test_pdf_round_trip_with_special_characters():
    text = "Patient (left knee) \\ backslash\nSigned by Dr. O'Neil on 11/20/2026"
    pdf = make_pdf(text, "Title (x)")
    assert is_pdf(pdf) and pdf.rstrip().endswith(b"%%EOF")
    out = extract_text(pdf)
    assert "Patient (left knee) \\ backslash" in out and "Dr. O'Neil" in out


def test_pdf_wraps_long_lines_and_paginates():
    pdf = make_pdf("\n".join(f"line {i} " + "word " * 40 for i in range(80)))
    assert pdf.count(b"/Type /Page ") == 3 or pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") >= 2
    out = extract_text(pdf)
    assert "line 0" in out and "line 79" in out
    assert max(len(l) for l in out.splitlines()) <= 95


def test_pdf_xref_offsets_are_correct():
    pdf = make_pdf("hello")
    xref_at = int(pdf.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    assert pdf[xref_at:xref_at + 4] == b"xref"
    entries = pdf[xref_at:].split(b"\n")[3:]
    for i, e in enumerate(entries, 1):
        if not e.endswith(b" n "):
            break
        off = int(e[:10])
        assert pdf[off:].startswith(f"{i} 0 obj".encode())


def test_non_pdf_and_empty():
    assert not is_pdf(b"hello") and extract_text(b"not a pdf") == ""


# ---------------------------------------------------------------- reference data
def test_dot_undot():
    assert codes_ref.undot(" i50.9 ") == "I509" and codes_ref.dot("I509") == "I50.9" and codes_ref.dot("I10") == "I10"


def test_lookup_billable_only():
    assert codes_ref.lookup("I50.9").description == "Heart failure, unspecified"
    assert codes_ref.lookup("I50") is None                     # category header, not billable
    assert codes_ref.lookup_any("I50") is not None
    assert codes_ref.lookup("ZZZ") is None


def test_primary_acceptability_from_pdgm():
    assert codes_ref.lookup("I50.9").primary_ok
    assert not codes_ref.lookup("R26.89").primary_ok           # symptom
    assert not codes_ref.lookup("Z79.4").primary_ok            # long-term drug use
    assert not codes_ref.lookup("M17.10").primary_ok           # unspecified knee
    assert codes_ref.lookup("M17.11").primary_ok


def test_reference_counts():
    t = codes_ref._table()
    billable = [i for i in t.values() if i.billable]
    assert len(t) == 98403 and len(billable) == 74879
    assert sum(1 for i in billable if not i.primary_ok) == 30966
    assert set(codes_ref.clinical_group_names()) == set("ABCDEFGHIJKL")


def test_search():
    assert [i.dotted for i in codes_ref.search("R26.89")] == ["R26.89"]
    hf = codes_ref.search("heart failure", limit=50)
    assert hf and all("heart" in i.description.lower() and "failure" in i.description.lower() for i in hf)  # all words, any order
    assert all(i.primary_ok for i in codes_ref.search("gait", limit=50, primary_only=True))
    assert codes_ref.search("") == [] and codes_ref.search("xqzv nonsense") == []
    assert len(codes_ref.search("E11", limit=5)) == 5


# ---------------------------------------------------------------- build script (pure parsing helpers)
def test_build_norm_and_ranges():
    assert build.norm("E10.-") == "E10" and build.norm("O24.4-") == "O244"
    assert build.expand_range("I10", "I13") == ["I10", "I11", "I12", "I13"]
    assert build.expand_range("C7A", "C7B") == ["C7A", "C7B"]                # non-numeric falls back to endpoints


def test_build_refs_in_note_text():
    assert build.refs_in("type 1 diabetes mellitus (E10.-)") == ["E10"]
    assert build.refs_in("gestational diabetes (O24.4-)") == ["O244"]
    assert sorted(build.refs_in("hypertensive disease (I10-I13)")) == ["I10", "I11", "I12", "I13"]
    assert sorted(build.refs_in("something (A01.1, B02.-)")) == ["A011", "B02"]
    assert build.refs_in("no codes here") == []


@pytest.mark.skipif(not (ZIPS / "hhgs.v08.0.27.r0.software.p.zip").exists(), reason="CMS downloads not present")
def test_build_script_reproduces_committed_data(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "OUT", tmp_path)
    build.build_codes()
    build.build_excludes1()
    import gzip
    import json
    committed = Path(codes_ref.DATA)
    with gzip.open(tmp_path / "icd10cm_2027.tsv.gz", "rt") as a, gzip.open(committed / "icd10cm_2027.tsv.gz", "rt") as b:
        assert a.read() == b.read()
    assert json.loads((tmp_path / "excludes1.json").read_text()) == json.loads((committed / "excludes1.json").read_text())
