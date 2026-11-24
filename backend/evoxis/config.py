"""Central configuration. Every secret comes from environment variables, never from code."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


DATA_DIR = Path(os.environ.get("EVOXIS_DATA_DIR", ROOT / "data")).resolve()
DB_PATH = Path(os.environ.get("EVOXIS_DB_PATH", DATA_DIR / "evoxis.db")).resolve()
STORAGE_DIR = DATA_DIR / "storage"
FRONTEND_DIR = Path(os.environ.get("EVOXIS_FRONTEND_DIR", ROOT / "frontend")).resolve()
SAMPLES_DIR = ROOT / "samples"

HOST = os.environ.get("EVOXIS_HOST", "127.0.0.1")
PORT = _int("EVOXIS_PORT", 8000)
DEMO_TARGET_HOST = "127.0.0.1"
DEMO_TARGET_PORT = _int("EVOXIS_DEMO_PORT", 8001)
DEMO_TARGET_URL = f"http://{DEMO_TARGET_HOST}:{DEMO_TARGET_PORT}"

# Upload / execution limits
MAX_UPLOAD_BYTES = _int("EVOXIS_MAX_UPLOAD_MB", 20) * 1024 * 1024
MAX_ZIP_FILES = _int("EVOXIS_MAX_ZIP_FILES", 2000)
MAX_ZIP_UNCOMPRESSED = _int("EVOXIS_MAX_ZIP_UNCOMPRESSED_MB", 100) * 1024 * 1024
MAX_FILE_BYTES = _int("EVOXIS_MAX_FILE_KB", 1024) * 1024
SESSION_TTL_SECONDS = _int("EVOXIS_SESSION_HOURS", 12) * 3600

# Execution mode for untrusted code: auto | docker | subprocess | disabled
# "auto" = docker when a Docker daemon is reachable, otherwise execution is DISABLED.
EXECUTION_MODE = os.environ.get("EVOXIS_EXECUTION_MODE", "auto").lower()
SANDBOX_IMAGE = os.environ.get("EVOXIS_SANDBOX_IMAGE", "evoxis-sandbox:latest")
SANDBOX_TIMEOUT = _int("EVOXIS_SANDBOX_TIMEOUT", 60)
SANDBOX_MEMORY_MB = _int("EVOXIS_SANDBOX_MEMORY_MB", 512)

MAX_REPAIR_ATTEMPTS_DEFAULT = _int("EVOXIS_MAX_REPAIR_ATTEMPTS", 3)

# External integrations (all optional)
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
LLM_PROVIDER = os.environ.get("EVOXIS_LLM_PROVIDER", "")  # anthropic | openai | "" (auto)
LLM_MODEL = os.environ.get("EVOXIS_LLM_MODEL", "")

CORS_ORIGINS = [o.strip() for o in os.environ.get(
    "EVOXIS_CORS_ORIGINS", f"http://localhost:{PORT},http://127.0.0.1:{PORT}").split(",") if o.strip()]
COOKIE_SECURE = os.environ.get("EVOXIS_COOKIE_SECURE", "0") == "1"

ADMIN_EMAIL = os.environ.get("EVOXIS_ADMIN_EMAIL", "admin@evoxis.local")
ADMIN_PASSWORD = os.environ.get("EVOXIS_ADMIN_PASSWORD", "")

SUPPORTED_LANGUAGES = {".py": "python"}
# Extensions we accept into a project (stored + viewable); only Python has an analyzer.
ACCEPTED_EXTENSIONS = {
    ".py", ".txt", ".md", ".json", ".toml", ".cfg", ".ini", ".yml", ".yaml", ".html", ".css",
    ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".h", ".go", ".rs", ".rb", ".php", ".sh",
    ".sql", ".csv", ".env.example", ".rst", ".lock",
}
EXTENSION_LANGUAGES = {
    ".py": "python", ".js": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".jsx": "javascript", ".java": "java", ".c": "c", ".cpp": "cpp", ".h": "c", ".go": "go",
    ".rs": "rust", ".rb": "ruby", ".php": "php", ".sh": "shell",
}
IGNORED_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache",
                ".ruff_cache", ".idea", ".vscode", "dist", "build", ".tox", ".eggs"}


def ensure_dirs() -> None:
    for p in (DATA_DIR, STORAGE_DIR):
        p.mkdir(parents=True, exist_ok=True)
