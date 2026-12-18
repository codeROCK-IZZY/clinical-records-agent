"""Read any supported document into pages of text, keeping where every character came from.

Formats are detected from the file's bytes, never its name: PDF, DOCX, PNG/JPEG/TIFF (OCR), FHIR R4 JSON and plain
text. A PDF page with no text layer is treated as a scan and sent to OCR. OCR results are cached by content hash so
re-reading the same file is instant.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_BYTES = 25 * 1024 * 1024
MAX_PAGES = 200
MAX_UNZIPPED = 100 * 1024 * 1024  # zip-bomb guard for .docx


class UnsupportedDocument(ValueError):
    pass


@dataclass
class Page:
    number: int
    text: str
    ocr_confidence: float | None = None  # mean OCR confidence, None when the text layer was read directly


@dataclass
class ReadDocument:
    media: str  # pdf | docx | image | fhir | text
    pages: list[Page]
    sha256: str
    structured: dict[str, Any] = field(default_factory=dict)  # FHIR resources, when the source was FHIR

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.pages)

    @property
    def ocr_confidence(self) -> float | None:
        scores = [p.ocr_confidence for p in self.pages if p.ocr_confidence is not None]
        return round(sum(scores) / len(scores), 3) if scores else None


def sniff(data: bytes) -> str:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff") or data[:4] in (b"II*\x00", b"MM\x00*"):
        return "image"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
        raise UnsupportedDocument("zip file that is not a Word document")
    head = data[:2048].lstrip()
    if head.startswith(b"{"):
        try:
            obj = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise UnsupportedDocument("malformed JSON") from None
        if isinstance(obj, dict) and obj.get("resourceType") in ("Bundle", "Patient", "MedicationStatement"):
            return "fhir"
        raise UnsupportedDocument("JSON that is not a FHIR resource")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise UnsupportedDocument("unrecognised binary format") from None
    return "text"


def read_bytes(data: bytes) -> ReadDocument:
    if len(data) > MAX_BYTES:
        raise UnsupportedDocument(f"file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    if not data:
        raise UnsupportedDocument("empty file")
    media = sniff(data)
    digest = hashlib.sha256(data).hexdigest()
    if media == "pdf":
        return ReadDocument("pdf", _pdf(data), digest)
    if media == "docx":
        return ReadDocument("docx", _docx(data), digest)
    if media == "image":
        return ReadDocument("image", [_ocr_cached(data, digest, 1)], digest)
    if media == "fhir":
        obj = json.loads(data.decode("utf-8"))
        return ReadDocument("fhir", [Page(1, _fhir_text(obj))], digest, {"fhir": obj})
    return ReadDocument("text", [Page(1, data.decode("utf-8").replace("\r\n", "\n"))], digest)


def read_path(path: str | Path) -> ReadDocument:
    return read_bytes(Path(path).read_bytes())


# ---------------------------------------------------------------------------------------------------------- formats
def _pdf(data: bytes) -> list[Page]:
    import pdfplumber

    pages: list[Page] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise UnsupportedDocument(f"more than {MAX_PAGES} pages")
        for i, page in enumerate(pdf.pages, start=1):
            text = page.extract_text(layout=False) or ""
            tables = page.extract_tables()
            if tables:
                # keep table rows as tab-separated lines so values stay attached to their test names
                rows = ["\t".join((c or "").strip() for c in row) for t in tables for row in t]
                text = _replace_table_lines(text, rows)
            if len(text.strip()) < 20:  # no text layer: a scanned page
                img = page.to_image(resolution=200).original
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                text_page = _ocr_cached(buf.getvalue(), hashlib.sha256(buf.getvalue()).hexdigest(), i)
                pages.append(text_page)
                continue
            pages.append(Page(i, text))
    return pages


def _replace_table_lines(text: str, rows: list[str]) -> str:
    """pdfplumber's text flattens table cells into spaces; swap those lines for the tab-separated rows."""
    lines = text.split("\n")
    out: list[str] = []
    row_keys = {" ".join(r.split()): r for r in rows}
    used = set()
    for ln in lines:
        key = " ".join(ln.split())
        if key in row_keys:
            out.append(row_keys[key])
            used.add(key)
        else:
            out.append(ln)
    out += [r for k, r in row_keys.items() if k not in used]
    return "\n".join(out)


def _docx(data: bytes) -> list[Page]:
    from docx import Document

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
            raise UnsupportedDocument("Word file expands too large")
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        parts += ["\t".join(c.text.strip() for c in row.cells) for row in t.rows]
    return [Page(1, "\n".join(parts))]


def _fhir_text(obj: dict[str, Any]) -> str:
    """Render FHIR resources as plain lines, so search, citations and the agent treat them like any document."""
    resources = [e.get("resource", {}) for e in obj.get("entry", [])] if obj.get("resourceType") == "Bundle" else [obj]
    lines = [
        f"FHIR {obj.get('resourceType')} from {obj.get('meta', {}).get('source', 'unknown source')}"
        + (f", {obj.get('timestamp', '')[:10]}" if obj.get("timestamp") else "")
    ]
    for r in resources:
        kind = r.get("resourceType")
        if kind == "Patient":
            name = (r.get("name") or [{}])[0]
            lines.append(
                f"Patient: {' '.join(name.get('given', []))} {name.get('family', '')}; "
                f"MRN {(r.get('identifier') or [{}])[0].get('value', '')}; DOB {r.get('birthDate', '')}"
            )
        elif kind == "MedicationStatement":
            med = r.get("medicationCodeableConcept", {}).get("text", "")
            lines.append(f"Medication ({r.get('status', 'unknown')}): {med}")
        elif kind == "AllergyIntolerance":
            reaction = ((r.get("reaction") or [{}])[0].get("manifestation") or [{}])[0].get("text", "")
            lines.append(f"Allergy: {r.get('code', {}).get('text', '')}" + (f" ({reaction})" if reaction else ""))
        elif kind == "Condition":
            lines.append(f"Condition: {r.get('code', {}).get('text', '')}")
        elif kind == "Observation":
            v = r.get("valueQuantity", {})
            lines.append(f"Observation: {r.get('code', {}).get('text', '')} {v.get('value', '')} {v.get('unit', '')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------- OCR
_ENGINE: Any = None


def _cache_dir() -> Path:
    d = Path(os.environ.get("CHARTWISE_CACHE", Path(__file__).resolve().parents[2] / "var" / "ocr-cache"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ocr_cached(data: bytes, digest: str, number: int) -> Page:
    cached = _cache_dir() / f"{digest}.json"
    if cached.exists():
        obj = json.loads(cached.read_text(encoding="utf-8"))
        return Page(number, obj["text"], obj["confidence"])
    text, conf = ocr_image(data)
    cached.write_text(json.dumps({"text": text, "confidence": conf}), encoding="utf-8")
    return Page(number, text, conf)


def ocr_image(data: bytes) -> tuple[str, float]:
    """OCR an image into reading-order lines (top to bottom, left to right) and the mean confidence."""
    global _ENGINE
    if _ENGINE is None:
        import logging

        from rapidocr import RapidOCR

        logging.getLogger("RapidOCR").setLevel(logging.ERROR)
        _ENGINE = RapidOCR()
    res = _ENGINE(data)
    if res.txts is None or len(res.txts) == 0:
        return "", 0.0
    items = []
    for txt, score, box in zip(res.txts, res.scores, res.boxes, strict=False):
        ys = [pt[1] for pt in box]
        xs = [pt[0] for pt in box]
        items.append((sum(ys) / len(ys), min(xs), max(ys) - min(ys), str(txt), float(score)))
    items.sort()
    # group boxes whose vertical centres are within half a line height into one line
    lines: list[list[tuple[Any, ...]]] = []
    for it in items:
        if lines and abs(lines[-1][0][0] - it[0]) < max(8.0, 0.5 * it[2]):
            lines[-1].append(it)
        else:
            lines.append([it])
    text = "\n".join("   ".join(x[3] for x in sorted(line, key=lambda x: x[1])) for line in lines)
    conf = sum(x[4] for x in items) / len(items)
    return normalise_ocr(text), round(conf, 3)


_LOOKALIKE = str.maketrans({"ı": "i", "ł": "l", "|": "l", "€": "e", "§": "s", "¢": "c", "—": "-", "–": "-"})


def normalise_ocr(text: str) -> str:
    """OCR on clinical forms has no reason to produce accents: fold them ("Lísínopríl" -> "Lisinopril")."""
    import unicodedata

    folded = unicodedata.normalize("NFKD", text.translate(_LOOKALIKE))
    text = "".join(ch for ch in folded if not unicodedata.combining(ch))
    # letter O read inside a dose ("2OMG", "1O0 mg") is a zero
    return re.sub(r"(?<=\d)[Oo](?=[\dOo]*\s*(?:mg|mcg|MG|MCG)\b)|(?<=\d)[Oo](?=[Oo]*(?:MG|MCG|mg|mcg))", "0", text)
