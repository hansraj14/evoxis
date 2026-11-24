# Requirements traceability (PDF -> implementation)

| Requirement | Where implemented | Evidence |
|---|---|---|
| Register/login/logout, RBAC, ownership | `api/auth_admin.py`, `api/core.py` | `test_tc01`, `test_tc02`, `test_tc13`, `test_admin_functions` |
| Upload files / ZIP / paste, validation, zip-slip protection | `projects.py`, `api/projects_api.py` | `test_tc03`, `test_tc04`, `test_zip_upload_ok`, `test_tc15` |
| Python AST, Ruff, Bandit*, Radon* analysis | `analysis/engine.py` | `test_tc05_06_07`, `test_syntax_error_detected` |
| Findings with severity/category/snippet/explanation/tool | `analysis/knowledge.py` | `test_tc05_06_07` |
| AI explanation / repair (optional provider) | `ai.py`, `repair.py` | `test_ai_unavailable_is_honest` (provider path needs a key; not executed here) |
| Rule-based repair, versions, diff, original preserved | `fixers.py`, `repair.py` | `test_tc08_...` |
| Test generation, pytest execution, verification states | `testgen.py`, `sandbox.py`, `repair.verify` | `test_tc08_...` |
| Bounded retry (default 3) | `repair.run_repair` | attempt 1 Failed -> attempt 2 Passed |
| Reports + download | `reports.py` | `test_tc08_...` |
| MAPE-K monitoring, 3x 500/timeout anomaly, auto-heal, audit | `monitor.py` | `test_monitoring.py` |
| Synthetic failure on demo target only | `demo_target/`, `monitor_api.inject` | `test_injection_refused...` |
| Dashboard / 14 sections | `frontend/` | browser flow run (Playwright) |
| GitHub import / PR | `github.py` | implemented, NOT exercised against live GitHub |
| PostgreSQL, non-Python analyzers, cache/reroute/scale recovery | not implemented | listed in Settings -> integrations |

\* Bandit/Radon are used when installed; otherwise built-in equivalents run and the report says so.
