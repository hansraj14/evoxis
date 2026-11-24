"""Runtime monitoring and self-healing: a MAPE-K loop (Monitor, Analyze, Plan, Execute, Knowledge).

Monitor   - probe(): HTTP health check -> status code, latency, timeout, CPU/memory/db connections when the service exposes them
Analyze   - evaluate(): N consecutive HTTP 5xx / timeouts / connection errors => anomaly (N configurable, default 3)
Plan      - plan(): choose the recovery action the service owner configured
Execute   - execute(): auto-heal endpoint call or an administrator-configured process restart
Knowledge - telemetry, anomalies, recovery_actions and audit_logs tables
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from urllib.parse import urlparse

import psutil
import requests

from . import audit, config, db

HEALTHY, DEGRADED, CRASHED, UNREACHABLE = "HEALTHY", "DEGRADED", "CRASHED", "UNREACHABLE"
MAX_RECOVERY_ATTEMPTS = 3
RECOVERY_COOLDOWN_S = 6.0
TELEMETRY_KEEP = 3000


def validate_url(url: str) -> str:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Base URL must be http(s)://host[:port]")
    if p.username or p.password:
        raise ValueError("Credentials in URLs are not allowed.")
    if p.hostname in ("169.254.169.254", "metadata.google.internal"):
        raise ValueError("Cloud metadata endpoints cannot be monitored.")
    return url.rstrip("/")


# ------------------------------------------------------------------ Monitor
def probe(svc: dict) -> dict:
    url = svc["base_url"].rstrip("/") + svc["health_path"]
    res = {"status_code": None, "latency_ms": None, "timed_out": 0, "error": None, "cpu_percent": None,
           "memory_percent": None, "db_connections": None}
    t0 = time.perf_counter()
    try:
        r = requests.get(url, timeout=svc["timeout_s"], allow_redirects=False)
        res["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        res["status_code"] = r.status_code
        try:
            body = r.json()
            if isinstance(body, dict):
                for k in ("cpu_percent", "memory_percent"):
                    if isinstance(body.get(k), (int, float)):
                        res[k] = float(body[k])
                if isinstance(body.get("db_connections"), int):
                    res["db_connections"] = body["db_connections"]
        except ValueError:
            pass
    except requests.exceptions.Timeout:
        res["timed_out"] = 1
        res["error"] = f"timeout after {svc['timeout_s']}s"
    except requests.exceptions.RequestException as exc:
        res["error"] = type(exc).__name__ + ": " + str(exc)[:160]
    return res


# ------------------------------------------------------------------ Analyze
def classify(svc: dict, res: dict, consecutive: int) -> tuple[str, bool, str | None]:
    """Return (state, is_failure, failure_kind)."""
    code = res["status_code"]
    if res["timed_out"] or code is None:
        kind = "timeout" if res["timed_out"] else "unreachable"
        return (UNREACHABLE if consecutive >= svc["failure_threshold"] else DEGRADED), True, kind
    if code >= 500:
        return (CRASHED if consecutive >= svc["failure_threshold"] else DEGRADED), True, f"http_{code}"
    if code >= 400 or (res["latency_ms"] or 0) > svc["degraded_latency_ms"]:
        return DEGRADED, False, None
    return HEALTHY, False, None


# ------------------------------------------------------------------ Plan / Execute
def plan(svc: dict, cause: str) -> dict:
    action = svc["recovery_action"]
    cfg = db.jloads(svc["recovery_config_json"], {}) or {}
    if action == "auto_heal":
        return {"action": action, "description": f"Call auto-heal endpoint {cfg.get('method', 'POST')} {cfg.get('heal_path', '/auto-heal')}", "cfg": cfg}
    if action == "process_restart":
        return {"action": action, "description": f"Restart process: {' '.join(cfg.get('argv', []))}", "cfg": cfg}
    if action == "restart_demo_process" and svc["is_demo"]:
        return {"action": action, "description": "Restart the EVOXIS demo target process", "cfg": cfg}
    return {"action": "none", "description": "No recovery action configured - alert only", "cfg": cfg}


def execute(svc: dict, pl: dict) -> tuple[bool, str]:
    cfg = pl["cfg"]
    if pl["action"] == "auto_heal":
        path = cfg.get("heal_path", "/auto-heal")
        if not path.startswith("/"):
            return False, "invalid heal_path"
        try:
            r = requests.request(cfg.get("method", "POST"), svc["base_url"].rstrip("/") + path, timeout=max(svc["timeout_s"], 3))
            return r.status_code < 400, f"HTTP {r.status_code}: {r.text[:200]}"
        except requests.exceptions.RequestException as exc:
            return False, f"auto-heal call failed: {type(exc).__name__}"
    if pl["action"] == "restart_demo_process":
        demo_stop()
        return demo_start().get("running", False), "demo target process restarted"
    if pl["action"] == "process_restart":
        argv = cfg.get("argv")
        if not argv or not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
            return False, "process_restart is not configured with an argument list"
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=30, shell=False, check=False)  # noqa: S603
            return r.returncode == 0, f"exit {r.returncode}: {(r.stdout or r.stderr)[:200]}"
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"restart command failed: {type(exc).__name__}: {exc}"
    return False, "no recovery action configured"


def run_recovery(svc_id: int, anomaly_id: int | None, triggered_by: str, user: dict | None = None,
                 detected_at: float | None = None) -> dict:
    """Plan + execute + verify + record. Used by the loop and by the authorised manual endpoint."""
    t_decide0 = time.perf_counter()
    svc = db.one("SELECT * FROM services WHERE id=?", (svc_id,))
    if not svc:
        raise ValueError("service not found")
    pl = plan(svc, "anomaly")
    decision_ms = round((time.perf_counter() - t_decide0) * 1000, 2)
    if pl["action"] == "none":
        ok, detail = False, "No recovery action configured; operator attention required."
        verified = svc["state"]
    else:
        ok, detail = execute(svc, pl)
        verified = svc["state"]
        for _ in range(4):  # re-check the target after the action
            time.sleep(0.6)
            r = probe(svc)
            if r["status_code"] is not None and r["status_code"] < 500 and not r["timed_out"]:
                verified = HEALTHY
                break
            verified = CRASHED if (r["status_code"] or 0) >= 500 else UNREACHABLE
        ok = ok and verified == HEALTHY
    outcome = "recovered" if ok else "failed"
    rid = db.insert("recovery_actions", service_id=svc_id, anomaly_id=anomaly_id, ts=db.now(), plan=pl["description"],
                    action=pl["action"], triggered_by=triggered_by, outcome=outcome, detail=detail[:500],
                    decision_ms=decision_ms, verified_state=verified)
    db.run("UPDATE services SET state=?, consecutive_failures=? WHERE id=?",
           (verified, 0 if ok else svc["consecutive_failures"], svc_id))
    if ok and anomaly_id:
        db.run("UPDATE anomalies SET resolved=1, resolved_at=? WHERE id=?", (db.now(), anomaly_id))
    audit.log("recovery." + outcome, user, "service", svc_id, f"{pl['description']} -> {verified}; {detail[:200]}")
    return {"id": rid, "outcome": outcome, "verified_state": verified, "plan": pl["description"], "detail": detail,
            "decision_ms": decision_ms}


# ------------------------------------------------------------------ the loop
class Monitor(threading.Thread):
    def __init__(self, svc_id: int) -> None:
        super().__init__(daemon=True, name=f"evoxis-monitor-{svc_id}")
        self.svc_id = svc_id
        self.stop_event = threading.Event()
        self.attempts = 0
        self.last_recovery = 0.0
        self.first_fail_ts: float | None = None

    def tick(self) -> None:
        svc = db.one("SELECT * FROM services WHERE id=?", (self.svc_id,))
        if not svc or not svc["enabled"]:
            self.stop_event.set()
            return
        res = probe(svc)
        detected = time.perf_counter()
        prev_consec = svc["consecutive_failures"]
        failing = res["timed_out"] or res["status_code"] is None or (res["status_code"] or 0) >= 500
        consec = prev_consec + 1 if failing else 0
        state, is_fail, kind = classify(svc, res, consec)
        if failing and self.first_fail_ts is None:
            self.first_fail_ts = time.time()
        if not failing:
            self.first_fail_ts = None
            if svc["state"] in (CRASHED, UNREACHABLE) or self.attempts:
                db.run("UPDATE anomalies SET resolved=1, resolved_at=? WHERE service_id=? AND resolved=0", (db.now(), self.svc_id))
                self.attempts = 0
        db.insert("telemetry", service_id=self.svc_id, ts=db.now(), status_code=res["status_code"], latency_ms=res["latency_ms"],
                  timed_out=res["timed_out"], error=res["error"], cpu_percent=res["cpu_percent"],
                  memory_percent=res["memory_percent"], db_connections=res["db_connections"], state=state)
        db.run("UPDATE services SET state=?, consecutive_failures=?, last_checked=? WHERE id=?", (state, consec, db.now(), self.svc_id))
        if failing and consec >= svc["failure_threshold"]:
            open_anom = db.one("SELECT id FROM anomalies WHERE service_id=? AND resolved=0 ORDER BY id DESC LIMIT 1", (self.svc_id,))
            if open_anom is None:
                cause = f"{consec} consecutive failures ({kind}): {res['error'] or 'HTTP ' + str(res['status_code'])}"
                aid = db.insert("anomalies", service_id=self.svc_id, ts=db.now(), cause=cause, consecutive=consec, state=state)
                audit.log("anomaly.detected", None, "service", self.svc_id, cause)
                self.attempts = 0
            else:
                aid = open_anom["id"]
            if self.attempts < MAX_RECOVERY_ATTEMPTS and time.time() - self.last_recovery >= RECOVERY_COOLDOWN_S:
                self.attempts += 1
                self.last_recovery = time.time()
                out = run_recovery(self.svc_id, aid, "automatic (MAPE-K loop)", detected_at=detected)
                if self.first_fail_ts:
                    db.run("UPDATE recovery_actions SET detail=detail || ? WHERE id=?",
                           (f" | first failed probe -> decision: {round((time.time() - self.first_fail_ts) * 1000)} ms", out["id"]))
                if out["outcome"] == "recovered":
                    self.attempts = 0
                    self.first_fail_ts = None
        if db.now() % 30 < svc["interval_s"] + 1:
            db.run("DELETE FROM telemetry WHERE service_id=? AND id < (SELECT MAX(id)-? FROM telemetry WHERE service_id=?)",
                   (self.svc_id, TELEMETRY_KEEP, self.svc_id))

    def run(self) -> None:
        while not self.stop_event.is_set():
            started = time.time()
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - the loop must survive any single failure
                audit.log("monitor.error", None, "service", self.svc_id, f"{type(exc).__name__}: {exc}")
            svc = db.one("SELECT interval_s FROM services WHERE id=?", (self.svc_id,))
            wait = max(0.5, (svc["interval_s"] if svc else 3) - (time.time() - started))
            self.stop_event.wait(wait)


class Manager:
    def __init__(self) -> None:
        self.threads: dict[int, Monitor] = {}
        self.lock = threading.Lock()
        self.started_at = time.time()
        self._proc = psutil.Process()
        self._cpu0 = self._proc.cpu_times()
        self._t0 = time.time()

    def start(self, svc_id: int) -> None:
        with self.lock:
            t = self.threads.get(svc_id)
            if t and t.is_alive():
                return
            db.run("UPDATE services SET enabled=1 WHERE id=?", (svc_id,))
            t = Monitor(svc_id)
            self.threads[svc_id] = t
            t.start()

    def stop(self, svc_id: int) -> None:
        with self.lock:
            db.run("UPDATE services SET enabled=0 WHERE id=?", (svc_id,))
            t = self.threads.pop(svc_id, None)
            if t:
                t.stop_event.set()

    def resume_enabled(self) -> None:
        for s in db.q("SELECT id FROM services WHERE enabled=1"):
            self.start(s["id"])

    def stop_all(self) -> None:
        for sid in list(self.threads):
            t = self.threads.pop(sid)
            t.stop_event.set()

    def active(self) -> list[int]:
        return [i for i, t in self.threads.items() if t.is_alive()]

    def overhead(self) -> dict:
        now = self._proc.cpu_times()
        used = (now.user + now.system) - (self._cpu0.user + self._cpu0.system)
        wall = max(time.time() - self._t0, 1e-6)
        ncpu = psutil.cpu_count() or 1
        pct_process = 100 * used / wall
        return {"evoxis_process_cpu_percent": round(pct_process, 2), "of_host_cpu_percent": round(pct_process / ncpu, 2),
                "host_cpus": ncpu, "active_monitors": len(self.active()), "window_seconds": round(wall, 1),
                "note": "Whole EVOXIS server process (API + monitors) since start, as share of one core and of all host cores. "
                        "REQ-NF02 target: < 2% of host CPU."}


manager = Manager()


# ------------------------------------------------------------------ demo target process management
_demo_proc: subprocess.Popen | None = None


def demo_alive() -> bool:
    try:
        return requests.get(config.DEMO_TARGET_URL + "/", timeout=1.5).status_code < 500
    except requests.exceptions.RequestException:
        return False


def demo_start() -> dict:
    global _demo_proc
    if demo_alive():
        return {"running": True, "note": "already running"}
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _demo_proc = subprocess.Popen([sys.executable, "-m", "demo_target"], cwd=backend_dir, stdout=subprocess.DEVNULL,  # noqa: S603
                                  stderr=subprocess.DEVNULL, env={**os.environ, "EVOXIS_DEMO_PORT": str(config.DEMO_TARGET_PORT)})
    for _ in range(30):
        time.sleep(0.2)
        if demo_alive():
            return {"running": True, "note": "started"}
    return {"running": False, "note": "demo target did not start in time"}


def demo_stop() -> dict:
    global _demo_proc
    if _demo_proc and _demo_proc.poll() is None:
        _demo_proc.terminate()
        try:
            _demo_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _demo_proc.kill()
    _demo_proc = None
    return {"running": demo_alive()}
