"""Shared helpers for the App 自动化 integration tests (port of zhice-api tests/conftest.py)."""
import os
import pathlib
import signal
import sqlite3
import subprocess
import sys
import time

import httpx

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
PKG = REPO / "deeptutor" / "services" / "appauto"
NODE = PKG / "assets" / "node" / "deeptutor_node.py"
BIN = HERE / "bin"
API_PORT = int(os.environ.get("APPAUTO_TEST_PORT", "18182"))
ORIGIN = f"http://127.0.0.1:{API_PORT}"
API = f"{ORIGIN}/api/appauto"
ALICE = {"Authorization": "Bearer tok-alice"}
BOB = {"Authorization": "Bearer tok-bob"}


def wait_http(url: str, timeout: float = 40):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"{url} 没有在 {timeout}s 内就绪")


class Service:
    """可以随时停止、强杀、重启的测试服务进程。"""

    def __init__(self, data_dir: str, extra_env: dict):
        self.data_dir = data_dir
        self.env = {**os.environ, "PYTHONPATH": str(REPO), "DEEPTUTOR_APPAUTO_DATA_DIR": data_dir,
                    "DEEPTUTOR_APPAUTO_PUBLIC_URL": API, "DEEPTUTOR_APPAUTO_STANDBY_WAIT": "3", **extra_env}
        self.proc = None
        self.log = open(os.path.join(data_dir, "service.log"), "ab")

    def start(self):
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "tests.appauto.harness_app:app", "--host", "127.0.0.1", "--port", str(API_PORT),
                                      "--no-access-log"], cwd=str(REPO), env=self.env, stdout=self.log, stderr=subprocess.STDOUT)
        wait_http(f"{API}/health")

    def stop(self, sig=signal.SIGTERM):
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(sig)
            self.proc.wait(timeout=20)
        self.proc = None

    def kill(self):
        self.stop(signal.SIGKILL)

    def restart(self, sig=signal.SIGTERM):
        self.stop(sig)
        self.start()

    def sql(self, query: str, params=()):
        with sqlite3.connect(os.path.join(self.data_dir, "appauto.db"), timeout=30) as c:
            cur = c.execute(query, params)
            out = cur.fetchall()
            c.commit()
            return out


def data(r: httpx.Response, status: int = 200):
    assert r.status_code == status, f"{r.request.method} {r.request.url} -> {r.status_code} {r.text[:400]}"
    return r.json().get("data")
