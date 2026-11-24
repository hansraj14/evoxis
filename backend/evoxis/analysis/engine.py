"""Static-analysis engine: Python AST + Ruff + Bandit(or built-in rules) + Radon(or built-in metrics) + upgrade checks."""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Callable

from .. import db, fixers, projects
from . import builtin_security, complexity, knowledge as kb, upgrades

RUFF_SELECT = "E,F,W,B,UP,S,PLE"
RUFF_IGNORE = "E501,S101,UP015,W291,W293,E401"
ProgressFn = Callable[[str], None]


# ------------------------------------------------------------------ tool discovery
def ruff_cmd() -> list[str] | None:
    exe = shutil.which("ruff")
    if exe:
        return [exe]
    try:
        import ruff  # type: ignore  # noqa: F401
        return [sys.executable, "-m", "ruff"]
    except Exception:  # noqa: BLE001
        return None


def tool_version(cmd: list[str]) -> str:
    try:
        out = subprocess.run([*cmd, "--version"], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
        return out.stdout.strip() or out.stderr.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def bandit_available() -> str | None:
    try:
        r = subprocess.run([sys.executable, "-m", "bandit", "--version"], capture_output=True, text=True,  # noqa: S603
                           timeout=15, check=False)
        if r.returncode == 0:
            return (r.stdout or r.stderr).strip().splitlines()[0]
    except Exception:  # noqa: BLE001
        pass
    return None


def tools_status() -> list[dict]:
    rc = ruff_cmd()
    bv = bandit_available()
    rv = complexity.radon_version()
    return [
        {"name": "python-ast", "role": "Syntax / structure parsing", "available": True, "version": sys.version.split()[0],
         "note": "Python standard library"},
        {"name": "ruff", "role": "Linting and code quality (incl. flake8-bandit S rules, pyupgrade UP rules)",
         "available": bool(rc), "version": tool_version(rc) if rc else None,
         "note": "" if rc else "Ruff is not installed (pip install ruff)."},
        {"name": "bandit", "role": "Security weakness detection", "available": bool(bv), "version": bv,
         "note": "" if bv else "Bandit is not installed; EVOXIS built-in security rules + Ruff S rules are used instead (pip install bandit)."},
        {"name": "radon", "role": "Complexity / maintainability", "available": bool(rv), "version": rv,
         "note": "" if rv else "Radon is not installed; EVOXIS built-in AST complexity metrics are used instead (pip install radon)."},
        {"name": "evoxis-security-rules", "role": "Built-in AST security rules (not Bandit)", "available": True,
         "version": "1.0", "note": "Always runs; supplements Bandit/Ruff."},
        {"name": "pypi-upgrade-check", "role": "Dependency upgrade suggestions", "available": True, "version": None,
         "note": "Needs outbound access to pypi.org."},
    ]


# ------------------------------------------------------------------ helpers
def snippet_for(lines: list[str], line: int | None, end_line: int | None = None, context: int = 2) -> str:
    if not line or not lines:
        return ""
    end = end_line or line
    start = max(1, line - context)
    stop = min(len(lines), end + context)
    out = []
    for n in range(start, stop + 1):
        mark = ">" if line <= n <= end else " "
        out.append(f"{mark} {n:>4} | {lines[n - 1].rstrip()}")
    return "\n".join(out)


def _issue(file: str | None, line: int | None, *, category: str, severity: str, title: str, tool: str,
           rule_id: str, confirmed: bool = True, end_line: int | None = None, col: int | None = None,
           fixable: bool = False, message: str = "") -> dict:
    expl, impact, sugg = kb.lookup(rule_id, message or title)
    return {"file": file, "line": line, "end_line": end_line, "col": col, "category": category,
            "severity": severity, "title": title, "tool": tool, "rule_id": rule_id, "confirmed": confirmed,
            "fixable": fixable, "explanation": expl, "impact": impact, "suggestion": sugg, "snippet": ""}


def _run_ruff(cmd: list[str], cwd: str, files: list[str]) -> list[dict]:
    args = [*cmd, "check", "--isolated", "--no-cache", "--output-format", "json", "--select", RUFF_SELECT,
            "--ignore", RUFF_IGNORE, "--line-length", "100", "--target-version", "py39", *files]
    proc = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=120, check=False)  # noqa: S603
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"ruff failed: {proc.stderr.strip()[:300]}")
    try:
        return json.loads(proc.stdout or "[]")
    except ValueError as exc:
        raise RuntimeError("ruff produced unreadable output") from exc


def _run_bandit(cwd: str, files: list[str]) -> list[dict]:
    proc = subprocess.run([sys.executable, "-m", "bandit", "-q", "-f", "json", *files], cwd=cwd,  # noqa: S603
                          capture_output=True, text=True, timeout=180, check=False)
    data = json.loads(proc.stdout or "{}")
    return data.get("results", [])


# ------------------------------------------------------------------ main entry
def analyze_version(project_id: int, version_id: int, analysis_id: int, progress: ProgressFn | None = None) -> dict:
    t0 = time.time()
    say = progress or (lambda _m: None)
    v = projects.get_version(version_id)
    if not v:
        raise ValueError("version not found")
    base = projects.version_dir(project_id, v["number"])
    files = projects.list_files(version_id)
    py_files = [f["path"] for f in files if f["path"].endswith(".py")]
    sources: dict[str, str] = {}
    for p in py_files:
        sources[p] = projects.decode((base / p).read_bytes())

    tools: list[dict] = [dict(t, ran=False) for t in tools_status()]
    tool = {t["name"]: t for t in tools}
    issues: list[dict] = []
    trees: dict[str, ast.AST] = {}
    files_ok = 0

    # 1. AST ----------------------------------------------------------------
    say("Parsing Python sources (AST)")
    tool["python-ast"]["ran"] = True
    for p, src in sources.items():
        try:
            trees[p] = ast.parse(src, filename=p)
            files_ok += 1
        except SyntaxError as exc:
            lines = src.splitlines()
            msg = f"{exc.msg}"
            iss = _issue(p, exc.lineno, category=kb.CAT_SYNTAX, severity="Critical", tool="python-ast",
                         rule_id="SYNTAX", title=f"Syntax error: {msg}", col=exc.offset, message=msg)
            iss["snippet"] = snippet_for(lines, exc.lineno)
            issues.append(iss)
        except (ValueError, RecursionError) as exc:  # null bytes, absurd nesting
            issues.append(_issue(p, 1, category=kb.CAT_SYNTAX, severity="High", tool="python-ast", rule_id="SYNTAX",
                                 title=f"File could not be parsed: {exc}"))
    valid = [p for p in py_files if p in trees]

    # 2. Ruff ---------------------------------------------------------------
    rc = ruff_cmd()
    if rc and valid:
        say("Running Ruff")
        try:
            for r in _run_ruff(rc, str(base), valid):
                code = r.get("code") or ""
                if not re.fullmatch(r"[A-Z]+\d+", code):
                    continue
                rel = os.path.relpath(r["filename"], str(base)).replace(os.sep, "/")
                if code.startswith("S") and projects.is_test_path(rel):
                    continue
                fix = r.get("fix") or {}
                sev = kb.ruff_severity(code)
                iss = _issue(rel, r["location"]["row"], category=kb.ruff_category(code), severity=sev,
                             title=r.get("message", code), tool="ruff", rule_id=code, col=r["location"]["column"],
                             end_line=(r.get("end_location") or {}).get("row"),
                             fixable=(fix.get("applicability") == "safe"), message=r.get("message", ""))
                issues.append(iss)
            tool["ruff"]["ran"] = True
        except Exception as exc:  # noqa: BLE001
            tool["ruff"]["note"] = f"Ruff failed: {exc}"
            tool["ruff"]["available"] = False
    elif not rc:
        tool["ruff"]["note"] = "Ruff is not installed; no lint results."

    # 3. Security: Bandit (real) when installed + built-in rules --------------
    say("Running security checks")
    if tool["bandit"]["available"] and valid:
        try:
            for r in _run_bandit(str(base), valid):
                rel = os.path.relpath(r["filename"], str(base)).replace(os.sep, "/")
                if projects.is_test_path(rel):
                    continue
                sev = {"HIGH": "High", "MEDIUM": "Medium", "LOW": "Low"}.get(r.get("issue_severity", "LOW"), "Low")
                issues.append(_issue(rel, r["line_number"], category=kb.CAT_SECURITY, severity=sev, tool="bandit",
                                     rule_id=r["test_id"], title=r["issue_text"], message=r["issue_text"]))
            tool["bandit"]["ran"] = True
        except Exception as exc:  # noqa: BLE001
            tool["bandit"]["note"] = f"Bandit failed: {exc}"
    tool["evoxis-security-rules"]["ran"] = True
    for p, tree in trees.items():
        if projects.is_test_path(p):
            continue
        for f in builtin_security.scan(tree):
            issues.append(_issue(p, f["line"], category=kb.CAT_SECURITY, severity=f["severity"], tool="evoxis-security-rules",
                                 rule_id=f["rule_id"], title=f["title"], end_line=f["end_line"], col=f["col"],
                                 fixable=f["fixable"]))

    # 4. Complexity / maintainability -----------------------------------------
    say("Measuring complexity and maintainability")
    cx_files: list[dict] = []
    engine_name = "radon" if tool["radon"]["available"] else "evoxis-ast"
    for p, tree in trees.items():
        m = complexity.analyze_file(sources[p], tree)
        cx_files.append({"file": p, "mi": round(m["mi"], 1), "mi_rank": complexity.mi_rank(m["mi"]),
                         "loc": m["loc"], "functions": m["functions"]})
        for fn in m["functions"]:
            if fn["cc"] > 10:
                sev = "High" if fn["cc"] > 30 else ("Medium" if fn["cc"] > 20 else "Low")
                issues.append(_issue(p, fn["line"], category=kb.CAT_COMPLEXITY, severity=sev,
                                     title=f"Function `{fn['name']}` has cyclomatic complexity {fn['cc']} (rank {fn['rank']})",
                                     tool=m["engine"], rule_id="CC", end_line=fn["end_line"]))
        if m["mi"] < 20 and m["loc"] > 30:
            issues.append(_issue(p, 1, category=kb.CAT_MAINT, severity="Medium" if m["mi"] >= 10 else "High",
                                 title=f"Low maintainability index {m['mi']:.1f} (rank {complexity.mi_rank(m['mi'])})",
                                 tool=m["engine"], rule_id="MI"))
    tool["radon"]["ran"] = engine_name == "radon"
    tool["radon"]["note"] = tool["radon"]["note"] or "Real Radon used."
    tool["evoxis-ast-complexity"] = {"name": "evoxis-ast-complexity", "role": "Built-in complexity metrics (Radon-compatible ranks)",
                                      "available": True, "ran": engine_name == "evoxis-ast", "version": "1.0",
                                      "note": "Used because Radon is not installed." if engine_name == "evoxis-ast" else "Not needed."}
    tools.append(tool["evoxis-ast-complexity"])

    # 5. Upgrade suggestions ---------------------------------------------------
    say("Checking dependencies for upgrades")
    reqs = {f["path"]: projects.decode((base / f["path"]).read_bytes()) for f in files
            if re.match(r"requirements.*\.txt$", f["path"].split("/")[-1])}
    dep_findings, dep_status = upgrades.check(reqs)
    tool["pypi-upgrade-check"].update(dep_status)
    for d in dep_findings:
        issues.append(_issue(d["file"], d["line"], category=kb.CAT_UPGRADE, severity=d["severity"], title=d["title"],
                             tool="pypi-upgrade-check", rule_id=d["rule_id"], fixable=False))
        issues[-1]["snippet"] = d["snippet"]
    # project-level modernisation hints that come from real facts about the project
    val = db.jloads(v.get("validation_json"), {})
    if val.get("python_files") and not val.get("test_files"):
        issues.append(_issue(None, None, category=kb.CAT_UPGRADE, severity="Low", tool="evoxis-project-checks",
                             rule_id="UPGRADE", title="No automated tests found in the project; add pytest tests",
                             message="Projects without tests cannot be verified automatically."))
        issues[-1]["suggestion"] = "Add a `tests/` directory with pytest tests. EVOXIS can generate starter tests during repair."
        issues[-1]["explanation"] = "No test files were detected, so EVOXIS can only verify repairs with static checks and generated characterization tests."
        issues[-1]["impact"] = "Regressions introduced by changes cannot be detected reliably."
    if val.get("python_files") and not any(re.match(r"(requirements.*\.txt|pyproject\.toml|setup\.py|Pipfile)$", f["path"].split("/")[-1]) for f in files):
        issues.append(_issue(None, None, category=kb.CAT_UPGRADE, severity="Low", tool="evoxis-project-checks",
                             rule_id="DEP-UNPINNED", title="No dependency manifest (requirements.txt / pyproject.toml) found",
                             message="Dependencies are not declared."))

    # 6. Merge / de-duplicate / snippets ----------------------------------------
    say("Consolidating findings")
    deduped: dict[tuple, dict] = {}
    for iss in issues:
        key = (iss["file"], iss["line"], iss["category"] if iss["category"] == kb.CAT_SECURITY else iss["rule_id"])
        cur = deduped.get(key)
        if cur is None or kb.SEV_RANK[iss["severity"]] < kb.SEV_RANK[cur["severity"]]:
            deduped[key] = iss
    final = list(deduped.values())
    for iss in final:
        iss["fixable"] = bool(iss["fixable"] or iss["rule_id"] in fixers.RULE_TO_FIXER
                            or (iss["tool"] == "ruff" and iss["rule_id"] in {"E711", "E712", "B006"}))
    lines_cache = {p: s.splitlines() for p, s in sources.items()}
    for iss in final:
        if not iss["snippet"] and iss["file"] in lines_cache:
            iss["snippet"] = snippet_for(lines_cache[iss["file"]], iss["line"], iss["end_line"])
    final.sort(key=lambda i: (kb.SEV_RANK[i["severity"]], i["file"] or "", i["line"] or 0))
    for iss in final:
        db.insert("issues", analysis_id=analysis_id, project_id=project_id, file=iss["file"], line=iss["line"],
                  end_line=iss["end_line"], col=iss["col"], category=iss["category"], severity=iss["severity"],
                  title=iss["title"][:500], tool=iss["tool"], rule_id=iss["rule_id"], confirmed=int(iss["confirmed"]),
                  snippet=iss["snippet"], explanation=iss["explanation"], impact=iss["impact"],
                  suggestion=iss["suggestion"], fixable=int(iss["fixable"]), status="open")

    # 7. Summary ------------------------------------------------------------------
    by_sev = {s: 0 for s in kb.SEVERITIES}
    by_cat: dict[str, int] = {}
    for iss in final:
        by_sev[iss["severity"]] += 1
        by_cat[iss["category"]] = by_cat.get(iss["category"], 0) + 1
    all_fns = [(f["cc"], f["name"], c["file"]) for c in cx_files for f in c["functions"]]
    summary = {
        "total_issues": len(final), "by_severity": by_sev, "by_category": by_cat,
        "security_findings": by_cat.get(kb.CAT_SECURITY, 0),
        "files_total": len(files), "python_files": len(py_files), "files_ok": files_ok,
        "complexity": {
            "engine": engine_name, "functions_measured": len(all_fns),
            "average_cc": round(sum(a for a, _, _ in all_fns) / len(all_fns), 2) if all_fns else None,
            "max_cc": max(all_fns)[0] if all_fns else None,
            "max_cc_function": (lambda m: f"{m[2]}:{m[1]}")(max(all_fns)) if all_fns else None,
            "average_mi": round(sum(c["mi"] for c in cx_files) / len(cx_files), 1) if cx_files else None,
            "files": [{"file": c["file"], "mi": c["mi"], "mi_rank": c["mi_rank"], "loc": c["loc"],
                       "max_cc": max((f["cc"] for f in c["functions"]), default=0)} for c in cx_files],
        },
        "fixable": sum(1 for i in final if i["fixable"]),
        "unconfirmed_ai_observations": 0,
    }
    prev = db.one("SELECT id, summary_json FROM analysis_sessions WHERE project_id=? AND id<? AND status='completed' "
                  "ORDER BY id DESC LIMIT 1", (project_id, analysis_id))
    if prev:
        ps = db.jloads(prev["summary_json"], {})
        summary["comparison"] = {"previous_analysis_id": prev["id"], "previous_total": ps.get("total_issues"),
                                 "delta_total": len(final) - (ps.get("total_issues") or 0),
                                 "delta_by_severity": {s: by_sev[s] - (ps.get("by_severity", {}).get(s, 0)) for s in kb.SEVERITIES}}
    duration = int((time.time() - t0) * 1000)
    db.update("analysis_sessions", analysis_id, summary_json=json.dumps(summary), tools_json=json.dumps(tools),
              files_total=len(files), files_ok=files_ok, duration_ms=duration)
    return summary
