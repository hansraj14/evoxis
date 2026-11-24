"""Complexity / maintainability metrics. Uses Radon when importable; otherwise EVOXIS's own AST implementation."""
from __future__ import annotations

import ast
import io
import keyword
import math
import tokenize


def radon_version() -> str | None:
    try:
        import radon  # type: ignore
        return getattr(radon, "__version__", "installed")
    except Exception:  # noqa: BLE001
        return None


def rank(cc: int) -> str:
    for limit, r in ((5, "A"), (10, "B"), (20, "C"), (30, "D"), (40, "E")):
        if cc <= limit:
            return r
    return "F"


class _CC(ast.NodeVisitor):
    def __init__(self) -> None:
        self.score = 1

    def generic_visit(self, node: ast.AST) -> None:  # do not descend into nested function bodies
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and getattr(self, "_root", None) is not node:
            return
        super().generic_visit(node)

    def visit_If(self, n): self.score += 1; self.generic_visit(n)
    def visit_For(self, n): self.score += 1; self.generic_visit(n)
    def visit_AsyncFor(self, n): self.score += 1; self.generic_visit(n)
    def visit_While(self, n): self.score += 1; self.generic_visit(n)
    def visit_ExceptHandler(self, n): self.score += 1; self.generic_visit(n)
    def visit_Assert(self, n): self.score += 1; self.generic_visit(n)
    def visit_IfExp(self, n): self.score += 1; self.generic_visit(n)
    def visit_BoolOp(self, n): self.score += len(n.values) - 1; self.generic_visit(n)
    def visit_comprehension(self, n): self.score += 1 + len(n.ifs); self.generic_visit(n)
    def visit_match_case(self, n): self.score += 1; self.generic_visit(n)


def _function_cc(fn: ast.AST) -> int:
    v = _CC()
    v._root = fn  # type: ignore[attr-defined]
    for child in ast.iter_child_nodes(fn):
        v.visit(child)
    return v.score


def functions(tree: ast.AST) -> list[dict]:
    out: list[dict] = []

    def walk(node: ast.AST, prefix: str = "") -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _function_cc(child)
                out.append({"name": prefix + child.name, "line": child.lineno, "end_line": child.end_lineno,
                            "cc": cc, "rank": rank(cc)})
                walk(child, prefix + child.name + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)

    walk(tree)
    return out


def halstead_volume(source: str) -> float:
    operators: dict[str, int] = {}
    operands: dict[str, int] = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.OP or (tok.type == tokenize.NAME and keyword.iskeyword(tok.string)):
                operators[tok.string] = operators.get(tok.string, 0) + 1
            elif tok.type in (tokenize.NAME, tokenize.NUMBER, tokenize.STRING):
                operands[tok.string] = operands.get(tok.string, 0) + 1
    except (tokenize.TokenError, IndentationError):
        pass
    n = len(operators) + len(operands)
    big_n = sum(operators.values()) + sum(operands.values())
    return big_n * math.log2(n) if n > 1 and big_n else 0.0


def maintainability_index(source: str, total_cc: int) -> float:
    loc = sum(1 for line in source.splitlines() if line.strip() and not line.strip().startswith("#"))
    if loc == 0:
        return 100.0
    vol = max(halstead_volume(source), 1.0)
    mi = (171 - 5.2 * math.log(vol) - 0.23 * total_cc - 16.2 * math.log(loc)) * 100 / 171
    return max(0.0, min(100.0, mi))


def mi_rank(mi: float) -> str:
    return "A" if mi >= 20 else ("B" if mi >= 10 else "C")


def analyze_file(source: str, tree: ast.AST) -> dict:
    """Return {'functions': [...], 'mi': float, 'engine': 'radon'|'evoxis-ast', 'loc': int}."""
    rv = radon_version()
    if rv:
        try:
            from radon.complexity import cc_visit  # type: ignore
            from radon.metrics import mi_visit  # type: ignore
            blocks = cc_visit(source)
            fns = [{"name": b.fullname, "line": b.lineno, "end_line": b.endline, "cc": b.complexity,
                    "rank": rank(b.complexity)} for b in blocks if hasattr(b, "fullname")]
            return {"functions": fns, "mi": float(mi_visit(source, multi=True)), "engine": "radon",
                    "loc": len(source.splitlines())}
        except Exception:  # noqa: BLE001 - fall through to built-in implementation
            pass
    fns = functions(tree)
    total = sum(f["cc"] for f in fns) or 1
    return {"functions": fns, "mi": maintainability_index(source, total), "engine": "evoxis-ast",
            "loc": len(source.splitlines())}
