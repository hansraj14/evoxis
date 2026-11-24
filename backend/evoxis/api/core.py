"""HTTP plumbing: auth/session, RBAC, request parsing, error handling. Handlers are plain sync functions run in a thread pool."""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .. import audit, config, db
from ..projects import ProjectError
from ..security import new_token, token_digest

COOKIE = "evoxis_session"
ROUTES: list[Route] = []
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


@dataclass
class Ctx:
    request: Request
    user: dict | None = None
    json: dict = field(default_factory=dict)
    files: list[tuple[str, bytes]] = field(default_factory=list)
    form: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)
    token: str | None = None

    @property
    def query(self):
        return self.request.query_params

    @property
    def ip(self) -> str:
        return self.request.client.host if self.request.client else ""

    def qint(self, name: str, default: int | None = None) -> int | None:
        v = self.query.get(name)
        if v in (None, ""):
            return default
        try:
            return int(v)
        except ValueError:
            raise ApiError(400, f"Query parameter '{name}' must be an integer.") from None


def _extract_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get(COOKIE)


def session_user(request: Request) -> tuple[dict | None, str | None]:
    token = _extract_token(request)
    if not token:
        return None, None
    row = db.one("SELECT s.expires_at, u.id, u.email, u.name, u.role, u.active, u.created_at FROM sessions s "
                 "JOIN users u ON u.id=s.user_id WHERE s.token_hash=?", (token_digest(token),))
    if not row or row["expires_at"] < time.time() or not row["active"]:
        return None, token
    return {k: row[k] for k in ("id", "email", "name", "role", "created_at")}, token


def start_session(user_id: int) -> str:
    token = new_token()
    now = time.time()
    db.insert("sessions", token_hash=token_digest(token), user_id=user_id, created_at=now, expires_at=now + config.SESSION_TTL_SECONDS)
    db.run("DELETE FROM sessions WHERE expires_at < ?", (now,))
    return token


def route(path: str, methods: tuple[str, ...] = ("GET",), auth: str | None = "user", body: str | None = None) -> Callable:
    def deco(fn: Callable[[Ctx], Any]) -> Callable:
        async def endpoint(request: Request) -> Response:
            try:
                ctx = Ctx(request, params=dict(request.path_params))
                ctx.user, ctx.token = session_user(request)
                if auth in ("user", "admin") and not ctx.user:
                    raise ApiError(401, "Authentication required. Please sign in.")
                if auth == "admin" and ctx.user and ctx.user["role"] != "admin":
                    audit.log("access.denied", ctx.user, "route", path, f"{request.method} {request.url.path}", ctx.ip)
                    raise ApiError(403, "Administrator access required.")
                bearer = request.headers.get("authorization", "").lower().startswith("bearer ")
                if request.method not in ("GET", "HEAD", "OPTIONS") and not bearer and not request.headers.get("x-evoxis-client"):
                    raise ApiError(403, "Missing X-EVOXIS-Client header (CSRF protection).")
                if body == "json":
                    try:
                        data = await request.json()
                    except Exception:  # noqa: BLE001
                        raise ApiError(400, "Request body must be valid JSON.") from None
                    if not isinstance(data, dict):
                        raise ApiError(400, "JSON body must be an object.")
                    ctx.json = data
                elif body == "multipart":
                    await _read_multipart(ctx)
                result = await run_in_threadpool(fn, ctx)
                if isinstance(result, Response):
                    return result
                resp = JSONResponse(result if result is not None else {"ok": True})
                cookie = getattr(ctx, "_set_cookie", None)
                if cookie is not None:
                    if cookie == "":
                        resp.delete_cookie(COOKIE, path="/")
                    else:
                        resp.set_cookie(COOKIE, cookie, httponly=True, samesite="lax", secure=config.COOKIE_SECURE,
                                        max_age=config.SESSION_TTL_SECONDS, path="/")
                return resp
            except ApiError as e:
                return JSONResponse({"error": e.message, **e.extra}, status_code=e.status)
            except ProjectError as e:
                return JSONResponse({"error": str(e)}, status_code=400)
        ROUTES.append(Route(path, endpoint, methods=list(methods)))
        return fn
    return deco


async def _read_multipart(ctx: Ctx) -> None:
    length = int(ctx.request.headers.get("content-length") or 0)
    if length > config.MAX_UPLOAD_BYTES * 3:
        raise ApiError(413, f"Upload too large (limit {config.MAX_UPLOAD_BYTES // 1024 // 1024} MB per file).")
    try:
        form = await ctx.request.form(max_files=500, max_fields=50)
    except Exception:  # noqa: BLE001
        raise ApiError(400, "Malformed multipart upload.") from None
    for key, value in form.multi_items():
        if hasattr(value, "filename") and hasattr(value, "read"):
            content = await value.read(config.MAX_UPLOAD_BYTES + 1)
            if len(content) > config.MAX_UPLOAD_BYTES:
                raise ApiError(413, f"{value.filename}: exceeds the {config.MAX_UPLOAD_BYTES // 1024 // 1024} MB upload limit.")
            ctx.files.append((value.filename or "upload", content))
        else:
            ctx.form[key] = str(value)


# ------------------------------------------------------------------ access control helpers
def is_admin(user: dict) -> bool:
    return user["role"] == "admin"


def project_of(ctx: Ctx, pid: int, write: bool = False) -> dict:
    p = db.one("SELECT * FROM projects WHERE id=?", (pid,))
    user = ctx.user
    assert user is not None
    if not p or (p["owner_id"] != user["id"] and not is_admin(user)):
        if p:
            audit.log("access.denied", user, "project", pid, f"{ctx.request.method} {ctx.request.url.path}", ctx.ip)
        raise ApiError(404, "Project not found.")
    if write and p["owner_id"] != user["id"]:
        raise ApiError(403, "Administrators can review other users' projects but not modify them.")
    return p


def version_of(ctx: Ctx, vid: int, write: bool = False) -> tuple[dict, dict]:
    v = db.one("SELECT * FROM project_versions WHERE id=?", (vid,))
    if not v:
        raise ApiError(404, "Version not found.")
    return v, project_of(ctx, v["project_id"], write)


def service_of(ctx: Ctx, sid: int, write: bool = False) -> dict:
    s = db.one("SELECT * FROM services WHERE id=?", (sid,))
    user = ctx.user
    assert user is not None
    if not s or (s["owner_id"] != user["id"] and not is_admin(user)):
        if s:
            audit.log("access.denied", user, "service", sid, f"{ctx.request.method} {ctx.request.url.path}", ctx.ip)
        raise ApiError(404, "Service not found.")
    if write and s["owner_id"] != user["id"] and not is_admin(user):
        raise ApiError(403, "Not allowed.")
    return s


def need(data: dict, key: str, kind: type = str, default: Any = None, required: bool = True, maxlen: int | None = None) -> Any:
    v = data.get(key, default)
    if v is None or v == "":
        if required:
            raise ApiError(400, f"'{key}' is required.")
        return default
    if kind is int:
        try:
            v = int(v)
        except (TypeError, ValueError):
            raise ApiError(400, f"'{key}' must be an integer.") from None
    elif kind is float:
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ApiError(400, f"'{key}' must be a number.") from None
    elif kind is str:
        if not isinstance(v, str):
            raise ApiError(400, f"'{key}' must be text.")
        if maxlen and len(v) > maxlen:
            raise ApiError(400, f"'{key}' is too long (max {maxlen}).")
    return v


# ------------------------------------------------------------------ login throttling
_fail_lock = threading.Lock()
_fails: dict[str, list[float]] = {}


def throttled(key: str) -> bool:
    with _fail_lock:
        recent = [t for t in _fails.get(key, []) if time.time() - t < 600]
        _fails[key] = recent
        return len(recent) >= 5


def record_failure(key: str) -> None:
    with _fail_lock:
        _fails.setdefault(key, []).append(time.time())


def clear_failures(key: str) -> None:
    with _fail_lock:
        _fails.pop(key, None)
