"""Hybrid search inside one patient's record: keyword (SQLite FTS5, BM25) + meaning (bge-small embeddings),
fused with Reciprocal Rank Fusion, then re-ranked by a cross-encoder. All local ONNX models, no API calls.

When the model files are missing (CI, a fresh clone before `make models`), search falls back to keyword only and
says so in its result, rather than failing.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .store import Store

if TYPE_CHECKING:
    import numpy as np

ROOT = Path(__file__).resolve().parents[2]
STOP = {
    "what",
    "is",
    "the",
    "a",
    "an",
    "of",
    "for",
    "to",
    "and",
    "or",
    "does",
    "did",
    "was",
    "were",
    "has",
    "have",
    "on",
    "in",
    "at",
    "with",
    "her",
    "his",
    "their",
    "this",
    "that",
    "patient",
    "patients",
    "show",
    "tell",
    "me",
    "please",
    "any",
    "about",
    "how",
    "when",
    "who",
    "why",
    "which",
    "do",
    "are",
    "be",
    "s",
}


def models_dir() -> Path:
    return Path(os.environ.get("CHARTWISE_MODELS", ROOT / "var" / "models"))


@dataclass
class Hit:
    chunk_id: int
    doc_id: str
    page: int
    start: int
    end: int
    text: str
    score: float
    doc_kind: str = ""
    doc_date: str | None = None

    def cite(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "kind": self.doc_kind,
            "date": self.doc_date,
            "page": self.page,
            "quote": self.text.strip()[:400],
            "start": self.start,
            "end": self.end,
        }


class _Onnx:
    def __init__(self, folder: Path, model_file: str, max_len: int) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.max_len = max_len
        # tokenizers 0.x pads and truncates for us; 1.x dropped enable_truncation/enable_padding, so run() does it
        self.tok = cast(Any, Tokenizer.from_file(str(folder / "tokenizer.json")))
        if hasattr(self.tok, "enable_truncation"):
            self.tok.enable_truncation(max_length=max_len)
            self.tok.enable_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        self.sess = ort.InferenceSession(str(folder / model_file), opts, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}

    def run(self, enc: list[Any]) -> np.ndarray:
        import numpy as np

        ids = [list(e.ids)[: self.max_len] for e in enc]
        mask = [list(e.attention_mask)[: self.max_len] for e in enc]
        types = [list(e.type_ids)[: self.max_len] for e in enc]
        width = max(len(x) for x in ids)

        def pad(rows: list[list[int]]) -> np.ndarray:
            return np.array([r + [0] * (width - len(r)) for r in rows], dtype=np.int64)

        feed = {"input_ids": pad(ids), "attention_mask": pad(mask)}
        if "token_type_ids" in self.inputs:
            feed["token_type_ids"] = pad(types)
        return self.sess.run(None, feed)[0]


@lru_cache(maxsize=1)
def embedder() -> _Onnx | None:
    folder = models_dir() / "bge-small-en-v1.5"
    return _Onnx(folder, "model_optimized.onnx", 512) if (folder / "model_optimized.onnx").exists() else None


@lru_cache(maxsize=1)
def reranker() -> _Onnx | None:
    folder = models_dir() / "ms-marco-MiniLM-L-6-v2"
    return _Onnx(folder, "onnx/model.onnx", 512) if (folder / "onnx" / "model.onnx").exists() else None


def embed(texts: list[str], query: bool = False) -> np.ndarray | None:
    import numpy as np

    m = embedder()
    if m is None or not texts:
        return None
    prefix = "Represent this sentence for searching relevant passages: " if query else ""
    out = []
    for i in range(0, len(texts), 32):
        enc = m.tok.encode_batch([prefix + t for t in texts[i : i + 32]])
        cls = m.run(enc)[:, 0, :]  # bge uses the [CLS] vector
        out.append(cls / np.linalg.norm(cls, axis=1, keepdims=True))
    return np.vstack(out).astype(np.float32)


def _fts_query(q: str) -> str:
    terms = [t for t in re.findall(r"[a-z0-9]+", q.lower()) if t not in STOP and len(t) > 1]
    return " OR ".join(f'"{t}"' for t in terms[:12])


def search(store: Store, patient_id: str, query: str, k: int = 5) -> tuple[list[Hit], str]:
    """Returns (hits, mode) where mode says which signals were used."""
    rows = {
        r["id"]: dict(r)
        for r in store.db.execute(
            'SELECT c.id, c.doc_id, c.page, c.start, c."end", c.text, d.kind AS doc_kind, d.date AS doc_date FROM chunks c '
            "JOIN documents d ON d.id = c.doc_id WHERE c.patient_id = ? AND d.status = 'ready'",
            (patient_id,),
        )
    }
    if not rows:
        return [], "empty"
    ranks: list[list[int]] = []
    fq = _fts_query(query)
    if fq:
        ids = [
            r[0]
            for r in store.db.execute(
                "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT 200", (fq,)
            )
            if r[0] in rows
        ]
        ranks.append(ids[:30])
    mode = "keyword"
    qv = embed([query], query=True)
    if qv is not None:
        import numpy as np

        mode = "hybrid"
        have = {
            r[0]: np.frombuffer(r[1], dtype=np.float32)
            for r in store.db.execute(
                f"SELECT chunk_id, vec FROM vectors WHERE chunk_id IN ({','.join('?' * len(rows))})", list(rows)
            )
        }
        missing = [cid for cid in rows if cid not in have]
        if missing:
            vecs = embed([rows[c]["text"] for c in missing])
            assert vecs is not None
            with store.tx() as db:
                for cid, v in zip(missing, vecs, strict=False):
                    db.execute("INSERT OR REPLACE INTO vectors VALUES (?, ?)", (cid, v.tobytes()))
                    have[cid] = v
        ids_v = list(have)
        sims = np.vstack([have[c] for c in ids_v]) @ qv[0]
        ranks.append([ids_v[i] for i in np.argsort(-sims)[:30]])
    fused: dict[int, float] = {}
    for ranking in ranks:
        for pos, cid in enumerate(ranking):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (60 + pos)
    cands = sorted(fused, key=lambda c: -fused[c])[:15]
    rr = reranker()
    if rr is not None and cands:
        mode += "+rerank"
        enc = rr.tok.encode_batch([(query, rows[c]["text"]) for c in cands])
        logits = rr.run(enc).reshape(len(cands), -1)[:, 0]
        order = sorted(zip(cands, logits.tolist(), strict=False), key=lambda x: -x[1])
        scored = [(c, float(s)) for c, s in order]
    else:
        scored = [(c, fused[c]) for c in cands]
    hits = [
        Hit(
            c,
            rows[c]["doc_id"],
            rows[c]["page"],
            rows[c]["start"],
            rows[c]["end"],
            rows[c]["text"],
            s,
            rows[c]["doc_kind"],
            rows[c]["doc_date"],
        )
        for c, s in scored[:k]
    ]
    return hits, mode
