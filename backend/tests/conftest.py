import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
import requests

BACKEND = Path(__file__).resolve().parents[1]
H = {"X-EVOXIS-Client": "test"}


def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="session")
def server():
    data = tempfile.mkdtemp(prefix="evoxis-test-")
    port, demo = _port(), _port()
    env = {**os.environ, "EVOXIS_DATA_DIR": data, "EVOXIS_PORT": str(port), "EVOXIS_DEMO_PORT": str(demo),
           "EVOXIS_ADMIN_EMAIL": "admin@test.local", "EVOXIS_ADMIN_PASSWORD": "AdminPass123",
           "EVOXIS_EXECUTION_MODE": "subprocess", "PYTHONPATH": str(BACKEND)}
    proc = subprocess.Popen([sys.executable, "-m", "evoxis"], cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            if requests.get(base + "/api/health", timeout=1).status_code == 200:
                break
        except requests.RequestException:
            time.sleep(0.25)
    else:
        proc.kill()
        pytest.fail("server did not start")
    yield base
    requests.post(base + "/api/demo-target/stop", headers=H, timeout=3)
    proc.terminate()
    proc.wait(timeout=10)


class Client:
    def __init__(self, base):
        self.base, self.s = base, requests.Session()
        self.s.headers.update(H)

    def req(self, method, path, **kw):
        return self.s.request(method, self.base + path, timeout=60, **kw)

    def get(self, p, **kw): return self.req("GET", p, **kw)
    def post(self, p, **kw): return self.req("POST", p, **kw)
    def patch(self, p, **kw): return self.req("PATCH", p, **kw)
    def put(self, p, **kw): return self.req("PUT", p, **kw)
    def delete(self, p, **kw): return self.req("DELETE", p, **kw)


@pytest.fixture(scope="session")
def make_user(server):
    def _make(email, password="Passw0rdX1"):
        c = Client(server)
        r = c.post("/api/auth/register", json={"email": email, "name": email.split("@")[0], "password": password})
        assert r.status_code == 200, r.text
        return c
    return _make


@pytest.fixture(scope="session")
def alice(make_user): return make_user("alice@test.local")


@pytest.fixture(scope="session")
def bob(make_user): return make_user("bob@test.local")


@pytest.fixture(scope="session")
def admin(server):
    c = Client(server)
    r = c.post("/api/auth/login", json={"email": "admin@test.local", "password": "AdminPass123"})
    assert r.status_code == 200, r.text
    return c


def wait(fn, timeout=90, every=0.4):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(every)
    raise AssertionError("timed out waiting")
