"""AWS Lambda entry point for the public demo (function URL, always-free tier).

The package carries a pre-built demo database. Lambda's code folder is read-only, so on a fresh start the database is
copied to /tmp, which each instance can write (sessions are signed cookies, so instances need not share it).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

PACKAGED_DB = Path(__file__).resolve().parent / "demo.sqlite"
WORK_DB = Path("/tmp/chartwise.sqlite")  # noqa: S108 (Lambda's only writable folder)

os.environ.setdefault("CHARTWISE_DEMO", "1")
os.environ.setdefault("CHARTWISE_STATELESS", "1")
os.environ.setdefault("CHARTWISE_HTTPS", "1")
os.environ.setdefault("CHARTWISE_SECRET_FILE", "/tmp/chartwise-secret.key")  # noqa: S108
os.environ.setdefault("CHARTWISE_CACHE", "/tmp/ocr-cache")  # noqa: S108
os.environ.setdefault("CHARTWISE_FILES", str(Path(__file__).resolve().parent / "files"))

_handler: Any = None


def _app() -> Any:
    from mangum import Mangum

    from .api import create_app
    from .store import Store

    if not WORK_DB.exists():
        shutil.copyfile(PACKAGED_DB, WORK_DB)
    web = Path(__file__).resolve().parent / "web"
    return Mangum(create_app(Store(WORK_DB), model=None, static_dir=web), lifespan="off")


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    global _handler
    if _handler is None:
        _handler = _app()
    result: dict[str, Any] = _handler(event, context)
    return result
