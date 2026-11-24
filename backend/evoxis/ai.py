"""Modular LLM provider interface. Credentials come ONLY from environment variables and never leave the backend."""
from __future__ import annotations

import ast
import json
import re
import time

import requests

from . import config, db

DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "openai": "gpt-4o-mini"}


class AIUnavailable(RuntimeError):
    pass


class Provider:
    name = "base"

    def __init__(self, model: str) -> None:
        self.model = model

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> str:  # pragma: no cover - interface
        raise NotImplementedError


class AnthropicProvider(Provider):
    name = "anthropic"

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> str:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=120,
                          headers={"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
                                   "content-type": "application/json"},
                          json={"model": self.model, "max_tokens": max_tokens, "system": system,
                                "messages": [{"role": "user", "content": user}]})
        if r.status_code != 200:
            raise AIUnavailable(f"Anthropic API error {r.status_code}: {r.text[:200]}")
        return "".join(b.get("text", "") for b in r.json().get("content", []))


class OpenAIProvider(Provider):
    name = "openai"

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> str:
        r = requests.post(config.OPENAI_BASE_URL.rstrip("/") + "/chat/completions", timeout=120,
                          headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
                          json={"model": self.model, "max_tokens": max_tokens,
                                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        if r.status_code != 200:
            raise AIUnavailable(f"OpenAI-compatible API error {r.status_code}: {r.text[:200]}")
        return r.json()["choices"][0]["message"]["content"]


_PROVIDERS = {"anthropic": (AnthropicProvider, lambda: bool(config.ANTHROPIC_API_KEY)),
              "openai": (OpenAIProvider, lambda: bool(config.OPENAI_API_KEY))}
_override: Provider | None = None  # tests inject a fake provider here


def set_override(p: Provider | None) -> None:
    global _override
    _override = p


def status() -> dict:
    wanted = db.get_setting("llm_provider") or config.LLM_PROVIDER
    model_cfg = db.get_setting("llm_model") or config.LLM_MODEL
    out = {"providers": {}, "selected": None, "configured": False, "model": None}
    for name, (_cls, has_key) in _PROVIDERS.items():
        out["providers"][name] = {"key_configured": has_key()}
    chosen = wanted if wanted in _PROVIDERS else next((n for n, (_c, k) in _PROVIDERS.items() if k()), None)
    if _override is not None:
        return {**out, "selected": _override.name, "configured": True, "model": _override.model}
    if chosen and _PROVIDERS[chosen][1]():
        out.update(selected=chosen, configured=True, model=model_cfg or DEFAULT_MODELS[chosen])
    else:
        out.update(selected=chosen, configured=False, model=model_cfg or (DEFAULT_MODELS.get(chosen) if chosen else None))
    return out


def provider() -> Provider | None:
    if _override is not None:
        return _override
    st = status()
    if not st["configured"]:
        return None
    return _PROVIDERS[st["selected"]][0](st["model"])


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        a, b = text.find("{"), text.rfind("}")
        if a != -1 and b > a:
            text = text[a:b + 1]
    return json.loads(text)


SYSTEM = ("You are EVOXIS, a careful senior software engineer. You analyse REAL source code and REAL static-analysis "
          "findings. Never invent findings. Reply with a single JSON object and nothing else.")


def explain_issue(issue: dict, source: str) -> dict:
    p = provider()
    if not p:
        raise AIUnavailable("No LLM provider is configured (set ANTHROPIC_API_KEY or OPENAI_API_KEY on the server).")
    prompt = (f"Static analysis finding:\n{json.dumps({k: issue.get(k) for k in ('file', 'line', 'category', 'severity', 'title', 'tool', 'rule_id')})}\n\n"
              f"Code snippet:\n{issue.get('snippet')}\n\nFull file:\n```python\n{source[:12000]}\n```\n\n"
              'Return JSON with string keys: "what" (what is wrong), "where" (location), "why" (why it occurred), '
              '"impact", "fix" (how to correct it), "improvement" (recommended improvement), "why_better" '
              "(why the proposed approach is better).")
    data = _extract_json(p.complete(SYSTEM, prompt, 1500))
    data = {k: str(data.get(k, "")) for k in ("what", "where", "why", "impact", "fix", "improvement", "why_better")}
    data.update(provider=p.name, model=p.model, generated_at=time.time(), ai_generated=True)
    return data


def improve_file(path: str, source: str, issues: list[dict], context: str = "", failure: str | None = None) -> dict:
    p = provider()
    if not p:
        raise AIUnavailable("No LLM provider is configured.")
    listing = "\n".join(f"- line {i.get('line')}: [{i.get('severity')}] {i.get('title')} ({i.get('tool')} {i.get('rule_id')})" for i in issues)
    prompt = (f"Project context:\n{context[:3000]}\n\nFile `{path}`:\n```python\n{source[:20000]}\n```\n\n"
              f"Confirmed findings to fix:\n{listing}\n\n")
    if failure:
        prompt += f"A previous repair attempt FAILED verification with this output:\n{failure[-4000:]}\nRefine the repair to fix this.\n\n"
    prompt += ('Return JSON {"code": "<the complete corrected file>", "explanation": "<what you changed and why>"}. '
               "Change only what is needed for the findings, keep public APIs and behaviour otherwise identical.")
    data = _extract_json(p.complete(SYSTEM, prompt, 8000))
    code = data.get("code", "")
    ast.parse(code)  # an unparsable answer is rejected, never installed
    return {"code": code, "explanation": str(data.get("explanation", "")), "provider": p.name, "model": p.model}


def generate_tests(path: str, original: str, improved: str) -> str:
    p = provider()
    if not p:
        raise AIUnavailable("No LLM provider is configured.")
    prompt = (f"Write a pytest module that verifies the improved version of `{path}` keeps the original behaviour and the fix works.\n"
              f"ORIGINAL:\n```python\n{original[:8000]}\n```\nIMPROVED:\n```python\n{improved[:8000]}\n```\n"
              'Return JSON {"tests": "<pytest source>"}. Tests must be deterministic and must not use network, files outside a tmp_path, or sleeps.')
    code = _extract_json(p.complete(SYSTEM, prompt, 4000)).get("tests", "")
    ast.parse(code)
    return code
