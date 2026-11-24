"""Project storage, validation, safe archive extraction and version management (D1)."""
from __future__ import annotations

import hashlib
import io
import shutil
import stat
import zipfile
from pathlib import PurePosixPath

from . import config, db
from .security import clean_relative, safe_join

CONFIG_FILES = {"requirements.txt", "pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini",
                "Pipfile", "Dockerfile", "package.json", "conftest.py", "poetry.lock", "requirements-dev.txt"}


class ProjectError(ValueError):
    """User-facing validation problem."""


def is_test_path(path: str) -> bool:
    p = PurePosixPath(path)
    name = p.name
    return (name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
            or any(part in ("tests", "test") for part in p.parts[:-1]))


def language_of(path: str) -> str | None:
    return config.EXTENSION_LANGUAGES.get(PurePosixPath(path).suffix.lower())


def version_dir(project_id: int, number: int):
    return config.STORAGE_DIR / "projects" / str(project_id) / f"v{number}"


# ---------------------------------------------------------------- archive handling
def extract_zip(data: bytes) -> tuple[dict[str, bytes], list[str]]:
    """Safely read a ZIP in memory. Returns (files, skipped_notes). Raises ProjectError on bad archives."""
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise ProjectError("The uploaded file is not a valid ZIP archive.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ProjectError(f"Corrupt ZIP archive: {exc}") from exc
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > config.MAX_ZIP_FILES:
        raise ProjectError(f"Archive contains {len(infos)} files; the limit is {config.MAX_ZIP_FILES}.")
    total = sum(i.file_size for i in infos)
    if total > config.MAX_ZIP_UNCOMPRESSED:
        raise ProjectError("Archive expands beyond the allowed size (possible ZIP bomb).")
    files: dict[str, bytes] = {}
    skipped: list[str] = []
    for info in infos:
        try:
            rel = clean_relative(info.filename)
        except ValueError:
            raise ProjectError(f"Archive rejected: unsafe path {info.filename!r} (path traversal attempt).") from None
        mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            skipped.append(f"{rel}: symbolic link skipped")
            continue
        parts = rel.split("/")
        if any(p in config.IGNORED_DIRS for p in parts[:-1]):
            continue
        if info.file_size > config.MAX_FILE_BYTES:
            skipped.append(f"{rel}: larger than {config.MAX_FILE_BYTES // 1024} KB, skipped")
            continue
        suffix = PurePosixPath(rel).suffix.lower()
        if suffix not in config.ACCEPTED_EXTENSIONS and parts[-1] not in CONFIG_FILES:
            skipped.append(f"{rel}: unsupported file type '{suffix or 'none'}', skipped")
            continue
        with zf.open(info) as fh:
            content = fh.read(config.MAX_FILE_BYTES + 1)
        files[rel] = content
    # strip a single wrapper directory (e.g. project-main/...)
    tops = {p.split("/")[0] for p in files}
    if len(tops) == 1 and all("/" in p for p in files):
        prefix = next(iter(tops)) + "/"
        files = {p[len(prefix):]: c for p, c in files.items()}
    return files, skipped


def normalise_upload(name: str, content: bytes) -> dict[str, bytes]:
    """Validate one uploaded file (or zip) and return {relative_path: bytes}."""
    if len(content) > config.MAX_UPLOAD_BYTES:
        raise ProjectError(f"{name}: exceeds the {config.MAX_UPLOAD_BYTES // 1024 // 1024} MB upload limit.")
    lowered = name.lower()
    if lowered.endswith(".zip"):
        files, _ = extract_zip(content)
        return files
    try:
        rel = clean_relative(name)
    except ValueError:
        raise ProjectError(f"Unsafe file name: {name!r}") from None
    suffix = PurePosixPath(rel).suffix.lower()
    if suffix not in config.ACCEPTED_EXTENSIONS and PurePosixPath(rel).name not in CONFIG_FILES:
        raise ProjectError(f"Unsupported file type '{suffix or 'none'}' for {name}. "
                           f"Accepted: source files, config files and .zip archives.")
    if b"\x00" in content[:4096]:
        raise ProjectError(f"{name} looks like a binary file and cannot be analysed.")
    if len(content) > config.MAX_FILE_BYTES:
        raise ProjectError(f"{name}: larger than {config.MAX_FILE_BYTES // 1024} KB.")
    return {rel: content}


# ---------------------------------------------------------------- validation
def validate_files(files: dict[str, bytes], skipped: list[str] | None = None) -> dict:
    errors: list[str] = []
    warnings: list[str] = list(skipped or [])
    langs: dict[str, int] = {}
    py_files = test_files = 0
    configs: list[str] = []
    for path in files:
        lang = language_of(path)
        if lang:
            langs[lang] = langs.get(lang, 0) + 1
        if path.endswith(".py"):
            py_files += 1
            if is_test_path(path):
                test_files += 1
        if PurePosixPath(path).name in CONFIG_FILES:
            configs.append(path)
    if not files:
        errors.append("No usable source files were found.")
    primary = max(langs, key=langs.get) if langs else "unknown"
    supported = langs.get("python", 0)
    if files and not supported:
        warnings.append("No Python files found. EVOXIS currently has an analyzer for Python only; "
                        "other languages can be stored and viewed but not analysed.")
    for lang in langs:
        if lang != "python":
            warnings.append(f"{langs[lang]} {lang} file(s): no analyzer is implemented for {lang}.")
    if py_files and not test_files:
        warnings.append("No test files detected; verification will rely on static checks and generated tests.")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "languages": langs,
            "primary_language": primary, "total_files": len(files),
            "total_bytes": sum(len(c) for c in files.values()),
            "supported_files": supported, "python_files": py_files, "test_files": test_files,
            "config_files": configs}


# ---------------------------------------------------------------- versions
def create_project(owner_id: int, name: str, description: str = "", source: str = "upload",
                   is_sample: bool = False) -> int:
    name = (name or "").strip()
    if not name or len(name) > 120:
        raise ProjectError("Project name is required (max 120 characters).")
    ts = db.now()
    return db.insert("projects", owner_id=owner_id, name=name, description=(description or "")[:2000],
                     source=source, is_sample=int(is_sample), created_at=ts, updated_at=ts)


def create_version(project_id: int, files: dict[str, bytes], kind: str = "original", label: str = "",
                   parent_version_id: int | None = None, repair_id: int | None = None,
                   skipped: list[str] | None = None) -> int:
    validation = validate_files(files, skipped)
    if not validation["ok"]:
        raise ProjectError("; ".join(validation["errors"]))
    row = db.one("SELECT COALESCE(MAX(number),0)+1 AS n FROM project_versions WHERE project_id=?", (project_id,))
    number = row["n"]  # type: ignore[index]
    vid = db.insert("project_versions", project_id=project_id, number=number, kind=kind, label=label,
                    parent_version_id=parent_version_id, repair_id=repair_id,
                    validation_json=__import__("json").dumps(validation), created_at=db.now())
    base = version_dir(project_id, number)
    base.mkdir(parents=True, exist_ok=True)
    for path, content in files.items():
        target = safe_join(base, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        db.insert("project_files", version_id=vid, path=path, size=len(content),
                  sha256=hashlib.sha256(content).hexdigest(), language=language_of(path),
                  is_test=int(is_test_path(path)))
    lang = validation["primary_language"]
    db.run("UPDATE projects SET language=?, updated_at=? WHERE id=?", (lang, db.now(), project_id))
    return vid


def get_version(version_id: int) -> dict | None:
    return db.one("SELECT * FROM project_versions WHERE id=?", (version_id,))


def latest_original(project_id: int) -> dict | None:
    return db.one("SELECT * FROM project_versions WHERE project_id=? AND kind='original' ORDER BY number DESC LIMIT 1",
                  (project_id,))


def list_files(version_id: int) -> list[dict]:
    return db.q("SELECT path,size,sha256,language,is_test FROM project_files WHERE version_id=? ORDER BY path",
                (version_id,))


def read_version_files(version_id: int) -> dict[str, bytes]:
    v = get_version(version_id)
    if not v:
        raise ProjectError("Version not found.")
    base = version_dir(v["project_id"], v["number"])
    out: dict[str, bytes] = {}
    for f in list_files(version_id):
        out[f["path"]] = safe_join(base, f["path"]).read_bytes()
    return out


def read_file(version_id: int, path: str) -> bytes:
    v = get_version(version_id)
    if not v:
        raise ProjectError("Version not found.")
    if not db.one("SELECT 1 FROM project_files WHERE version_id=? AND path=?", (version_id, path)):
        raise ProjectError("File not found in this version.")
    return safe_join(version_dir(v["project_id"], v["number"]), path).read_bytes()


def decode(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")


def zip_version(version_id: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in read_version_files(version_id).items():
            zf.writestr(path, content)
    return buf.getvalue()


def delete_project(project_id: int) -> None:
    db.run("DELETE FROM projects WHERE id=?", (project_id,))
    shutil.rmtree(config.STORAGE_DIR / "projects" / str(project_id), ignore_errors=True)
