"""Chartwise as an MCP server: a clinician's AI assistant (Claude Code, Cursor, VS Code…) can read the records that
clinician may read, through the same access checks and audit log as the web app.

Clients send a personal access token (created in Chartwise → Settings → AI assistants) as a bearer token. Tokens
expire (at most 90 days), can be revoked, and can only read and ask: no uploads, flags or exports through MCP.

Tools: list_patients, patient_summary, medication_list, safety_check, ask_nora.
"""

from __future__ import annotations

import json
import os
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AnyHttpUrl

from . import tools
from .agent import Nora
from .security import User, audit, can, readable_patients, token_hash
from .store import Store, now


class TokenVerifier:
    def __init__(self, store: Store) -> None:
        self.store = store

    async def verify_token(self, token: str) -> AccessToken | None:
        row = self.store.db.execute(
            "SELECT u.id FROM tokens t JOIN users u ON u.id = t.user_id WHERE t.hash = ? AND t.revoked = 0 AND "
            "t.expires_at > ? AND u.active = 1 AND u.role IN ('clinician', 'nurse')",
            (token_hash(token), now()),
        ).fetchone()
        if not row:
            return None
        return AccessToken(token=token, client_id=row["id"], scopes=["records:read"], subject=row["id"])


def create_server(store: Store, public_url: str, nora: Nora | None = None) -> MCPServer[Any]:
    nora = nora or Nora(store)
    server: MCPServer[Any] = MCPServer(
        name="Chartwise",
        instructions=(
            "Chartwise holds patient records the signed-in clinician may read. Use list_patients first, then "
            "patient_summary, medication_list or safety_check for structured, cited facts, and ask_nora for "
            "questions in plain language. Every answer cites its source documents. Never present the output "
            "as clinical advice."
        ),
        website_url=public_url,
        token_verifier=TokenVerifier(store),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(public_url),
            resource_server_url=AnyHttpUrl(public_url),
            required_scopes=["records:read"],
            validate_token_resource=False,
        ),
    )

    def user() -> User:
        tok = get_access_token()
        if tok is None:
            raise ToolError("No access token.")
        row = store.db.execute("SELECT * FROM users WHERE id = ?", (tok.client_id,)).fetchone()
        return User(row["id"], row["display"], row["role"], row["patient_id"])

    def allowed(u: User, pid: str) -> None:
        if not can(store, u, "read", pid).allowed:
            raise ToolError("Not found among your patients.")
        audit(store, u, "mcp_read", pid, {})

    @server.tool()
    def list_patients() -> list[dict[str, Any]]:
        """Patients you can read: id, name, date of birth and the number of open safety alerts."""
        u = user()
        return [
            {"id": p["id"], "name": p["name"], "dob": p["dob"], "alerts": len(tools.safety(store, p["id"]))}
            for p in store.patients(readable_patients(store, u))
        ]

    @server.tool()
    def patient_summary(patient_id: str) -> dict[str, Any]:
        """Problems, current medicines, allergies, latest labs, admissions, alerts and discrepancies, with sources."""
        u = user()
        allowed(u, patient_id)
        s = tools.summary(store, patient_id)
        s.pop("documents", None)
        return json.loads(json.dumps(s, default=str))

    @server.tool()
    def medication_list(patient_id: str) -> list[dict[str, Any]]:
        """Current medicines with dose, route, frequency, prescriber and the document each was read from."""
        u = user()
        allowed(u, patient_id)
        return [
            {
                "drug": m.drug,
                "strength": m.strength,
                "dose": m.dose,
                "route": m.route,
                "frequency": m.frequency,
                "as_needed": m.prn,
                "prescriber": m.prescriber,
                "source": m.evidence[0].cite() if m.evidence else None,
            }
            for m in tools.current_medications(store, patient_id)
        ]

    @server.tool()
    def safety_check(patient_id: str) -> list[dict[str, Any]]:
        """Rule-based allergy, interaction, duplicate-therapy and lab checks on the current medicines (not advice)."""
        u = user()
        allowed(u, patient_id)
        return [
            {
                "kind": a.kind,
                "severity": a.severity,
                "drugs": a.drugs,
                "message": a.message,
                "rule_source": a.source,
                "evidence": [e.cite() for e in a.evidence],
            }
            for a in tools.safety(store, patient_id)
        ]

    @server.tool()
    def ask_nora(patient_id: str, question: str) -> dict[str, Any]:
        """Ask Nora a question about one patient. Answers come only from the record, with numbered citations; if the
        record doesn't say, she says so."""
        u = user()
        allowed(u, patient_id)
        r = nora.ask(u, question[:2000], chat={"patient_id": patient_id})
        if r.action:
            return {"answer": "Actions (flags, exports) can only be confirmed in the Chartwise app.", "citations": []}
        return {"answer": r.answer, "citations": r.citations, "verified": r.verified, "mode": r.mode}

    return server


def mcp_app(store: Store, public_url: str | None = None, nora: Nora | None = None) -> Any:
    public = public_url or os.environ.get("CHARTWISE_PUBLIC_URL", "http://127.0.0.1:8300")
    return create_server(store, public, nora).streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True, host="127.0.0.1"
    )


class Service:
    """One ASGI app: MCP at /mcp (and its metadata under /.well-known); everything else to the web API.
    The MCP app owns the lifespan (it runs the session manager)."""

    MCP_PATHS = ("/mcp", "/.well-known/oauth-protected-resource")

    def __init__(self, api: Any, mcp: Any) -> None:
        self.api, self.mcp = api, mcp

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan" or str(scope.get("path", "")).startswith(self.MCP_PATHS):
            await self.mcp(scope, receive, send)
        else:
            await self.api(scope, receive, send)
