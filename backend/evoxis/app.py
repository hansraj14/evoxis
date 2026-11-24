"""EVOXIS application entry point (Starlette ASGI app + static frontend)."""
from __future__ import annotations

import secrets
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles

from . import config, db, monitor
from .api import auth_admin, core, monitor_api, projects_api  # noqa: F401 - importing registers routes
from .security import hash_password

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def ensure_admin() -> None:
    if db.one("SELECT 1 FROM users WHERE role='admin' LIMIT 1"):
        return
    password = config.ADMIN_PASSWORD or secrets.token_urlsafe(12) + "9"
    db.insert("users", email=config.ADMIN_EMAIL, name="Administrator", password_hash=hash_password(password), role="admin", created_at=db.now())
    if not config.ADMIN_PASSWORD:
        f = config.DATA_DIR / "first_run_admin.txt"
        f.write_text(f"EVOXIS administrator account (delete this file after noting it)\nemail: {config.ADMIN_EMAIL}\npassword: {password}\n")
        f.chmod(0o600)
        print(f"\n[EVOXIS] First run: administrator created -> {config.ADMIN_EMAIL} / {password}\n[EVOXIS] (also saved to {f})\n")


@asynccontextmanager
async def lifespan(app):
    db.init()
    ensure_admin()
    monitor.manager.resume_enabled()
    yield
    monitor.manager.stop_all()


class SecurityHeaders:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def wrapped(message):
            if message["type"] == "http.response.start":
                h = list(message.get("headers", []))
                for k, v in ((b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer"),
                             (b"content-security-policy", CSP.encode()), (b"cache-control", b"no-store")):
                    h.append((k, v))
                message["headers"] = h
            await send(message)
        await self.app(scope, receive, wrapped)


async def not_found(request, exc):
    return JSONResponse({"error": "Not found."}, status_code=404)


def create_app() -> Starlette:
    routes = [*core.ROUTES]
    if config.FRONTEND_DIR.exists():
        routes.append(Mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend"))
    return Starlette(routes=routes, lifespan=lifespan, exception_handlers={}, middleware=[
        Middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_credentials=True, allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
                   allow_headers=["Content-Type", "X-EVOXIS-Client", "Authorization"]),
        Middleware(SecurityHeaders)])


app = create_app()
