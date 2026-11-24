"""Authentication, profile, settings, integrations and the administrator panel."""
from __future__ import annotations

import re
import shutil
import sys

from .. import ai, audit, config, db, github, monitor, sandbox
from ..analysis import engine
from ..security import hash_password, verify_password
from .core import ApiError, Ctx, EMAIL_RE, clear_failures, is_admin, need, record_failure, route, start_session, throttled, token_digest

PUBLIC_USER_FIELDS = ("id", "email", "name", "role", "created_at")


def _public(u: dict) -> dict:
    return {k: u[k] for k in PUBLIC_USER_FIELDS}


def _check_password(pw: str) -> None:
    if len(pw) < 8 or not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        raise ApiError(400, "Password must be at least 8 characters and contain letters and digits.")
    if len(pw) > 200:
        raise ApiError(400, "Password is too long.")


@route("/api/health", auth=None)
def health(ctx: Ctx):
    return {"status": "ok", "service": "EVOXIS", "version": "1.0.0"}


@route("/api/auth/register", ("POST",), auth=None, body="json")
def register(ctx: Ctx):
    email = need(ctx.json, "email", maxlen=200).strip().lower()
    name = need(ctx.json, "name", maxlen=80).strip()
    password = need(ctx.json, "password")
    if not EMAIL_RE.match(email):
        raise ApiError(400, "Enter a valid email address.")
    _check_password(password)
    if db.one("SELECT 1 FROM users WHERE email=?", (email,)):
        raise ApiError(409, "An account with this email already exists.")
    uid = db.insert("users", email=email, name=name, password_hash=hash_password(password), role="developer", created_at=db.now())
    user = db.one("SELECT * FROM users WHERE id=?", (uid,))
    audit.log("auth.register", user, "user", uid, "", ctx.ip)
    ctx._set_cookie = start_session(uid)  # type: ignore[attr-defined]
    return {"user": _public(user)}


@route("/api/auth/login", ("POST",), auth=None, body="json")
def login(ctx: Ctx):
    email = need(ctx.json, "email", maxlen=200).strip().lower()
    password = need(ctx.json, "password")
    key = f"{email}|{ctx.ip}"
    if throttled(key):
        raise ApiError(429, "Too many failed sign-in attempts. Try again in a few minutes.")
    user = db.one("SELECT * FROM users WHERE email=?", (email,))
    if not user or not verify_password(password, user["password_hash"]):
        record_failure(key)
        audit.log("auth.login_failed", None, "user", email, "invalid credentials", ctx.ip)
        raise ApiError(401, "Invalid email or password.")
    if not user["active"]:
        audit.log("auth.login_blocked", user, "user", user["id"], "disabled account", ctx.ip)
        raise ApiError(403, "This account has been disabled by an administrator.")
    clear_failures(key)
    db.run("UPDATE users SET last_login=? WHERE id=?", (db.now(), user["id"]))
    audit.log("auth.login", user, "user", user["id"], "", ctx.ip)
    ctx._set_cookie = start_session(user["id"])  # type: ignore[attr-defined]
    return {"user": _public(user)}


@route("/api/auth/logout", ("POST",), auth=None)
def logout(ctx: Ctx):
    if ctx.token:
        db.run("DELETE FROM sessions WHERE token_hash=?", (token_digest(ctx.token),))
    if ctx.user:
        audit.log("auth.logout", ctx.user, "user", ctx.user["id"], "", ctx.ip)
    ctx._set_cookie = ""  # type: ignore[attr-defined]
    return {"ok": True}


@route("/api/auth/me")
def me(ctx: Ctx):
    return {"user": ctx.user}


@route("/api/auth/me", ("PATCH",), body="json")
def update_me(ctx: Ctx):
    assert ctx.user
    sets = {}
    if "name" in ctx.json:
        sets["name"] = need(ctx.json, "name", maxlen=80).strip()
    if ctx.json.get("new_password"):
        row = db.one("SELECT password_hash FROM users WHERE id=?", (ctx.user["id"],))
        if not verify_password(ctx.json.get("current_password", ""), row["password_hash"]):  # type: ignore[index]
            raise ApiError(400, "Current password is incorrect.")
        _check_password(ctx.json["new_password"])
        sets["password_hash"] = hash_password(ctx.json["new_password"])
    if not sets:
        raise ApiError(400, "Nothing to update.")
    db.update("users", ctx.user["id"], **sets)
    audit.log("user.update", ctx.user, "user", ctx.user["id"], ",".join(k for k in sets if k != "password_hash") + (" password" if "password_hash" in sets else ""), ctx.ip)
    return {"user": _public(db.one("SELECT * FROM users WHERE id=?", (ctx.user["id"],)))}  # type: ignore[arg-type]


# ------------------------------------------------------------------ integrations / settings
def integrations() -> list[dict]:
    llm = ai.status()
    mode = sandbox.resolve_mode()
    out = [
        {"name": "LLM provider (explanations, AI repair, AI test generation)", "kind": "optional",
         "status": "configured" if llm["configured"] else "not configured",
         "detail": (f"{llm['selected']} / {llm['model']}" if llm["configured"] else
                    "Set ANTHROPIC_API_KEY or OPENAI_API_KEY on the server. Static analysis and rule-based repair work without it; "
                    "AI explanations / AI repair show as unavailable.")},
        {"name": "GitHub import & pull requests", "kind": "optional",
         "status": "available" if True else "n/a",
         "detail": "Public repos import without a token. " + ("A server token (GITHUB_TOKEN) is configured." if config.GITHUB_TOKEN
                                                            else "No server GITHUB_TOKEN; paste a token per request for private repos / pull requests.")},
        {"name": "Docker sandbox", "kind": "optional", "status": "available" if mode["docker_available"] else "unavailable",
         "detail": f"Test execution mode in use: {mode['mode']}. " + (mode["reason"] or "")},
    ]
    for t in engine.tools_status():
        out.append({"name": t["name"], "kind": "analysis tool", "status": "available" if t["available"] else "not installed",
                    "detail": f"{t['role']}. " + (t.get("version") or "") + " " + (t.get("note") or "")})
    pytest_path = shutil.which("pytest")
    out.append({"name": "pytest", "kind": "verification", "status": "available" if pytest_path else "not installed", "detail": "Runs project and generated tests."})
    out += [
        {"name": "Runtime recovery: auto-heal endpoint call", "kind": "recovery", "status": "available", "detail": "Implemented and tested against the demo target."},
        {"name": "Runtime recovery: configured process restart", "kind": "recovery", "status": "available", "detail": "Administrator-configured argument list; no shell."},
        {"name": "Recovery: cache clearing / traffic rerouting / auto-scaling", "kind": "recovery", "status": "not available",
         "detail": "Mentioned in the SRS but no real integration exists, so they are intentionally not offered."},
        {"name": "PostgreSQL", "kind": "database", "status": "not implemented", "detail": "This build persists to SQLite (data/evoxis.db). Production PostgreSQL support is not implemented yet."},
        {"name": "Selenium / Postman / JMeter / OWASP ZAP", "kind": "external testing", "status": "not bundled",
         "detail": "Documented in the SRS test plan; run them externally against this server. EVOXIS ships pytest API tests instead."},
        {"name": "Languages other than Python", "kind": "analysis", "status": "not implemented",
         "detail": "Files of other languages can be stored and viewed; no analyzer exists for them."},
    ]
    return out


@route("/api/integrations")
def get_integrations(ctx: Ctx):
    return {"integrations": integrations(), "tools": engine.tools_status(), "ai": ai.status(), "execution": sandbox.resolve_mode(),
            "github": github.status(), "python": sys.version.split()[0]}


@route("/api/settings")
def get_settings(ctx: Ctx):
    return {"execution_mode": db.get_setting("execution_mode") or config.EXECUTION_MODE, "execution": sandbox.resolve_mode(),
            "max_repair_attempts": int(db.get_setting("max_repair_attempts") or config.MAX_REPAIR_ATTEMPTS_DEFAULT),
            "default_failure_threshold": int(db.get_setting("default_failure_threshold") or 3),
            "llm": {**ai.status(), "provider_setting": db.get_setting("llm_provider") or "", "model_setting": db.get_setting("llm_model") or ""},
            "editable": ctx.user is not None and is_admin(ctx.user)}


@route("/api/settings", ("PUT",), auth="admin", body="json")
def put_settings(ctx: Ctx):
    d, changed = ctx.json, []
    if "execution_mode" in d:
        if d["execution_mode"] not in ("auto", "docker", "subprocess", "disabled"):
            raise ApiError(400, "execution_mode must be auto, docker, subprocess or disabled.")
        db.set_setting("execution_mode", d["execution_mode"])
        changed.append(f"execution_mode={d['execution_mode']}")
    if "max_repair_attempts" in d:
        n = need(d, "max_repair_attempts", int)
        if not 1 <= n <= 10:
            raise ApiError(400, "max_repair_attempts must be between 1 and 10.")
        db.set_setting("max_repair_attempts", str(n))
        changed.append(f"max_repair_attempts={n}")
    if "default_failure_threshold" in d:
        n = need(d, "default_failure_threshold", int)
        if not 1 <= n <= 10:
            raise ApiError(400, "default_failure_threshold must be between 1 and 10.")
        db.set_setting("default_failure_threshold", str(n))
        changed.append(f"default_failure_threshold={n}")
    if "llm_provider" in d:
        if d["llm_provider"] not in ("", "anthropic", "openai"):
            raise ApiError(400, "llm_provider must be anthropic, openai or empty.")
        db.set_setting("llm_provider", d["llm_provider"])
        changed.append(f"llm_provider={d['llm_provider'] or 'auto'}")
    if "llm_model" in d:
        db.set_setting("llm_model", str(d["llm_model"])[:100])
        changed.append("llm_model")
    audit.log("settings.update", ctx.user, "settings", "", ", ".join(changed), ctx.ip)
    return get_settings(ctx)


# ------------------------------------------------------------------ administration
@route("/api/admin/overview", auth="admin")
def admin_overview(ctx: Ctx):
    def n(sql: str) -> int:
        return db.one(sql)["c"]  # type: ignore[index]
    return {
        "counts": {"users": n("SELECT COUNT(*) c FROM users"), "projects": n("SELECT COUNT(*) c FROM projects"),
                   "analyses": n("SELECT COUNT(*) c FROM analysis_sessions WHERE progress NOT LIKE 'verification%'"),
                   "repairs": n("SELECT COUNT(*) c FROM repair_attempts"), "test_executions": n("SELECT COUNT(*) c FROM test_executions"),
                   "services": n("SELECT COUNT(*) c FROM services"), "anomalies": n("SELECT COUNT(*) c FROM anomalies"),
                   "recoveries": n("SELECT COUNT(*) c FROM recovery_actions"), "audit_events": n("SELECT COUNT(*) c FROM audit_logs")},
        "projects": db.q("SELECT p.id,p.name,p.language,p.created_at,u.email owner FROM projects p JOIN users u ON u.id=p.owner_id ORDER BY p.id DESC LIMIT 50"),
        "analyses": db.q("SELECT a.id,a.project_id,p.name project,a.status,a.started_at,a.duration_ms,a.summary_json FROM analysis_sessions a "
                         "JOIN projects p ON p.id=a.project_id WHERE a.progress NOT LIKE 'verification%' ORDER BY a.id DESC LIMIT 30"),
        "repairs": db.q("SELECT r.id,r.project_id,p.name project,r.scope,r.status,r.verification_status,r.created_at FROM repair_attempts r "
                        "JOIN projects p ON p.id=r.project_id ORDER BY r.id DESC LIMIT 30"),
        "services": db.q("SELECT s.id,s.name,s.base_url,s.state,s.enabled,s.recovery_action,u.email owner FROM services s JOIN users u ON u.id=s.owner_id ORDER BY s.id DESC"),
        "recoveries": db.q("SELECT r.id,s.name service,r.ts,r.plan,r.outcome,r.verified_state,r.triggered_by FROM recovery_actions r JOIN services s ON s.id=r.service_id ORDER BY r.id DESC LIMIT 30"),
    }


@route("/api/admin/users", auth="admin")
def admin_users(ctx: Ctx):
    return {"users": db.q("SELECT u.id,u.email,u.name,u.role,u.active,u.created_at,u.last_login,"
                          "(SELECT COUNT(*) FROM projects p WHERE p.owner_id=u.id) projects FROM users u ORDER BY u.id")}


@route("/api/admin/users/{uid:int}", ("PATCH",), auth="admin", body="json")
def admin_update_user(ctx: Ctx):
    uid = ctx.params["uid"]
    target = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not target:
        raise ApiError(404, "User not found.")
    sets = {}
    if "role" in ctx.json:
        if ctx.json["role"] not in ("developer", "admin"):
            raise ApiError(400, "role must be developer or admin.")
        sets["role"] = ctx.json["role"]
    if "active" in ctx.json:
        sets["active"] = int(bool(ctx.json["active"]))
    admins = db.one("SELECT COUNT(*) c FROM users WHERE role='admin' AND active=1")["c"]  # type: ignore[index]
    losing_admin = target["role"] == "admin" and (sets.get("role") == "developer" or sets.get("active") == 0)
    if losing_admin and admins <= 1:
        raise ApiError(400, "At least one active administrator must remain.")
    if not sets:
        raise ApiError(400, "Nothing to update.")
    db.update("users", uid, **sets)
    if sets.get("active") == 0:
        db.run("DELETE FROM sessions WHERE user_id=?", (uid,))
    audit.log("admin.user_update", ctx.user, "user", uid, str(sets), ctx.ip)
    return {"user": _public(db.one("SELECT * FROM users WHERE id=?", (uid,)))}  # type: ignore[arg-type]


@route("/api/admin/audit", auth="admin")
def admin_audit(ctx: Ctx):
    limit = min(ctx.qint("limit", 100) or 100, 500)
    before = ctx.qint("before")
    action = ctx.query.get("action") or ""
    sql, args = "SELECT * FROM audit_logs WHERE 1=1", []
    if before:
        sql += " AND id < ?"
        args.append(before)
    if action:
        sql += " AND action LIKE ?"
        args.append(action + "%")
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    return {"events": db.q(sql, args)}


@route("/api/audit/mine")
def my_audit(ctx: Ctx):
    assert ctx.user
    return {"events": db.q("SELECT id,ts,action,entity,entity_id,detail FROM audit_logs WHERE user_id=? ORDER BY id DESC LIMIT 25", (ctx.user["id"],))}
