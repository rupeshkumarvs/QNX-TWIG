# `GET /api/me` before and after the capabilities fix (H21)

Four full runs of `python3 scripts/perf.py --no-write` on 2026-12-10, one after another on the same 4-CPU VM, in the
order old-1, new-1, old-2, new-2, so that a drift in the machine's speed would hit both versions alike.

- **old**: this change's tree with `host/twig/system.py` as at commit `de207e2`, which read the capabilities one row
  at a time (31 queries per listing).
- **new**: this change's tree, which reads them twice per listing. Nothing else differed between the two.

Both ran from copies of the tree without git metadata, so their `meta.commit` reads `unknown`. Provenance: the
host software (Python) on this machine, load generator and server sharing its CPUs; not QNX or twigd timing.
Each figure in a file is the median of 3 repetitions of 3 s; the table gives each run's figure.

| transport | clients | old-1 req/s | old-2 req/s | new-1 req/s | new-2 req/s | p99 ms old (1, 2) | p99 ms new (1, 2) |
|---|---:|---:|---:|---:|---:|---|---|
| http | 1 | 1445.4 | 1412.5 | 1699.5 | 1810.9 | 1.04, 1.12 | 0.91, 0.95 |
| http | 4 | 731.6 | 708.5 | 1309.7 | 1254.8 | 12.49, 11.8 | 5.25, 5.82 |
| http | 16 | 699.7 | 699.7 | 1393.1 | 1296.9 | 47.09, 50.66 | 27.96, 29.57 |
| https | 1 | 565.2 | 569.6 | 585.1 | 603.5 | 2.67, 2.54 | 2.64, 2.32 |
| https | 4 | 699.5 | 706.4 | 959.4 | 1064.9 | 10.97, 11.0 | 7.38, 6.4 |
| https | 16 | 582.9 | 604.9 | 839.7 | 841.3 | 53.03, 51.21 | 43.95, 45.05 |

Errors across all four runs: 0. The README's before and after figures are the mean of the two runs of each.
