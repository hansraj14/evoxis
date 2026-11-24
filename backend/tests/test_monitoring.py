"""Runtime monitoring / self-healing workflow tests against the local demo target."""
import time

import requests

from conftest import wait


def test_demo_selfheal_cycle(alice, admin):
    assert alice.post("/api/demo-target/start").json()["running"]
    svc = alice.post("/api/services/demo", json={}).json()["service"]
    sid = svc["id"]
    alice.patch(f"/api/services/{sid}", json={"interval_s": 1, "timeout_s": 1})
    assert alice.post(f"/api/services/{sid}/check").json()["state"] == "HEALTHY"
    alice.post(f"/api/services/{sid}/start")
    wait(lambda: alice.get(f"/api/services/{sid}").json()["service"]["state"] == "HEALTHY")
    # unauthorised users cannot inject / recover / stop
    from conftest import Client
    other = Client(alice.base)
    other.post("/api/auth/register", json={"email": "mallory@test.local", "name": "m", "password": "Passw0rd9"})
    assert other.post(f"/api/services/{sid}/inject", json={"mode": "crash"}).status_code == 404
    assert other.post(f"/api/services/{sid}/recover").status_code == 404
    assert other.post(f"/api/services/{sid}/stop").status_code == 404
    # synthetic crash -> 3 consecutive 500s -> anomaly -> auto-heal -> verified recovery
    assert alice.post(f"/api/services/{sid}/inject", json={"mode": "crash"}).json()["ok"]
    hist = wait(lambda: (lambda h: h if h["recoveries"] else None)(alice.get("/api/self-healing/history").json()), timeout=40)
    rec = hist["recoveries"][0]
    assert rec["outcome"] == "recovered" and rec["verified_state"] == "HEALTHY" and rec["action"] == "auto_heal"
    assert hist["anomalies"][0]["consecutive"] >= 3 and "500" in hist["anomalies"][0]["cause"]
    assert rec["decision_ms"] < 2000
    wait(lambda: alice.get(f"/api/services/{sid}").json()["service"]["state"] == "HEALTHY")
    tel = alice.get(f"/api/services/{sid}/telemetry").json()["telemetry"]
    assert any(t["status_code"] == 500 for t in tel) and any(t["status_code"] == 200 for t in tel)
    assert tel[-1]["db_connections"] is None  # never invented
    # timeout path: 3 consecutive timeouts
    before = len(hist["recoveries"])
    assert alice.post(f"/api/services/{sid}/inject", json={"mode": "hang"}).json()["ok"]
    h2 = wait(lambda: (lambda h: h if len(h["recoveries"]) > before else None)(alice.get("/api/self-healing/history").json()), timeout=60)
    assert h2["recoveries"][0]["outcome"] in ("recovered", "failed")
    assert "timeout" in h2["anomalies"][0]["cause"] or "unreachable" in h2["anomalies"][0]["cause"]
    alice.post(f"/api/services/{sid}/stop")
    acts = {e["action"] for e in admin.get("/api/admin/audit", params={"limit": 500}).json()["events"]}
    assert {"anomaly.detected", "recovery.recovered", "inject.crash", "access.denied"} <= acts
    assert alice.get("/api/monitoring/overhead").json()["host_cpus"] >= 1


def test_unreachable_and_failed_recovery(alice):
    s = alice.post("/api/services", json={"name": "ghost", "base_url": "http://127.0.0.1:9", "interval_s": 1, "timeout_s": 0.5,
                                          "recovery_action": "auto_heal"}).json()["service"]
    alice.post(f"/api/services/{s['id']}/start")
    st = wait(lambda: (lambda x: x if x["state"] == "UNREACHABLE" else None)(alice.get(f"/api/services/{s['id']}").json()["service"]), timeout=30)
    assert st["state"] == "UNREACHABLE"
    h = wait(lambda: (lambda h: [r for r in h["recoveries"] if r["service_id"] == s["id"]] or None)(alice.get("/api/self-healing/history").json()), timeout=30)
    assert h[0]["outcome"] == "failed"  # honest: recovery could not succeed
    alice.post(f"/api/services/{s['id']}/stop")


def test_injection_refused_for_non_demo_and_process_restart_admin_only(alice, admin):
    s = alice.post("/api/services", json={"name": "other", "base_url": "http://127.0.0.1:9"}).json()["service"]
    assert alice.post(f"/api/services/{s['id']}/inject", json={"mode": "crash"}).status_code == 403
    assert alice.patch(f"/api/services/{s['id']}", json={"recovery_action": "process_restart", "recovery_config": {"argv": ["true"]}}).status_code == 403
    assert alice.patch(f"/api/services/{s['id']}", json={"recovery_action": "restart_demo_process"}).status_code == 403
    assert alice.post("/api/services", json={"name": "bad", "base_url": "ftp://x"}).status_code == 400
