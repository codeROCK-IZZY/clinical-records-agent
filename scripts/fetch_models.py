"""Download the two small ONNX models used for semantic search and re-ranking into var/models (about 150 MB).

python scripts/fetch_models.py

Optional: without them, search is keyword-only (BM25) and everything else works the same.
"""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = {
    "bge-small-en-v1.5": ("Qdrant/bge-small-en-v1.5-onnx-Q", ["model_optimized.onnx", "tokenizer.json", "config.json",
                                                              "special_tokens_map.json", "tokenizer_config.json"]),
    "ms-marco-MiniLM-L-6-v2": ("Xenova/ms-marco-MiniLM-L-6-v2", ["onnx/model.onnx", "tokenizer.json", "config.json",
                                                                 "special_tokens_map.json", "tokenizer_config.json"]),
}


def main() -> None:
    for folder, (repo, files) in MODELS.items():
        for f in files:
            out = ROOT / "var" / "models" / folder / f
            if out.exists():
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            url = f"https://huggingface.co/{repo}/resolve/main/{f}"
            print("downloading", url, flush=True)
            req = urllib.request.Request(url, headers={"User-Agent": "chartwise-setup"})
            with urllib.request.urlopen(req, timeout=120) as r, open(out, "wb") as fh:
                while chunk := r.read(1 << 20):
                    fh.write(chunk)
    print("models ready in", ROOT / "var" / "models")


if __name__ == "__main__":
    sys.exit(main())
