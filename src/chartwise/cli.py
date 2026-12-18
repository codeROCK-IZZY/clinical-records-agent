"""chartwise seed <split> | chartwise serve [--port 8300] | chartwise ask "<question>" --user dr.raman"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    ap = argparse.ArgumentParser(prog="chartwise")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seed", help="build a database from a corpus split (dev, test, fresh)")
    s.add_argument("split", nargs="?", default="dev")
    s.add_argument("--db", default=None)
    v = sub.add_parser("serve", help="run the web app and the MCP server")
    v.add_argument("--db", default=None)
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8300)
    q = sub.add_parser("ask", help="ask Nora from the command line")
    q.add_argument("question")
    q.add_argument("--user", default="dr.raman")
    q.add_argument("--db", default=None)
    args = ap.parse_args()
    db = Path(args.db or os.environ.get("CHARTWISE_DB", ROOT / "var" / "dev.sqlite"))
    if args.cmd == "seed":
        from .seed import build

        build(args.split, db if args.db else ROOT / "var" / f"{args.split}.sqlite")
        print("done")
    elif args.cmd == "serve":
        import uvicorn

        from .api import create_app
        from .mcp_server import Service, mcp_app
        from .store import Store

        if not db.exists():
            raise SystemExit(f"{db} not found: run `chartwise seed dev` first")
        store = Store(db)
        os.environ.setdefault("CHARTWISE_PUBLIC_URL", f"http://{args.host}:{args.port}")
        uvicorn.run(Service(create_app(store), mcp_app(store)), host=args.host, port=args.port, log_level="info")
    else:
        from .agent import Nora
        from .llm import chat_model
        from .security import User
        from .store import Store

        store = Store(db)
        row = store.db.execute("SELECT * FROM users WHERE id = ?", (args.user,)).fetchone()
        if not row:
            raise SystemExit("unknown user")
        r = Nora(store, chat_model()).ask(User(row["id"], row["display"], row["role"], row["patient_id"]), args.question)
        print(r.answer)
        for c in r.citations:
            print(f"  [{c['n']}] {c['doc_id']} ({c['kind']}, {c['date']}): {c['quote'][:100]}")
        print(f"  mode: {r.mode}; steps: {' -> '.join(r.steps)}")


if __name__ == "__main__":
    main()
