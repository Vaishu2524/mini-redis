# LEARN.md: mini-redis ko poora samjho

Is order mein padho: `resp.py`, `store.py`, `commands.py`, `persistence.py`, `server.py`. Har file 150 lines se kam ki hai.

## 1. Basics jo pehle aane chahiye

- **TCP:** do programs ke beech bytes ki reliable stream. Isme "messages" nahi hote, sirf bytes aate hain. Isliye ek command do tukdon mein bhi aa sakta hai, aur ek tukde mein do commands bhi.
- **Client-server:** server ek port pe sunta rehta hai (6380), aur client connect karke request bhejta hai.
- **Event loop (asyncio):** ek thread mein ek loop chalta hai, jo poochta rehta hai "kis socket pe data aaya?" aur usi ko handle karta hai. Jab tak data nahi aata, `await` pe ruk ke doosre client ka kaam karta hai.

## 2. `resp.py`: protocol

- RESP format file ke top pe likha hai. Ise khud `redis-cli --verbose` ya `nc localhost 6380` se dekho.
- `Parser` **incremental** hai: jab tak poore bytes nahi aate, `None` lautata hai aur wait karta hai. Test `test_parser_handles_split_packets` command ko ek-ek byte karke bhejta hai.
- **Pipelining:** client 100 commands ek saath bhejta hai bina reply ka wait kiye. Parser ek hi buffer se saare nikal leta hai, aur server saare replies ek `write` mein bhejta hai. Isi wajah se pipeline 16 pe throughput ~6x hai.

## 3. `store.py`: data structures

| Kya | Structure | Complexity |
| --- | --- | --- |
| Values | `OrderedDict` | get/set O(1) |
| LRU order | same OrderedDict, `move_to_end` | O(1) |
| Evict oldest | `next(iter(d))` | O(1) |
| TTL | alag `dict key -> expire_ms` | O(1) |

**Lazy vs active expiry:** lazy expiry key access hone pe check karti hai. Par jo key kabhi access nahi hoti, woh memory mein padi rehti. Isliye active cycle har 100 ms 20 random keys check karta hai, aur agar 25% se zyada expired milein to dobara check karta hai. Ye Redis ka asli algorithm hai.

**Interview classic:** "LRU cache design karo" (LeetCode 146). Tumhara jawab: "Maine apne Redis mein OrderedDict se LRU banaya. Andar se ye hashmap aur doubly linked list hi hai."

## 4. `commands.py`: OOP

- **Command pattern:** har command ek class hai jiska ek common interface hai (`execute`).
- **Registry + decorator:** `@register` class ko dictionary mein daal deta hai. `dispatch` naam se class dhoondhta hai, isliye bahut saare `if/elif` nahi likhne padte.
- **Inheritance:** `_IncrBase` ka `_apply` INCR, DECR, INCRBY aur DECRBY share karte hain (DRY).
- **Open/Closed principle:** naya command add karne ke liye sirf nayi class chahiye, purana code nahi badalta.
- Errors `CommandError` se aate hain aur RESP error reply ban jaate hain. Connection band nahi hota.

**Practice:** khud `APPEND key value` command add karo (string ke end mein jodna) aur uska test likho.

## 5. `persistence.py`: durability

- Write command chalne ke baad uska RESP form file ke end mein append hota hai.
- Server start hone pe file replay hoti hai, yaani saare commands dobara chalte hain.
- **fsync trade-off:** `always` sabse safe aur sabse slow hai. `everysec` crash pe lagbhag 1 sec ka data kho sakta hai. `no` sabse fast hai par sabse risky.
- **`kill -9` vs power cut:** `write()` ke baad data OS ke page cache mein hota hai. Process mar jaaye to bhi OS file mein likh deta hai. fsync sirf OS crash ya power cut ke liye zaroori hai.
- **Absolute TTL bug:** ye "hardest bug" ka achha example hai. Agar AOF mein `EX 10` likha hota, to restart ke baad key phir se 10 sec jeeti. Isliye `PEXPIREAT` likha jaata hai.

## 6. `server.py`

- `asyncio.start_server` har naye client ke liye `handle` coroutine chalata hai.
- `await reader.read()`: jab tak data nahi aata, loop doosre clients ko serve karta hai.
- `await writer.drain()`: **backpressure**. Agar client slow padh raha hai to server ruk jaata hai, taaki memory na bhare.
- `_cron` har 100 ms active expiry aur fsync karta hai.
- Lock kyun nahi chahiye? Ek waqt mein sirf ek coroutine chalta hai, aur `dispatch` ke beech mein koi `await` nahi hai, isliye har command atomic hai. Test: 20 threads ne 200-200 baar INCR kiya, aur result exactly 4000 aaya.

## 7. Benchmark ka matlab

- Real Redis C mein hai aur hum Python mein, phir bhi ~25% throughput aaya.
- uvloop ek C event loop hai (libuv, jo Node.js bhi use karta hai). GET ~2x tez hua.
- **Bottleneck kya hai?** Python interpreter mein har command ka parse, dispatch aur encode. Speed badhane ke tareeke: Cython, ya C mein rewrite, ya multi-process sharding.

## 8. Interview sawaal (jawab practice karo)

1. "Redis fast kyun hai?" In-memory hai, single thread hai (locks nahi), simple protocol hai, aur epoll/event loop use karta hai.
2. "Thread per client kyun nahi?" Har thread ko ~8 MB stack chahiye, context switching ka kharcha hai, aur shared data pe locks lagane padte.
3. "Data loss kab hoga?" `everysec` + power cut pe ~1 sec. Fix: `always`, par woh slow hai.
4. "AOF file badhti hi rahegi?" Haan, ye ek limitation hai. Solution: rewrite/compaction, yaani current state se nayi file banana.
5. "KEYS * production mein kyun nahi?" O(n) hai aur single thread ko block karta hai. Redis mein iski jagah `SCAN` use hota hai.

## 9. Tumhare apne notes

- Hardest bug: `[likho]`. Example: redis-py ka `decr()` andar se `DECRBY` bhejta hai, jo pehle implement nahi tha. Test timeout hua tab pata chala.
- Dobara banati to: `[likho]`
