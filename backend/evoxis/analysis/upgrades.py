"""Dependency upgrade suggestions based on the real latest versions published on PyPI.

If PyPI is unreachable (offline / blocked network) the check reports itself as unavailable and
produces NO version findings; it never guesses versions.
"""
from __future__ import annotations

import re
import time

REQ_LINE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*(\[[^\]]*\])?\s*(==|>=|<=|~=|>|<|!=)?\s*([A-Za-z0-9_.\-*+]*)")


def parse_requirements(text: str) -> list[dict]:
    deps = []
    for i, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http")):
            continue
        m = REQ_LINE.match(line)
        if not m:
            continue
        name, _, op, ver = m.groups()
        deps.append({"name": name, "op": op or "", "version": ver or "", "line": i, "raw": raw.strip()})
    return deps


def _vtuple(v: str) -> tuple[int, ...]:
    nums = []
    for part in re.split(r"[.\-+]", v):
        m = re.match(r"\d+", part)
        if not m:
            break
        nums.append(int(m.group()))
    return tuple(nums)


def latest_version(name: str, timeout: float = 4.0) -> str | None:
    import requests
    r = requests.get(f"https://pypi.org/pypi/{name}/json", timeout=timeout)
    if r.status_code != 200:
        return None
    return r.json().get("info", {}).get("version")


def check(requirements: dict[str, str], budget_s: float = 15.0) -> tuple[list[dict], dict]:
    """requirements: {path: text}. Returns (findings, status)."""
    findings: list[dict] = []
    status = {"name": "pypi-upgrade-check", "role": "Dependency upgrade suggestions", "available": True,
              "ran": False, "note": ""}
    deps = [(p, d) for p, t in requirements.items() for d in parse_requirements(t)]
    if not deps:
        status["note"] = "No requirements files with dependencies found."
        return findings, status
    start = time.time()
    failures = 0
    checked = 0
    for path, d in deps:
        if d["op"] != "==":
            if not d["op"]:
                findings.append({"file": path, "line": d["line"], "rule_id": "DEP-UNPINNED", "severity": "Low",
                                 "title": f"Dependency `{d['name']}` has no version constraint",
                                 "snippet": d["raw"], "fixable": False})
            continue
        if time.time() - start > budget_s or failures >= 2:
            break
        try:
            latest = latest_version(d["name"])
        except Exception:  # noqa: BLE001 - network failures are expected offline
            failures += 1
            continue
        checked += 1
        if not latest:
            continue
        cur, new = _vtuple(d["version"]), _vtuple(latest)
        if new > cur:
            major = bool(cur) and bool(new) and new[0] > cur[0]
            findings.append({"file": path, "line": d["line"], "rule_id": "DEP-OUTDATED",
                             "severity": "Medium" if major else "Low",
                             "title": f"`{d['name']}` {d['version']} -> {latest} available" + (" (new major version)" if major else ""),
                             "snippet": d["raw"], "fixable": False})
    status["ran"] = checked > 0
    if failures >= 1 and checked == 0:
        status["available"] = False
        status["note"] = "PyPI is not reachable from this server; pinned versions could not be compared with the latest releases."
    else:
        status["note"] = f"Compared {checked} pinned dependencies with PyPI."
    return findings, status
