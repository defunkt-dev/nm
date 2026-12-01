"""Tiny PDF helpers: write simple text PDFs for demo documents, and best-effort text extraction
for the stand-in AI (Claude reads PDFs natively)."""
from __future__ import annotations

import re
import zlib


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(text: str, title: str = "Document") -> bytes:
    """Letter-size, Helvetica 10pt, wraps long lines, paginates."""
    wrapped: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        while len(line) > 95:
            cut = line.rfind(" ", 0, 95)
            cut = cut if cut > 40 else 95
            wrapped.append(line[:cut])
            line = line[cut:].lstrip()
        wrapped.append(line)
    pages = [wrapped[i:i + 60] for i in range(0, max(len(wrapped), 1), 60)] or [[""]]

    objs: list[bytes] = []
    def add(b: bytes) -> int:
        objs.append(b)
        return len(objs)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids = []
    content_ids = []
    for pg in pages:
        stream = "BT /F1 10 Tf 12 TL 54 742 Td\n" + "\n".join(f"({_esc(l)}) Tj T*" for l in pg) + "\nET"
        data = stream.encode("latin-1", "replace")
        content_ids.append(add(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"))
        page_ids.append(add(b"PAGE"))
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    pages_id = add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
    for cid, pid in zip(content_ids, page_ids):
        objs[pid - 1] = (
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font} 0 R >> >> /Contents {cid} 0 R >>"
        ).encode()
    info = add(f"<< /Title ({_esc(title)}) >>".encode("latin-1", "replace"))
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def extract_text(data: bytes) -> str:
    """Best effort: handles simple (optionally Flate-compressed) text PDFs. Returns "" if nothing found."""
    chunks: list[str] = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        body = m.group(1)
        try:
            body = zlib.decompress(body)
        except Exception:
            pass
        for line in re.findall(rb"\(((?:\\.|[^\\)])*)\)\s*Tj", body):
            s = line.decode("latin-1")
            s = s.replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\")
            chunks.append(s)
    return "\n".join(chunks)


def is_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-"
