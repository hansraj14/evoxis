"""Repair engine: rule-based + optional LLM repairs, test generation, verification and bounded refinement."""
from __future__ import annotations

import ast
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import ai, audit, config, db, fixers, projects, sandbox, testgen
from .analysis import engine
from .analysis import knowledge as kb
from .security import safe_join

UNSAFE_OK = {"E711", "E712", "B006"}  # ruff rules whose "unsafe" fix is the standard, well-understood rewrite
GENERATED_DIR = "tests/evoxis_generated/"
STATUS_RANK = {"Passed": 4, "Partially Verified": 3, "Needs Review": 2, "Failed": 1, "Pending": 0}


# --------------------------------------------------------------------------- helpers
def _diff(path: str, before: str, after: str) -> tuple[str, int, int]:
    d = list(difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{path}", f"b/{path}", lineterm="", n=3))
    added = sum(1 for ln in d if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in d if ln.startswith("-") and not ln.startswith("---"))
    return "\n".join(d), added, removed


def _ruff_fix(files: dict[str, bytes], paths: list[str], codes: set[str]) -> dict[str, bytes]:
    cmd = engine.ruff_cmd()
    if not cmd or not paths or not codes:
        return {}
    tmp = tempfile.mkdtemp(prefix="evoxis-fix-")
    try:
        root = Path(tmp)
        for p in paths:
            t = safe_join(root, p)
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_bytes(files[p])
        common = [*cmd, "check", "--isolated", "--no-cache", "--fix", "--target-version", "py39", "--line-length", "100"]
        safe_codes = sorted(codes)
        subprocess.run([*common, "--select", ",".join(safe_codes), *paths], cwd=tmp, capture_output=True,  # noqa: S603
                       timeout=120, check=False)
        unsafe = sorted(codes & UNSAFE_OK)
        if unsafe:
            subprocess.run([*common, "--unsafe-fixes", "--select", ",".join(unsafe), *paths], cwd=tmp,  # noqa: S603
                           capture_output=True, timeout=120, check=False)
        return {p: safe_join(root, p).read_bytes() for p in paths}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _select_issues(repair: dict) -> list[dict]:
    ids = db.jloads(repair["issue_ids_json"], [])
    if repair["scope"] == "issue":
        rows = [db.one("SELECT * FROM issues WHERE id=? AND project_id=?", (i, repair["project_id"])) for i in ids]
        return [r for r in rows if r]
    rows = db.q("SELECT * FROM issues WHERE analysis_id=? AND status='open'", (repair["analysis_id"],))
    if repair["scope"] == "file":
        rows = [r for r in rows if r["file"] == repair["target"]]
    return [r for r in rows if r["file"] and r["file"].endswith(".py")
            and (r["category"] != kb.CAT_UPGRADE or r["tool"] == "ruff")]


def create_repair(project_id: int, user: dict, base_version_id: int, analysis_id: int, scope: str,
                  target: str | None, issue_ids: list[int], max_attempts: int) -> int:
    rid = db.insert("repair_attempts", project_id=project_id, user_id=user["id"], base_version_id=base_version_id,
                    analysis_id=analysis_id, scope=scope, target=target, issue_ids_json=json.dumps(issue_ids),
                    max_attempts=max_attempts, status="queued", verification_status="Pending", created_at=db.now())
    audit.log("repair.requested", user, "repair", rid, f"scope={scope} target={target} issues={issue_ids}")
    return rid


# --------------------------------------------------------------------------- one repair attempt
def _apply_attempt(base_files: dict[str, bytes], issues: list[dict], excluded: set[tuple], previous: dict[str, bytes] | None,
                   failure: str | None, use_llm: bool) -> tuple[dict[str, bytes], list[dict], str, str]:
    """Return (new_files, changes, explanation, provider_label)."""
    files = dict(base_files)
    changes: list[dict] = []
    notes: list[str] = []
    provider_label = "rule-based"
    by_file: dict[str, list[dict]] = {}
    for iss in issues:
        by_file.setdefault(iss["file"], []).append(iss)

    for path, file_issues in by_file.items():
        original = projects.decode(files[path])
        src = original
        fixer_keys = {fixers.RULE_TO_FIXER[i["rule_id"]] for i in file_issues if i["rule_id"] in fixers.RULE_TO_FIXER
                      and (path, fixers.RULE_TO_FIXER[i["rule_id"]]) not in excluded}
        applied: list[dict] = []
        if fixer_keys:
            src, applied = fixers.apply_fixes(src, fixer_keys)
        ruff_codes = {i["rule_id"] for i in file_issues if i["tool"] == "ruff" and i["rule_id"] not in fixers.RULE_TO_FIXER
                      and (i["fixable"] or i["rule_id"] in UNSAFE_OK)}
        if ruff_codes:
            fixed = _ruff_fix({**files, path: src.encode()}, [path], ruff_codes)
            if path in fixed and fixed[path].decode("utf-8", "replace") != src:
                src = fixed[path].decode("utf-8", "replace")
                applied.append({"fixer": "ruff", "line": None,
                                "description": "Applied Ruff automatic fixes for: " + ", ".join(sorted(ruff_codes))})
        for a in applied:
            changes.append({"path": path, **a, "source": "rule-based"})
        # LLM for anything the deterministic fixers cannot handle (or when refining after a failure)
        handled = fixer_keys | ruff_codes
        remaining = [i for i in file_issues if i["rule_id"] not in fixers.RULE_TO_FIXER and i["rule_id"] not in handled]
        if excluded and not use_llm:
            remaining = []
        if use_llm and (remaining or failure) and ai.provider():
            try:
                res = ai.improve_file(path, src, remaining or file_issues, context=_context(files), failure=failure)
                if res["code"].strip() and res["code"] != src:
                    src = res["code"]
                    provider_label = f"{res['provider']}:{res['model']}"
                    changes.append({"path": path, "fixer": "llm", "line": None, "source": "ai-generated",
                                    "description": "AI-generated repair: " + (res["explanation"] or "see diff")[:500]})
                    notes.append(res["explanation"])
            except Exception as exc:  # noqa: BLE001 - AI failures must never break the deterministic path
                notes.append(f"AI repair unavailable for {path}: {exc}")
        if src != original:
            files[path] = src.encode("utf-8")
    explanation = "\n".join(f"- {c['path']}" + (f":{c['line']}" if c.get("line") else "") + f" - {c['description']}" +
                            (" (AI-generated, unverified until tests pass)" if c["source"] == "ai-generated" else "")
                            for c in changes) or "No automatic fix is available for the selected issues."
    if notes:
        explanation += "\n\nNotes:\n" + "\n".join(f"- {n}" for n in notes if n)
    return files, changes, explanation, provider_label


def _context(files: dict[str, bytes]) -> str:
    return "Project files: " + ", ".join(sorted(files)[:60])


def _add_generated_tests(base_files: dict[str, bytes], new_files: dict[str, bytes], changed: list[str]) -> dict[str, bytes]:
    out = dict(new_files)
    for path in changed:
        if not path.endswith(".py") or projects.is_test_path(path):
            continue
        orig = projects.decode(base_files[path])
        imp = projects.decode(new_files[path])
        res = testgen.characterization_test(path, orig, imp)
        if res:
            out[res[0]] = res[1].encode()
        if ai.provider():
            try:
                code = ai.generate_tests(path, orig, imp)
                slug = re.sub(r"\W+", "_", path[:-3])
                out[f"{GENERATED_DIR}test_ai_{slug}.py"] = code.encode()
            except Exception:  # noqa: BLE001 - optional enhancement
                pass
    return out


def _record_execution(project_id: int, repair_id: int, step_id: int, version_id: int, kind: str, res: dict) -> int:
    return db.insert("test_executions", project_id=project_id, version_id=version_id, repair_id=repair_id, step_id=step_id,
                     kind=kind, mode=res.get("mode"), command=res.get("command"), status=res.get("status", "error"),
                     exit_code=res.get("exit_code"), passed=res.get("passed", 0), failed=res.get("failed", 0),
                     errors=res.get("errors", 0), skipped=res.get("skipped", 0), output=res.get("output", ""),
                     duration_ms=res.get("duration_ms", 0), created_at=db.now(), note=res.get("note", ""))


def _issue_key_counts(rows: list[dict]) -> dict[tuple, int]:
    out: dict[tuple, int] = {}
    for r in rows:
        k = (r["file"], r["rule_id"])
        out[k] = out.get(k, 0) + 1
    return out


def verify(repair: dict, step_id: int, version_id: int, base_files: dict[str, bytes], new_files: dict[str, bytes],
           target_issues: list[dict], base_exec: dict, user: dict | None) -> dict:
    """Run every configured check and derive a status ONLY from their real results."""
    checks: list[dict] = []
    failure_parts: list[str] = []
    pid = repair["project_id"]

    # 1. syntax
    syntax_errors, preexisting = [], []
    for p, c in new_files.items():
        if p.endswith(".py"):
            try:
                ast.parse(projects.decode(c))
            except SyntaxError as exc:
                was_broken = p in base_files and c == base_files[p]
                (preexisting if was_broken else syntax_errors).append(f"{p}:{exc.lineno}: {exc.msg}")
    checks.append({"name": "Python syntax (AST)", "status": "failed" if syntax_errors else "passed",
                   "detail": "; ".join(syntax_errors) or ("No new syntax errors." + (f" Pre-existing, unchanged: {'; '.join(preexisting)}" if preexisting else " All Python files parse."))})
    if syntax_errors:
        failure_parts.append("Syntax errors introduced:\n" + "\n".join(syntax_errors))

    # 2. static re-analysis of the improved version
    aid = db.insert("analysis_sessions", project_id=pid, version_id=version_id, user_id=(user or {}).get("id"),
                    status="running", progress="verification re-analysis", started_at=db.now())
    try:
        engine.analyze_version(pid, version_id, aid)
        db.update("analysis_sessions", aid, status="completed", finished_at=db.now())
    except Exception as exc:  # noqa: BLE001
        db.update("analysis_sessions", aid, status="failed", error=str(exc), finished_at=db.now())
    after = db.q("SELECT * FROM issues WHERE analysis_id=?", (aid,))
    before = db.q("SELECT * FROM issues WHERE analysis_id=?", (repair["analysis_id"],))
    tgt = _issue_key_counts(target_issues)
    aft = _issue_key_counts(after)
    resolved = sum(max(0, n - aft.get(k, 0)) for k, n in tgt.items())
    bef_all = _issue_key_counts(before)
    new_severe, seen = [], set()
    for r in after:
        key = (r["file"], r["rule_id"])
        if r["severity"] in ("Critical", "High") and aft.get(key, 0) > bef_all.get(key, 0) and key not in seen:
            seen.add(key)
            new_severe.append(r)
    checks.append({"name": "Static re-analysis", "status": "failed" if new_severe else "passed",
                   "detail": f"{resolved} of {sum(tgt.values())} targeted finding(s) resolved; {len(after)} finding(s) remain "
                             f"(was {len(before)}); {len(new_severe)} new High/Critical finding(s).",
                   "analysis_id": aid, "resolved": resolved, "remaining": len(after)})
    if new_severe:
        failure_parts.append("New High/Critical findings introduced:\n" + "\n".join(
            f"{r['file']}:{r['line']} {r['rule_id']} {r['title']}" for r in new_severe))

    # 3. project's existing tests
    existing_files = {p: c for p, c in new_files.items() if not p.startswith(GENERATED_DIR)}
    has_tests = any(projects.is_test_path(p) and p.endswith(".py") for p in existing_files)
    ex_res: dict = {"status": "no_tests", "note": "The project has no test files."}
    regression = False
    if has_tests:
        ex_res = sandbox.run_pytest(existing_files)
        _record_execution(pid, repair["id"], step_id, version_id, "existing", ex_res)
        if ex_res["status"] == "disabled":
            checks.append({"name": "Project tests (pytest)", "status": "not_run", "detail": ex_res.get("note") or "Execution disabled."})
        else:
            base_bad = (base_exec.get("failed", 0) + base_exec.get("errors", 0)) if base_exec.get("status") not in (None, "disabled") else 0
            new_bad = ex_res.get("failed", 0) + ex_res.get("errors", 0)
            newly_failing = sorted(set(ex_res.get("failed_ids", [])) - set(base_exec.get("failed_ids", [])))
            fixed_tests = sorted(set(base_exec.get("failed_ids", [])) - set(ex_res.get("failed_ids", [])))
            regression = ex_res["status"] in ("failed",) and bool(newly_failing or (not ex_res.get("failed_ids") and new_bad > base_bad))
            st = "passed" if ex_res["status"] == "passed" else ("failed" if regression else "needs_review")
            checks.append({"name": "Project tests (pytest)", "status": st,
                           "detail": f"{ex_res['passed']} passed, {ex_res['failed']} failed, {ex_res['errors']} errors, "
                                     f"{ex_res['skipped']} skipped ({ex_res['mode']} mode, exit code {ex_res['exit_code']}); "
                                     f"baseline had {base_bad} failing; {len(fixed_tests)} previously failing test(s) now pass; "
                                     f"{len(newly_failing)} newly failing."})
            if regression:
                failure_parts.append("Existing tests regressed:\n" + ex_res["output"][-3500:])
    else:
        checks.append({"name": "Project tests (pytest)", "status": "not_run", "detail": "No project test files to execute."})

    # 4. EVOXIS-generated tests
    gen_paths = [p for p in new_files if p.startswith(GENERATED_DIR)]
    gen_res: dict = {"status": "none"}
    if gen_paths:
        gen_res = sandbox.run_pytest(new_files, targets=[GENERATED_DIR.rstrip("/")])
        _record_execution(pid, repair["id"], step_id, version_id, "generated", gen_res)
        if gen_res["status"] == "disabled":
            checks.append({"name": "Generated tests (pytest)", "status": "not_run", "detail": gen_res.get("note") or "Execution disabled."})
        else:
            checks.append({"name": "Generated tests (pytest)", "status": "passed" if gen_res["status"] == "passed" else "needs_review",
                           "detail": f"{gen_res['passed']} passed, {gen_res['failed']} failed, {gen_res['errors']} errors, "
                                     f"{gen_res['skipped']} skipped ({gen_res['mode']} mode)."})
    else:
        checks.append({"name": "Generated tests (pytest)", "status": "not_run", "detail": "No generated tests for this change."})

    # ---- status decision (only real results matter) ----
    executed_existing = has_tests and ex_res["status"] in ("passed", "failed")
    gen_ok = gen_res["status"] == "passed"
    gen_ran = gen_res["status"] in ("passed", "failed")
    if syntax_errors or new_severe or regression:
        status = "Failed"
    elif resolved == 0 and sum(tgt.values()) > 0:
        status = "Needs Review"
        checks.append({"name": "Effect of repair", "status": "needs_review", "detail": "None of the targeted findings was resolved by this attempt."})
    elif executed_existing and ex_res["status"] == "passed":
        status = "Passed" if (gen_ok or not gen_ran) else "Needs Review"
    elif executed_existing and ex_res["status"] == "failed":
        status = "Needs Review"  # pre-existing failures, no regression
    elif ex_res["status"] in ("timeout", "error"):
        status = "Needs Review"
    else:
        status = "Partially Verified" if (gen_ok or ex_res["status"] == "disabled" or gen_res["status"] == "disabled"
                                          or not has_tests) else "Needs Review"
    if status == "Partially Verified":
        why = ("test execution is disabled on this server" if "disabled" in (ex_res["status"], gen_res["status"])
               else "the project has no tests of its own; only static checks and EVOXIS-generated tests ran")
        checks.append({"name": "Verification limits", "status": "info", "detail": f"Partially verified: {why}."})
    db.insert("verification_records", repair_id=repair["id"], step_id=step_id, status=status,
              checks_json=json.dumps(checks), created_at=db.now())
    return {"status": status, "checks": checks, "failure": "\n\n".join(failure_parts), "resolved": resolved}


def _implicated(failure: str, changes: list[dict]) -> set[tuple]:
    """Which (path, fixer) changes does the failure output point at? Symbol (function/variable) matches win."""
    by_symbol = set()
    for c in changes:
        sym = c.get("symbol")
        if sym and sym != "<module>" and re.search(r"(?<![A-Za-z0-9])" + re.escape(sym) + r"(?![A-Za-z0-9])", failure):
            by_symbol.add((c["path"], c["fixer"]))
    if by_symbol:
        return by_symbol
    return {(c["path"], c["fixer"]) for c in changes if c["fixer"] in fixers.FIXER_DESCRIPTIONS
            and re.search(r"(?<![A-Za-z0-9/_.-])" + re.escape(c["path"]) + r":\d+", failure)}


# --------------------------------------------------------------------------- orchestration
def run_repair(repair_id: int) -> None:
    repair = db.one("SELECT * FROM repair_attempts WHERE id=?", (repair_id,))
    if not repair:
        return
    user = db.one("SELECT id,email,role FROM users WHERE id=?", (repair["user_id"],))
    pid = repair["project_id"]
    try:
        db.update("repair_attempts", repair_id, status="running")
        issues = _select_issues(repair)
        base_files = projects.read_version_files(repair["base_version_id"])
        if not issues:
            db.update("repair_attempts", repair_id, status="completed", verification_status="Needs Review",
                      explanation="No repairable findings were selected.", finished_at=db.now())
            return
        base_exec = sandbox.run_pytest({p: c for p, c in base_files.items()}) if any(
            projects.is_test_path(p) for p in base_files) else {"status": "no_tests"}
        if base_exec.get("status") not in ("no_tests", None):
            _record_execution(pid, repair_id, 0, repair["base_version_id"], "baseline", base_exec)
        excluded: set[tuple] = set()
        failure: str | None = None
        best: tuple[int, int] | None = None  # (rank, step_id)
        best_version: int | None = None
        best_status = "Pending"
        use_llm = bool(ai.provider())
        last_files: dict[str, bytes] | None = None
        for attempt in range(1, repair["max_attempts"] + 1):
            strategy = "initial repair" if attempt == 1 else ("AI refinement" if use_llm else "narrowed repair (revert implicated files)")
            step_id = db.insert("repair_steps", repair_id=repair_id, attempt_no=attempt, strategy=strategy, status="running",
                                created_at=db.now())
            new_files, changes, explanation, provider = _apply_attempt(base_files, issues, excluded, last_files, failure, use_llm)
            changed = [c for c in sorted({c["path"] for c in changes})]
            if not changed:
                db.update("repair_steps", step_id, status="no_change", verification_status="Needs Review", explanation=explanation,
                          provider=provider)
                if attempt == 1:
                    best_status = "Needs Review"
                break
            with_tests = _add_generated_tests(base_files, new_files, changed)
            vid = projects.create_version(pid, with_tests, kind="improved", label=f"EVOXIS repair #{repair_id} attempt {attempt}",
                                          parent_version_id=repair["base_version_id"], repair_id=repair_id)
            for path in changed:
                d, a, r = _diff(path, projects.decode(base_files[path]), projects.decode(new_files[path]))
                reasons = "; ".join(c["description"] for c in changes if c["path"] == path)
                ids = [i["id"] for i in issues if i["file"] == path]
                db.insert("file_changes", repair_id=repair_id, step_id=step_id, path=path, diff=d, added=a, removed=r,
                          reason=reasons[:1500], issue_ids_json=json.dumps(ids))
            for tpath in [p for p in with_tests if p.startswith(GENERATED_DIR)]:
                db.insert("test_suites", project_id=pid, version_id=vid, repair_id=repair_id, kind="generated", path=tpath,
                          content=with_tests[tpath].decode(), source="ai" if "test_ai_" in tpath else "evoxis-characterization",
                          created_at=db.now())
            db.update("repair_steps", step_id, version_id=vid, explanation=explanation, provider=provider)
            res = verify(repair, step_id, vid, base_files, with_tests, issues, base_exec, user)
            db.update("repair_steps", step_id, status="completed", verification_status=res["status"],
                      failure_output=res["failure"][:8000] or None)
            audit.log("repair.attempt", user, "repair", repair_id, f"attempt={attempt} status={res['status']} version={vid}")
            rank = STATUS_RANK[res["status"]]
            if best is None or rank >= best[0]:
                best, best_version, best_status = (rank, step_id), vid, res["status"]
            last_files = new_files
            if res["status"] != "Failed":
                break
            failure = res["failure"]
            impl = _implicated(failure, changes)
            if not use_llm:
                if not impl or impl <= excluded:
                    break  # cannot narrow automatically; stop instead of looping
                excluded |= impl
        final_expl = db.one("SELECT explanation FROM repair_steps WHERE repair_id=? AND version_id=?", (repair_id, best_version))
        db.update("repair_attempts", repair_id, status="completed", verification_status=best_status, final_version_id=best_version,
                  explanation=(final_expl or {}).get("explanation") or "No automatic fix could be produced.", finished_at=db.now())
        audit.log("repair.completed", user, "repair", repair_id, f"status={best_status} version={best_version}")
    except Exception as exc:  # noqa: BLE001
        db.update("repair_attempts", repair_id, status="error", verification_status="Failed", error=str(exc)[:1000],
                  finished_at=db.now())
        audit.log("repair.error", user, "repair", repair_id, str(exc)[:500])


# --------------------------------------------------------------------------- side-by-side data for the UI
def side_by_side(before: str, after: str) -> list[dict]:
    a, b = before.splitlines(), after.splitlines()
    rows: list[dict] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                rows.append({"t": "eq", "l": i1 + k + 1, "lt": a[i1 + k], "r": j1 + k + 1, "rt": b[j1 + k]})
        else:
            n = max(i2 - i1, j2 - j1)
            for k in range(n):
                left = a[i1 + k] if i1 + k < i2 else None
                right = b[j1 + k] if j1 + k < j2 else None
                kind = "mod" if left is not None and right is not None else ("del" if left is not None else "add")
                rows.append({"t": kind, "l": i1 + k + 1 if left is not None else None, "lt": left,
                             "r": j1 + k + 1 if right is not None else None, "rt": right})
    return rows
