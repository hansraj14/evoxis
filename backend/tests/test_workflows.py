"""End-to-end tests against a real running EVOXIS server (SRS test cases TC-01 ... TC-15)."""
import io
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

from conftest import Client, wait

SAMPLE_SRC = b'''import os\n\n\ndef add(a, b=[]):\n    b.append(a)\n    return b\n\n\ndef check(x):\n    if x == None:\n        return True\n    try:\n        return int(x)\n    except:\n        return 0\n\n\ndef run(cmd):\n    return eval(cmd)\n'''


@pytest.fixture(scope="module")
def project(alice):
    pid = alice.post("/api/projects", json={"name": "T", "description": "d"}).json()["project"]["id"]
    return pid


def upload(c, pid, files):
    return c.post(f"/api/projects/{pid}/upload", files=[("files", f) for f in files])


def analyze(c, pid):
    aid = c.post(f"/api/projects/{pid}/analyze", json={}).json()["analysis_id"]
    return wait(lambda: (lambda a: a if a["status"] != "running" else None)(c.get(f"/api/analyses/{aid}").json()["analysis"]))


def test_tc01_login_valid(server):
    c = Client(server)
    assert c.post("/api/auth/register", json={"email": "tc1@test.local", "name": "T", "password": "Passw0rd1"}).status_code == 200
    c2 = Client(server)
    r = c2.post("/api/auth/login", json={"email": "tc1@test.local", "password": "Passw0rd1"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "developer"
    assert c2.get("/api/auth/me").json()["user"]["email"] == "tc1@test.local"
    c2.post("/api/auth/logout")
    assert c2.get("/api/auth/me").status_code == 401


def test_tc02_login_invalid(server):
    r = Client(server).post("/api/auth/login", json={"email": "nobody@test.local", "password": "wrong"})
    assert r.status_code == 401 and "Invalid" in r.json()["error"]


def test_protected_routes_need_auth(server):
    assert Client(server).get("/api/projects").status_code == 401
    assert requests.post(server + "/api/auth/login", json={}).status_code == 403  # CSRF header missing


def test_tc03_upload_valid_and_validation(alice, project):
    r = upload(alice, project, [("app.py", SAMPLE_SRC, "text/x-python"), ("requirements.txt", b"flask\n", "text/plain")])
    assert r.status_code == 200, r.text
    v = r.json()["validation"]
    assert v["ok"] and v["python_files"] == 1 and v["primary_language"] == "python" and "requirements.txt" in v["config_files"]


def test_tc04_reject_unsupported_and_bad_zip(alice, project):
    assert upload(alice, project, [("evil.exe", b"MZ\x00\x00", "application/octet-stream")]).status_code == 400
    assert upload(alice, project, [("x.zip", b"not a zip", "application/zip")]).status_code == 400
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../../etc/evil.py", "print(1)")
    r = upload(alice, project, [("slip.zip", buf.getvalue(), "application/zip")])
    assert r.status_code == 400 and "path traversal" in r.json()["error"]


def test_zip_upload_ok(alice):
    pid = alice.post("/api/projects", json={"name": "Z"}).json()["project"]["id"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("proj/main.py", "print('hi')\n")
        z.writestr("proj/tests/test_main.py", "def test_x():\n    assert True\n")
        z.writestr("proj/node_modules/skip.js", "x")
    r = upload(alice, pid, [("proj.zip", buf.getvalue(), "application/zip")])
    assert r.status_code == 200
    assert r.json()["validation"]["test_files"] == 1
    files = alice.get(f"/api/projects/{pid}").json()["files"]
    assert {f["path"] for f in files} == {"main.py", "tests/test_main.py"}


def test_tc05_06_07_analysis_detects_issues(alice, project):
    a = analyze(alice, project)
    assert a["status"] == "completed" and a["summary"]["total_issues"] > 0
    issues = alice.get(f"/api/analyses/{a['id']}/issues").json()["issues"]
    rules = {i["rule_id"] for i in issues}
    assert {"B006", "E711", "E722", "SEC-EVAL"} <= rules
    sec = [i for i in issues if i["category"] == "Security"]
    assert sec and any(i["severity"] == "Critical" for i in sec)
    detail = alice.get(f"/api/issues/{issues[0]['id']}").json()["issue"]
    assert detail["explanation"] and detail["suggestion"] and detail["snippet"] and detail["tool"]
    assert a["summary"]["by_severity"]["Critical"] >= 1
    tools = {t["name"]: t for t in a["tools"]}
    assert tools["ruff"]["ran"] and tools["python-ast"]["ran"]


def test_syntax_error_detected(alice):
    pid = alice.post("/api/projects", json={"name": "Syn"}).json()["project"]["id"]
    upload(alice, pid, [("bad.py", b"def f(:\n  pass\n", "text/x-python")])
    a = analyze(alice, pid)
    issues = alice.get(f"/api/analyses/{a['id']}/issues").json()["issues"]
    assert any(i["category"] == "Syntax error" and i["severity"] == "Critical" for i in issues)


def test_ai_unavailable_is_honest(alice, project):
    a = analyze(alice, project)
    iid = alice.get(f"/api/analyses/{a['id']}/issues").json()["issues"][0]["id"]
    r = alice.post(f"/api/issues/{iid}/explain", json={})
    assert r.status_code == 503 and r.json()["ai_available"] is False


def test_tc08_09_10_11_12_repair_verify_report(alice):
    r = alice.post("/api/projects/sample", json={})
    pid = r.json()["project"]["id"]
    a = analyze(alice, pid)
    before = alice.get(f"/api/projects/{pid}").json()
    orig_vid = before["current_version_id"]
    rid = alice.post(f"/api/projects/{pid}/repairs", json={"scope": "project", "analysis_id": a["id"]}).json()["repair_id"]
    rep = wait(lambda: (lambda x: x if x["status"] in ("completed", "error") else None)(alice.get(f"/api/repairs/{rid}").json()["repair"]), timeout=180)
    assert rep["status"] == "completed", rep
    # retry within the configured limit, first attempt failed, a later one passed
    assert 2 <= len(rep["steps"]) <= rep["max_attempts"]
    assert rep["steps"][0]["verification_status"] == "Failed"
    assert rep["verification_status"] == "Passed"
    names = {c["name"] for s in rep["steps"] for c in s["checks"]}
    assert {"Project tests (pytest)", "Generated tests (pytest)"} <= names
    assert any(e["kind"] == "generated" and e["status"] == "passed" for e in rep["executions"])
    # original preserved
    assert alice.get(f"/api/versions/{orig_vid}/file", params={"path": "inventory.py"}).json()["content"].count("items=[]") == 1
    final = rep["final_version_id"]
    assert final != orig_vid
    new_src = alice.get(f"/api/versions/{final}/file", params={"path": "inventory.py"}).json()["content"]
    assert "items=[]" not in new_src and "is None" in new_src
    cmp = alice.get(f"/api/projects/{pid}/compare", params={"from": orig_vid, "to": final, "path": "inventory.py"}).json()
    assert any(r_["t"] in ("mod", "add", "del") for r_ in cmp["rows"])
    assert alice.get(f"/api/versions/{final}/download").headers["content-type"] == "application/zip"
    # report
    rpt = alice.post(f"/api/projects/{pid}/reports", json={"analysis_id": a["id"], "repair_id": rid}).json()["report_id"]
    md = alice.get(f"/api/reports/{rpt}").json()["report"]["markdown"]
    assert "Verification status: Passed" in md and "Attempt 1" in md and "Attempt 2" in md
    assert "never claims" in md
    for fmt in ("md", "json", "html"):
        assert alice.get(f"/api/reports/{rpt}/download", params={"format": fmt}).status_code == 200
    # manual test run
    ex = alice.post(f"/api/projects/{pid}/tests/run", json={"version_id": final}).json()["execution"]
    assert ex["status"] == "passed"
    ex0 = alice.post(f"/api/projects/{pid}/tests/run", json={"version_id": orig_vid}).json()["execution"]
    assert ex0["status"] == "failed" and ex0["failed"] == 1
    assert alice.get(f"/api/projects/{pid}/history").json()["events"]


def test_tc13_authorization(alice, bob, project, server):
    assert bob.get(f"/api/projects/{project}").status_code == 404
    assert bob.post(f"/api/projects/{project}/analyze", json={}).status_code == 404
    assert bob.delete(f"/api/projects/{project}").status_code == 404
    assert bob.get("/api/admin/users").status_code == 403
    assert bob.get("/api/admin/audit").status_code == 403
    assert bob.put("/api/settings", json={"execution_mode": "disabled"}).status_code == 403
    assert project not in [p["id"] for p in bob.get("/api/projects").json()["projects"]]


def test_admin_functions(admin, alice):
    users = admin.get("/api/admin/users").json()["users"]
    assert any(u["email"] == "alice@test.local" for u in users)
    assert admin.get("/api/admin/audit").json()["events"]
    ov = admin.get("/api/admin/overview").json()
    assert ov["counts"]["users"] >= 3
    # admin can review but not modify another user's project
    pid = alice.get("/api/projects").json()["projects"][0]["id"]
    assert admin.get(f"/api/projects/{pid}").status_code == 200
    assert admin.delete(f"/api/projects/{pid}").status_code == 403
    me = [u for u in users if u["email"] == "admin@test.local"][0]
    assert admin.patch(f"/api/admin/users/{me['id']}", json={"role": "developer"}).status_code == 400
    actions = {e["action"] for e in admin.get("/api/admin/audit", params={"limit": 500}).json()["events"]}
    assert {"auth.login", "project.upload", "analysis.start", "repair.requested"} <= actions


def test_tc14_concurrent_analysis_response_time(alice, project):
    def one(_):
        t = time.time()
        a = analyze(alice, project)
        return a["status"], time.time() - t
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, range(4)))
    assert all(s == "completed" for s, _ in res)
    print("concurrent analysis latencies (s):", [round(t, 2) for _, t in res])


def test_tc15_upload_security(alice, project):
    r = upload(alice, project, [("../../etc/passwd.py", b"x=1", "text/plain")])
    assert r.status_code == 400
    r = alice.post(f"/api/projects/{project}/paste", json={"filename": "ok.py", "content": "x = 1\n"})
    assert r.status_code == 200
    assert alice.get("/api/versions/999999/file", params={"path": "x"}).status_code == 404
    v = alice.get(f"/api/projects/{project}").json()["current_version_id"]
    assert alice.get(f"/api/versions/{v}/file", params={"path": "../../../etc/passwd"}).status_code == 400


def test_settings_and_integrations_honest(alice, admin):
    ints = alice.get("/api/integrations").json()
    names = {i["name"]: i for i in ints["integrations"]}
    assert names["PostgreSQL"]["status"] == "not implemented"
    assert any("LLM" in n and i["status"] == "not configured" for n, i in names.items())
    assert admin.put("/api/settings", json={"max_repair_attempts": 3}).status_code == 200
    assert admin.put("/api/settings", json={"max_repair_attempts": 99}).status_code == 400
