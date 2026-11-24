"""Report generation (D5). Reports distinguish confirmed tool findings, AI-generated text, proposed repairs and verified changes."""
from __future__ import annotations

import html
import json
import time

from . import ai, db, projects, sandbox
from .analysis import engine
from .analysis import knowledge as kb


def _ts(t: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(t)) if t else "-"


def build(project_id: int, analysis_id: int | None = None, repair_id: int | None = None) -> dict:
    project = db.one("SELECT * FROM projects WHERE id=?", (project_id,))
    if analysis_id:
        analysis = db.one("SELECT * FROM analysis_sessions WHERE id=? AND project_id=?", (analysis_id, project_id))
    else:
        analysis = db.one("SELECT * FROM analysis_sessions WHERE project_id=? AND status='completed' AND progress NOT LIKE 'verification%' "
                          "ORDER BY id DESC LIMIT 1", (project_id,))
    if not analysis:
        raise ValueError("Run an analysis before generating a report.")
    summary = db.jloads(analysis["summary_json"], {})
    tools = db.jloads(analysis["tools_json"], [])
    issues = db.q("SELECT * FROM issues WHERE analysis_id=? ORDER BY CASE severity WHEN 'Critical' THEN 0 WHEN 'High' THEN 1 "
                  "WHEN 'Medium' THEN 2 ELSE 3 END, file, line", (analysis["id"],))
    for i in issues:
        i["ai"] = db.jloads(i.pop("ai_json", None))
    repair = db.one("SELECT * FROM repair_attempts WHERE id=? AND project_id=?", (repair_id, project_id)) if repair_id else \
        db.one("SELECT * FROM repair_attempts WHERE project_id=? AND analysis_id=? ORDER BY id DESC LIMIT 1", (project_id, analysis["id"]))
    rep: dict = {"generated_at": db.now(), "project": {k: project[k] for k in ("id", "name", "description", "language", "source", "created_at")},
                 "analysis": {"id": analysis["id"], "version_id": analysis["version_id"], "status": analysis["status"],
                              "started_at": analysis["started_at"], "duration_ms": analysis["duration_ms"],
                              "files_total": analysis["files_total"], "files_ok": analysis["files_ok"]},
                 "summary": summary, "tools": tools, "issues": issues, "repair": None,
                 "limitations": ["EVOXIS never claims a project is error-free: only the checks listed under 'Tools executed' ran, "
                                 "and only the listed tests were executed.",
                                 "Findings from Ruff, Bandit, the AST parser and Radon/EVOXIS metrics are confirmed tool results. "
                                 "AI explanations (if any) are generated text and are labelled as such."]}
    for t in tools:
        if not t.get("ran"):
            rep["limitations"].append(f"{t['name']} did not run: {t.get('note') or 'unavailable'}")
    mode = sandbox.resolve_mode()
    rep["execution"] = {"mode": mode["mode"], "reason": mode["reason"]}
    if repair:
        steps = db.q("SELECT * FROM repair_steps WHERE repair_id=? ORDER BY attempt_no", (repair["id"],))
        for st in steps:
            st["checks"] = [c for v in db.q("SELECT checks_json FROM verification_records WHERE step_id=?", (st["id"],))
                            for c in db.jloads(v["checks_json"], [])]
        changes = db.q("SELECT path,diff,added,removed,reason FROM file_changes WHERE repair_id=? AND step_id="
                       "(SELECT id FROM repair_steps WHERE repair_id=? AND version_id=? LIMIT 1)",
                       (repair["id"], repair["id"], repair["final_version_id"]))
        execs = db.q("SELECT id,kind,mode,status,passed,failed,errors,skipped,duration_ms,command,output,note FROM test_executions "
                     "WHERE repair_id=? ORDER BY id", (repair["id"],))
        final_issues = []
        if repair["final_version_id"]:
            fa = db.one("SELECT id FROM analysis_sessions WHERE version_id=? AND progress LIKE 'verification%' ORDER BY id DESC LIMIT 1",
                        (repair["final_version_id"],))
            if fa:
                final_issues = db.q("SELECT severity,category,file,line,title,tool,rule_id FROM issues WHERE analysis_id=?", (fa["id"],))
        rep["repair"] = {"id": repair["id"], "scope": repair["scope"], "target": repair["target"], "status": repair["status"],
                         "verification_status": repair["verification_status"], "final_version_id": repair["final_version_id"],
                         "explanation": repair["explanation"], "attempts": steps, "modified_files": changes,
                         "test_executions": execs, "remaining_issues": final_issues, "max_attempts": repair["max_attempts"],
                         "ai_used": any(":" in (s.get("provider") or "") for s in steps)}
    prev = summary.get("comparison")
    rep["comparison"] = prev
    return rep


def to_markdown(r: dict) -> str:
    p, a, s = r["project"], r["analysis"], r["summary"]
    out = [f"# EVOXIS Report - {p['name']}", "", f"_Generated {_ts(r['generated_at'])}_", "",
           "## 1. Project details", f"- Name: **{p['name']}**", f"- Description: {p['description'] or '-'}",
           f"- Primary language: {p['language']}", f"- Source: {p['source']}", "",
           "## 2. Analysis", f"- Analysis #{a['id']} - status **{a['status']}** - started {_ts(a['started_at'])} - duration {a['duration_ms']} ms",
           f"- Files analysed: {a['files_total']} total, {s.get('python_files', 0)} Python, {a['files_ok']} parsed successfully",
           f"- Total findings: **{s.get('total_issues', 0)}** (security: {s.get('security_findings', 0)})", ""]
    out.append("| Severity | Count |\n|---|---|")
    out += [f"| {k} | {v} |" for k, v in s.get("by_severity", {}).items()]
    out += ["", "| Category | Count |\n|---|---|"] + [f"| {k} | {v} |" for k, v in s.get("by_category", {}).items()]
    cx = s.get("complexity") or {}
    if cx.get("functions_measured"):
        out += ["", f"Complexity ({cx['engine']}): {cx['functions_measured']} functions, average CC {cx['average_cc']}, "
                    f"max CC {cx['max_cc']} ({cx['max_cc_function']}), average maintainability index {cx['average_mi']}."]
    if r.get("comparison"):
        c = r["comparison"]
        out += ["", f"Compared with analysis #{c['previous_analysis_id']}: {c['delta_total']:+d} findings ({c['previous_total']} -> {c['previous_total'] + c['delta_total']})."]
    out += ["", "## 3. Tools executed"]
    for t in r["tools"]:
        out.append(f"- **{t['name']}** - {t['role']} - {'RAN' if t.get('ran') else 'did NOT run'}"
                   + (f" ({t['version']})" if t.get("version") else "") + (f" - {t['note']}" if t.get("note") else ""))
    out += ["", f"Test execution mode: **{r['execution']['mode']}**" + (f" - {r['execution']['reason']}" if r["execution"]["reason"] else ""),
            "", "## 4. Detected issues (confirmed tool findings)"]
    if not r["issues"]:
        out.append("No findings were reported by the tools that ran.")
    for i in r["issues"]:
        loc = f"{i['file']}:{i['line']}" if i["file"] and i["line"] else (i["file"] or "project")
        out += ["", f"### [{i['severity']}] {i['title']}", f"- Category: {i['category']} | Tool: {i['tool']} ({i['rule_id']}) | Location: `{loc}`",
                f"- Explanation (EVOXIS rule knowledge base): {i['explanation']}", f"- Possible impact: {i['impact']}",
                f"- Suggested correction: {i['suggestion']}"]
        if i.get("snippet"):
            out += ["```", i["snippet"], "```"]
        if i.get("ai"):
            ai_ = i["ai"]
            out += [f"- **AI-generated explanation** ({ai_.get('provider')}/{ai_.get('model')}, not a confirmed finding): {ai_.get('what')} "
                    f"Why: {ai_.get('why')} Fix: {ai_.get('fix')}"]
    rp = r.get("repair")
    out += ["", "## 5. Repair and verification"]
    if not rp:
        out.append("No repair has been requested for this analysis.")
    else:
        out += [f"- Repair #{rp['id']} - scope **{rp['scope']}**" + (f" ({rp['target']})" if rp['target'] else "") + f" - status {rp['status']}",
                f"- **Verification status: {rp['verification_status']}**",
                f"- AI used: {'yes (AI-generated changes are marked below)' if rp['ai_used'] else 'no - rule-based fixers only'}", "",
                "### Repair attempts (all attempts are shown, including failures)"]
        for st in rp["attempts"]:
            out += [f"**Attempt {st['attempt_no']} - {st['strategy']}** -> {st['verification_status']}", st["explanation"] or ""]
            for c in st["checks"]:
                out.append(f"  - [{c['status']}] {c['name']}: {c['detail']}")
            if st.get("failure_output"):
                out += ["  Failure output:", "```", st["failure_output"][:1500], "```"]
        out += ["", "### Modified files and diffs (final version)"]
        for c in rp["modified_files"]:
            out += [f"**{c['path']}** (+{c['added']} / -{c['removed']}) - {c['reason']}", "```diff", c["diff"] or "", "```"]
        out += ["", "### Test execution details"]
        for e in rp["test_executions"]:
            out.append(f"- {e['kind']} tests ({e['mode']}): **{e['status']}** - {e['passed']} passed, {e['failed']} failed, {e['errors']} errors, "
                       f"{e['skipped']} skipped, {e['duration_ms']} ms" + (f" - {e['note']}" if e.get("note") else ""))
        if not rp["test_executions"]:
            out.append("- No tests were executed (see execution mode above). Unexecuted tests are NOT reported as passed.")
        out += ["", "### Remaining known issues after repair"]
        out += [f"- [{i['severity']}] {i['file']}:{i['line']} {i['title']} ({i['tool']} {i['rule_id']})" for i in rp["remaining_issues"]] or \
            ["- Verification analysis not available."]
    out += ["", "## 6. Limitations"] + [f"- {x}" for x in r["limitations"]]
    return "\n".join(out) + "\n"


def to_html(md: str, title: str) -> str:
    body = html.escape(md)
    return (f"<!doctype html><meta charset='utf-8'><title>{html.escape(title)}</title>"
            "<style>body{font:14px/1.5 system-ui;max-width:960px;margin:32px auto;padding:0 16px;background:#0b1020;color:#e6ecff}"
            "pre{white-space:pre-wrap;word-wrap:break-word}</style><pre>" + body + "</pre>")


def create(project_id: int, user_id: int, analysis_id: int | None = None, repair_id: int | None = None) -> int:
    rep = build(project_id, analysis_id, repair_id)
    md = to_markdown(rep)
    title = f"{rep['project']['name']} - analysis #{rep['analysis']['id']}" + (f" + repair #{rep['repair']['id']}" if rep["repair"] else "")
    return db.insert("reports", project_id=project_id, analysis_id=rep["analysis"]["id"], repair_id=(rep["repair"] or {}).get("id"),
                     user_id=user_id, title=title, content_json=json.dumps(rep, default=str), content_md=md, created_at=db.now())
