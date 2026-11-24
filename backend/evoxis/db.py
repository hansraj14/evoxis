"""SQLite persistence (relational schema covering the SRS data stores D1-D6).

D1 Project DB:    users, projects, project_versions, project_files
D2 Issue DB:      analysis_sessions, issues
D3 Repair DB:     repair_attempts, file_changes
D4 Test DB:       test_suites, test_executions, verification_records
D5 Report DB:     reports
D6 Analytics DB:  analysis_sessions.summary_json (+ telemetry / anomalies / recovery_actions for MAPE-K knowledge)
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Iterable

from . import config

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'developer', active INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL, last_login REAL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at REAL NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, description TEXT DEFAULT '', language TEXT DEFAULT 'unknown', source TEXT DEFAULT 'upload',
  is_sample INTEGER DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS project_versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  number INTEGER NOT NULL, kind TEXT NOT NULL, label TEXT DEFAULT '', parent_version_id INTEGER,
  repair_id INTEGER, validation_json TEXT DEFAULT '{}', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS project_files(
  id INTEGER PRIMARY KEY AUTOINCREMENT, version_id INTEGER NOT NULL REFERENCES project_versions(id) ON DELETE CASCADE,
  path TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, language TEXT, is_test INTEGER DEFAULT 0,
  UNIQUE(version_id, path));
CREATE TABLE IF NOT EXISTS analysis_sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  version_id INTEGER NOT NULL, user_id INTEGER, status TEXT NOT NULL, progress TEXT DEFAULT '',
  started_at REAL NOT NULL, finished_at REAL, duration_ms INTEGER, files_total INTEGER DEFAULT 0,
  files_ok INTEGER DEFAULT 0, summary_json TEXT DEFAULT '{}', tools_json TEXT DEFAULT '[]', error TEXT);
CREATE TABLE IF NOT EXISTS issues(
  id INTEGER PRIMARY KEY AUTOINCREMENT, analysis_id INTEGER NOT NULL REFERENCES analysis_sessions(id) ON DELETE CASCADE,
  project_id INTEGER NOT NULL, file TEXT, line INTEGER, end_line INTEGER, col INTEGER,
  category TEXT NOT NULL, severity TEXT NOT NULL, title TEXT NOT NULL, tool TEXT NOT NULL, rule_id TEXT,
  confirmed INTEGER NOT NULL DEFAULT 1, snippet TEXT, explanation TEXT, impact TEXT, suggestion TEXT,
  fixable INTEGER DEFAULT 0, ai_json TEXT, status TEXT NOT NULL DEFAULT 'open');
CREATE INDEX IF NOT EXISTS ix_issues_analysis ON issues(analysis_id);
CREATE TABLE IF NOT EXISTS repair_attempts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER, base_version_id INTEGER NOT NULL, analysis_id INTEGER, scope TEXT NOT NULL,
  target TEXT, issue_ids_json TEXT DEFAULT '[]', max_attempts INTEGER DEFAULT 3, status TEXT NOT NULL,
  verification_status TEXT DEFAULT 'Pending', final_version_id INTEGER, explanation TEXT,
  created_at REAL NOT NULL, finished_at REAL, error TEXT, accepted INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS repair_steps(
  id INTEGER PRIMARY KEY AUTOINCREMENT, repair_id INTEGER NOT NULL REFERENCES repair_attempts(id) ON DELETE CASCADE,
  attempt_no INTEGER NOT NULL, strategy TEXT NOT NULL, provider TEXT, version_id INTEGER, status TEXT NOT NULL,
  verification_status TEXT DEFAULT 'Pending', explanation TEXT, failure_output TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS file_changes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, repair_id INTEGER NOT NULL REFERENCES repair_attempts(id) ON DELETE CASCADE,
  step_id INTEGER, path TEXT NOT NULL, diff TEXT, added INTEGER DEFAULT 0, removed INTEGER DEFAULT 0,
  reason TEXT, issue_ids_json TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS test_suites(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL, version_id INTEGER, repair_id INTEGER,
  kind TEXT NOT NULL, path TEXT, content TEXT, source TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS test_executions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL, version_id INTEGER, repair_id INTEGER,
  step_id INTEGER, kind TEXT NOT NULL, mode TEXT, command TEXT, status TEXT NOT NULL, exit_code INTEGER,
  passed INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, errors INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
  output TEXT, duration_ms INTEGER, created_at REAL NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS verification_records(
  id INTEGER PRIMARY KEY AUTOINCREMENT, repair_id INTEGER NOT NULL, step_id INTEGER, status TEXT NOT NULL,
  checks_json TEXT DEFAULT '[]', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reports(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  analysis_id INTEGER, repair_id INTEGER, user_id INTEGER, title TEXT NOT NULL, content_json TEXT NOT NULL,
  content_md TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS services(
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, base_url TEXT NOT NULL, health_path TEXT NOT NULL DEFAULT '/health',
  interval_s REAL NOT NULL DEFAULT 3, timeout_s REAL NOT NULL DEFAULT 2, failure_threshold INTEGER NOT NULL DEFAULT 3,
  degraded_latency_ms INTEGER NOT NULL DEFAULT 1000, recovery_action TEXT NOT NULL DEFAULT 'none',
  recovery_config_json TEXT DEFAULT '{}', enabled INTEGER NOT NULL DEFAULT 0, is_demo INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'UNKNOWN', consecutive_failures INTEGER DEFAULT 0, last_checked REAL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS telemetry(
  id INTEGER PRIMARY KEY AUTOINCREMENT, service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
  ts REAL NOT NULL, status_code INTEGER, latency_ms REAL, timed_out INTEGER DEFAULT 0, error TEXT,
  cpu_percent REAL, memory_percent REAL, db_connections INTEGER, state TEXT);
CREATE INDEX IF NOT EXISTS ix_tel_service ON telemetry(service_id, id);
CREATE TABLE IF NOT EXISTS anomalies(
  id INTEGER PRIMARY KEY AUTOINCREMENT, service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
  ts REAL NOT NULL, cause TEXT NOT NULL, consecutive INTEGER, state TEXT, resolved INTEGER DEFAULT 0, resolved_at REAL);
CREATE TABLE IF NOT EXISTS recovery_actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
  anomaly_id INTEGER, ts REAL NOT NULL, plan TEXT, action TEXT, triggered_by TEXT, outcome TEXT NOT NULL,
  detail TEXT, decision_ms REAL, verified_state TEXT);
CREATE TABLE IF NOT EXISTS audit_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, user_id INTEGER, actor TEXT, action TEXT NOT NULL,
  entity TEXT, entity_id TEXT, detail TEXT, ip TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(config.DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


def init() -> None:
    config.ensure_dirs()
    with connect() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)


def q(sql: str, args: Iterable[Any] = ()) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(sql, tuple(args)).fetchall()]


def one(sql: str, args: Iterable[Any] = ()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def run(sql: str, args: Iterable[Any] = ()) -> int:
    with connect() as c:
        cur = c.execute(sql, tuple(args))
        return cur.lastrowid or 0


def insert(table: str, **cols: Any) -> int:
    names = ",".join(cols)
    marks = ",".join("?" for _ in cols)
    return run(f"INSERT INTO {table}({names}) VALUES({marks})", cols.values())  # noqa: S608 - table names are internal constants


def update(table: str, row_id: int, **cols: Any) -> None:
    if not cols:
        return
    sets = ",".join(f"{k}=?" for k in cols)
    run(f"UPDATE {table} SET {sets} WHERE id=?", [*cols.values(), row_id])  # noqa: S608


def get_setting(key: str, default: str | None = None) -> str | None:
    row = one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value))


def jloads(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


def now() -> float:
    return time.time()
