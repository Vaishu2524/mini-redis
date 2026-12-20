"""
RESP (REdis Serialization Protocol) parser aur encoder.

Client command aise bhejta hai (array of bulk strings):
    *3\r\n$3\r\nSET\r\n$4\r\nname\r\n$5\r\nvaish\r\n
      |      |            |
      |      |            +-- "$5" = agla string 5 bytes ka
      |      +-- "$3" = 3 bytes ka string "SET"
      +-- "*3" = array mein 3 items

Reply types:
    +OK\r\n            simple string
    -ERR msg\r\n       error
    :42\r\n            integer
    $5\r\nhello\r\n    bulk string      ($-1\r\n = nil)
    *2\r\n...          array
"""

from __future__ import annotations

CRLF = b"\r\n"


class ProtocolError(Exception):
    pass


class Parser:
    """
    Incremental parser. TCP pe data tukdon mein aata hai: ek command do packets
    mein bhi aa sakta hai, ya ek packet mein 100 commands (pipelining).
    Isliye bytes buffer mein jodte jao, aur jitne poore commands ban sakein utne nikalo.
    """

    def __init__(self) -> None:
        self.buf = bytearray()

    def feed(self, data: bytes) -> None:
        self.buf.extend(data)

    def commands(self) -> list[list[bytes]]:
        out = []
        while True:
            cmd, consumed = self._parse_one(0)
            if cmd is None:
                break
            del self.buf[:consumed]
            if cmd:
                out.append(cmd)
        return out

    def _parse_one(self, pos: int):
        if pos >= len(self.buf):
            return None, 0
        if self.buf[pos:pos + 1] != b"*":
            return self._parse_inline(pos)          # e.g. telnet se "PING\r\n"
        end = self.buf.find(CRLF, pos)
        if end == -1:
            return None, 0
        try:
            n = int(self.buf[pos + 1:end])
        except ValueError:
            raise ProtocolError("invalid multibulk length")
        pos = end + 2
        items = []
        for _ in range(n):
            if pos >= len(self.buf):
                return None, 0
            if self.buf[pos:pos + 1] != b"$":
                raise ProtocolError("expected '$'")
            end = self.buf.find(CRLF, pos)
            if end == -1:
                return None, 0
            size = int(self.buf[pos + 1:end])
            start = end + 2
            if len(self.buf) < start + size + 2:
                return None, 0                        # poora data abhi nahi aaya, wait karo
            items.append(bytes(self.buf[start:start + size]))
            pos = start + size + 2
        return items, pos

    def _parse_inline(self, pos: int):
        end = self.buf.find(b"\n", pos)
        if end == -1:
            return None, 0
        line = bytes(self.buf[pos:end]).rstrip(b"\r")
        return line.split(), end + 1


# ---------------------------------------------------------------- encoders
def simple(s: str) -> bytes:
    return b"+" + s.encode() + CRLF


def error(msg: str) -> bytes:
    return b"-" + msg.encode() + CRLF


def integer(n: int) -> bytes:
    return b":" + str(n).encode() + CRLF


def bulk(b: bytes | None) -> bytes:
    if b is None:
        return b"$-1\r\n"
    return b"$" + str(len(b)).encode() + CRLF + b + CRLF


def array(items: list[bytes] | None) -> bytes:
    """items = already-encoded replies."""
    if items is None:
        return b"*-1\r\n"
    return b"*" + str(len(items)).encode() + CRLF + b"".join(items)


def command(*args: bytes) -> bytes:
    """Ek command ko RESP array mein encode karo (AOF file mein likhne ke liye)."""
    return array([bulk(a) for a in args])


OK = simple("OK")
NIL = bulk(None)
