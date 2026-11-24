"""Unit tests: fixers, analysis rules, archive safety, security helpers, monitoring classification."""
import ast
import io
import zipfile

import pytest

from evoxis import fixers, monitor, projects, security
from evoxis.analysis import builtin_security, complexity, upgrades


def test_password_hash_roundtrip():
    h = security.hash_password("Secret123")
    assert h != "Secret123" and security.verify_password("Secret123", h) and not security.verify_password("nope", h)
    assert not security.verify_password("x", "garbage")


def test_safe_join_blocks_traversal(tmp_path):
    with pytest.raises(ValueError):
        security.safe_join(tmp_path, "../x")
    with pytest.raises(ValueError):
        security.safe_join(tmp_path, "/etc/passwd")
    assert security.safe_join(tmp_path, "a/b.py").parent.name == "a"


def test_zip_rejects_traversal_and_bomb_limits(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../evil.py", "x")
    with pytest.raises(projects.ProjectError):
        projects.extract_zip(buf.getvalue())
    monkeypatch.setattr("evoxis.config.MAX_ZIP_FILES", 1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.py", "1")
        z.writestr("b.py", "2")
    with pytest.raises(projects.ProjectError):
        projects.extract_zip(buf.getvalue())


SRC = '''import yaml, requests

PASSWORD = "hunter22"

def f(x):
    try:
        data = yaml.load(x)
        r = requests.get("http://a")
        return eval(x)
    except:
        return None
'''


def test_builtin_security_rules():
    rules = {f["rule_id"] for f in builtin_security.scan(ast.parse(SRC))}
    assert {"SEC-SECRET", "SEC-YAML", "SEC-REQ-TIMEOUT", "SEC-EVAL"} <= rules
    sql = ast.parse('def q(c, n):\n    c.execute(f"SELECT * FROM t WHERE n={n}")\n')
    assert builtin_security.scan(sql)[0]["rule_id"] == "SEC-SQLI"
    safe = ast.parse('def q(c, n):\n    c.execute("SELECT * FROM t WHERE n=?", (n,))\n')
    assert not builtin_security.scan(safe)


def test_fixers_produce_valid_code():
    new, applied = fixers.apply_fixes(SRC, {"bare_except", "yaml_safe", "req_timeout", "secret_env", "literal_eval"})
    ast.parse(new)
    assert "except Exception:" in new and "yaml.safe_load(x)" in new and "timeout=30" in new
    assert 'os.environ.get("PASSWORD", "")' in new and "ast.literal_eval(x)" in new
    assert new.count("import os") == 1 and "import ast" in new
    assert {a["fixer"] for a in applied} == {"bare_except", "yaml_safe", "req_timeout", "secret_env", "literal_eval"}


def test_complexity():
    src = "def f(a):\n    if a and a > 1:\n        for i in a:\n            pass\n    return [x for x in a if x]\n"
    fn = complexity.functions(ast.parse(src))[0]
    assert fn["cc"] == 6 and fn["rank"] == "B"


def test_requirements_parser():
    deps = upgrades.parse_requirements("requests==2.19.0\nflask\n# c\npytest>=7 # x\n")
    assert [(d["name"], d["op"]) for d in deps] == [("requests", "=="), ("flask", ""), ("pytest", ">=")]


def test_anomaly_classification():
    svc = {"failure_threshold": 3, "degraded_latency_ms": 1000}
    ok = {"status_code": 200, "latency_ms": 10, "timed_out": 0}
    assert monitor.classify(svc, ok, 0)[0] == monitor.HEALTHY
    assert monitor.classify(svc, {**ok, "latency_ms": 5000}, 0)[0] == monitor.DEGRADED
    bad = {"status_code": 500, "latency_ms": 5, "timed_out": 0}
    assert monitor.classify(svc, bad, 1)[0] == monitor.DEGRADED and monitor.classify(svc, bad, 2)[0] == monitor.DEGRADED
    assert monitor.classify(svc, bad, 3)[0] == monitor.CRASHED
    to = {"status_code": None, "latency_ms": None, "timed_out": 1}
    assert monitor.classify(svc, to, 3)[0] == monitor.UNREACHABLE
