# Host performance

Measured 2026-12-10 at commit `de207e2+changes` on Intel(R) Xeon(R) Processor @ 2.30GHz (4 CPUs), Linux x86_64, Python 3.13.18.

Provenance: the host software (Python) on this machine, load generator and server sharing its CPUs; not QNX or twigd timing.

## HTTP API (`twig serve --sim 1`, loopback, one request per connection)

Each cell ran 3 times for 3.0 s, round robin; the table gives the median of each figure and the range of the request rate.

| call | transport | clients | req/s (median) | req/s range | p50 ms | p95 ms | p99 ms | errors |
|---|---|---:|---:|---|---:|---:|---:|---|
| `GET /api/health` | http | 1 | 1928.4 | 1899.1 to 1959.1 | 0.51 | 0.64 | 0.73 | 0 |
| `GET /api/health` | http | 4 | 1637.8 | 1447.9 to 1682.5 | 2.33 | 3.9 | 4.88 | 0 |
| `GET /api/health` | http | 16 | 1619.5 | 1552.3 to 1645.2 | 8.15 | 21.63 | 30.13 | 0 |
| `GET /api/me` | http | 1 | 1743.1 | 1658.7 to 1780.5 | 0.55 | 0.77 | 0.88 | 0 |
| `GET /api/me` | http | 4 | 1325.3 | 1205.4 to 1510.4 | 2.88 | 4.28 | 5.04 | 0 |
| `GET /api/me` | http | 16 | 1391.7 | 1316.4 to 1481.8 | 10.73 | 21.26 | 26.81 | 0 |
| `GET /api/me` | https | 1 | 606.3 | 595.9 to 645.1 | 1.65 | 2.0 | 2.37 | 0 |
| `GET /api/me` | https | 4 | 1014.6 | 941.0 to 1024.8 | 3.84 | 5.85 | 6.74 | 0 |
| `GET /api/me` | https | 16 | 853.4 | 645.4 to 900.8 | 17.68 | 33.48 | 41.36 | 0 |

## In process

| what | result |
|---|---|
| journal append (hash-chained, one committed SQLite transaction each) | 7481 events/s (0.134 ms each, 2001 events, chain ok: True) |
| journal read back and verify | 158489 events/s |
| twigd ledger verify (12 committed QNX ledgers, 1458 lines) | 264693 lines/s |
| `twig explain` on `docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/T` (83474 kernel-trace lines) | median 4.34 s over 3 runs, verdict DIAGNOSED (19214 trace lines/s) |
| sign-in token check (SHA-256 digest + one SQLite read) | 124102 /s |
| agent grant signed (HMAC-SHA256 + one SQLite insert) | 9415 /s |
| agent grant checked (HMAC-SHA256 + one SQLite read) | 78582 /s |

Regenerate: `python3 scripts/perf.py`. Figures vary from run to run; compare runs on one machine.
