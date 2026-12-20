# mini-redis

A Redis-compatible key-value server written from scratch in Python (asyncio). It works with the official `redis-cli`, `redis-benchmark` and the `redis-py` client. It supports TTL expiry, append-only-file persistence that survives `kill -9`, and LRU eviction.

![tests](https://github.com/Vaishu2524/mini-redis/actions/workflows/ci.yml/badge.svg)

```text
$ redis-cli -p 6380
127.0.0.1:6380> SET user:1 vaishali EX 60
OK
127.0.0.1:6380> TTL user:1
(integer) 60
127.0.0.1:6380> INCR visits
(integer) 1
```

## Architecture

```mermaid
flowchart LR
    C1[redis-cli] & C2[redis-py] & C3[redis-benchmark] -->|TCP, RESP| S
    subgraph S[server.py: single-threaded asyncio event loop]
      P[resp.Parser<br/>incremental, pipelining] --> D[commands.dispatch<br/>Command classes]
      D --> ST[Store<br/>OrderedDict LRU + TTL map]
      D -->|write commands| A[AOF<br/>append + fsync policy]
      CR[cron every 100 ms<br/>active expiry, fsync] --> ST
    end
    A --> F[(appendonly.aof)]
    F -->|replay on start| ST
```

## Benchmarks

These numbers come from the official `redis-benchmark` tool: 50,000 requests and 50 clients on a 2-core cloud VM. Run `python bench.py` to reproduce them on your machine.

| Server | Pipeline | SET ops/s (p99 ms) | GET ops/s (p99 ms) | INCR ops/s (p99 ms) |
| --- | --- | --- | --- | --- |
| real Redis 7 | 1 | 113,122 (0.63) | 112,613 (0.47) | 107,527 (0.49) |
| real Redis 7 | 16 | 1,428,571 (0.72) | 1,666,667 (0.60) | 1,666,667 (0.61) |
| mini-redis | 1 | 28,555 (2.69) | 30,120 (2.35) | 28,670 (2.68) |
| mini-redis | 16 | 170,648 (6.31) | 233,645 (6.27) | 165,563 (5.10) |
| mini-redis + uvloop | 1 | 33,898 (2.17) | 62,814 (1.66) | 33,693 (2.31) |
| mini-redis + AOF (everysec) | 1 | 27,949 (2.43) | 36,955 (2.08) | 27,809 (2.60) |

**Reading the table:**
- Without pipelining, mini-redis does about **25% of real Redis's throughput**. That is a reasonable result for pure Python against hand-optimised C.
- Pipelining 16 commands per round trip raises throughput about **6x**, because most of the time is spent on network round trips and the event loop, not on the dictionary work.
- **AOF with `everysec` costs almost nothing** at pipeline 1. The fsync happens once a second on the cron tick, not on every write.

## Features

| Area | What is supported |
| --- | --- |
| Protocol | RESP2 arrays, inline commands (telnet), pipelining, binary-safe values, values split across TCP packets |
| Commands | `PING ECHO SET(EX/PX/NX/XX/KEEPTTL) GET DEL EXISTS INCR DECR INCRBY DECRBY EXPIRE PEXPIRE PEXPIREAT TTL PTTL PERSIST KEYS DBSIZE FLUSHALL FLUSHDB INFO SELECT CONFIG COMMAND` |
| Expiry | Lazy (on access) plus active (every 100 ms, samples 20 keys and repeats if more than 25% are expired), the same algorithm Redis uses |
| Persistence | Append-only file with `always`, `everysec` or `no` fsync. Relative TTLs are logged as absolute `PEXPIREAT`, so replay stays correct |
| Eviction | LRU with `--max-keys`, O(1) using `OrderedDict.move_to_end` |
| Tests | 26 tests: unit tests plus integration tests through `redis-py`, including `kill -9` recovery, 20 concurrent clients and a 2 MB value |

## Run

```bash
python -m mini_redis --port 6380 --aof appendonly.aof        # start
redis-cli -p 6380                                            # talk to it
pip install -r requirements-dev.txt && python -m pytest -q   # tests
python bench.py                                              # benchmark against real Redis
docker build -t mini-redis . && docker run -p 6380:6380 -v $PWD/data:/data mini-redis
```

## Design decisions

- **A single-threaded event loop, not a thread per client.** One thread can serve thousands of connections without locks, because only one command runs at a time and every command is atomic. This is the same model Redis uses. The cost is that a slow command, such as `KEYS *` on a large database, blocks everyone.
- **The Command pattern with a registry.** Each command is its own class with `arity` and `is_write`. Adding a command means adding a class and nothing else changes. `is_write` decides what goes to the AOF.
- **Absolute expiry times in the AOF.** `SET k v EX 10` is logged as `SET` plus `PEXPIREAT <ms>`. If a relative `EX 10` were replayed an hour later, the key would wrongly live for another 10 seconds.
- **OrderedDict for LRU.** Moving a key to the end and popping the oldest are both O(1), without writing a separate doubly linked list. This is the same structure as the classic LRU cache interview problem.

## Known limitations

- Only string values are supported (no lists, hashes or sets), and there is only database 0.
- The AOF is never compacted (no `BGREWRITEAOF`), so the file keeps growing.
- No replication.
- Active expiry builds a list of all TTL keys on each cycle, which is O(n) with millions of TTL keys. Redis avoids this with random dictionary sampling.
