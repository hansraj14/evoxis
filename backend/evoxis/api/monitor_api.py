"""Runtime monitoring and self-healing routes."""
from __future__ import annotations

import requests

from .. import audit, config, db, monitor
from .core import ApiError, Ctx, is_admin, need, route, service_of

RECOVERY_ACTIONS = ("none", "auto_heal", "restart_demo_process", "process_restart")


def _svc_view(s: dict) -> dict:
    s = dict(s)
    s["recovery_config"] = db.jloads(s.pop("recovery_config_json"), {})
    s["monitoring"] = s["id"] in monitor.manager.active()
    return s


def _validate(ctx: Ctx, d: dict, existing: dict | None = None) -> dict:
    out: dict = {}
    if "name" in d or not existing:
        out["name"] = need(d, "name", maxlen=80).strip()
    if "base_url" in d or not existing:
        try:
            out["base_url"] = monitor.validate_url(need(d, "base_url", maxlen=300))
        except ValueError as e:
            raise ApiError(400, str(e)) from None
    if "health_path" in d or not existing:
        hp = need(d, "health_path", default="/health", required=False) or "/health"
        if not hp.startswith("/"):
            raise ApiError(400, "Health path must start with '/'.")
        out["health_path"] = hp
    bounds = {"interval_s": (1, 3600, float), "timeout_s": (0.5, 30, float), "failure_threshold": (1, 10, int), "degraded_latency_ms": (50, 60000, int)}
    for k, (lo, hi, kind) in bounds.items():
        if k in d:
            v = need(d, k, kind)
            if not lo <= v <= hi:
                raise ApiError(400, f"{k} must be between {lo} and {hi}.")
            out[k] = v
    if "recovery_action" in d:
        act = d["recovery_action"]
        if act not in RECOVERY_ACTIONS:
            raise ApiError(400, f"recovery_action must be one of {', '.join(RECOVERY_ACTIONS)}.")
        is_demo = bool(existing and existing["is_demo"])
        if act == "restart_demo_process" and not is_demo:
            raise ApiError(403, "restart_demo_process is only available for the built-in demo target.")
        if act == "process_restart" and not is_admin(ctx.user):  # type: ignore[arg-type]
            raise ApiError(403, "Only administrators can configure a process-restart command.")
        out["recovery_action"] = act
    if "recovery_config" in d:
        cfg = d["recovery_config"] or {}
        if not isinstance(cfg, dict):
            raise ApiError(400, "recovery_config must be an object.")
        clean: dict = {}
        if "heal_path" in cfg:
            if not str(cfg["heal_path"]).startswith("/"):
                raise ApiError(400, "heal_path must start with '/'.")
            clean["heal_path"] = str(cfg["heal_path"])
        if "method" in cfg:
            if cfg["method"] not in ("GET", "POST"):
                raise ApiError(400, "method must be GET or POST.")
            clean["method"] = cfg["method"]
        if "argv" in cfg:
            if not is_admin(ctx.user):  # type: ignore[arg-type]
                raise ApiError(403, "Only administrators can configure a process-restart command.")
            if not isinstance(cfg["argv"], list) or not cfg["argv"] or not all(isinstance(a, str) for a in cfg["argv"]):
                raise ApiError(400, "argv must be a non-empty list of strings.")
            clean["argv"] = cfg["argv"]
        import json
        out["recovery_config_json"] = json.dumps(clean)
    return out


@route("/api/services")
def list_services(ctx: Ctx):
    assert ctx.user
    rows = db.q("SELECT * FROM services WHERE owner_id=? ORDER BY id", (ctx.user["id"],))
    return {"services": [_svc_view(s) for s in rows], "demo_target": {"url": config.DEMO_TARGET_URL, "running": monitor.demo_alive()}}


@route("/api/services", ("POST",), body="json")
def create_service(ctx: Ctx):
    assert ctx.user
    d = _validate(ctx, ctx.json)
    d.setdefault("failure_threshold", int(db.get_setting("default_failure_threshold") or 3))
    d.setdefault("recovery_action", "none")
    sid = db.insert("services", owner_id=ctx.user["id"], created_at=db.now(), **d)
    audit.log("service.create", ctx.user, "service", sid, d["base_url"], ctx.ip)
    return {"service": _svc_view(db.one("SELECT * FROM services WHERE id=?", (sid,)))}  # type: ignore[arg-type]


@route("/api/services/demo", ("POST",), body="json")
def register_demo(ctx: Ctx):
    assert ctx.user
    existing = db.one("SELECT * FROM services WHERE owner_id=? AND is_demo=1", (ctx.user["id"],))
    if existing:
        return {"service": _svc_view(existing)}
    sid = db.insert("services", owner_id=ctx.user["id"], name="EVOXIS Demo Target", base_url=config.DEMO_TARGET_URL, health_path="/health",
                    interval_s=3, timeout_s=2, failure_threshold=int(db.get_setting("default_failure_threshold") or 3),
                    recovery_action="auto_heal", recovery_config_json='{"heal_path": "/auto-heal", "method": "POST"}', is_demo=1, created_at=db.now())
    audit.log("service.create_demo", ctx.user, "service", sid, "", ctx.ip)
    return {"service": _svc_view(db.one("SELECT * FROM services WHERE id=?", (sid,)))}  # type: ignore[arg-type]


@route("/api/services/{sid:int}")
def get_service(ctx: Ctx):
    return {"service": _svc_view(service_of(ctx, ctx.params["sid"]))}


@route("/api/services/{sid:int}", ("PATCH",), body="json")
def update_service(ctx: Ctx):
    s = service_of(ctx, ctx.params["sid"], write=True)
    d = _validate(ctx, ctx.json, s)
    if s["is_demo"]:
        d.pop("base_url", None)
    if d:
        db.update("services", s["id"], **d)
    audit.log("service.update", ctx.user, "service", s["id"], ",".join(d), ctx.ip)
    return {"service": _svc_view(db.one("SELECT * FROM services WHERE id=?", (s["id"],)))}  # type: ignore[arg-type]


@route("/api/services/{sid:int}", ("DELETE",))
def delete_service(ctx: Ctx):
    s = service_of(ctx, ctx.params["sid"], write=True)
    monitor.manager.stop(s["id"])
    db.run("DELETE FROM services WHERE id=?", (s["id"],))
    audit.log("service.delete", ctx.user, "service", s["id"], s["name"], ctx.ip)
    return {"ok": True}


@route("/api/services/{sid:int}/start", ("POST",))
def start_monitoring(ctx: Ctx):
    s = service_of(ctx, ctx.params["sid"], write=True)
    monitor.manager.start(s["id"])
    audit.log("monitor.start", ctx.user, "service", s["id"], "", ctx.ip)
    return {"ok": True, "monitoring": True}


@route("/api/services/{sid:int}/stop", ("POST",))
def stop_monitoring(ctx: Ctx):
    s = service_of(ctx, ctx.params["sid"], write=True)
    monitor.manager.stop(s["id"])
    audit.log("monitor.stop", ctx.user, "service", s["id"], "", ctx.ip)
    return {"ok": True, "monitoring": False}


@route("/api/services/{sid:int}/check", ("POST",))
def check_now(ctx: Ctx):
    s = service_of(ctx, ctx.params["sid"], write=True)
    res = monitor.probe(s)
    failing = res["timed_out"] or res["status_code"] is None or (res["status_code"] or 0) >= 500
    state = monitor.HEALTHY if not failing else (monitor.UNREACHABLE if res["status_code"] is None else monitor.CRASHED)
    if not failing and (res["status_code"] >= 400 or (res["latency_ms"] or 0) > s["degraded_latency_ms"]):
        state = monitor.DEGRADED
    db.insert("telemetry", service_id=s["id"], ts=db.now(), status_code=res["status_code"], latency_ms=res["latency_ms"], timed_out=res["timed_out"],
              error=res["error"], cpu_percent=res["cpu_percent"], memory_percent=res["memory_percent"], db_connections=res["db_connections"], state=state)
    if not s["enabled"]:
        db.run("UPDATE services SET state=?, last_checked=? WHERE id=?", (state, db.now(), s["id"]))
    return {"result": res, "state": state}


@route("/api/services/{sid:int}/recover", ("POST",))
def manual_recover(ctx: Ctx):
    s = service_of(ctx, ctx.params["sid"], write=True)
    if s["recovery_action"] == "none":
        raise ApiError(400, "No recovery action is configured for this service.")
    anomaly = db.one("SELECT id FROM anomalies WHERE service_id=? AND resolved=0 ORDER BY id DESC LIMIT 1", (s["id"],))
    audit.log("recovery.manual_request", ctx.user, "service", s["id"], "", ctx.ip)
    return monitor.run_recovery(s["id"], anomaly["id"] if anomaly else None, f"manual ({ctx.user['email']})", ctx.user)  # type: ignore[index]


@route("/api/services/{sid:int}/inject", ("POST",), body="json")
def inject(ctx: Ctx):
    s = service_of(ctx, ctx.params["sid"], write=True)
    if not s["is_demo"] or s["base_url"].rstrip("/") != config.DEMO_TARGET_URL:
        audit.log("inject.denied", ctx.user, "service", s["id"], "not the demo target", ctx.ip)
        raise ApiError(403, "Synthetic failures can only be injected into the built-in demo target.")
    mode = need(ctx.json, "mode")
    path = {"crash": "/trigger-crash", "hang": "/trigger-hang", "reset": "/auto-heal"}.get(mode)
    if not path:
        raise ApiError(400, "mode must be crash, hang or reset.")
    try:
        r = requests.post(config.DEMO_TARGET_URL + path, timeout=3)
    except requests.exceptions.RequestException:
        raise ApiError(502, "The demo target is not running. Start it first.") from None
    audit.log("inject." + mode, ctx.user, "service", s["id"], f"HTTP {r.status_code}", ctx.ip)
    return {"ok": r.status_code < 400, "message": r.json().get("message") if r.headers.get("content-type", "").startswith("application/json") else ""}


@route("/api/demo-target")
def demo_status(ctx: Ctx):
    return {"url": config.DEMO_TARGET_URL, "running": monitor.demo_alive()}


@route("/api/demo-target/start", ("POST",))
def demo_start(ctx: Ctx):
    audit.log("demo.start", ctx.user, "demo", "", "", ctx.ip)
    return monitor.demo_start()


@route("/api/demo-target/stop", ("POST",))
def demo_stop(ctx: Ctx):
    audit.log("demo.stop", ctx.user, "demo", "", "", ctx.ip)
    return monitor.demo_stop()


@route("/api/services/{sid:int}/telemetry")
def telemetry(ctx: Ctx):
    s = service_of(ctx, ctx.params["sid"])
    n = min(ctx.qint("limit", 60) or 60, 500)
    rows = db.q("SELECT id,ts,status_code,latency_ms,timed_out,error,cpu_percent,memory_percent,db_connections,state FROM telemetry "
                "WHERE service_id=? ORDER BY id DESC LIMIT ?", (s["id"], n))
    return {"telemetry": rows[::-1], "service": _svc_view(s)}


@route("/api/monitoring/events")
def events(ctx: Ctx):
    """Live log stream: anomalies, recoveries and audit events for the user's services, newest first."""
    assert ctx.user
    sids = [s["id"] for s in db.q("SELECT id FROM services WHERE owner_id=?", (ctx.user["id"],))] if not is_admin(ctx.user) else \
        [s["id"] for s in db.q("SELECT id FROM services")]
    m = ",".join("?" for _ in sids) or "NULL"
    ev = []
    for a in db.q(f"SELECT a.id,a.ts,a.cause,a.resolved,s.name service FROM anomalies a JOIN services s ON s.id=a.service_id WHERE a.service_id IN ({m}) ORDER BY a.id DESC LIMIT 40", sids):  # noqa: S608
        ev.append({"ts": a["ts"], "kind": "anomaly", "service": a["service"], "text": f"Anomaly detected: {a['cause']}", "resolved": bool(a["resolved"]), "key": f"a{a['id']}"})
    for r in db.q(f"SELECT r.*,s.name service FROM recovery_actions r JOIN services s ON s.id=r.service_id WHERE r.service_id IN ({m}) ORDER BY r.id DESC LIMIT 40", sids):  # noqa: S608
        ev.append({"ts": r["ts"], "kind": "recovery", "service": r["service"], "key": f"r{r['id']}", "outcome": r["outcome"],
                   "text": f"{r['plan']} -> {r['outcome']} (target state: {r['verified_state']}); {r['detail']}"})
    ev.sort(key=lambda e: e["ts"], reverse=True)
    return {"events": ev[:60]}


@route("/api/monitoring/overhead")
def overhead(ctx: Ctx):
    return monitor.manager.overhead()


@route("/api/self-healing/history")
def healing_history(ctx: Ctx):
    assert ctx.user
    where, args = ("", []) if is_admin(ctx.user) else (" WHERE s.owner_id=?", [ctx.user["id"]])
    anomalies = db.q(f"SELECT a.*,s.name service FROM anomalies a JOIN services s ON s.id=a.service_id{where} ORDER BY a.id DESC LIMIT 100", args)  # noqa: S608
    recs = db.q(f"SELECT r.*,s.name service FROM recovery_actions r JOIN services s ON s.id=r.service_id{where} ORDER BY r.id DESC LIMIT 100", args)  # noqa: S608
    total = len(recs)
    ok = sum(1 for r in recs if r["outcome"] == "recovered")
    return {"anomalies": anomalies, "recoveries": recs, "stats": {"total": total, "recovered": ok, "failed": total - ok,
            "success_rate": round(100 * ok / total, 1) if total else None,
            "avg_decision_ms": round(sum(r["decision_ms"] or 0 for r in recs) / total, 2) if total else None}}
