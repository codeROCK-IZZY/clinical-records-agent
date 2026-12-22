"""Passwords, tokens, encryption at rest, role-based access, break-the-glass and a tamper-evident audit log."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .store import Store

ROOT = Path(__file__).resolve().parents[2]


# ----------------------------------------------------------------------------------------------- passwords & tokens
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        hashlib.scrypt(b"x", salt=b"0" * 16, n=2**14, r=8, p=1, dklen=32)  # same cost either way (no timing hint)
        return False
    _, salt_b64, digest_b64 = stored.split("$")
    digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest, base64.b64decode(digest_b64))


def new_token(prefix: str = "cw") -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sign_session(user_id: str, expires: int) -> str:
    """A self-contained session token (user, expiry, HMAC), for servers without shared session storage."""
    body = f"{user_id}.{expires}"
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"v1.{body}.{sig}"


def verify_session(token: str, now_epoch: int) -> str | None:
    """The user id of a valid, unexpired signed session token, else None."""
    if not token.startswith("v1."):
        return None
    parts = token[3:].rsplit(".", 2)  # user ids may contain dots ("dr.raman"): split from the right
    if len(parts) != 3 or not parts[1].isdigit():
        return None
    user_id, expires, sig = parts
    good = hmac.new(_secret(), f"{user_id}.{expires}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, sig) or int(expires) < now_epoch:
        return None
    return user_id


# ----------------------------------------------------------------------------------------------- encryption at rest
def _secret() -> bytes:
    env = os.environ.get("CHARTWISE_SECRET")
    if env:
        return hashlib.sha256(env.encode()).digest()
    path = Path(os.environ.get("CHARTWISE_SECRET_FILE", ROOT / "var" / "secret.key"))
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(32))
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)
    return path.read_bytes()


class Cipher:
    """Chat history is personal health information: stored encrypted (Fernet: AES-128-CBC + HMAC-SHA256)."""

    def __init__(self) -> None:
        from cryptography.fernet import Fernet

        self._f = Fernet(base64.urlsafe_b64encode(_secret()))

    def seal(self, text: str) -> str:
        return self._f.encrypt(text.encode()).decode()

    def open(self, token: str) -> str:
        return self._f.decrypt(token.encode()).decode()


# ----------------------------------------------------------------------------------------------- access control
@dataclass(frozen=True)
class User:
    id: str
    display: str
    role: str  # clinician | nurse | patient | admin
    patient_id: str | None = None


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str  # assigned | own_record | break_glass | not_assigned | role | unknown_patient
    break_glass: bool = False


ROLE_ACTIONS = {
    "clinician": {"read", "ask", "upload", "flag", "export", "break_glass"},
    "nurse": {"read", "ask", "upload", "flag"},
    "patient": {"read", "ask"},
    "admin": {"audit", "users", "reviews"},  # administers the system, never reads clinical content
}


def can(store: Store, user: User, action: str, patient_id: str | None = None) -> Decision:
    if action not in ROLE_ACTIONS.get(user.role, set()):
        return Decision(False, "role")
    if patient_id is None:
        return Decision(True, "role")
    if store.patient(patient_id) is None:
        return Decision(False, "unknown_patient")
    if user.role == "patient":
        return Decision(user.patient_id == patient_id, "own_record" if user.patient_id == patient_id else "not_assigned")
    if store.db.execute("SELECT 1 FROM assignments WHERE user_id = ? AND patient_id = ?", (user.id, patient_id)).fetchone():
        return Decision(True, "assigned")
    row = store.db.execute(
        "SELECT expires_at FROM break_glass WHERE user_id = ? AND patient_id = ? ORDER BY id DESC LIMIT 1", (user.id, patient_id)
    ).fetchone()
    if row and row["expires_at"] > _now():
        return Decision(True, "break_glass", break_glass=True)
    return Decision(False, "not_assigned")


def readable_patients(store: Store, user: User) -> list[str]:
    if user.role == "patient":
        return [user.patient_id] if user.patient_id else []
    if user.role not in ("clinician", "nurse"):
        return []
    ids = {r["patient_id"] for r in store.db.execute("SELECT patient_id FROM assignments WHERE user_id = ?", (user.id,))}
    ids |= {
        r["patient_id"]
        for r in store.db.execute("SELECT patient_id FROM break_glass WHERE user_id = ? AND expires_at > ?", (user.id, _now()))
    }
    return sorted(ids)


def break_glass(store: Store, user: User, patient_id: str, reason: str, hours: int = 4) -> Decision:
    """Emergency access to an unassigned patient: needs a written reason, expires, and is flagged in the audit log."""
    if not can(store, user, "break_glass").allowed:
        return Decision(False, "role")
    if len(reason.strip()) < 15:
        return Decision(False, "reason_required")
    if store.patient(patient_id) is None:
        return Decision(False, "unknown_patient")
    expires = (datetime.now(UTC) + timedelta(hours=hours)).isoformat(timespec="seconds")
    with store.tx() as db:
        db.execute(
            "INSERT INTO break_glass (user_id, patient_id, reason, granted_at, expires_at) VALUES (?,?,?,?,?)",
            (user.id, patient_id, reason.strip(), _now(), expires),
        )
    audit(store, user, "break_glass", patient_id, {"reason": reason.strip(), "expires_at": expires})
    return Decision(True, "break_glass", break_glass=True)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ----------------------------------------------------------------------------------------------- audit log
def audit(store: Store, user: User | None, action: str, patient_id: str | None, detail: dict[str, Any]) -> str:
    """Append-only, hash-chained: each entry's hash covers the previous one, so editing or deleting any past entry
    breaks verification from that point on."""
    with store.tx() as db:
        prev = db.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
        prev_hash = prev["hash"] if prev else "0" * 64
        entry = {
            "ts": _now(),
            "user_id": user.id if user else "system",
            "role": user.role if user else "system",
            "action": action,
            "patient_id": patient_id,
            "detail": detail,
        }
        h = hashlib.sha256((prev_hash + json.dumps(entry, sort_keys=True)).encode()).hexdigest()
        db.execute(
            "INSERT INTO audit (ts, user_id, role, action, patient_id, detail, prev, hash) VALUES (?,?,?,?,?,?,?,?)",
            (entry["ts"], entry["user_id"], entry["role"], action, patient_id, json.dumps(detail, sort_keys=True), prev_hash, h),
        )
    return h


def verify_audit(store: Store) -> tuple[bool, int | None]:
    """(intact, first broken entry id)."""
    prev_hash = "0" * 64
    for r in store.db.execute("SELECT * FROM audit ORDER BY id"):
        entry = {
            "ts": r["ts"],
            "user_id": r["user_id"],
            "role": r["role"],
            "action": r["action"],
            "patient_id": r["patient_id"],
            "detail": json.loads(r["detail"]),
        }
        expected = hashlib.sha256((prev_hash + json.dumps(entry, sort_keys=True)).encode()).hexdigest()
        if r["prev"] != prev_hash or r["hash"] != expected:
            return False, int(r["id"])
        prev_hash = r["hash"]
    return True, None
