"""Build compact reference data for the app from the official CMS downloads in zips/.

Inputs (not committed; see README):
  zips/2027-code-descriptions-in-tabular-order.zip  -> icd10cm_order_2027.txt (all codes + billable flag)
  zips/2027-icd-10-table-and-index.zip              -> icd10cm_tabular_2027.xml (Excludes1 notes)
  zips/hhgs.v08.0.27.r0.software.p.zip              -> grouper tables (PDGM clinical groups)

Outputs (committed, public data):
  app/data/icd10cm_2027.tsv.gz   code, description, billable(0/1), clinical_group ("" = not acceptable as primary)
  app/data/clinical_groups.json  group id -> name
  app/data/excludes1.json        [[owner_prefix, [target_prefix, ...], note_text], ...]

Usage: .venv/bin/python scripts/build_reference_data.py
"""
from __future__ import annotations

import gzip
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET  # CMS file is trusted public data; read-only parse

ROOT = Path(__file__).resolve().parent.parent
ZIPS = ROOT / "zips"
OUT = ROOT / "app" / "data"

# Grouper table version effective for the demo date (Oct 1 - Dec 31 2026). See Version_Range.txt.
GROUPER_VERSION = "07226"


def read_zip_member(zip_name: str, member_suffix: str) -> bytes:
    with zipfile.ZipFile(ZIPS / zip_name) as z:
        for n in z.namelist():
            if n.endswith(member_suffix):
                return z.read(n)
    raise SystemExit(f"{member_suffix} not found in {zip_name}")


def build_codes() -> dict[str, str]:
    order = read_zip_member("2027-code-descriptions-in-tabular-order.zip", "icd10cm_order_2027.txt").decode("latin-1")
    grouper = read_zip_member(
        "hhgs.v08.0.27.r0.software.p.zip", f"tables/Versions/{GROUPER_VERSION}/RT/Diagnosis_Codes.txt"
    ).decode("latin-1")
    groups = {}
    for line in grouper.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) > 2:
            groups[parts[0].strip()] = parts[2].strip()

    rows = []
    for line in order.splitlines():
        # fixed width: 5 order, space, 7 code, space, 1 billable, space, 60 short, space, long
        if len(line) < 16:
            continue
        code = line[6:13].strip()
        billable = line[14:15]
        long_desc = line[77:].strip()
        g = groups.get(code, "NA")
        rows.append(f"{code}\t{long_desc}\t{billable}\t{'' if g == 'NA' else g}")

    OUT.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT / "icd10cm_2027.tsv.gz", "wt", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")

    cg = read_zip_member(
        "hhgs.v08.0.27.r0.software.p.zip", f"tables/Versions/{GROUPER_VERSION}/RT/Clinical_Groups.txt"
    ).decode("latin-1")
    names = {}
    for line in cg.splitlines()[1:]:
        p = line.split("\t")
        if len(p) > 2 and p[0] != "NA":
            names[p[0]] = p[2]
    (OUT / "clinical_groups.json").write_text(json.dumps(names, indent=1))
    billable = sum(1 for r in rows if r.split("\t")[2] == "1")
    primary_ok = sum(1 for r in rows if r.split("\t")[2] == "1" and r.split("\t")[3])
    print(f"codes: {len(rows)} total, {billable} billable, {primary_ok} acceptable as primary")
    return groups


CODE_RE = re.compile(r"\b([A-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,4})?)(-?)")


def norm(code: str) -> str:
    return code.replace(".", "").rstrip("-")


def expand_range(a: str, b: str) -> list[str]:
    """Expand a category range like I10-I16 into prefixes ['I10','I11',...]. Falls back to endpoints."""
    a, b = norm(a)[:3], norm(b)[:3]
    if a[0] == b[0] and a[1:].isdigit() and b[1:].isdigit():
        return [f"{a[0]}{i:02d}" for i in range(int(a[1:]), int(b[1:]) + 1)]
    return [a, b]


def refs_in(text: str) -> list[str]:
    out: list[str] = []
    for paren in re.findall(r"\(([^)]*)\)", text):
        for part in re.split(r",\s*", paren):
            m = re.match(r"\s*([A-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,4})?)-?\s*-\s*([A-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,4})?)", part)
            if m:
                out += expand_range(m.group(1), m.group(2))
                continue
            for cm in CODE_RE.finditer(part):
                out.append(norm(cm.group(1)))
    return out


def build_excludes1() -> None:
    xml = read_zip_member("2027-icd-10-table-and-index.zip", "icd10cm_tabular_2027.xml")
    root = ET.parse(io.BytesIO(xml)).getroot()
    rules = []
    skipped = 0

    def owners_of(el) -> list[str]:
        if el.tag == "diag":
            return [norm(el.findtext("name", ""))]
        if el.tag == "section":
            sid = el.get("id", "")
            if "-" in sid:
                a, b = sid.split("-", 1)
                return expand_range(a, b)
            return [norm(sid)]
        return []

    for el in root.iter():
        if el.tag not in ("diag", "section"):
            continue
        ex = el.find("excludes1")
        if ex is None:
            continue
        owners = owners_of(el)
        for note in ex.findall("note"):
            text = (note.text or "").strip()
            targets = sorted(set(refs_in(text)))
            if not targets or not owners:
                skipped += 1
                continue
            for o in owners:
                rules.append([o, targets, text])
    (OUT / "excludes1.json").write_text(json.dumps(rules))
    print(f"excludes1: {len(rules)} rules, {skipped} notes without code references skipped")


if __name__ == "__main__":
    if not ZIPS.exists():
        sys.exit("zips/ folder with CMS downloads not found")
    build_codes()
    build_excludes1()
