# EVOXIS - Self-Evolving Software Analysis, Repair & Self-Healing Platform

Analyse a Python project (AST, Ruff, security rules, complexity, dependency upgrade check), explain each finding, repair it,
generate and run tests in an isolated runner, verify the result with bounded retries, and monitor live services with a MAPE-K
self-healing loop. Never claims "error-free": reports show exactly which tools/tests ran.

## Run
```bash
pip install -r requirements.txt     # Python 3.10+
./run.sh                            # -> http://localhost:8000
```
First run prints the administrator login (also saved in `data/first_run_admin.txt`). Or set `EVOXIS_ADMIN_PASSWORD`.
Click **Load sample project** to try it. Docker: `docker compose up --build`.

## Configuration (environment variables, see `.env.example`)
`EVOXIS_PORT`, `EVOXIS_DATA_DIR`, `EVOXIS_EXECUTION_MODE` (auto|docker|subprocess|disabled), `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`
(optional AI), `GITHUB_TOKEN` (optional), `EVOXIS_MAX_UPLOAD_MB`, `EVOXIS_SANDBOX_IMAGE`.
Database: SQLite at `data/evoxis.db` (PostgreSQL not implemented).

## Executing untrusted code
`auto` uses Docker if a daemon is reachable (`docker build -f Dockerfile.sandbox -t evoxis-sandbox .`), otherwise execution is
**disabled** and repairs are at most "Partially Verified". Admins can opt into `subprocess` mode (rlimits, scrubbed env, no
network namespace when available) - weaker than Docker; use only for code you trust.

## Tests
`cd backend && python -m pytest` - 26 tests against a real running server (SRS TC-01..TC-15, monitoring, units).
Selenium/JMeter/ZAP/Postman from the SRS are not bundled.

## GitHub
```bash
git remote add origin https://github.com/<you>/evoxis.git && git push -u origin main
```
In-app: Connect Software -> GitHub imports a repo; AI Improvements output can be pushed as a pull request (needs a token).

## Structure
`backend/evoxis` (api/, analysis/, repair.py, sandbox.py, monitor.py, ...), `backend/demo_target` (local service to crash/heal),
`frontend/` (dependency-free ES-module SPA), `samples/buggy_app`, `docs/`.

## Known deviations from the PDF spec
Starlette instead of FastAPI and a vanilla-JS UI instead of React/Tailwind (package installs were unavailable when built);
SQLite only; Python analyzer only; optional features (AI, GitHub, Docker) are implemented but untested live without credentials.
