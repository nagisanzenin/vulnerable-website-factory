"""Individual accounts, sessions and roles. Passwords: scrypt. Session tokens are stored hashed."""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import re
import secrets
import threading
import time

from . import audit

ROLES = {"viewer": {"view"},
         "operator": {"view", "pause", "cancel", "start", "ack"},
         "approver": {"view", "approve"},
         "admin": {"view", "pause", "cancel", "start", "ack", "approve", "configure", "audit"}}
NAME = re.compile(r"^[a-z][a-z0-9._-]{1,31}$")
MIN_PASSWORD, MAX_FAILURES, LOCK_S = 12, 5, 900
IDLE_S, ABSOLUTE_S = 1800, 8 * 3600


class Refused(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Principal:
    name: str
    role: str
    csrf: str
    session_id: str

    def can(self, action: str) -> bool:
        return action in ROLES.get(self.role, ())


_HASHING = threading.BoundedSemaphore(2)  # each hash takes 16 MB; the console has 160 MB in all


def _hash(password: str, salt: bytes) -> str:
    with _HASHING:
        return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1).hex()


def _stored(password: str) -> str:
    if not MIN_PASSWORD <= len(password) <= 256:
        raise Refused(f"a password needs {MIN_PASSWORD} to 256 characters")
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_hash(password, salt)}"


def create_user(store, name: str, password: str, role: str) -> None:
    if not NAME.match(name) or role not in ROLES or store.one("SELECT 1 FROM users WHERE name=?", name):
        raise Refused("the name is invalid or taken, or the role is unknown")
    store.run("INSERT INTO users VALUES(?,?,?,0,0,0)", name, role, _stored(password))
    audit.log(store, "cli", "user-created", name, {"role": role})


def set_password(store, name: str, password: str) -> None:
    store.run("UPDATE users SET password=?, failures=0, locked_until=0 WHERE name=?", _stored(password), name)
    store.run("DELETE FROM sessions WHERE user=?", name)
    audit.log(store, name, "password-changed", name)


def disable(store, name: str) -> None:
    store.run("UPDATE users SET disabled=1 WHERE name=?", name)
    store.run("DELETE FROM sessions WHERE user=?", name)
    audit.log(store, "cli", "user-disabled", name)


def authenticate(store, name: str, password: str, now: float | None = None) -> Principal:
    now = time.time() if now is None else now
    user = store.one("SELECT * FROM users WHERE name=?", name)
    salt, expected = user["password"].split("$") if user else ("00" * 16, "")
    matches = hmac.compare_digest(_hash(password[:256], bytes.fromhex(salt)), expected)  # same work for any name
    if user and not user["disabled"] and user["locked_until"] <= now and matches:
        store.run("UPDATE users SET failures=0 WHERE name=?", name)
        return Principal(name, user["role"], "", "cli")
    if user and user["locked_until"] <= now:
        failures = user["failures"] + 1
        locked = now + LOCK_S if failures >= MAX_FAILURES else 0
        store.run("UPDATE users SET failures=?, locked_until=? WHERE name=?", 0 if locked else failures, locked, name)
    audit.log(store, name if user else "unknown", "login-failed")
    raise Refused("sign-in failed")


def _sid(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(store, name: str, password: str, now: float | None = None) -> tuple[str, Principal]:
    now = time.time() if now is None else now
    person = authenticate(store, name, password, now)
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    store.run("INSERT INTO sessions VALUES(?,?,?,?,?)", _sid(token), name, csrf, now, now)
    audit.log(store, name, "login")
    return token, dataclasses.replace(person, csrf=csrf, session_id=_sid(token))


def session(store, token: str, now: float | None = None) -> Principal | None:
    now = time.time() if now is None else now
    row = store.one("SELECT s.*, u.role FROM sessions s JOIN users u ON u.name=s.user "
                    "WHERE s.id=? AND u.disabled=0", _sid(token))
    if not row or now - row["seen"] > IDLE_S or now - row["created"] > ABSOLUTE_S:
        return None
    store.run("UPDATE sessions SET seen=? WHERE id=?", now, row["id"])
    return Principal(row["user"], row["role"], row["csrf"], row["id"])


def logout(store, token: str) -> None:
    store.run("DELETE FROM sessions WHERE id=?", _sid(token))
