"""
AOF (Append-Only File) persistence.

Har write command (SET, DEL, EXPIRE ...) RESP format mein file ke end mein likho.
Server restart pe file shuru se padho aur commands dobara chalao (replay) -> data wapas.

fsync policy (data safety vs speed ka trade-off):
    always   : har write ke baad fsync. Sabse safe, sabse slow.
    everysec : har second fsync (default). Crash pe max ~1 sec ka data ja sakta hai.
    no       : OS pe chhod do. Sabse fast, OS crash pe zyada data loss.

Note: `kill -9` sirf process ko maarta hai; jo write() ho chuka woh OS ke paas hai, bachega.
fsync sirf power cut / OS crash ke liye matter karta hai.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from .resp import Parser
from .store import Store


class AOF:
    def __init__(self, path: str | Path, fsync: str = "everysec") -> None:
        if fsync not in ("always", "everysec", "no"):
            raise ValueError("fsync must be always | everysec | no")
        self.path = Path(path)
        self.fsync = fsync
        self._f = open(self.path, "ab", buffering=0)   # unbuffered: write() seedha OS ko
        self._last_sync = time.monotonic()
        self.writes = 0

    def append(self, entries: list[bytes]) -> None:
        if not entries:
            return
        self._f.write(b"".join(entries))
        self.writes += len(entries)
        if self.fsync == "always":
            os.fsync(self._f.fileno())

    def tick(self) -> None:
        """Server har ~100 ms bulata hai."""
        if self.fsync == "everysec" and time.monotonic() - self._last_sync >= 1:
            os.fsync(self._f.fileno())
            self._last_sync = time.monotonic()

    def close(self) -> None:
        try:
            os.fsync(self._f.fileno())
        finally:
            self._f.close()


def replay(path: str | Path, store: Store) -> int:
    """AOF file padho aur saare commands store pe chalao. Returns kitne commands chale."""
    from .commands import dispatch

    path = Path(path)
    if not path.exists():
        return 0
    parser = Parser()
    parser.feed(path.read_bytes())
    count = 0
    for parts in parser.commands():
        dispatch(store, parts)
        count += 1
    # Agar crash ke waqt aadha command likha gaya tha, woh buffer mein bacha rahega: ignore.
    return count
