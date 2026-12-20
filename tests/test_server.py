"""
Integration tests: official redis-py client se humara server use karo.
Agar ye pass hote hain, matlab server sach mein Redis protocol bolta hai.
"""

import signal
import threading
import time

import pytest
import redis

from conftest import free_port, start_process


# ---------------------------------------------------------------- basics
def test_ping_echo(r):
    assert r.ping() is True
    assert r.echo("hello") == "hello"


def test_set_get_overwrite(r):
    assert r.set("name", "vaishali") is True
    assert r.get("name") == "vaishali"
    r.set("name", "v2")
    assert r.get("name") == "v2"
    assert r.get("missing") is None


def test_binary_safe_values(server):
    c = redis.Redis(port=server.port)
    blob = bytes(range(256)) + b"\r\n$*"
    c.set(b"bin", blob)
    assert c.get(b"bin") == blob


def test_del_exists_dbsize(r):
    r.set("a", 1), r.set("b", 2)
    assert r.exists("a", "b", "c") == 2
    assert r.delete("a", "c") == 1
    assert r.dbsize() == 1


def test_incr_decr_incrby(r):
    assert r.incr("n") == 1
    assert r.incrby("n", 10) == 11
    assert r.decr("n") == 10
    r.set("s", "abc")
    with pytest.raises(redis.ResponseError, match="not an integer"):
        r.incr("s")


def test_keys_pattern(r):
    for k in ["user:1", "user:2", "post:1"]:
        r.set(k, "x")
    assert sorted(r.keys("user:*")) == ["user:1", "user:2"]


def test_set_nx_xx(r):
    assert r.set("k", "1", nx=True) is True
    assert r.set("k", "2", nx=True) is None
    assert r.set("new", "1", xx=True) is None
    assert r.set("k", "3", xx=True) is True
    assert r.get("k") == "3"


def test_errors_do_not_close_connection(r):
    with pytest.raises(redis.ResponseError, match="unknown command"):
        r.execute_command("NOPE")
    with pytest.raises(redis.ResponseError, match="wrong number of arguments"):
        r.execute_command("GET")
    assert r.ping()


def test_flushall(r):
    r.set("a", 1)
    r.flushall()
    assert r.dbsize() == 0


# ---------------------------------------------------------------- expiry
def test_expire_and_ttl(r):
    r.set("t", "v")
    assert r.ttl("t") == -1
    assert r.expire("t", 100)
    assert 99 <= r.ttl("t") <= 100
    assert r.persist("t")
    assert r.ttl("t") == -1
    assert r.ttl("missing") == -2


def test_set_px_expires(r):
    r.set("short", "v", px=150)
    assert r.get("short") == "v"
    time.sleep(0.25)
    assert r.get("short") is None          # lazy expiry


def test_active_expiry_removes_untouched_keys(server, r):
    for i in range(200):
        r.set(f"tmp:{i}", "v", px=50)
    time.sleep(0.6)                        # koi access nahi kiya, phir bhi background cycle hata de
    assert len(server.store) == 0
    assert server.store.expired >= 200


def test_set_clears_old_ttl(r):
    r.set("k", "v", ex=100)
    r.set("k", "v2")
    assert r.ttl("k") == -1


# ---------------------------------------------------------------- performance-ish
def test_pipelining(r):
    pipe = r.pipeline(transaction=False)
    for i in range(1000):
        pipe.set(f"p:{i}", i)
    pipe.get("p:999")
    out = pipe.execute()
    assert out[-1] == "999" and all(out[:-1])


def test_many_concurrent_clients(server):
    errors = []

    def worker(n):
        try:
            c = redis.Redis(port=server.port)
            for i in range(200):
                c.incr("counter")
            c.close()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert int(redis.Redis(port=server.port).get("counter")) == 20 * 200   # koi increment khoya nahi


def test_large_value_split_across_packets(r):
    big = "x" * 2_000_000                   # 2 MB: TCP pe kai tukdon mein aayega
    r.set("big", big)
    assert r.get("big") == big


# ---------------------------------------------------------------- persistence
def test_kill_minus_9_recovery(tmp_path):
    port, aof = free_port(), tmp_path / "crash.aof"
    p = start_process(port, aof, "--appendfsync", "always")
    c = redis.Redis(port=port, decode_responses=True)
    for i in range(500):
        c.set(f"k{i}", i)
    c.incrby("total", 42)
    c.set("ttl_key", "v", ex=1000)
    c.delete("k0")
    p.send_signal(signal.SIGKILL)          # bina warning ke process maaro
    p.wait()

    p2 = start_process(port, aof)
    c2 = redis.Redis(port=port, decode_responses=True)
    try:
        assert c2.dbsize() == 501          # 500 - 1 deleted + total + ttl_key
        assert c2.get("k499") == "499" and c2.get("k0") is None
        assert c2.get("total") == "42"
        assert 990 <= c2.ttl("ttl_key") <= 1000   # TTL bhi bacha (absolute PEXPIREAT ki wajah se)
    finally:
        p2.kill()


def test_expired_keys_stay_expired_after_replay(tmp_path):
    port, aof = free_port(), tmp_path / "exp.aof"
    p = start_process(port, aof)
    c = redis.Redis(port=port)
    c.set("gone", "v", px=100)
    p.kill()
    p.wait()
    time.sleep(0.2)
    p2 = start_process(port, aof)
    try:
        assert redis.Redis(port=port).get("gone") is None
    finally:
        p2.kill()


# ---------------------------------------------------------------- eviction
def test_lru_eviction(tmp_path):
    port = free_port()
    p = start_process(port, tmp_path / "lru.aof", "--max-keys", "3")
    c = redis.Redis(port=port, decode_responses=True)
    try:
        c.set("a", 1), c.set("b", 2), c.set("c", 3)
        c.get("a")                         # a ab recently used hai
        c.set("d", 4)                      # limit cross: least recently used = b
        assert c.get("b") is None
        assert {c.get("a"), c.get("c"), c.get("d")} == {"1", "3", "4"}
    finally:
        p.kill()
