"""
Store: in-memory key-value data + expiry + LRU eviction.

Data structures:
    _data:    OrderedDict[key -> value]   insertion/access order = LRU order
    _expires: dict[key -> expire_at_ms]   sirf un keys ke liye jinpe TTL hai

Expiry 2 tarike se (real Redis jaisa):
    1. Lazy:   key access karte waqt check karo, expire ho gayi to delete
    2. Active: background mein har 100 ms random keys sample karo aur expired delete karo
               (warna jo keys kabhi access nahi hoti, woh memory mein padi rehti)
"""

from __future__ import annotations

import random
import time
from collections import OrderedDict


def now_ms() -> int:
    return int(time.time() * 1000)


class Store:
    def __init__(self, max_keys: int = 0) -> None:
        self._data: OrderedDict[bytes, bytes] = OrderedDict()
        self._expires: dict[bytes, int] = {}
        self.max_keys = max_keys          # 0 = no limit
        self.evicted = 0
        self.expired = 0

    # ------------------------------------------------------------ internals
    def _is_expired(self, key: bytes) -> bool:
        exp = self._expires.get(key)
        return exp is not None and exp <= now_ms()

    def _remove(self, key: bytes) -> None:
        self._data.pop(key, None)
        self._expires.pop(key, None)

    def _check(self, key: bytes) -> bool:
        """Lazy expiry. True agar key exist karti hai (aur valid hai)."""
        if key not in self._data:
            return False
        if self._is_expired(key):
            self._remove(key)
            self.expired += 1
            return False
        return True

    def _touch(self, key: bytes) -> None:
        self._data.move_to_end(key)       # O(1): ab ye "most recently used" hai

    def _evict_if_needed(self) -> None:
        """LRU eviction: limit cross ho to sabse purani use hui key hatao."""
        while self.max_keys and len(self._data) > self.max_keys:
            oldest = next(iter(self._data))   # OrderedDict ka pehla = least recently used
            self._remove(oldest)
            self.evicted += 1

    # ------------------------------------------------------------ public API
    def get(self, key: bytes) -> bytes | None:
        if not self._check(key):
            return None
        self._touch(key)
        return self._data[key]

    def set(self, key: bytes, value: bytes, expire_at_ms: int | None = None, keep_ttl: bool = False) -> None:
        self._data[key] = value
        self._touch(key)
        if expire_at_ms is not None:
            self._expires[key] = expire_at_ms
        elif not keep_ttl:
            self._expires.pop(key, None)   # naya SET purana TTL hata deta hai (Redis jaisa)
        self._evict_if_needed()

    def exists(self, key: bytes) -> bool:
        return self._check(key)

    def delete(self, key: bytes) -> bool:
        if not self._check(key):
            return False
        self._remove(key)
        return True

    def expire_at(self, key: bytes, at_ms: int) -> bool:
        if not self._check(key):
            return False
        if at_ms <= now_ms():
            self._remove(key)
        else:
            self._expires[key] = at_ms
        return True

    def persist(self, key: bytes) -> bool:
        return self._check(key) and self._expires.pop(key, None) is not None

    def ttl_ms(self, key: bytes) -> int:
        """-2 = key nahi hai, -1 = key hai par TTL nahi, warna bacha hua time (ms)."""
        if not self._check(key):
            return -2
        exp = self._expires.get(key)
        return -1 if exp is None else max(0, exp - now_ms())

    def keys(self) -> list[bytes]:
        return [k for k in list(self._data) if self._check(k)]

    def flush(self) -> None:
        self._data.clear()
        self._expires.clear()

    def __len__(self) -> int:
        return len(self._data)

    def active_expire_cycle(self, sample: int = 20) -> int:
        """
        Redis ka algorithm: TTL wali keys mein se 20 random sample karo, expired delete karo.
        Agar 25% se zyada expired nikli, to dobara karo (shayad aur bhi bahut expired hain).
        Isse kaam bounded rehta hai, poori dictionary scan nahi karni padti.
        """
        removed = 0
        while self._expires:
            keys = random.sample(list(self._expires), min(sample, len(self._expires)))
            hit = 0
            for k in keys:
                if self._is_expired(k):
                    self._remove(k)
                    hit += 1
            removed += hit
            if hit <= len(keys) // 4:
                break
        self.expired += removed
        return removed
