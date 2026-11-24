"""Projects, uploads, analysis, issues, repairs, tests, reports, GitHub, overview."""
from __future__ import annotations

import json
import threading
import time

from starlette.responses import Response

from .. import ai, audit, config, db, github, projects, repair, reports, sandbox
from ..analysis import engine
from ..analysis import knowledge as kb
from .core import ApiError, Ctx, is_admin, need, project_of, route, version_of

_sem = threading.BoundedSemaphore(4)


def _proj_row(p: dict) -> dict:
    last = db.one("SELECT id,status,summary_json,finished_at,version_id FROM analysis_sessions WHERE project_id=? AND status='completed' "
                  "ORDER BY id DESC LIMIT 1", (p["id"],))
    s = db.jloads(last["summary_json"], {}) if last else {}
    p = dict(p)
    p["versions"] = db.one("SELECT COUNT(*) c FROM project_versions WHERE project_id=?", (p["id"],))["c"]  # type: ignore[index]
    p["analyses"] = db.one("SELECT COUNT(*) c FROM analysis_sessions WHERE project_id=? AND progress NOT LIKE 'verification%'", (p["id"],))["c"]  # type: ignore[index]
    p["last_analysis"] = ({"id": last["id"], "finished_at": last["finished_at"], "total_issues": s.get("total_issues"),
                           "by_severity": s.get("by_severity")} if last else None)
    return p


@route("/api/projects")
def list_projects(ctx: Ctx):
    assert ctx.user
    rows = db.q("SELECT * FROM projects WHERE owner_id=? ORDER BY updated_at DESC", (ctx.user["id"],))
    return {"projects": [_proj_row(p) for p in rows]}


@route("/api/projects", ("POST",), body="json")
def create_project(ctx: Ctx):
    assert ctx.user
    pid = projects.create_project(ctx.user["id"], need(ctx.json, "name", maxlen=120), ctx.json.get("description", ""))
    audit.log("project.create", ctx.user, "project", pid, ctx.json.get("name", ""), ctx.ip)
    return {"project": _proj_row(db.one("SELECT * FROM projects WHERE id=?", (pid,)))}  # type: ignore[arg-type]


@route("/api/projects/sample", ("POST",), body="json")
def create_sample(ctx: Ctx):
    assert ctx.user
    base = config.SAMPLES_DIR / "buggy_app"
    if not base.exists():
        raise ApiError(404, "Sample project is not installed.")
    files = {str(f.relative_to(base)): f.read_bytes() for f in base.rglob("*") if f.is_file() and "__pycache__" not in f.parts}
    pid = projects.create_project(ctx.user["id"], "EVOXIS Sample (demo data)",
                                  "Deliberately defective sample project bundled with EVOXIS. Demo data, not your code.", "sample", True)
    projects.create_version(pid, files, label="Sample project")
    audit.log("project.sample", ctx.user, "project", pid, "", ctx.ip)
    return {"project": _proj_row(db.one("SELECT * FROM projects WHERE id=?", (pid,)))}  # type: ignore[arg-type]


@route("/api/projects/{pid:int}")
def get_project(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"])
    vs = db.q("SELECT * FROM project_versions WHERE project_id=? ORDER BY number DESC", (p["id"],))
    for v in vs:
        v["validation"] = db.jloads(v.pop("validation_json"), {})
    latest = projects.latest_original(p["id"])
    return {"project": _proj_row(p), "versions": vs, "files": projects.list_files(latest["id"]) if latest else [],
            "current_version_id": latest["id"] if latest else None}


@route("/api/projects/{pid:int}", ("DELETE",))
def delete_project(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"], write=True)
    projects.delete_project(p["id"])
    audit.log("project.delete", ctx.user, "project", p["id"], p["name"], ctx.ip)
    return {"ok": True}


def _store(ctx: Ctx, p: dict, files: dict[str, bytes], label: str, merge: bool, skipped: list[str] | None = None) -> dict:
    if merge:
        prev = projects.latest_original(p["id"])
        if prev:
            files = {**projects.read_version_files(prev["id"]), **files}
    vid = projects.create_version(p["id"], files, "original", label, skipped=skipped)
    audit.log("project.upload", ctx.user, "project", p["id"], f"{label}: {len(files)} files, version {vid}", ctx.ip)
    v = projects.get_version(vid)
    return {"version_id": vid, "number": v["number"], "validation": db.jloads(v["validation_json"], {})}  # type: ignore[index]


@route("/api/projects/{pid:int}/upload", ("POST",), body="multipart")
def upload(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"], write=True)
    if not ctx.files:
        raise ApiError(400, "Choose at least one file or a ZIP archive.")
    merged: dict[str, bytes] = {}
    has_zip = False
    for name, content in ctx.files:
        has_zip = has_zip or name.lower().endswith(".zip")
        merged.update(projects.normalise_upload(name, content))
    mode = ctx.form.get("mode", "add")
    label = "ZIP upload" if has_zip else f"Upload of {len(ctx.files)} file(s)"
    return _store(ctx, p, merged, label, merge=(mode == "add" and not has_zip))


@route("/api/projects/{pid:int}/paste", ("POST",), body="json")
def paste(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"], write=True)
    name = need(ctx.json, "filename", default="pasted.py", required=False, maxlen=200) or "pasted.py"
    code = need(ctx.json, "content", maxlen=config.MAX_FILE_BYTES)
    return _store(ctx, p, projects.normalise_upload(name, code.encode()), "Pasted source", merge=True)


@route("/api/github/import", ("POST",), body="json")
def github_import(ctx: Ctx):
    assert ctx.user
    repo = need(ctx.json, "repo", maxlen=200)
    try:
        files, full = github.download_repo(repo, ctx.json.get("ref") or None, ctx.json.get("token") or None)
    except github.GitHubError as e:
        raise ApiError(502, str(e)) from None
    if ctx.json.get("project_id"):
        p = project_of(ctx, int(ctx.json["project_id"]), write=True)
    else:
        pid = projects.create_project(ctx.user["id"], ctx.json.get("name") or full.split("/")[1], f"Imported from GitHub: {full}", f"github:{full}")
        p = db.one("SELECT * FROM projects WHERE id=?", (pid,))  # type: ignore[assignment]
    res = _store(ctx, p, files, f"GitHub import {full}", merge=False)  # type: ignore[arg-type]
    return {"project": _proj_row(p), **res}  # type: ignore[arg-type]


@route("/api/projects/{pid:int}/github/pr", ("POST",), body="json")
def github_pr(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"], write=True)
    vid = need(ctx.json, "version_id", int)
    v, _ = version_of(ctx, vid)
    if v["kind"] != "improved":
        raise ApiError(400, "Choose an improved version.")
    base_files = projects.read_version_files(v["parent_version_id"])
    new_files = projects.read_version_files(vid)
    changed = {k: c for k, c in new_files.items() if base_files.get(k) != c and (ctx.json.get("include_tests", True) or not k.startswith(repair.GENERATED_DIR))}
    if not changed:
        raise ApiError(400, "This version has no changes against its base.")
    branch = ctx.json.get("branch") or f"evoxis/repair-{vid}-{int(time.time())}"
    body = f"Automated improvements generated and verified by EVOXIS (version {v['number']}).\n\nVerification status: " \
           f"{(db.one('SELECT verification_status s FROM repair_attempts WHERE id=?', (v['repair_id'],)) or {}).get('s', 'unknown')}"
    try:
        out = github.create_pull_request(need(ctx.json, "repo"), changed, ctx.json.get("base") or None, branch,
                                         ctx.json.get("title") or f"EVOXIS: improvements for {p['name']}", body, ctx.json.get("token") or None)
    except github.GitHubError as e:
        raise ApiError(502, str(e)) from None
    audit.log("github.pr", ctx.user, "project", p["id"], out["url"], ctx.ip)
    return out


# ------------------------------------------------------------------ versions / files
@route("/api/versions/{vid:int}/files")
def version_files(ctx: Ctx):
    v, _ = version_of(ctx, ctx.params["vid"])
    return {"version": {k: v[k] for k in ("id", "number", "kind", "label", "repair_id", "parent_version_id")}, "files": projects.list_files(v["id"])}


@route("/api/versions/{vid:int}/file")
def version_file(ctx: Ctx):
    v, _ = version_of(ctx, ctx.params["vid"])
    path = ctx.query.get("path", "")
    return {"path": path, "content": projects.decode(projects.read_file(v["id"], path))}


@route("/api/versions/{vid:int}/download")
def version_download(ctx: Ctx):
    v, p = version_of(ctx, ctx.params["vid"])
    audit.log("version.download", ctx.user, "version", v["id"], "", ctx.ip)
    return Response(projects.zip_version(v["id"]), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{p["id"]}-v{v["number"]}-{v["kind"]}.zip"'})


@route("/api/versions/{vid:int}/download-file")
def version_download_file(ctx: Ctx):
    v, _ = version_of(ctx, ctx.params["vid"])
    path = ctx.query.get("path", "")
    name = path.rsplit("/", 1)[-1].replace('"', "")
    return Response(projects.read_file(v["id"], path), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@route("/api/projects/{pid:int}/compare")
def compare(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"])
    a, b = ctx.qint("from"), ctx.qint("to")
    if not a or not b:
        raise ApiError(400, "Parameters 'from' and 'to' (version ids) are required.")
    va, _ = version_of(ctx, a)
    vb, _ = version_of(ctx, b)
    if va["project_id"] != p["id"] or vb["project_id"] != p["id"]:
        raise ApiError(400, "Versions belong to a different project.")
    fa = {f["path"]: f["sha256"] for f in projects.list_files(a)}
    fb = {f["path"]: f["sha256"] for f in projects.list_files(b)}
    changed = [{"path": k, "status": "added" if k not in fa else ("removed" if k not in fb else "modified")}
               for k in sorted(set(fa) | set(fb)) if fa.get(k) != fb.get(k)]
    path = ctx.query.get("path")
    rows = None
    if path:
        before = projects.decode(projects.read_file(a, path)) if path in fa else ""
        after = projects.decode(projects.read_file(b, path)) if path in fb else ""
        rows = repair.side_by_side(before, after)
    return {"from": {"id": a, "number": va["number"], "kind": va["kind"]}, "to": {"id": b, "number": vb["number"], "kind": vb["kind"]},
            "changed_files": changed, "path": path, "rows": rows}


# ------------------------------------------------------------------ analysis
def _run_analysis(project_id: int, version_id: int, analysis_id: int) -> None:
    with _sem:
        try:
            engine.analyze_version(project_id, version_id, analysis_id, lambda m: db.update("analysis_sessions", analysis_id, progress=m))
            db.update("analysis_sessions", analysis_id, status="completed", finished_at=db.now(), progress="done")
        except Exception as exc:  # noqa: BLE001
            db.update("analysis_sessions", analysis_id, status="failed", error=str(exc)[:500], finished_at=db.now(), progress="failed")


@route("/api/projects/{pid:int}/analyze", ("POST",), body="json")
def analyze(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"], write=True)
    vid = ctx.json.get("version_id")
    v = projects.get_version(int(vid)) if vid else projects.latest_original(p["id"])
    if not v or v["project_id"] != p["id"]:
        raise ApiError(400, "Upload source code to this project before analysing.")
    val = db.jloads(v["validation_json"], {})
    if not val.get("python_files"):
        raise ApiError(400, "No analyzer is available for this project: EVOXIS can currently analyse Python files only. "
                            "Other languages can be stored but not analysed.")
    aid = db.insert("analysis_sessions", project_id=p["id"], version_id=v["id"], user_id=ctx.user["id"], status="running",  # type: ignore[index]
                    progress="queued", started_at=db.now())
    audit.log("analysis.start", ctx.user, "analysis", aid, f"project={p['id']} version={v['id']}", ctx.ip)
    threading.Thread(target=_run_analysis, args=(p["id"], v["id"], aid), daemon=True).start()
    return {"analysis_id": aid, "status": "running"}


def _analysis_view(a: dict) -> dict:
    a = dict(a)
    a["summary"] = db.jloads(a.pop("summary_json"), {})
    a["tools"] = db.jloads(a.pop("tools_json"), [])
    return a


@route("/api/projects/{pid:int}/analyses")
def list_analyses(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"])
    rows = db.q("SELECT * FROM analysis_sessions WHERE project_id=? AND progress NOT LIKE 'verification%' ORDER BY id DESC LIMIT 100", (p["id"],))
    return {"analyses": [_analysis_view(r) for r in rows]}


def _analysis_of(ctx: Ctx, aid: int) -> dict:
    a = db.one("SELECT * FROM analysis_sessions WHERE id=?", (aid,))
    if not a:
        raise ApiError(404, "Analysis not found.")
    project_of(ctx, a["project_id"])
    return a


@route("/api/analyses/{aid:int}")
def get_analysis(ctx: Ctx):
    return {"analysis": _analysis_view(_analysis_of(ctx, ctx.params["aid"]))}


@route("/api/analyses/{aid:int}/issues")
def analysis_issues(ctx: Ctx):
    a = _analysis_of(ctx, ctx.params["aid"])
    sql, args = "SELECT id,file,line,end_line,category,severity,title,tool,rule_id,confirmed,fixable,status FROM issues WHERE analysis_id=?", [a["id"]]
    for col, key in (("severity", "severity"), ("category", "category"), ("file", "file"), ("status", "status")):
        if ctx.query.get(key):
            sql += f" AND {col}=?"  # noqa: S608 - column names are constants
            args.append(ctx.query[key])
    sql += " ORDER BY CASE severity WHEN 'Critical' THEN 0 WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END, file, line"
    return {"issues": db.q(sql, args)}


def _issue_of(ctx: Ctx, iid: int) -> dict:
    i = db.one("SELECT * FROM issues WHERE id=?", (iid,))
    if not i:
        raise ApiError(404, "Issue not found.")
    project_of(ctx, i["project_id"])
    return i


@route("/api/issues/{iid:int}")
def get_issue(ctx: Ctx):
    i = _issue_of(ctx, ctx.params["iid"])
    i["ai"] = db.jloads(i.pop("ai_json"), None)
    a = db.one("SELECT version_id FROM analysis_sessions WHERE id=?", (i["analysis_id"],))
    i["version_id"] = a["version_id"] if a else None
    return {"issue": i}


@route("/api/issues/{iid:int}/explain", ("POST",), body="json")
def explain(ctx: Ctx):
    i = _issue_of(ctx, ctx.params["iid"])
    a = db.one("SELECT version_id FROM analysis_sessions WHERE id=?", (i["analysis_id"],))
    source = projects.decode(projects.read_file(a["version_id"], i["file"])) if i["file"] and a else ""  # type: ignore[index]
    try:
        data = ai.explain_issue(i, source)
    except ai.AIUnavailable as e:
        raise ApiError(503, f"AI explanation unavailable: {e}", ai_available=False) from None
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, f"AI provider failed: {type(e).__name__}: {str(e)[:200]}", ai_available=False) from None
    db.update("issues", i["id"], ai_json=json.dumps(data))
    audit.log("issue.explain", ctx.user, "issue", i["id"], f"{data['provider']}/{data['model']}", ctx.ip)
    return {"ai": data}


@route("/api/issues/{iid:int}/preview-fix", ("POST",))
def preview_fix(ctx: Ctx):
    i = _issue_of(ctx, ctx.params["iid"])
    a = db.one("SELECT version_id FROM analysis_sessions WHERE id=?", (i["analysis_id"],))
    if not i["file"] or not a:
        raise ApiError(400, "This finding is not attached to a source file.")
    files = projects.read_version_files(a["version_id"])
    new, changes, expl, provider = repair._apply_attempt(files, [i], set(), None, None, False)
    if i["file"] not in new or new[i["file"]] == files[i["file"]]:
        return {"available": False, "message": "No automatic rule-based fix exists for this finding. "
                + ("Run an AI repair." if ai.provider() else "Configure an AI provider to generate one.")}
    d, add, rem = repair._diff(i["file"], projects.decode(files[i["file"]]), projects.decode(new[i["file"]]))
    return {"available": True, "diff": d, "added": add, "removed": rem, "explanation": expl,
            "rows": repair.side_by_side(projects.decode(files[i["file"]]), projects.decode(new[i["file"]]))}


@route("/api/issues/{iid:int}/status", ("POST",), body="json")
def issue_status(ctx: Ctx):
    i = _issue_of(ctx, ctx.params["iid"])
    project_of(ctx, i["project_id"], write=True)
    st = need(ctx.json, "status")
    if st not in ("open", "ignored", "fixed"):
        raise ApiError(400, "status must be open, ignored or fixed.")
    db.update("issues", i["id"], status=st)
    audit.log("issue.status", ctx.user, "issue", i["id"], st, ctx.ip)
    return {"ok": True}


# ------------------------------------------------------------------ repairs
@route("/api/projects/{pid:int}/repairs", ("POST",), body="json")
def start_repair(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"], write=True)
    scope = need(ctx.json, "scope")
    if scope not in ("issue", "file", "project"):
        raise ApiError(400, "scope must be issue, file or project.")
    aid = need(ctx.json, "analysis_id", int)
    a = _analysis_of(ctx, aid)
    if a["project_id"] != p["id"] or a["status"] != "completed":
        raise ApiError(400, "Choose a completed analysis of this project.")
    ids, target = [], None
    if scope == "issue":
        ids = [need(ctx.json, "issue_id", int)]
        iss = db.one("SELECT * FROM issues WHERE id=? AND analysis_id=?", (ids[0], aid))
        if not iss:
            raise ApiError(404, "Issue not found in that analysis.")
    elif scope == "file":
        target = need(ctx.json, "path")
    default = int(db.get_setting("max_repair_attempts") or config.MAX_REPAIR_ATTEMPTS_DEFAULT)
    n = int(ctx.json.get("max_attempts") or default)
    if not 1 <= n <= 10:
        raise ApiError(400, "max_attempts must be between 1 and 10.")
    rid = repair.create_repair(p["id"], ctx.user, a["version_id"], aid, scope, target, ids, n)  # type: ignore[arg-type]

    def job():
        with _sem:
            repair.run_repair(rid)
    threading.Thread(target=job, daemon=True).start()
    return {"repair_id": rid, "status": "queued"}


@route("/api/projects/{pid:int}/repairs")
def list_repairs(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"])
    return {"repairs": db.q("SELECT * FROM repair_attempts WHERE project_id=? ORDER BY id DESC", (p["id"],))}


def _repair_of(ctx: Ctx, rid: int) -> dict:
    r = db.one("SELECT * FROM repair_attempts WHERE id=?", (rid,))
    if not r:
        raise ApiError(404, "Repair not found.")
    project_of(ctx, r["project_id"])
    return r


@route("/api/repairs/{rid:int}")
def get_repair(ctx: Ctx):
    r = _repair_of(ctx, ctx.params["rid"])
    steps = db.q("SELECT * FROM repair_steps WHERE repair_id=? ORDER BY attempt_no", (r["id"],))
    for s in steps:
        s["checks"] = [c for v in db.q("SELECT checks_json FROM verification_records WHERE step_id=?", (s["id"],)) for c in db.jloads(v["checks_json"], [])]
        s["changes"] = db.q("SELECT id,path,added,removed,reason,diff FROM file_changes WHERE step_id=?", (s["id"],))
    r["steps"] = steps
    r["executions"] = db.q("SELECT * FROM test_executions WHERE repair_id=? ORDER BY id", (r["id"],))
    r["issue_ids"] = db.jloads(r.pop("issue_ids_json"), [])
    return {"repair": r}


@route("/api/repairs/{rid:int}/accept", ("POST",))
def accept_repair(ctx: Ctx):
    r = _repair_of(ctx, ctx.params["rid"])
    project_of(ctx, r["project_id"], write=True)
    if not r["final_version_id"]:
        raise ApiError(400, "This repair produced no improved version.")
    db.update("repair_attempts", r["id"], accepted=1)
    audit.log("repair.accept", ctx.user, "repair", r["id"], f"verification={r['verification_status']}", ctx.ip)
    return {"ok": True, "warning": None if r["verification_status"] == "Passed" else f"Accepted with verification status '{r['verification_status']}'."}


# ------------------------------------------------------------------ tests
@route("/api/projects/{pid:int}/tests/run", ("POST",), body="json")
def run_tests(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"], write=True)
    vid = ctx.json.get("version_id")
    v = projects.get_version(int(vid)) if vid else projects.latest_original(p["id"])
    if not v or v["project_id"] != p["id"]:
        raise ApiError(400, "Version not found.")
    files = projects.read_version_files(v["id"])
    if not any(projects.is_test_path(f) and f.endswith(".py") for f in files):
        raise ApiError(400, "This version contains no test files.")
    with _sem:
        res = sandbox.run_pytest(files)
    eid = db.insert("test_executions", project_id=p["id"], version_id=v["id"], kind="manual", mode=res.get("mode"), command=res.get("command"),
                    status=res["status"], exit_code=res.get("exit_code"), passed=res.get("passed", 0), failed=res.get("failed", 0),
                    errors=res.get("errors", 0), skipped=res.get("skipped", 0), output=res.get("output", ""),
                    duration_ms=res.get("duration_ms", 0), created_at=db.now(), note=res.get("note", ""))
    audit.log("tests.run", ctx.user, "version", v["id"], res["status"], ctx.ip)
    return {"execution": db.one("SELECT * FROM test_executions WHERE id=?", (eid,))}


@route("/api/projects/{pid:int}/executions")
def executions(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"])
    return {"executions": db.q("SELECT * FROM test_executions WHERE project_id=? ORDER BY id DESC LIMIT 100", (p["id"],)),
            "execution": sandbox.resolve_mode(),
            "suites": db.q("SELECT id,version_id,repair_id,kind,path,source,created_at FROM test_suites WHERE project_id=? ORDER BY id DESC LIMIT 100", (p["id"],))}


@route("/api/suites/{sid:int}")
def get_suite(ctx: Ctx):
    s = db.one("SELECT * FROM test_suites WHERE id=?", (ctx.params["sid"],))
    if not s:
        raise ApiError(404, "Test suite not found.")
    project_of(ctx, s["project_id"])
    return {"suite": s}


# ------------------------------------------------------------------ history / reports
@route("/api/projects/{pid:int}/history")
def history(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"])
    ev = []
    for v in db.q("SELECT id,number,kind,label,created_at FROM project_versions WHERE project_id=?", (p["id"],)):
        ev.append({"ts": v["created_at"], "type": "version", "title": f"Version {v['number']} ({v['kind']})", "detail": v["label"], "ref": v["id"]})
    for a in db.q("SELECT id,status,started_at,summary_json FROM analysis_sessions WHERE project_id=? AND progress NOT LIKE 'verification%'", (p["id"],)):
        s = db.jloads(a["summary_json"], {})
        ev.append({"ts": a["started_at"], "type": "analysis", "title": f"Analysis #{a['id']} {a['status']}", "detail": f"{s.get('total_issues', '-')} findings", "ref": a["id"]})
    for r in db.q("SELECT id,scope,status,verification_status,created_at FROM repair_attempts WHERE project_id=?", (p["id"],)):
        ev.append({"ts": r["created_at"], "type": "repair", "title": f"Repair #{r['id']} ({r['scope']})", "detail": f"{r['status']} - {r['verification_status']}", "ref": r["id"]})
    for t in db.q("SELECT id,kind,status,passed,failed,created_at FROM test_executions WHERE project_id=? AND kind!='baseline'", (p["id"],)):
        ev.append({"ts": t["created_at"], "type": "test", "title": f"{t['kind']} tests {t['status']}", "detail": f"{t['passed']} passed, {t['failed']} failed", "ref": t["id"]})
    for r in db.q("SELECT id,title,created_at FROM reports WHERE project_id=?", (p["id"],)):
        ev.append({"ts": r["created_at"], "type": "report", "title": "Report generated", "detail": r["title"], "ref": r["id"]})
    ev.sort(key=lambda e: e["ts"], reverse=True)
    return {"events": ev}


@route("/api/projects/{pid:int}/reports", ("POST",), body="json")
def create_report(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"], write=True)
    try:
        rid = reports.create(p["id"], ctx.user["id"], ctx.json.get("analysis_id"), ctx.json.get("repair_id"))  # type: ignore[index]
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    audit.log("report.create", ctx.user, "report", rid, "", ctx.ip)
    return {"report_id": rid}


@route("/api/projects/{pid:int}/reports")
def list_reports(ctx: Ctx):
    p = project_of(ctx, ctx.params["pid"])
    return {"reports": db.q("SELECT id,title,analysis_id,repair_id,created_at FROM reports WHERE project_id=? ORDER BY id DESC", (p["id"],))}


def _report_of(ctx: Ctx, rid: int) -> dict:
    r = db.one("SELECT * FROM reports WHERE id=?", (rid,))
    if not r:
        raise ApiError(404, "Report not found.")
    project_of(ctx, r["project_id"])
    return r


@route("/api/reports/{rid:int}")
def get_report(ctx: Ctx):
    r = _report_of(ctx, ctx.params["rid"])
    return {"report": {"id": r["id"], "title": r["title"], "created_at": r["created_at"], "markdown": r["content_md"], "data": db.jloads(r["content_json"], {})}}


@route("/api/reports/{rid:int}/download")
def download_report(ctx: Ctx):
    r = _report_of(ctx, ctx.params["rid"])
    fmt = ctx.query.get("format", "md")
    name = f"evoxis-report-{r['id']}"
    audit.log("report.download", ctx.user, "report", r["id"], fmt, ctx.ip)
    if fmt == "json":
        return Response(r["content_json"], media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{name}.json"'})
    if fmt == "html":
        return Response(reports.to_html(r["content_md"], r["title"]), media_type="text/html", headers={"Content-Disposition": f'attachment; filename="{name}.html"'})
    return Response(r["content_md"], media_type="text/markdown", headers={"Content-Disposition": f'attachment; filename="{name}.md"'})


# ------------------------------------------------------------------ overview
@route("/api/overview")
def overview(ctx: Ctx):
    assert ctx.user
    uid = ctx.user["id"]
    pids = [r["id"] for r in db.q("SELECT id FROM projects WHERE owner_id=?", (uid,))]
    out: dict = {"empty": not pids, "projects": len(pids)}
    latest = []
    for pid in pids:
        a = db.one("SELECT id,summary_json FROM analysis_sessions WHERE project_id=? AND status='completed' ORDER BY id DESC LIMIT 1", (pid,))
        if a:
            latest.append(a)
    sev = {s: 0 for s in kb.SEVERITIES}
    open_issues = upgrades = 0
    for a in latest:
        for r in db.q("SELECT severity,category,COUNT(*) c FROM issues WHERE analysis_id=? AND status='open' GROUP BY severity,category", (a["id"],)):
            sev[r["severity"]] += r["c"]
            open_issues += r["c"]
            if r["category"] == kb.CAT_UPGRADE:
                upgrades += r["c"]
    marks = ",".join("?" for _ in pids) or "NULL"
    out.update(
        analyses=db.one(f"SELECT COUNT(*) c FROM analysis_sessions WHERE project_id IN ({marks}) AND progress NOT LIKE 'verification%'", pids)["c"],  # type: ignore[index]  # noqa: S608
        open_issues=open_issues, critical_findings=sev["Critical"], by_severity=sev, upgrade_suggestions=upgrades,
        verification_passed=db.one(f"SELECT COUNT(*) c FROM repair_attempts WHERE project_id IN ({marks}) AND verification_status='Passed'", pids)["c"],  # type: ignore[index]  # noqa: S608
        verification_failed=db.one(f"SELECT COUNT(*) c FROM repair_attempts WHERE project_id IN ({marks}) AND verification_status='Failed'", pids)["c"],  # type: ignore[index]  # noqa: S608
        trend=[{"id": r["id"], "total": db.jloads(r["summary_json"], {}).get("total_issues", 0), "ts": r["finished_at"]} for r in db.q(
            f"SELECT id,summary_json,finished_at FROM analysis_sessions WHERE project_id IN ({marks}) AND status='completed' AND progress NOT LIKE 'verification%' ORDER BY id DESC LIMIT 12", pids)][::-1],  # noqa: S608
        recent_repairs=db.q(f"SELECT id,project_id,scope,status,verification_status,created_at FROM repair_attempts WHERE project_id IN ({marks}) ORDER BY id DESC LIMIT 5", pids),  # noqa: S608
        recent_activity=db.q("SELECT ts,action,entity,entity_id,detail FROM audit_logs WHERE user_id=? ORDER BY id DESC LIMIT 10", (uid,)),
    )
    svc = db.q("SELECT id,state,enabled FROM services WHERE owner_id=?", (uid,))
    sids = [s["id"] for s in svc]
    sm = ",".join("?" for _ in sids) or "NULL"
    out.update(connected_services=len(svc), healthy_services=sum(1 for s in svc if s["state"] == "HEALTHY"),
               recent_anomalies=db.q(f"SELECT a.id,a.ts,a.cause,a.resolved,s.name service FROM anomalies a JOIN services s ON s.id=a.service_id WHERE a.service_id IN ({sm}) ORDER BY a.id DESC LIMIT 5", sids))  # noqa: S608
    return out
