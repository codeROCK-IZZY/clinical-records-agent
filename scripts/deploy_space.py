"""Publish the demo to a Hugging Face Space (Docker SDK).

HF_TOKEN=... python scripts/deploy_space.py <user>/<space-name>

Uploads only what the demo needs (no tests, evaluation reports or held-out splits). The token is read from the
environment and never printed.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[1]
CARD = """---
title: Chartwise
emoji: 🩺
colorFrom: indigo
colorTo: green
sdk: docker
app_port: 7860
pinned: false
license: mit
short_description: Clinical records agent with cited answers (synthetic data)
---

# Chartwise: a clinical records agent with cited answers

Chartwise reads a patient's prescriptions (including scans), lab reports, discharge summaries, referral letters and
FHIR files into one structured record. **Nora**, its assistant, answers questions only from that record, citing the
page and passage, and says "not in the record" instead of guessing.

**Try it:** pick a demo account on the sign-in page, open a patient, and ask Nora a question. Click any numbered
citation to see the passage in the original document.

**Synthetic data only.** Every patient and document is invented. Not a medical device. In this public demo, uploads
and AI-assistant tokens are turned off and answers come from the record alone (offline mode).

Code, design and evaluation: https://github.com/codeROCK-IZZY/clinical-records-agent
"""
KEEP = [
    "Dockerfile",
    ".dockerignore",
    "pyproject.toml",
    "LICENSE",
    "src",
    "web",
    "scripts",
    "data/generate.py",
    "data/README.md",
    "data/corpus/dev",
]


def main() -> None:
    repo = sys.argv[1]
    token = os.environ.get("HF_TOKEN", "")
    if not token.startswith("hf_"):
        raise SystemExit("HF_TOKEN is not set")
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for item in KEEP:
            src, dst = ROOT / item, stage / item
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(src, dst)
        (stage / "README.md").write_text(CARD, encoding="utf-8")
        api = HfApi(token=token)
        api.create_repo(repo, repo_type="space", space_sdk="docker", private=False, exist_ok=True)
        api.upload_folder(
            folder_path=str(stage), repo_id=repo, repo_type="space", commit_message="Deploy Chartwise demo"
        )
    print(f"uploaded: https://huggingface.co/spaces/{repo}")


if __name__ == "__main__":
    main()
