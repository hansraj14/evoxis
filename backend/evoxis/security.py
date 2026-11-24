"""Password hashing, session tokens, safe paths. Standard library only (scrypt)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

_N, _R, _P = 2 ** 14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt${}${}".format(base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_b64, dk_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(dk_b64)
        dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=len(expected))
        return hmac.compare_digest(dk, expected)
    except Exception:  # noqa: BLE001 - malformed hash must never raise to the caller
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    """Only the SHA-256 digest of a session token is stored in the database."""
    return hashlib.sha256(token.encode()).hexdigest()


def safe_join(base: Path, relative: str) -> Path:
    """Resolve `relative` under `base`; raise ValueError on traversal or absolute paths."""
    if not relative or "\x00" in relative:
        raise ValueError("empty or invalid path")
    rel = relative.replace("\\", "/")
    if rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
        raise ValueError(f"absolute path not allowed: {relative}")
    target = (base / rel).resolve()
    base_resolved = base.resolve()
    if target != base_resolved and base_resolved not in target.parents:
        raise ValueError(f"path escapes project directory: {relative}")
    return target


def clean_relative(relative: str) -> str:
    """Normalise an archive/member name to a forward-slash relative path or raise ValueError."""
    rel = relative.replace("\\", "/").strip()
    if not rel or "\x00" in rel or rel.startswith("/") or (len(rel) > 1 and rel[1] == ":"):
        raise ValueError(f"unsafe path: {relative!r}")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts) or not parts:
        raise ValueError(f"unsafe path: {relative!r}")
    return "/".join(parts)
