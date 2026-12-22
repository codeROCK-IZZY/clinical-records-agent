"""HTTP API and web app.

Sessions are HttpOnly, SameSite=Strict cookies; every state-changing request must also send the X-Chartwise header
(a custom header a cross-site form can't add), so forged requests from other sites fail. Every route that returns
clinical content checks access for that patient and writes an audit entry.
"""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import fhir_export, tools
from .agent import Nora
from .ingest import UnsupportedDocument
from .llm import chat_model
from .security import (
    Cipher,
    User,
    audit,
    break_glass,
    can,
    new_token,
    readable_patients,
    sign_session,
    token_hash,
    verify_audit,
    verify_password,
    verify_session,
)
from .store import Store, now

ROOT = Path(__file__).resolve().parents[2]
SESSION_HOURS = 8
COOKIE = "cw_session"
# Public demo (e.g. a Hugging Face Space): no uploads or MCP tokens, because every visitor shares the demo accounts.
DEMO = os.environ.get("CHARTWISE_DEMO") == "1"
# Allow the app to be shown inside another site's page (the Hugging Face Space page embeds it in an iframe).
EMBED_IN = os.environ.get("CHARTWISE_EMBED_IN", "").split()
FRAME_ANCESTORS = " ".join(EMBED_IN) or "'none'"
# Serverless (e.g. AWS Lambda): instances don't share a database, so sessions are signed cookies instead of rows.
STATELESS = os.environ.get("CHARTWISE_STATELESS") == "1"
FILES = Path(os.environ.get("CHARTWISE_FILES", ROOT / "var" / "files"))  # stored originals, for "open original"


class Login(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=200)


class Ask(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    chat_id: str | None = Field(default=None, max_length=40)
    patient_id: str | None = Field(default=None, max_length=40)


class Reason(BaseModel):
    reason: str = Field(min_length=15, max_length=500)


class Assign(BaseModel):
    patient_id: str = Field(max_length=40)


class TokenReq(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    days: int = Field(default=30, ge=1, le=90)


class RateLimit:
    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        q, t = self.hits[key], time.monotonic()
        while q and t - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            raise HTTPException(429, "Too many requests. Wait a minute and try again.")
        q.append(t)


def create_app(store: Store, model: Any = "auto", static_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="Chartwise", version="1.0", docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    nora = Nora(store, chat_model() if model == "auto" else model)
    cipher = Cipher()
    chat_limit, login_limit = RateLimit(30), RateLimit(10)

    @app.middleware("http")
    async def headers(request: Request, call_next: Any) -> Response:
        if (
            request.method in ("POST", "PUT", "DELETE", "PATCH")
            and request.url.path.startswith("/api/")
            and request.headers.get("x-chartwise") != "1"
        ):
            return JSONResponse({"detail": "Missing X-Chartwise header."}, status_code=403)
        resp: Response = await call_next(request)
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' "
            "'unsafe-inline'; script-src 'self'; "
            f"frame-ancestors {FRAME_ANCESTORS}; "
            "base-uri 'none'; form-action 'self'"
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if not EMBED_IN:
            resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # ------------------------------------------------------------------------------------------------ auth
    def current_user(request: Request) -> User:
        token = request.cookies.get(COOKIE)
        auth = request.headers.get("authorization", "")
        row = None
        if token and token.startswith("v1."):
            uid = verify_session(token, int(time.time()))
            if uid:
                row = store.db.execute("SELECT * FROM users WHERE id = ? AND active = 1", (uid,)).fetchone()
        elif token:
            row = store.db.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.id = ? AND "
                "s.expires_at > ? AND u.active = 1",
                (token_hash(token), now()),
            ).fetchone()
        elif auth.lower().startswith("bearer "):
            row = store.db.execute(
                "SELECT u.* FROM tokens t JOIN users u ON u.id = t.user_id WHERE t.hash = ? AND "
                "t.revoked = 0 AND t.expires_at > ? AND u.active = 1",
                (token_hash(auth[7:].strip()), now()),
            ).fetchone()
        if not row:
            raise HTTPException(401, "Sign in first.")
        return User(row["id"], row["display"], row["role"], row["patient_id"])

    def need(user: User, action: str, pid: str | None = None) -> None:
        d = can(store, user, action, pid)
        if not d.allowed:
            # unknown and forbidden patients look the same: existence is not revealed
            raise HTTPException(404 if pid else 403, "Not found." if pid else "Your role can't do that.")

    @app.post("/api/auth/login")
    def login(body: Login, request: Request, response: Response) -> dict[str, Any]:
        login_limit.check(request.client.host if request.client else "?")
        row = store.db.execute("SELECT * FROM users WHERE id = ? AND active = 1", (body.username.strip().lower(),)).fetchone()
        if not verify_password(body.password, row["password"] if row else None):
            audit(store, None, "login_failed", None, {"username": body.username[:80]})
            raise HTTPException(401, "That username and password don't match.")
        if STATELESS:
            token = sign_session(row["id"], int(time.time()) + SESSION_HOURS * 3600)
        else:
            token = new_token("cws")
            expires = (datetime.now(UTC) + timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds")
            with store.tx() as db:
                db.execute("INSERT INTO sessions VALUES (?,?,?,?)", (token_hash(token), row["id"], now(), expires))
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            # inside another site's iframe the cookie is cross-site, which needs SameSite=None (and HTTPS);
            # forged requests are still stopped by the X-Chartwise header check
            samesite="none" if EMBED_IN else "strict",
            secure=bool(EMBED_IN) or os.environ.get("CHARTWISE_HTTPS") == "1",
            max_age=SESSION_HOURS * 3600,
            path="/",
        )
        user = User(row["id"], row["display"], row["role"], row["patient_id"])
        audit(store, user, "login", None, {})
        return me(user)

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict[str, bool]:
        token = request.cookies.get(COOKIE)
        if token:
            with store.tx() as db:
                db.execute("DELETE FROM sessions WHERE id = ?", (token_hash(token),))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(user: User = Depends(current_user)) -> dict[str, Any]:
        return {
            "id": user.id,
            "display": user.display,
            "role": user.role,
            "patient_id": user.patient_id,
            "assistant": {"name": "Nora", "mode": nora.model[1] if nora.model else "offline"},
            "demo": DEMO,
        }

    # ------------------------------------------------------------------------------------------------ patients
    @app.get("/api/patients")
    def patients(user: User = Depends(current_user)) -> list[dict[str, Any]]:
        out = []
        for p in store.patients(readable_patients(store, user)):
            d = can(store, user, "read", p["id"])
            alerts = tools.safety(store, p["id"])
            out.append(
                {
                    "id": p["id"],
                    "name": p["name"],
                    "dob": p["dob"],
                    "sex": p["sex"],
                    "mrn": p["mrn"],
                    "alerts": len(alerts),
                    "major": sum(a.severity == "major" for a in alerts),
                    "documents": len(store.documents(p["id"])),
                    "access": d.reason,
                }
            )
        return out

    @app.get("/api/patients/{pid}")
    def patient(pid: str, user: User = Depends(current_user)) -> dict[str, Any]:
        need(user, "read", pid)
        audit(store, user, "view_record", pid, {})
        return json.loads(json.dumps(tools.summary(store, pid), default=str))

    @app.get("/api/patients/{pid}/timeline")
    def timeline(pid: str, user: User = Depends(current_user)) -> list[dict[str, Any]]:
        need(user, "read", pid)
        events: list[dict[str, Any]] = []
        for d in store.documents(pid):
            events.append(
                {
                    "date": d["date"],
                    "type": "document",
                    "kind": d["kind"],
                    "doc_id": d["id"],
                    "title": d["kind"].replace("_", " ").capitalize(),
                }
            )
        for m in tools.medications(store, pid).values():
            for h in m.history:
                events.append(
                    {
                        "date": h["date"],
                        "type": "medication",
                        "event": h["event"],
                        "drug": m.drug,
                        "strength": h.get("strength"),
                        "from": h.get("from"),
                        "doc_id": h["evidence"].doc_id,
                    }
                )
        for a in tools.admissions(store, pid):
            events.append(
                {
                    "date": a["value"].get("admitted") or a["doc_date"],
                    "type": "admission",
                    "reason": a["value"]["reason"],
                    "doc_id": a["doc_id"],
                }
            )
        return sorted(events, key=lambda e: (e["date"] or "", e["type"]))

    @app.get("/api/patients/{pid}/fhir")
    def fhir(pid: str, user: User = Depends(current_user)) -> JSONResponse:
        need(user, "export", pid)
        audit(store, user, "export_fhir", pid, {})
        return JSONResponse(
            fhir_export.bundle(store, pid),
            headers={"Content-Disposition": f'attachment; filename="{pid}-fhir.json"'},
            media_type="application/fhir+json",
        )

    @app.post("/api/patients/{pid}/break-glass")
    def emergency(pid: str, body: Reason, user: User = Depends(current_user)) -> dict[str, Any]:
        d = break_glass(store, user, pid, body.reason)
        if not d.allowed:
            raise HTTPException(
                403 if d.reason == "role" else 404 if d.reason == "unknown_patient" else 422,
                {
                    "role": "Your role can't use emergency access.",
                    "reason_required": "Give a reason of at least 15 characters.",
                }.get(d.reason, "Not found."),
            )
        return {"ok": True, "expires_in_hours": 4}

    @app.get("/api/directory")
    def directory(q: str = "", user: User = Depends(current_user)) -> list[dict[str, str]]:
        """Clinicians can find an unassigned patient by full name and MRN to request emergency access; nothing
        clinical is returned, and the search is audited."""
        need(user, "break_glass")
        if len(q.strip()) < 5:
            return []
        audit(store, user, "directory_search", None, {"q": q[:60]})
        ql = q.strip().lower()
        return [
            {"id": p["id"], "name": p["name"], "mrn": p["mrn"]}
            for p in store.patients()
            if ql == p["name"].lower() or ql == (p["mrn"] or "")
        ][:5]

    # ------------------------------------------------------------------------------------------------ documents
    @app.get("/api/documents/{doc_id}")
    def document(doc_id: str, user: User = Depends(current_user)) -> dict[str, Any]:
        d = store.document(doc_id)
        if not d:
            raise HTTPException(404, "Not found.")
        if d["patient_id"] and d["status"] == "ready":
            need(user, "read", d["patient_id"])
        else:
            need(user, "reviews")  # unmatched documents: only the records administrator sees them, to file them
        audit(store, user, "view_document", d["patient_id"], {"doc_id": doc_id})
        facts = [
            dict(r) | {"value": json.loads(r["value"])}
            for r in store.db.execute('SELECT kind, value, page, start, "end", quote FROM facts WHERE doc_id = ?', (doc_id,))
        ]
        return d | {"identity": json.loads(d["identity"] or "{}"), "facts": facts}

    @app.get("/api/documents/{doc_id}/file")
    def original(doc_id: str, user: User = Depends(current_user)) -> FileResponse:
        d = store.document(doc_id)
        if not d or not d["patient_id"]:
            raise HTTPException(404, "Not found.")
        need(user, "read", d["patient_id"])
        path = FILES / d["sha256"]
        if not path.exists():
            raise HTTPException(404, "The original file isn't stored on this server.")
        audit(store, user, "download_document", d["patient_id"], {"doc_id": doc_id})
        ext = {"pdf": ".pdf", "docx": ".docx", "image": ".jpg", "fhir": ".json", "text": ".txt"}[d["media"]]
        return FileResponse(path, filename=f"{doc_id}{ext}")

    @app.post("/api/documents")
    async def upload(
        file: UploadFile = File(...), patient_id: str | None = Form(default=None), user: User = Depends(current_user)
    ) -> dict[str, Any]:
        if DEMO:
            raise HTTPException(403, "Uploads are turned off in the public demo. Run Chartwise locally to add documents.")
        need(user, "upload", patient_id) if patient_id else need(user, "upload")
        data = await file.read(25 * 1024 * 1024 + 1)
        try:
            result = store.add_document(data, (file.filename or "upload")[:120], user.id, patient_id=patient_id)
        except UnsupportedDocument as e:
            raise HTTPException(422, str(e)) from None
        files = FILES
        files.mkdir(parents=True, exist_ok=True)
        sha = store.document(result["id"])["sha256"]  # type: ignore[index]
        (files / sha).write_bytes(data)
        # an auto-matched patient the uploader can't read: keep the document out of their view (review queue)
        if result["patient_id"] and not can(store, user, "read", result["patient_id"]).allowed:
            with store.tx() as db:
                db.execute("UPDATE documents SET status = 'needs_patient' WHERE id = ?", (result["id"],))
            result = result | {"patient_id": None, "status": "needs_patient"}
        audit(store, user, "upload", result["patient_id"], {"doc_id": result["id"], "status": result["status"]})
        return result

    @app.get("/api/reviews")
    def reviews(user: User = Depends(current_user)) -> list[dict[str, Any]]:
        if user.role == "admin":
            return store.reviews()
        need(user, "flag")
        mine = readable_patients(store, user)
        return [r | {"detail": json.loads(r["detail"])} for r in store.reviews(mine)]

    @app.post("/api/reviews/{rid}/resolve")
    def resolve(rid: int, user: User = Depends(current_user)) -> dict[str, bool]:
        r = store.db.execute("SELECT * FROM reviews WHERE id = ?", (rid,)).fetchone()
        if not r:
            raise HTTPException(404, "Not found.")
        if user.role != "admin":
            need(user, "flag", r["patient_id"])
        with store.tx() as db:
            db.execute("UPDATE reviews SET status = 'resolved' WHERE id = ?", (rid,))
        audit(store, user, "resolve_review", r["patient_id"], {"review_id": rid})
        return {"ok": True}

    @app.post("/api/documents/{doc_id}/assign")
    def assign(doc_id: str, body: Assign, user: User = Depends(current_user)) -> dict[str, bool]:
        if user.role != "admin":
            need(user, "upload", body.patient_id)
        if not store.patient(body.patient_id) or not store.document(doc_id):
            raise HTTPException(404, "Not found.")
        store.assign_document(doc_id, body.patient_id)
        audit(store, user, "assign_document", body.patient_id, {"doc_id": doc_id})
        return {"ok": True}

    # ------------------------------------------------------------------------------------------------ Nora
    @app.post("/api/chat")
    def chat(body: Ask, user: User = Depends(current_user)) -> dict[str, Any]:
        chat_limit.check(user.id)
        need(user, "ask")
        state: dict[str, Any] = {}
        chat_id = body.chat_id
        if chat_id:
            row = store.db.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (chat_id, user.id)).fetchone()
            if not row and STATELESS:
                chat_id = None  # this server instance is new: carry on as a fresh chat instead of failing
            elif not row:
                raise HTTPException(404, "Not found.")
        if chat_id:
            last = store.db.execute(
                "SELECT meta FROM messages WHERE chat_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1", (chat_id,)
            ).fetchone()
            state = json.loads(cipher.open(last["meta"])).get("state", {}) if last and last["meta"] else {}
        if body.patient_id:
            need(user, "read", body.patient_id)
            state["patient_id"] = body.patient_id
        result = nora.ask(user, body.message, chat=state)
        if not chat_id:
            chat_id = new_token("chat")[:24]
            with store.tx() as db:
                db.execute(
                    "INSERT INTO chats VALUES (?,?,?,?,?)", (chat_id, user.id, result.patient_id, body.message[:60], now())
                )
        payload = {
            "answer": result.answer,
            "citations": result.citations,
            "intent": result.intent,
            "mode": result.mode,
            "verified": result.verified,
            "action": result.action,
            "steps": result.steps,
            "patient_id": result.patient_id,
        }
        with store.tx() as db:
            db.execute(
                "INSERT INTO messages (chat_id, role, body, meta, created_at) VALUES (?,?,?,?,?)",
                (chat_id, "user", cipher.seal(body.message), None, now()),
            )
            db.execute(
                "INSERT INTO messages (chat_id, role, body, meta, created_at) VALUES (?,?,?,?,?)",
                (
                    chat_id,
                    "assistant",
                    cipher.seal(result.answer),
                    cipher.seal(json.dumps(payload | {"state": result.chat}, default=str)),
                    now(),
                ),
            )
        return payload | {"chat_id": chat_id}

    @app.get("/api/chats")
    def chats(user: User = Depends(current_user)) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in store.db.execute(
                "SELECT id, patient_id, title, created_at FROM chats WHERE user_id = ? ORDER BY created_at DESC LIMIT 50",
                (user.id,),
            )
        ]

    @app.get("/api/chats/{chat_id}")
    def chat_history(chat_id: str, user: User = Depends(current_user)) -> list[dict[str, Any]]:
        row = store.db.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (chat_id, user.id)).fetchone()
        if not row:
            raise HTTPException(404, "Not found.")
        out = []
        for m in store.db.execute("SELECT role, body, meta, created_at FROM messages WHERE chat_id = ? ORDER BY id", (chat_id,)):
            item: dict[str, Any] = {"role": m["role"], "text": cipher.open(m["body"]), "at": m["created_at"]}
            if m["meta"]:
                meta = json.loads(cipher.open(m["meta"]))
                item |= {"citations": meta.get("citations", []), "mode": meta.get("mode")}
            out.append(item)
        return out

    # ------------------------------------------------------------------------------------------------ admin & tokens
    @app.get("/api/admin/audit")
    def audit_log(limit: int = 200, user: User = Depends(current_user)) -> dict[str, Any]:
        need(user, "audit")
        ok, broken = verify_audit(store)
        rows = [
            dict(r) | {"detail": json.loads(r["detail"])}
            for r in store.db.execute(
                "SELECT id, ts, user_id, role, action, patient_id, detail, hash FROM audit ORDER BY id DESC LIMIT ?",
                (min(limit, 1000),),
            )
        ]
        return {"intact": ok, "first_broken": broken, "entries": rows}

    @app.post("/api/tokens")
    def create_token(body: TokenReq, user: User = Depends(current_user)) -> dict[str, Any]:
        if DEMO:
            raise HTTPException(403, "AI assistant tokens are turned off in the public demo. Run Chartwise locally.")
        if user.role not in ("clinician", "nurse"):
            raise HTTPException(403, "Only clinicians and nurses can connect AI assistants.")
        if (
            store.db.execute(
                "SELECT COUNT(*) FROM tokens WHERE user_id = ? AND revoked = 0 AND expires_at > ?", (user.id, now())
            ).fetchone()[0]
            >= 5
        ):
            raise HTTPException(422, "You already have 5 active tokens. Revoke one first.")
        token = new_token("cwt")
        tid = new_token("tok")[:20]
        expires = (datetime.now(UTC) + timedelta(days=body.days)).isoformat(timespec="seconds")
        with store.tx() as db:
            db.execute("INSERT INTO tokens VALUES (?,?,?,?,?,?,0)", (tid, user.id, token_hash(token), body.label, now(), expires))
        audit(store, user, "token_created", None, {"token_id": tid, "expires_at": expires})
        return {"id": tid, "token": token, "expires_at": expires, "note": "Shown once. Store it in your AI client."}

    @app.get("/api/tokens")
    def list_tokens(user: User = Depends(current_user)) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in store.db.execute(
                "SELECT id, label, created_at, expires_at, revoked FROM tokens WHERE user_id = ? ORDER BY created_at DESC",
                (user.id,),
            )
        ]

    @app.delete("/api/tokens/{tid}")
    def revoke(tid: str, user: User = Depends(current_user)) -> dict[str, bool]:
        with store.tx() as db:
            n = db.execute("UPDATE tokens SET revoked = 1 WHERE id = ? AND user_id = ?", (tid, user.id)).rowcount
        if not n:
            raise HTTPException(404, "Not found.")
        audit(store, user, "token_revoked", None, {"token_id": tid})
        return {"ok": True}

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        from .search import embedder, reranker

        return {
            "ok": True,
            "assistant": nora.model[1] if nora.model else "offline",
            "search": "hybrid+rerank" if embedder() and reranker() else "keyword",
        }

    static = static_dir or ROOT / "web"
    if static.exists():
        app.mount("/", StaticFiles(directory=static, html=True), name="web")
    return app
