"""Isolated execution of untrusted project tests.

Modes (setting `execution_mode`, env EVOXIS_EXECUTION_MODE):
  docker      - `docker run --network none --read-only` with CPU/memory/pids limits (recommended)
  subprocess  - restricted local subprocess: scrubbed env, temp dir, rlimits, timeout, network namespace if available.
                NOT a security boundary equal to Docker; admin must opt in explicitly.
  disabled    - never execute uploaded code.
  auto        - docker if a daemon is reachable, otherwise disabled.
"""
from __future__ import annotations

import os
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import config, db
from .security import safe_join

_docker_cache: dict = {"t": 0.0, "ok": False, "why": ""}
_unshare_cache: dict = {}


def docker_usable() -> tuple[bool, str]:
    if time.time() - _docker_cache["t"] < 30:
        return _docker_cache["ok"], _docker_cache["why"]
    ok, why = False, "docker CLI not found"
    exe = shutil.which("docker")
    if exe:
        try:
            r = subprocess.run([exe, "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True,  # noqa: S603
                               timeout=6, check=False)
            ok = r.returncode == 0 and bool(r.stdout.strip())
            why = "" if ok else "Docker daemon is not reachable"
        except Exception as exc:  # noqa: BLE001
            why = f"docker check failed: {exc}"
    _docker_cache.update(t=time.time(), ok=ok, why=why)
    return ok, why


def _unshare_ok() -> bool:
    if "ok" not in _unshare_cache:
        exe = shutil.which("unshare")
        ok = False
        if exe:
            try:
                ok = subprocess.run([exe, "-rn", "true"], capture_output=True, timeout=5, check=False).returncode == 0  # noqa: S603
            except Exception:  # noqa: BLE001
                ok = False
        _unshare_cache["ok"] = ok
    return _unshare_cache["ok"]


def resolve_mode() -> dict:
    requested = (db.get_setting("execution_mode") or config.EXECUTION_MODE or "auto").lower()
    d_ok, d_why = docker_usable()
    if requested == "docker":
        return {"requested": requested, "mode": "docker" if d_ok else "disabled", "docker_available": d_ok,
                "reason": "" if d_ok else f"Docker requested but unavailable: {d_why}"}
    if requested == "subprocess":
        return {"requested": requested, "mode": "subprocess", "docker_available": d_ok,
                "reason": "Restricted local subprocess runner (not a full sandbox)."
                          + ("" if _unshare_ok() else " Network namespace isolation is unavailable on this host.")}
    if requested == "disabled":
        return {"requested": requested, "mode": "disabled", "docker_available": d_ok,
                "reason": "Execution disabled by configuration."}
    return {"requested": "auto", "mode": "docker" if d_ok else "disabled", "docker_available": d_ok,
            "reason": "" if d_ok else f"No safe sandbox: {d_why}. Test execution is disabled until Docker is available "
                                       f"or an administrator enables the restricted subprocess mode in Settings."}


_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)")


def _parse(output: str) -> dict:
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    tail = "\n".join(output.strip().splitlines()[-6:])
    for n, kind in _COUNT.findall(tail):
        key = "errors" if kind.startswith("error") else kind
        if key in counts:
            counts[key] = int(n)
    return counts


def _limits(timeout: int):
    def apply():
        mem = config.SANDBOX_MEMORY_MB * 1024 * 1024 * 2
        resource.setrlimit(resource.RLIMIT_CPU, (timeout + 5, timeout + 5))
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        resource.setrlimit(resource.RLIMIT_FSIZE, (50 * 1024 * 1024, 50 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        os.setsid()
    return apply


def run_pytest(files: dict[str, bytes], timeout: int | None = None, targets: list[str] | None = None) -> dict:
    """Run pytest over `files` (a complete project tree). Returns a result dict; never raises."""
    timeout = timeout or config.SANDBOX_TIMEOUT
    info = resolve_mode()
    base = {"mode": info["mode"], "command": "", "exit_code": None, "passed": 0, "failed": 0, "errors": 0,
            "skipped": 0, "output": "", "duration_ms": 0, "note": info["reason"]}
    if info["mode"] == "disabled":
        return {**base, "status": "disabled"}
    tmp = tempfile.mkdtemp(prefix="evoxis-run-")
    try:
        root = Path(tmp)
        for path, content in files.items():
            target = safe_join(root, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        t0 = time.time()
        pytest_args = ["-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short", "-rfE", "-o", "pythonpath=.",
                       "--rootdir", ".", *(targets or [])]
        if info["mode"] == "docker":
            name = f"evoxis-{os.getpid()}-{int(t0 * 1000)}"
            cmd = ["docker", "run", "--rm", "--name", name, "--network", "none", "--memory", f"{config.SANDBOX_MEMORY_MB}m",
                   "--cpus", "1", "--pids-limit", "128", "--read-only", "--tmpfs", "/tmp:rw,size=64m", "--cap-drop", "ALL",  # noqa: S108
                   "--security-opt", "no-new-privileges", "-e", "PYTHONDONTWRITEBYTECODE=1", "-v", f"{tmp}:/work:ro",
                   "-w", "/work", config.SANDBOX_IMAGE, "python", *pytest_args]
            env = None
            kill = ["docker", "kill", name]
        else:
            cmd = [sys.executable, *pytest_args]
            if _unshare_ok():
                cmd = ["unshare", "-rn", *cmd]
            env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": tmp, "PYTHONDONTWRITEBYTECODE": "1",
                   "LANG": "C.UTF-8", "TMPDIR": tmp}
            kill = None
        base["command"] = " ".join(cmd[-8:]) if info["mode"] == "docker" else "python " + " ".join(pytest_args)
        try:
            proc = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, text=True, timeout=timeout,  # noqa: S603
                                  preexec_fn=_limits(timeout) if info["mode"] == "subprocess" else None, check=False)
            out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr.strip() else "")
            rc = proc.returncode
        except subprocess.TimeoutExpired as exc:
            if kill:
                subprocess.run(kill, capture_output=True, check=False)  # noqa: S603
            out = ((exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")) + \
                f"\n[EVOXIS] Execution stopped after {timeout}s timeout."
            return {**base, "status": "timeout", "exit_code": None, "output": out[-12000:],
                    "duration_ms": int((time.time() - t0) * 1000)}
        counts = _parse(out)
        failed_ids = sorted(set(re.findall(r"^(?:FAILED|ERROR) (\S+)", out, re.M)))
        if rc == 5:
            status = "no_tests"
        elif rc == 0 and counts["passed"] > 0:
            status = "passed"
        elif rc == 0:
            status = "no_tests"
        else:
            status = "failed"
        return {**base, **counts, "status": status, "exit_code": rc, "output": out[-12000:], "failed_ids": failed_ids,
                "duration_ms": int((time.time() - t0) * 1000)}
    except Exception as exc:  # noqa: BLE001
        return {**base, "status": "error", "output": f"Sandbox error: {exc}"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
