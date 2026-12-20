import asyncio
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import redis

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mini_redis.server import Server  # noqa: E402


def _run_in_thread(srv: Server):
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def runner():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(srv.start())
        ready.set()
        loop.run_forever()

    t = threading.Thread(target=runner, daemon=True)
    t.start()
    ready.wait(5)
    return loop


@pytest.fixture
def server(tmp_path):
    """Har test ke liye fresh server, random free port pe, AOF ke saath."""
    srv = Server(port=0, aof_path=str(tmp_path / "test.aof"), appendfsync="always")
    loop = _run_in_thread(srv)
    yield srv
    loop.call_soon_threadsafe(srv.close)
    loop.call_soon_threadsafe(loop.stop)


@pytest.fixture
def r(server):
    c = redis.Redis(port=server.port, decode_responses=True)
    yield c
    c.close()


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_process(port: int, aof: Path, *extra: str) -> subprocess.Popen:
    """Asli alag process mein server chalao (kill -9 test ke liye)."""
    p = subprocess.Popen([sys.executable, "-m", "mini_redis", "--port", str(port), "--aof", str(aof), *extra],
                         cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            redis.Redis(port=port).ping()
            return p
        except redis.ConnectionError:
            time.sleep(0.1)
    p.kill()
    raise RuntimeError("server did not start")
