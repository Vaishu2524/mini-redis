"""
Commands: har Redis command ek class hai (Command pattern).

Naya command add karna = ek nayi class likho + @register lagao. Server ko badalna
nahi padta (Open/Closed principle). Har class batati hai:
    name     : command ka naam
    arity    : kitne arguments chahiye (negative = "kam se kam itne")
    is_write : kya ye data badalta hai? (sirf write commands AOF mein jaate hain)
    execute(): asli kaam. Returns (reply_bytes, aof_entries)
               aof_entries = AOF file mein kya likhna hai (deterministic form mein)
"""

from __future__ import annotations

import fnmatch
from typing import ClassVar

from . import resp
from .store import Store, now_ms

REGISTRY: dict[bytes, "Command"] = {}


class CommandError(Exception):
    pass


def register(cls):
    REGISTRY[cls.name.encode()] = cls()
    return cls


class Command:
    name: ClassVar[str] = ""
    arity: ClassVar[int] = 1
    is_write: ClassVar[bool] = False

    def check_arity(self, args: list[bytes]) -> None:
        n = len(args) + 1
        if (self.arity > 0 and n != self.arity) or (self.arity < 0 and n < -self.arity):
            raise CommandError(f"ERR wrong number of arguments for '{self.name.lower()}' command")

    def execute(self, store: Store, args: list[bytes]) -> tuple[bytes, list[bytes]]:
        raise NotImplementedError


def _int(b: bytes) -> int:
    try:
        return int(b)
    except ValueError:
        raise CommandError("ERR value is not an integer or out of range")


# ================================================================ connection
@register
class Ping(Command):
    name, arity = "PING", -1

    def execute(self, store, args):
        return (resp.bulk(args[0]) if args else resp.simple("PONG")), []


@register
class Echo(Command):
    name, arity = "ECHO", 2

    def execute(self, store, args):
        return resp.bulk(args[0]), []


# ================================================================ strings
@register
class Set(Command):
    """SET key value [EX seconds | PX ms] [NX | XX] [KEEPTTL]"""
    name, arity, is_write = "SET", -3, True

    def execute(self, store, args):
        key, value, opts = args[0], args[1], [a.upper() for a in args[2:]]
        expire_at, nx, xx, keep = None, False, False, False
        i = 0
        while i < len(opts):
            o = opts[i]
            if o in (b"EX", b"PX") and i + 1 < len(opts):
                n = _int(args[2 + i + 1])
                if n <= 0:
                    raise CommandError("ERR invalid expire time in 'set' command")
                expire_at = now_ms() + (n * 1000 if o == b"EX" else n)
                i += 2
                continue
            if o == b"NX":
                nx = True
            elif o == b"XX":
                xx = True
            elif o == b"KEEPTTL":
                keep = True
            else:
                raise CommandError("ERR syntax error")
            i += 1
        if nx and xx:
            raise CommandError("ERR syntax error")
        exists = store.exists(key)
        if (nx and exists) or (xx and not exists):
            return resp.NIL, []
        store.set(key, value, expire_at, keep_ttl=keep)
        # AOF mein relative "EX 10" nahi, absolute time likho: replay kal bhi ho to sahi rahe
        aof = [resp.command(b"SET", key, value)]
        if expire_at is not None:
            aof.append(resp.command(b"PEXPIREAT", key, str(expire_at).encode()))
        elif keep and store.ttl_ms(key) > 0:
            aof = [resp.command(b"SET", key, value, b"KEEPTTL")]
        return resp.OK, aof


@register
class Get(Command):
    name, arity = "GET", 2

    def execute(self, store, args):
        return resp.bulk(store.get(args[0])), []


@register
class Del(Command):
    name, arity, is_write = "DEL", -2, True

    def execute(self, store, args):
        deleted = [k for k in args if store.delete(k)]
        aof = [resp.command(b"DEL", *deleted)] if deleted else []
        return resp.integer(len(deleted)), aof


@register
class Exists(Command):
    name, arity = "EXISTS", -2

    def execute(self, store, args):
        return resp.integer(sum(store.exists(k) for k in args)), []


class _IncrBase(Command):
    is_write = True

    def _apply(self, store, key: bytes, delta: int):
        cur = store.get(key)
        n = _int(cur) if cur is not None else 0
        n += delta
        store.set(key, str(n).encode(), keep_ttl=True)
        return resp.integer(n), [resp.command(b"SET", key, str(n).encode(), b"KEEPTTL")]


@register
class Incr(_IncrBase):
    name, arity = "INCR", 2

    def execute(self, store, args):
        return self._apply(store, args[0], 1)


@register
class Decr(_IncrBase):
    name, arity = "DECR", 2

    def execute(self, store, args):
        return self._apply(store, args[0], -1)


@register
class IncrBy(_IncrBase):
    name, arity = "INCRBY", 3

    def execute(self, store, args):
        return self._apply(store, args[0], _int(args[1]))


@register
class DecrBy(_IncrBase):
    name, arity = "DECRBY", 3

    def execute(self, store, args):
        return self._apply(store, args[0], -_int(args[1]))


# ================================================================ expiry
@register
class Expire(Command):
    name, arity, is_write = "EXPIRE", 3, True

    def execute(self, store, args):
        at = now_ms() + _int(args[1]) * 1000
        ok = store.expire_at(args[0], at)
        aof = [resp.command(b"PEXPIREAT", args[0], str(at).encode())] if ok else []
        return resp.integer(int(ok)), aof


@register
class PExpire(Command):
    name, arity, is_write = "PEXPIRE", 3, True

    def execute(self, store, args):
        at = now_ms() + _int(args[1])
        ok = store.expire_at(args[0], at)
        aof = [resp.command(b"PEXPIREAT", args[0], str(at).encode())] if ok else []
        return resp.integer(int(ok)), aof


@register
class PExpireAt(Command):
    name, arity, is_write = "PEXPIREAT", 3, True

    def execute(self, store, args):
        ok = store.expire_at(args[0], _int(args[1]))
        return resp.integer(int(ok)), ([resp.command(b"PEXPIREAT", *args)] if ok else [])


@register
class Ttl(Command):
    name, arity = "TTL", 2

    def execute(self, store, args):
        ms = store.ttl_ms(args[0])
        return resp.integer(ms if ms < 0 else (ms + 999) // 1000), []


@register
class PTtl(Command):
    name, arity = "PTTL", 2

    def execute(self, store, args):
        return resp.integer(store.ttl_ms(args[0])), []


@register
class Persist(Command):
    name, arity, is_write = "PERSIST", 2, True

    def execute(self, store, args):
        ok = store.persist(args[0])
        return resp.integer(int(ok)), ([resp.command(b"PERSIST", args[0])] if ok else [])


# ================================================================ keyspace
@register
class Keys(Command):
    name, arity = "KEYS", 2

    def execute(self, store, args):
        pat = args[0].decode(errors="replace")
        return resp.array([resp.bulk(k) for k in store.keys()
                           if fnmatch.fnmatchcase(k.decode(errors="replace"), pat)]), []


@register
class DbSize(Command):
    name, arity = "DBSIZE", 1

    def execute(self, store, args):
        return resp.integer(len(store)), []


@register
class FlushAll(Command):
    name, arity, is_write = "FLUSHALL", -1, True

    def execute(self, store, args):
        store.flush()
        return resp.OK, [resp.command(b"FLUSHALL")]


@register
class FlushDb(FlushAll):
    name = "FLUSHDB"


# ================================================================ admin
@register
class Info(Command):
    name, arity = "INFO", -1

    def execute(self, store, args):
        text = (f"# Server\r\nredis_version:7.0.0-mini\r\n# Keyspace\r\nkeys:{len(store)}\r\n"
                f"expired_keys:{store.expired}\r\nevicted_keys:{store.evicted}\r\n")
        return resp.bulk(text.encode()), []


@register
class Config(Command):
    """redis-benchmark aur redis-cli start pe CONFIG GET bhejte hain; khaali jawab kaafi hai."""
    name, arity = "CONFIG", -2

    def execute(self, store, args):
        return resp.array([]), []


@register
class CommandCmd(Command):
    """redis-cli connect hote hi 'COMMAND DOCS' bhejta hai."""
    name, arity = "COMMAND", -1

    def execute(self, store, args):
        return resp.array([]), []


@register
class Select(Command):
    name, arity = "SELECT", 2

    def execute(self, store, args):
        if args[0] != b"0":
            raise CommandError("ERR DB index is out of range (only db 0 supported)")
        return resp.OK, []


def dispatch(store: Store, parts: list[bytes]) -> tuple[bytes, list[bytes]]:
    """Ek parsed command chalao. Errors ko RESP error reply mein badlo (connection band nahi)."""
    cmd = REGISTRY.get(parts[0].upper())
    if cmd is None:
        return resp.error(f"ERR unknown command '{parts[0].decode(errors='replace')}'"), []
    try:
        cmd.check_arity(parts[1:])
        return cmd.execute(store, parts[1:])
    except CommandError as e:
        return resp.error(str(e)), []
