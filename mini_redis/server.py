"""
asyncio TCP server.

Single-threaded event loop (real Redis jaisa): ek hi thread hazaaron connections
handle karta hai. Jab ek client ka data nahi aaya, loop doosre client pe chala jaata
hai (non-blocking I/O). Lock ki zaroorat nahi, kyunki ek waqt pe ek hi command chalta hai.

    python -m mini_redis.server --port 6380 --aof data.aof --appendfsync everysec --max-keys 100000
"""

from __future__ import annotations

import argparse
import asyncio
import logging

from . import resp
from .commands import REGISTRY, dispatch
from .persistence import AOF, replay
from .store import Store

log = logging.getLogger("mini_redis")


class Server:
    def __init__(self, host: str = "127.0.0.1", port: int = 6380, aof_path: str | None = None,
                 appendfsync: str = "everysec", max_keys: int = 0) -> None:
        self.host, self.port = host, port
        self.store = Store(max_keys=max_keys)
        self.aof: AOF | None = None
        self.aof_path, self.appendfsync = aof_path, appendfsync
        self.clients = 0
        self._server: asyncio.base_events.Server | None = None
        self._cron_task: asyncio.Task | None = None

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.clients += 1
        parser = resp.Parser()
        try:
            while data := await reader.read(65536):
                parser.feed(data)
                try:
                    cmds = parser.commands()
                except resp.ProtocolError as e:
                    writer.write(resp.error(f"ERR Protocol error: {e}"))
                    break
                out = []
                for parts in cmds:                       # pipelining: saare replies ek saath bhejo
                    reply, aof_entries = dispatch(self.store, parts)
                    if self.aof and aof_entries and REGISTRY.get(parts[0].upper()).is_write:
                        self.aof.append(aof_entries)
                    out.append(reply)
                writer.write(b"".join(out))
                await writer.drain()                     # backpressure: slow client pe ruko
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            self.clients -= 1
            writer.close()

    async def _cron(self) -> None:
        """Background kaam har 100 ms: active expiry + AOF fsync."""
        while True:
            await asyncio.sleep(0.1)
            self.store.active_expire_cycle()
            if self.aof:
                self.aof.tick()

    async def start(self) -> None:
        if self.aof_path:
            n = replay(self.aof_path, self.store)
            log.info("AOF replay: %d commands, %d keys loaded", n, len(self.store))
            self.aof = AOF(self.aof_path, self.appendfsync)
        self._server = await asyncio.start_server(self.handle, self.host, self.port)
        self.port = self._server.sockets[0].getsockname()[1]   # port 0 diya ho to asli port
        self._cron_task = asyncio.get_running_loop().create_task(self._cron())
        log.info("mini-redis listening on %s:%d", self.host, self.port)

    async def serve_forever(self) -> None:
        await self.start()
        async with self._server:
            await self._server.serve_forever()

    def close(self) -> None:
        if self._cron_task:
            self._cron_task.cancel()
        if self._server:
            self._server.close()
        if self.aof:
            self.aof.close()


def main() -> None:
    p = argparse.ArgumentParser(description="mini-redis server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=6380)
    p.add_argument("--aof", default=None, help="append-only file path (persistence off if not given)")
    p.add_argument("--appendfsync", default="everysec", choices=["always", "everysec", "no"])
    p.add_argument("--max-keys", type=int, default=0, help="LRU eviction above this many keys (0 = off)")
    p.add_argument("--uvloop", action="store_true", help="use uvloop (libuv based, faster event loop) if installed")
    a = p.parse_args()
    if a.uvloop:
        try:
            import uvloop  # C mein likha event loop (Node.js wala libuv), asyncio ka drop-in replacement
            uvloop.install()
        except ImportError:
            log.warning("uvloop not installed, using default asyncio loop")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    srv = Server(a.host, a.port, a.aof, a.appendfsync, a.max_keys)
    try:
        asyncio.run(srv.serve_forever())
    except KeyboardInterrupt:
        pass
    finally:
        srv.close()


if __name__ == "__main__":
    main()
