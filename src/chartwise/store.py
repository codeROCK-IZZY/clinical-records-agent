"""SQLite storage: patients, documents, facts, search chunks, users, chats, audit log.

One file, no server, so the whole system runs on a laptop and in CI. Every query that returns clinical content
takes a patient id that the caller has already been authorised for (see access.py); there is no "all patients"
query outside the admin console.
"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .extract import Extraction, extract
from .ingest import ReadDocument, read_bytes

SCHEMA = """
CREATE TABLE IF NOT EXISTS patients (id TEXT PRIMARY KEY, name TEXT NOT NULL, dob TEXT, mrn TEXT UNIQUE, sex TEXT);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, patient_id TEXT REFERENCES patients(id), filename TEXT, media TEXT, kind TEXT, date TEXT,
  sha256 TEXT, ocr_confidence REAL, uploaded_by TEXT, uploaded_at TEXT, match_method TEXT, match_score REAL,
  status TEXT NOT NULL DEFAULT 'ready', identity TEXT);
CREATE INDEX IF NOT EXISTS documents_patient ON documents(patient_id);
CREATE TABLE IF NOT EXISTS pages (doc_id TEXT REFERENCES documents(id), number INTEGER, text TEXT, ocr_confidence REAL,
  PRIMARY KEY (doc_id, number));
CREATE TABLE IF NOT EXISTS facts (id INTEGER PRIMARY KEY, doc_id TEXT REFERENCES documents(id), patient_id TEXT,
  kind TEXT, value TEXT, page INTEGER, start INTEGER, "end" INTEGER, quote TEXT);
CREATE INDEX IF NOT EXISTS facts_patient ON facts(patient_id, kind);
CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY, doc_id TEXT, patient_id TEXT, page INTEGER, start INTEGER,
  "end" INTEGER, text TEXT);
CREATE INDEX IF NOT EXISTS chunks_patient ON chunks(patient_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, content='chunks', content_rowid='id',
  tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS vectors (chunk_id INTEGER PRIMARY KEY, vec BLOB);
CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, display TEXT, role TEXT NOT NULL, password TEXT,
  patient_id TEXT, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS assignments (user_id TEXT, patient_id TEXT, PRIMARY KEY (user_id, patient_id));
CREATE TABLE IF NOT EXISTS break_glass (id INTEGER PRIMARY KEY, user_id TEXT, patient_id TEXT, reason TEXT,
  granted_at TEXT, expires_at TEXT);
CREATE TABLE IF NOT EXISTS tokens (id TEXT PRIMARY KEY, user_id TEXT, hash TEXT UNIQUE, label TEXT, created_at TEXT,
  expires_at TEXT, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, user_id TEXT, created_at TEXT, expires_at TEXT);
CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, user_id TEXT, patient_id TEXT, title TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, chat_id TEXT, role TEXT, body TEXT, meta TEXT,
  created_at TEXT);
CREATE TABLE IF NOT EXISTS reviews (id INTEGER PRIMARY KEY, patient_id TEXT, doc_id TEXT, kind TEXT, detail TEXT,
  created_by TEXT, created_at TEXT, status TEXT NOT NULL DEFAULT 'open');
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, ts TEXT, user_id TEXT, role TEXT, action TEXT,
  patient_id TEXT, detail TEXT, prev TEXT, hash TEXT);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Match:
    patient_id: str | None
    method: str  # mrn | name_dob | unmatched | assigned
    score: float


def letters(s: str | None) -> str:
    return re.sub(r"[^a-z]", "", (s or "").lower())


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._local = threading.local()
        with self.tx() as db:
            db.executescript(SCHEMA)

    @property
    def db(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            self._local.conn = conn
        return conn

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        db = self.db
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise

    # ------------------------------------------------------------------------------------------------ patients
    def add_patient(self, pid: str, name: str, dob: str | None, mrn: str | None, sex: str | None = None) -> None:
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO patients VALUES (?,?,?,?,?)", (pid, name, dob, mrn, sex))

    def patient(self, pid: str) -> dict[str, Any] | None:
        r = self.db.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()
        return dict(r) if r else None

    def patients(self, ids: list[str] | None = None) -> list[dict[str, Any]]:
        if ids is None:
            return [dict(r) for r in self.db.execute("SELECT * FROM patients ORDER BY name")]
        if not ids:
            return []
        q = f"SELECT * FROM patients WHERE id IN ({','.join('?' * len(ids))}) ORDER BY name"
        return [dict(r) for r in self.db.execute(q, ids)]

    def match_patient(self, identity: dict[str, str | None]) -> Match:
        """MRN exact; otherwise name (OCR-tolerant) plus date of birth; otherwise unmatched (sent to review)."""
        if identity.get("mrn"):
            r = self.db.execute("SELECT id FROM patients WHERE mrn = ?", (identity["mrn"],)).fetchone()
            if r:
                return Match(r["id"], "mrn", 1.0)
        name = letters(identity.get("name"))
        if name and identity.get("dob"):
            best: tuple[float, str] | None = None
            for r in self.db.execute("SELECT id, name FROM patients WHERE dob = ?", (identity["dob"],)):
                score = difflib.SequenceMatcher(None, name, letters(r["name"])).ratio()
                if best is None or score > best[0]:
                    best = (score, r["id"])
            if best and best[0] >= 0.85:
                return Match(best[1], "name_dob", round(best[0], 3))
        return Match(None, "unmatched", 0.0)

    # ------------------------------------------------------------------------------------------------ documents
    def add_document(
        self, data: bytes, filename: str, uploaded_by: str, patient_id: str | None = None, doc_id: str | None = None
    ) -> dict[str, Any]:
        doc = read_bytes(data)
        ex = extract(doc)
        match = Match(patient_id, "assigned", 1.0) if patient_id else self.match_patient(ex.patient)
        if patient_id is None and match.patient_id is None:
            status = "needs_patient"
        else:
            status = "ready"
            # a document whose header names a different patient than the one it was filed under goes to review
            if patient_id and (ex.patient.get("mrn") or ex.patient.get("name")):
                auto = self.match_patient(ex.patient)
                if auto.patient_id and auto.patient_id != patient_id:
                    status = "identity_conflict"
        if doc_id is None:
            n = self.db.execute("SELECT COUNT(*) FROM documents").fetchone()[0] + 1
            doc_id = f"DOC-{n:05d}"
        with self.tx() as db:
            db.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE doc_id = ?)", (doc_id,))
            for t in ("facts", "chunks", "pages"):
                db.execute(f"DELETE FROM {t} WHERE doc_id = ?", (doc_id,))
            db.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            db.execute(
                "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    doc_id,
                    match.patient_id,
                    filename,
                    doc.media,
                    ex.kind,
                    ex.date,
                    doc.sha256,
                    doc.ocr_confidence,
                    uploaded_by,
                    now(),
                    match.method,
                    match.score,
                    status,
                    json.dumps(ex.patient),
                ),
            )
            for p in doc.pages:
                db.execute("INSERT INTO pages VALUES (?,?,?,?)", (doc_id, p.number, p.text, p.ocr_confidence))
            self._write_facts(db, doc_id, match.patient_id, ex)
            self._write_chunks(db, doc_id, match.patient_id, doc)
            for f in ex.of("needs_review"):
                db.execute(
                    "INSERT INTO reviews (patient_id, doc_id, kind, detail, created_by, created_at) VALUES (?,?,?,?,?,?)",
                    (match.patient_id, doc_id, "unreadable", json.dumps(f.value), "system", now()),
                )
            if status != "ready":
                db.execute(
                    "INSERT INTO reviews (patient_id, doc_id, kind, detail, created_by, created_at) VALUES (?,?,?,?,?,?)",
                    (match.patient_id, doc_id, status, json.dumps(ex.patient), "system", now()),
                )
        return {
            "id": doc_id,
            "patient_id": match.patient_id,
            "kind": ex.kind,
            "date": ex.date,
            "status": status,
            "match": match.method,
            "facts": len(ex.facts),
            "ocr_confidence": doc.ocr_confidence,
        }

    def _write_facts(self, db: sqlite3.Connection, doc_id: str, pid: str | None, ex: Extraction) -> None:
        for f in ex.facts:
            db.execute(
                'INSERT INTO facts (doc_id, patient_id, kind, value, page, start, "end", quote) VALUES (?,?,?,?,?,?,?,?)',
                (doc_id, pid, f.kind, json.dumps(f.value), f.page, f.start, f.end, f.quote),
            )

    def _write_chunks(self, db: sqlite3.Connection, doc_id: str, pid: str | None, doc: ReadDocument) -> None:
        for p in doc.pages:
            for start, end, text in chunk_text(p.text):
                cur = db.execute(
                    'INSERT INTO chunks (doc_id, patient_id, page, start, "end", text) VALUES (?,?,?,?,?,?)',
                    (doc_id, pid, p.number, start, end, text),
                )
                db.execute("INSERT INTO chunks_fts (rowid, text) VALUES (?, ?)", (cur.lastrowid, text))

    def assign_document(self, doc_id: str, patient_id: str) -> None:
        with self.tx() as db:
            for t in ("facts", "chunks"):
                db.execute(f"UPDATE {t} SET patient_id = ? WHERE doc_id = ?", (patient_id, doc_id))
            db.execute(
                "UPDATE documents SET patient_id = ?, status = 'ready', match_method = 'assigned' WHERE id = ?",
                (patient_id, doc_id),
            )
            db.execute(
                "UPDATE reviews SET status = 'resolved' WHERE doc_id = ? AND kind IN ('needs_patient','identity_conflict')",
                (doc_id,),
            )

    def documents(self, patient_id: str) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT id, patient_id, filename, media, kind, date, ocr_confidence, status, match_method FROM documents "
                "WHERE patient_id = ? AND status = 'ready' ORDER BY date",
                (patient_id,),
            )
        ]

    def document(self, doc_id: str) -> dict[str, Any] | None:
        r = self.db.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["pages"] = [
            dict(p)
            for p in self.db.execute("SELECT number, text, ocr_confidence FROM pages WHERE doc_id = ? ORDER BY number", (doc_id,))
        ]
        return d

    def facts(self, patient_id: str, kinds: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        q = (
            "SELECT f.*, d.kind AS doc_kind, d.date AS doc_date FROM facts f JOIN documents d ON d.id = f.doc_id "
            "WHERE f.patient_id = ? AND d.status = 'ready'"
        )
        args: list[Any] = [patient_id]
        if kinds:
            q += f" AND f.kind IN ({','.join('?' * len(kinds))})"
            args += list(kinds)
        rows = []
        for r in self.db.execute(q, args):
            d = dict(r)
            d["value"] = json.loads(d["value"])
            rows.append(d)
        return rows

    def reviews(self, patient_ids: list[str] | None = None, status: str = "open") -> list[dict[str, Any]]:
        rows = [dict(r) for r in self.db.execute("SELECT * FROM reviews WHERE status = ? ORDER BY id DESC", (status,))]
        return [r for r in rows if patient_ids is None or r["patient_id"] in patient_ids]

    def add_review(self, patient_id: str, doc_id: str | None, kind: str, detail: dict[str, Any], user_id: str) -> int:
        with self.tx() as db:
            cur = db.execute(
                "INSERT INTO reviews (patient_id, doc_id, kind, detail, created_by, created_at) VALUES (?,?,?,?,?,?)",
                (patient_id, doc_id, kind, json.dumps(detail), user_id, now()),
            )
            return int(cur.lastrowid or 0)


def chunk_text(text: str, size: int = 520) -> list[tuple[int, int, str]]:
    """Group whole lines into chunks of about `size` characters, keeping character offsets for citations."""
    out: list[tuple[int, int, str]] = []
    start, buf, pos = 0, "", 0
    for ln in text.split("\n"):
        if buf and len(buf) + len(ln) + 1 > size:
            out.append((start, start + len(buf), buf))
            start, buf = pos, ""
        if not buf:
            start = pos
        buf = f"{buf}\n{ln}" if buf else ln
        pos += len(ln) + 1
    if buf.strip():
        out.append((start, start + len(buf), buf))
    return [c for c in out if c[2].strip()]
