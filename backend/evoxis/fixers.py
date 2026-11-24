"""Deterministic, AST-guided code fixers used by the repair engine (no LLM required).

Each fixer re-scans the *current* source, so line numbers never go stale between edits.
Ruff-owned rules (unused imports, `== None`, mutable defaults, pyupgrade ...) are fixed through Ruff itself in repair.py.
"""
from __future__ import annotations

import ast
import re

from .analysis.builtin_security import PLACEHOLDER, REQ_FUNCS, SECRET_NAME, _dotted, _kw

# issue rule_id -> fixer key
RULE_TO_FIXER = {
    "E722": "bare_except",
    "SEC-YAML": "yaml_safe", "S506": "yaml_safe",
    "SEC-REQ-TIMEOUT": "req_timeout", "S113": "req_timeout",
    "SEC-SECRET": "secret_env", "S105": "secret_env",
    "SEC-EVAL": "literal_eval", "S307": "literal_eval",
    "SEC-TLS": "tls_verify",
    "SEC-DEBUG": "debug_off",
}
FIXER_DESCRIPTIONS = {
    "bare_except": "Replaced bare `except:` with `except Exception:`",
    "yaml_safe": "Replaced `yaml.load` with `yaml.safe_load`",
    "req_timeout": "Added `timeout=30` to an HTTP request",
    "secret_env": "Moved a hard-coded secret into an environment variable",
    "literal_eval": "Replaced `eval()` with `ast.literal_eval()`",
    "tls_verify": "Re-enabled TLS certificate verification",
    "debug_off": "Disabled `debug=True`",
}


class _Doc:
    def __init__(self, source: str) -> None:
        self.source = source
        self.lines = source.splitlines(keepends=True)
        self.starts = []
        pos = 0
        for ln in self.lines:
            self.starts.append(pos)
            pos += len(ln)

    def idx(self, lineno: int, col_bytes: int) -> int:
        line = self.lines[lineno - 1]
        col = len(line.encode("utf-8")[:col_bytes].decode("utf-8", errors="ignore"))
        return self.starts[lineno - 1] + col

    def span(self, node: ast.AST) -> tuple[int, int]:
        return self.idx(node.lineno, node.col_offset), self.idx(node.end_lineno, node.end_col_offset)  # type: ignore[attr-defined]


def _apply(source: str, edits: list[tuple]) -> tuple[str, list[dict]]:
    """edits: (start, end, replacement, fixer_key, lineno, symbol). Non-overlapping, applied back to front."""
    edits = sorted(edits, key=lambda e: e[0], reverse=True)
    applied, last_start = [], len(source) + 1
    out = source
    for start, end, repl, key, line, symbol in edits:
        if end > last_start:
            continue  # overlaps an edit already applied; the next repair pass can handle it
        out = out[:start] + repl + out[end:]
        last_start = start
        applied.append({"fixer": key, "line": line, "symbol": symbol, "description": FIXER_DESCRIPTIONS[key]})
    applied.reverse()
    return out, applied


def _function_spans(tree: ast.AST) -> list[tuple[int, int, str]]:
    out = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((n.lineno, n.end_lineno or n.lineno, n.name))
    return out


def _sym(spans: list[tuple[int, int, str]], line: int) -> str:
    best = None
    for a, b, name in spans:
        if a <= line <= b and (best is None or a >= best[0]):
            best = (a, name)
    return best[1] if best else "<module>"


def ensure_import(source: str, module: str) -> str:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    for n in tree.body:
        if isinstance(n, ast.Import) and any(a.name == module and not a.asname for a in n.names):
            return source
    insert_after = 0
    for i, n in enumerate(tree.body):
        is_doc = i == 0 and isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant) and isinstance(n.value.value, str)
        is_future = isinstance(n, ast.ImportFrom) and n.module == "__future__"
        if is_doc or is_future:
            insert_after = n.end_lineno or insert_after
        else:
            break
    lines = source.splitlines(keepends=True)
    lines.insert(insert_after, f"import {module}\n")
    return "".join(lines)


def apply_fixes(source: str, fixers: set[str]) -> tuple[str, list[dict]]:
    """Apply the requested fixers. Returns (new_source, applied_changes)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source, []
    doc = _Doc(source)
    edits: list[tuple] = []
    spans = _function_spans(tree)
    need_imports: set[str] = set()
    for node in ast.walk(tree):
        if "bare_except" in fixers and isinstance(node, ast.ExceptHandler) and node.type is None:
            s = doc.idx(node.lineno, node.col_offset)
            m = re.match(r"except\s*:", source[s:])
            if m:
                edits.append((s, s + m.end(), "except Exception:", "bare_except", node.lineno, _sym(spans, node.lineno)))
        if isinstance(node, ast.Call):
            name = _dotted(node.func)
            short = name.split(".")[-1]
            if "yaml_safe" in fixers and name == "yaml.load" and node.args:
                loader = _kw(node, "Loader") or (node.args[1] if len(node.args) > 1 else None)
                if loader is None or "Safe" not in _dotted(loader):
                    a0 = ast.get_source_segment(source, node.args[0]) or ""
                    s, e = doc.span(node)
                    edits.append((s, e, f"yaml.safe_load({a0})", "yaml_safe", node.lineno, _sym(spans, node.lineno)))
            if "req_timeout" in fixers and name.startswith(("requests.", "httpx.")) and short in REQ_FUNCS \
                    and _kw(node, "timeout") is None:
                s, e = doc.span(node)
                seg = source[s:e]
                inner = seg[:-1].rstrip().rstrip(",")
                sep = "" if inner.endswith("(") else ", "
                edits.append((s, e, f"{inner}{sep}timeout=30)", "req_timeout", node.lineno, _sym(spans, node.lineno)))
            if "literal_eval" in fixers and name == "eval" and node.args and not isinstance(node.args[0], ast.Constant):
                s, e = doc.span(node.func)
                edits.append((s, e, "ast.literal_eval", "literal_eval", node.lineno, _sym(spans, node.lineno)))
                need_imports.add("ast")
            if "tls_verify" in fixers and name.startswith(("requests.", "httpx.")):
                v = _kw(node, "verify")
                if isinstance(v, ast.Constant) and v.value is False:
                    s, e = doc.span(v)
                    edits.append((s, e, "True", "tls_verify", node.lineno, _sym(spans, node.lineno)))
            if "debug_off" in fixers and short == "run":
                d = _kw(node, "debug")
                if isinstance(d, ast.Constant) and d.value is True:
                    s, e = doc.span(d)
                    edits.append((s, e, "False", "debug_off", node.lineno, _sym(spans, node.lineno)))
        if "secret_env" in fixers and isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            tname = node.targets[0].id
            if SECRET_NAME.search(tname) and not PLACEHOLDER.match(node.value.value.strip()):
                s, e = doc.span(node.value)
                edits.append((s, e, f'os.environ.get("{tname.upper()}", "")', "secret_env", node.lineno, tname))
                need_imports.add("os")
    new, applied = _apply(source, edits)
    if applied:
        if "ast" in need_imports and any(a["fixer"] == "literal_eval" for a in applied):
            new = ensure_import(new, "ast")
        if "os" in need_imports and any(a["fixer"] == "secret_env" for a in applied):
            new = ensure_import(new, "os")
        try:
            ast.parse(new)
        except SyntaxError:
            return source, []  # never emit a fix that breaks the file
    return new, applied
