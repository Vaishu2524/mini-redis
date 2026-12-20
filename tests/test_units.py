"""Unit tests: parser aur Store bina network ke."""

import time

import pytest

from mini_redis import resp
from mini_redis.store import Store, now_ms


def test_parser_handles_split_packets():
    p = resp.Parser()
    msg = resp.command(b"SET", b"key", b"value")
    for i in range(len(msg)):               # ek-ek byte karke bhejo
        p.feed(msg[i:i + 1])
        cmds = p.commands()
        if i < len(msg) - 1:
            assert cmds == []
    assert cmds == [[b"SET", b"key", b"value"]]


def test_parser_handles_pipelined_commands():
    p = resp.Parser()
    p.feed(resp.command(b"PING") + resp.command(b"GET", b"a") + b"PING\r\n")
    assert p.commands() == [[b"PING"], [b"GET", b"a"], [b"PING"]]


def test_parser_rejects_garbage():
    p = resp.Parser()
    p.feed(b"*abc\r\n")
    with pytest.raises(resp.ProtocolError):
        p.commands()


def test_encoders():
    assert resp.bulk(None) == b"$-1\r\n"
    assert resp.bulk(b"hi") == b"$2\r\nhi\r\n"
    assert resp.integer(-2) == b":-2\r\n"
    assert resp.array([resp.integer(1)]) == b"*1\r\n:1\r\n"


def test_store_lru_order():
    s = Store(max_keys=2)
    s.set(b"a", b"1")
    s.set(b"b", b"2")
    s.get(b"a")
    s.set(b"c", b"3")
    assert s.get(b"b") is None and s.evicted == 1


def test_store_ttl_states():
    s = Store()
    assert s.ttl_ms(b"x") == -2
    s.set(b"x", b"1")
    assert s.ttl_ms(b"x") == -1
    s.expire_at(b"x", now_ms() + 50)
    assert 0 < s.ttl_ms(b"x") <= 50
    time.sleep(0.07)
    assert s.get(b"x") is None


def test_active_expire_cycle():
    s = Store()
    for i in range(100):
        s.set(f"k{i}".encode(), b"v", expire_at_ms=now_ms() - 1)
    s.set(b"keep", b"v")
    assert s.active_expire_cycle() == 100
    assert len(s) == 1
