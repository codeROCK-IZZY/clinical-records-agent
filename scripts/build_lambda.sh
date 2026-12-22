#!/usr/bin/env bash
# Build the AWS Lambda package for the public demo: build/lambda/chartwise-lambda.zip
# Linux wheels are downloaded for Python 3.12 / x86_64, so this works from Windows or macOS without Docker.
# The demo needs no OCR or ONNX at runtime (the database is pre-built and search runs keyword-only), which keeps the
# zip under Lambda's 50 MB direct-upload limit: no S3 bucket or container registry is needed (both cost money later).
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PY:-python}
OUT=build/lambda
rm -rf "$OUT" && mkdir -p "$OUT/package"

echo "1/4 demo database"
rm -f var/demo.sqlite var/demo.sqlite-wal var/demo.sqlite-shm
PYTHONPATH=src "$PY" -m chartwise.cli seed dev --db var/demo.sqlite >/dev/null
"$PY" - <<'PYEOF'
import sqlite3
db = sqlite3.connect("var/demo.sqlite")
db.execute("PRAGMA journal_mode = DELETE")
db.execute("DELETE FROM vectors")
db.commit()
db.execute("VACUUM")
db.close()
PYEOF

echo "2/4 Linux wheels"
"$PY" -m pip install --quiet --target "$OUT/package" --platform manylinux2014_x86_64 --implementation cp \
  --python-version 3.12 --only-binary=:all: \
  fastapi mangum "pydantic>=2.7" python-multipart langgraph langchain-core cryptography

# optional extras the demo never uses: compression for LangSmith tracing, and numpy if a dependency pulled it in
rm -rf "$OUT"/package/zstandard* "$OUT"/package/numpy*

echo "3/4 app"
cp -r src/chartwise "$OUT/package/chartwise"
cp -r web "$OUT/package/chartwise/web"
cp var/demo.sqlite "$OUT/package/chartwise/demo.sqlite"
mkdir -p "$OUT/package/chartwise/files" && cp var/files/* "$OUT/package/chartwise/files/" 2>/dev/null || true
find "$OUT/package" -name "__pycache__" -type d -prune -exec rm -rf {} +

echo "4/4 zip"
(cd "$OUT/package" && "$PY" -c "
import os, zipfile
with zipfile.ZipFile('../chartwise-lambda.zip', 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, _, files in os.walk('.'):
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, '.'))
")
SIZE=$(stat -c %s "$OUT/chartwise-lambda.zip")
UNZ=$(du -sb "$OUT/package" | cut -f1)
echo "zip: $((SIZE / 1024 / 1024)) MB, unzipped: $((UNZ / 1024 / 1024)) MB"
[ "$SIZE" -lt 52428800 ] || { echo "too big for direct upload (50 MB)"; exit 1; }
[ "$UNZ" -lt 262144000 ] || { echo "too big for Lambda (250 MB unzipped)"; exit 1; }
