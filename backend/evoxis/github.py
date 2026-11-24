"""GitHub integration (optional): import a repository as a project, open a pull request with improved files.

Credentials: a token may be supplied per request (never stored or logged) or through the GITHUB_TOKEN environment variable.
Nothing here pretends to succeed: every failure is surfaced to the caller.
"""
from __future__ import annotations

import base64
import re

import requests

from . import config
from .projects import ProjectError

API = "https://api.github.com"
REPO_RE = re.compile(r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


class GitHubError(RuntimeError):
    pass


def parse_repo(text: str) -> tuple[str, str]:
    m = REPO_RE.match((text or "").strip())
    if not m:
        raise GitHubError("Enter a repository as owner/name or https://github.com/owner/name")
    return m.group(1), m.group(2)


def _headers(token: str | None) -> dict:
    h = {"Accept": "application/vnd.github+json", "User-Agent": "EVOXIS", "X-GitHub-Api-Version": "2022-11-28"}
    tok = token or config.GITHUB_TOKEN
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


def _check(r: requests.Response, what: str) -> None:
    if r.status_code in (200, 201, 204):
        return
    if r.status_code == 404:
        raise GitHubError(f"{what}: not found. For a private repository a token with access is required.")
    if r.status_code in (401, 403):
        hint = " (rate limit reached? provide a token)" if r.headers.get("x-ratelimit-remaining") == "0" else ""
        raise GitHubError(f"{what}: GitHub refused access (HTTP {r.status_code}){hint}. Check the token and its scopes.")
    if r.status_code == 422:
        raise GitHubError(f"{what}: GitHub rejected the request: {r.text[:200]}")
    raise GitHubError(f"{what}: GitHub returned HTTP {r.status_code}")


def status() -> dict:
    return {"server_token_configured": bool(config.GITHUB_TOKEN),
            "note": "Public repositories can be imported without a token (rate limited). Private repositories and pull requests need a token."}


def download_repo(repo: str, ref: str | None, token: str | None) -> tuple[dict[str, bytes], str]:
    owner, name = parse_repo(repo)
    url = f"{API}/repos/{owner}/{name}/zipball" + (f"/{ref}" if ref else "")
    try:
        r = requests.get(url, headers=_headers(token), timeout=60, stream=True)
    except requests.exceptions.RequestException as exc:
        raise GitHubError(f"Could not reach GitHub: {type(exc).__name__}. Check the server's internet access.") from exc
    _check(r, f"{owner}/{name}")
    data = b""
    for chunk in r.iter_content(65536):
        data += chunk
        if len(data) > config.MAX_UPLOAD_BYTES:
            raise ProjectError("Repository archive exceeds the upload size limit.")
    from .projects import extract_zip
    files, skipped = extract_zip(data)
    return files, f"{owner}/{name}"


def create_pull_request(repo: str, files: dict[str, bytes], base: str | None, branch: str, title: str, body: str,
                        token: str | None) -> dict:
    if not (token or config.GITHUB_TOKEN):
        raise GitHubError("A GitHub token with 'repo' scope is required to open a pull request.")
    owner, name = parse_repo(repo)
    h = _headers(token)
    root = f"{API}/repos/{owner}/{name}"
    try:
        info = requests.get(root, headers=h, timeout=30)
        _check(info, "Repository lookup")
        base = base or info.json().get("default_branch", "main")
        ref = requests.get(f"{root}/git/ref/heads/{base}", headers=h, timeout=30)
        _check(ref, f"Base branch '{base}'")
        sha = ref.json()["object"]["sha"]
        _check(requests.post(f"{root}/git/refs", headers=h, timeout=30, json={"ref": f"refs/heads/{branch}", "sha": sha}),
               f"Creating branch '{branch}'")
        for path, content in files.items():
            existing = requests.get(f"{root}/contents/{path}", headers=h, params={"ref": branch}, timeout=30)
            payload = {"message": f"EVOXIS: update {path}", "content": base64.b64encode(content).decode(), "branch": branch}
            if existing.status_code == 200:
                payload["sha"] = existing.json()["sha"]
            _check(requests.put(f"{root}/contents/{path}", headers=h, timeout=30, json=payload), f"Committing {path}")
        pr = requests.post(f"{root}/pulls", headers=h, timeout=30, json={"title": title, "head": branch, "base": base, "body": body})
        _check(pr, "Opening pull request")
        return {"url": pr.json()["html_url"], "number": pr.json()["number"], "branch": branch, "base": base}
    except requests.exceptions.RequestException as exc:
        raise GitHubError(f"Could not reach GitHub: {type(exc).__name__}") from exc
