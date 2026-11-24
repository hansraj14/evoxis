"""EVOXIS built-in AST security rules.

These are EVOXIS's own checks (NOT Bandit). They run when Bandit is not installed, and add
data-flow-lite rules (dynamic SQL / shell strings) that complement Ruff's flake8-bandit (S) rules.
"""
from __future__ import annotations

import ast
import re

SECRET_NAME = re.compile(r"(password|passwd|pwd|secret|api[_-]?key|apikey|token|private[_-]?key|access[_-]?key)", re.I)
PLACEHOLDER = re.compile(r"^(|\*+|x+|changeme|change_me|your[-_ ].*|<.*>|\$\{.*\}|none|null|todo)$", re.I)
SQL_KEYWORDS = re.compile(r"\b(select|insert|update|delete|drop|create|alter|where|from)\b", re.I)
REQ_FUNCS = {"get", "post", "put", "delete", "patch", "head", "options", "request"}


def _dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _is_dynamic_string(node: ast.AST) -> bool:
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(v, ast.FormattedValue) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
        return _string_ish(node.left) or _string_ish(node.right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return _string_ish(node.func.value)
    return False


def _string_ish(node: ast.AST) -> bool:
    return (isinstance(node, ast.Constant) and isinstance(node.value, str)) or isinstance(node, ast.JoinedStr) \
        or _is_dynamic_string(node)


def _kw(call: ast.Call, name: str):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _const_str_text(node: ast.AST) -> str:
    """Concatenate the literal text parts of a (possibly dynamic) string expression."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            out.append(n.value)
    return " ".join(out)


def scan(tree: ast.AST) -> list[dict]:
    findings: list[dict] = []

    def add(node: ast.AST, rule: str, title: str, severity: str, fixable: bool = False) -> None:
        findings.append({"line": getattr(node, "lineno", 1), "end_line": getattr(node, "end_lineno", None),
                         "col": getattr(node, "col_offset", 0) + 1, "rule_id": rule, "title": title,
                         "severity": severity, "fixable": fixable})

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _dotted(node.func)
            short = name.split(".")[-1]
            # eval / exec
            if name in ("eval", "exec") and node.args and not isinstance(node.args[0], ast.Constant):
                add(node, "SEC-EVAL", f"`{name}()` called with a non-constant argument", "Critical")
            # shell execution
            if name in ("os.system", "os.popen"):
                dynamic = bool(node.args) and not isinstance(node.args[0], ast.Constant)
                add(node, "SEC-SHELL", f"`{name}` runs a shell command" + (" built dynamically" if dynamic else ""),
                    "Critical" if dynamic else "High")
            if name.startswith("subprocess.") and short in ("run", "call", "check_call", "check_output", "Popen"):
                sh = _kw(node, "shell")
                if isinstance(sh, ast.Constant) and sh.value is True:
                    dynamic = bool(node.args) and _is_dynamic_string(node.args[0])
                    add(node, "SEC-SHELL", "subprocess call with `shell=True`" + (" and a dynamically built command" if dynamic else ""),
                        "Critical" if dynamic else "High")
            # SQL injection
            if short in ("execute", "executemany", "executescript") and node.args and _is_dynamic_string(node.args[0]):
                text = _const_str_text(node.args[0])
                if SQL_KEYWORDS.search(text):
                    add(node, "SEC-SQLI", "SQL query built with string formatting / concatenation", "Critical")
            # pickle / marshal
            if name in ("pickle.load", "pickle.loads", "cPickle.load", "cPickle.loads", "marshal.load", "marshal.loads"):
                add(node, "SEC-PICKLE", f"`{name}` deserialises untrusted-capable data", "High")
            # yaml.load without SafeLoader
            if name == "yaml.load":
                loader = _kw(node, "Loader") or (node.args[1] if len(node.args) > 1 else None)
                if loader is None or "Safe" not in _dotted(loader):
                    add(node, "SEC-YAML", "`yaml.load` without a safe loader", "High", fixable=True)
            # weak hashes
            if name in ("hashlib.md5", "hashlib.sha1"):
                uses = _kw(node, "usedforsecurity")
                if not (isinstance(uses, ast.Constant) and uses.value is False):
                    add(node, "SEC-WEAKHASH", f"Weak hash function `{name}`", "Medium")
            # requests without timeout / verify=False
            if name.startswith(("requests.", "httpx.")) and short in REQ_FUNCS:
                if _kw(node, "timeout") is None:
                    add(node, "SEC-REQ-TIMEOUT", f"`{name}` called without a timeout", "Medium", fixable=True)
                v = _kw(node, "verify")
                if isinstance(v, ast.Constant) and v.value is False:
                    add(node, "SEC-TLS", "TLS certificate verification disabled (`verify=False`)", "High")
            # debug mode
            if short == "run" and _kw(node, "debug") is not None:
                d = _kw(node, "debug")
                if isinstance(d, ast.Constant) and d.value is True:
                    add(node, "SEC-DEBUG", "Application started with `debug=True`", "High")
            if name == "tempfile.mktemp":
                add(node, "SEC-TMP", "Insecure `tempfile.mktemp`", "Medium")
        # hard-coded secrets
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for t in node.targets:
                tname = t.id if isinstance(t, ast.Name) else (t.attr if isinstance(t, ast.Attribute) else "")
                if tname and SECRET_NAME.search(tname) and not PLACEHOLDER.match(node.value.value.strip()):
                    add(node, "SEC-SECRET", f"Hard-coded secret in `{tname}`", "High")
        if isinstance(node, ast.AnnAssign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) \
                and isinstance(node.target, ast.Name) and SECRET_NAME.search(node.target.id) \
                and not PLACEHOLDER.match(node.value.value.strip()):
            add(node, "SEC-SECRET", f"Hard-coded secret in `{node.target.id}`", "High")
    return findings
