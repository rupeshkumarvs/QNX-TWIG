#!/usr/bin/env python3
"""Measure what the host software costs on the machine it runs on, and record it.

    python3 scripts/perf.py [--out DIR] [--quick] [--no-write]     # default out: docs/evidence/host/perf

  http      requests per second and p50/p95/p99 latency against a live `twig serve --sim 1` on loopback, at 1, 4
            and 16 concurrent clients: an anonymous call (/api/health), a signed-in call (/api/me: token digest,
            user, capabilities), and the signed-in call over the server's own TLS (one handshake per request: the
            server speaks HTTP/1.0, one request per connection)
  journal   hash-chained events appended per second (each its own committed SQLite transaction, as the server
            writes them), then read back and verified per second
  ledger    twigd ledger lines verified per second (the committed QNX scenario ledgers)
  explain   seconds for `twig explain` on the committed QNX deadline miss, in process
  auth      sign-in token checks per second; agent grants signed per second and checked per second

--quick runs every measurement briefly (a smoke check for CI and the tests); its figures are not for quoting.
exit 0 measured, 2 a server could not be started (then nothing is claimed)

Provenance: the host software (Python) on this machine. The load generator shares the CPUs with the server, so the
HTTP figures are what this machine sustains with both on it, not a capacity claim; nothing here is QNX or twigd
timing, and figures vary from run to run.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import glob
import gzip
import json
import math
import multiprocessing
import os
import platform
import shutil
import socket
import ssl
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "host"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from attack import Lab, free_port, status_of  # noqa: E402  (the attack suite's throwaway installation)

CLIENTS = (1, 4, 16)
EXPLAIN_RUN = os.path.join(ROOT, "docs", "evidence", "qnx", "twigbench-qnx-x86_64-qemu-T", "T")
LEDGERS = os.path.join(ROOT, "docs", "evidence", "qnx", "twigbench-qnx-x86_64-qemu")
FULL = {"cell_s": 3.0, "reps": 3, "warm_s": 0.5, "journal_events": 2000, "explain_runs": 3, "loop_s": 1.0}
QUICK = {"cell_s": 0.3, "reps": 1, "warm_s": 0.1, "journal_events": 200, "explain_runs": 1, "loop_s": 0.2}


# ------------------------------------------------------------------------------------------------- http ----
def once(port: int, req: bytes, tls: ssl.SSLContext | None) -> int:
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        if tls:
            s = tls.wrap_socket(s, server_hostname="127.0.0.1")
        s.sendall(req)
        chunks = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            chunks.append(b)
        return status_of(b"".join(chunks))
    finally:
        s.close()


def pct(xs: list[float], p: float) -> float:
    """Nearest-rank percentile of an already sorted list."""
    return xs[min(len(xs) - 1, max(0, math.ceil(p / 100 * len(xs)) - 1))]


def client(port: int, req: bytes, cafile: str | None, start_at: float, seconds: float):
    """One load-generating process: requests back to back from `start_at` for `seconds`; only 200s count."""
    tls = ssl.create_default_context(cafile=cafile) if cafile else None
    time.sleep(max(0.0, start_at - time.time()))
    lat, errs = [], {}
    stop = time.perf_counter() + seconds
    while time.perf_counter() < stop:
        t0 = time.perf_counter()
        try:
            code = once(port, req, tls)
        except (OSError, ssl.SSLError) as e:
            errs[type(e).__name__] = errs.get(type(e).__name__, 0) + 1
            continue
        if code == 200:
            lat.append(time.perf_counter() - t0)
        else:
            errs[str(code)] = errs.get(str(code), 0) + 1
    return lat, errs, time.time()


def load(pool, port: int, path: str, token: str | None, clients: int, seconds: float,
         cafile: str | None = None) -> dict:
    """`clients` concurrent connections, each from its own process (so the generator's GIL is not the server's)."""
    head = f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n"
    if token:
        head += f"Authorization: Bearer {token}\r\n"
    req = (head + "\r\n").encode()
    start_at = time.time() + 0.3
    lat: list[float] = []
    errors: dict[str, int] = {}
    end = start_at
    for f in [pool.submit(client, port, req, cafile, start_at, seconds) for _ in range(clients)]:
        mine, errs, t = f.result()
        lat += mine
        end = max(end, t)
        for k, v in errs.items():
            errors[k] = errors.get(k, 0) + v
    elapsed = end - start_at
    lat.sort()
    ms = (lambda p: round(pct(lat, p) * 1000, 2)) if lat else (lambda p: None)
    return {"clients": clients, "requests": len(lat), "seconds": round(elapsed, 2),
            "req_per_s": round(len(lat) / elapsed, 1), "p50_ms": ms(50), "p95_ms": ms(95), "p99_ms": ms(99),
            "errors": errors}


def make_cert(d: str) -> tuple[str, str] | None:
    if not shutil.which("openssl"):
        return None
    cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
    mk = subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                         "-nodes", "-keyout", key, "-out", cert, "-days", "2", "-subj", "/CN=localhost",
                         "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"], capture_output=True)
    if mk.returncode:
        return None
    os.chmod(key, 0o600)
    return cert, key


def http(cfg: dict) -> tuple[list[dict], list[str]]:
    rows, problems = [], []
    lab = Lab()
    for k in ("TWIG_HTTP_DEADLINE_S", "TWIG_HTTP_MAX_CONNS", "TWIG_AUTH_FAIL_LIMIT"):
        lab.env.pop(k, None)        # measure the defaults a fresh install runs with
    try:
        token = lab.tokens["alice"]
        port = free_port()
        _, err = lab.serve(port)
        if err:
            return rows, [f"http: the server did not start: {err[-200:]}"]
        plans = [("GET /api/health", "http", "/api/health", None, None),
                 ("GET /api/me", "http", "/api/me", token, None)]
        cert = make_cert(lab.home)
        if cert:
            tport = free_port()
            _, err = lab.serve(tport, "--tls-cert", cert[0], "--tls-key", cert[1],
                               tls_client=ssl.create_default_context(cafile=cert[0]))
            if err:
                problems.append(f"https: the server did not start: {err[-200:]}")
            else:
                plans.append(("GET /api/me", "https", "/api/me", token, (tport, cert[0])))
        else:
            problems.append("https: not measured (no openssl to make a test certificate)")
        cells = [(plan, n) for plan in plans for n in CLIENTS]
        runs: dict[int, list[dict]] = {i: [] for i in range(len(cells))}
        ctx = multiprocessing.get_context("spawn")
        with concurrent.futures.ProcessPoolExecutor(max(CLIENTS), mp_context=ctx) as pool:
            list(pool.map(time.sleep, [0.5] * max(CLIENTS)))     # start every client process before measuring
            for name, transport, path, tok, alt in plans:
                p, cafile = alt if alt else (port, None)
                load(pool, p, path, tok, 1, cfg["warm_s"], cafile)
            for _ in range(cfg["reps"]):        # round robin, so a slow spell on a shared machine hits every cell
                for i, ((name, transport, path, tok, alt), n) in enumerate(cells):
                    p, cafile = alt if alt else (port, None)
                    runs[i].append(load(pool, p, path, tok, n, cfg["cell_s"], cafile))
        for i, ((name, transport, *_), n) in enumerate(cells):
            r = summarize(runs[i])
            rows.append({"call": name, "transport": transport, **r})
            print(f"  {name:16} {transport:5} {n:>2} clients  {r['req_per_s']:>8} req/s {r['req_per_s_range']}  "
                  f"p50 {r['p50_ms']} ms  p99 {r['p99_ms']} ms  errors {r['errors'] or 0}", file=sys.stderr)
    finally:
        lab.close()
    return rows, problems


def summarize(runs: list[dict]) -> dict:
    """Median over repetitions of each figure; the range of the request rate; every error counted."""
    med = lambda k: statistics.median(r[k] for r in runs) if all(r[k] is not None for r in runs) else None  # noqa: E731
    errors: dict[str, int] = {}
    for r in runs:
        for k, v in r["errors"].items():
            errors[k] = errors.get(k, 0) + v
    rates = [r["req_per_s"] for r in runs]
    return {"clients": runs[0]["clients"], "repetitions": len(runs), "requests": sum(r["requests"] for r in runs),
            "req_per_s": round(statistics.median(rates), 1), "req_per_s_range": [min(rates), max(rates)],
            "p50_ms": med("p50_ms"), "p95_ms": med("p95_ms"), "p99_ms": med("p99_ms"), "errors": errors}


# ------------------------------------------------------------------------------------------- in process ----
def rate(fn, seconds: float) -> float:
    """Calls of `fn` per second, over at least `seconds`."""
    n, t0 = 0, time.perf_counter()
    while time.perf_counter() - t0 < seconds:
        fn()
        n += 1
    return n / (time.perf_counter() - t0)


def journal(tmp: str, cfg: dict) -> dict:
    from twig.journal import Journal
    from twig.store import Store
    st = Store(os.path.join(tmp, "journal.db"))
    try:
        j, n = Journal(st), cfg["journal_events"]
        t0 = time.perf_counter()
        for i in range(n):
            j.append("bench", actor="perf", subject=f"event-{i}", n=i)
        append_s = time.perf_counter() - t0
        t0 = time.perf_counter()
        v = j.verify()
        verify_s = time.perf_counter() - t0
    finally:
        st.close()
    return {"events": v.get("events"), "chain_ok": v["ok"], "append_per_s": round(n / append_s),
            "append_ms": round(append_s / n * 1000, 3), "verify_per_s": round(v.get("events", 0) / verify_s)}


def ledgers(cfg: dict) -> dict:
    from twig import ledger
    texts = []
    for p in sorted(glob.glob(os.path.join(LEDGERS, "*", "events.jsonl"))):
        with open(p, encoding="utf-8") as f:
            lines = f.read().splitlines()
        if ledger.verify(lines)["ok"]:
            texts.append(lines)
    total = sum(map(len, texts))
    per_s = rate(lambda: [ledger.verify(x) for x in texts], cfg["loop_s"]) * total
    return {"ledgers": len(texts), "lines": total, "lines_per_s": round(per_s)}


def explaining(cfg: dict) -> dict:
    from twig import explain
    trace = os.path.join(EXPLAIN_RUN, "trace.txt.gz")
    with gzip.open(trace, "rt", encoding="utf-8", errors="replace") as f:
        trace_lines = sum(1 for _ in f)
    times, verdict = [], None
    for _ in range(cfg["explain_runs"]):
        t0 = time.perf_counter()
        verdict = explain.explain(EXPLAIN_RUN)["verdict"]
        times.append(time.perf_counter() - t0)
    med = statistics.median(times)
    return {"run": os.path.relpath(EXPLAIN_RUN, ROOT), "verdict": verdict, "trace_lines": trace_lines,
            "runs": len(times), "median_s": round(med, 2), "min_s": round(min(times), 2),
            "trace_lines_per_s": round(trace_lines / med)}


def auth(tmp: str, cfg: dict) -> dict:
    from twig.journal import Journal
    from twig.security import Identity
    from twig.store import Store
    st = Store(os.path.join(tmp, "auth.db"))
    try:
        ident = Identity(st, Journal(st))
        token = ident.add_user("perf", ["viewer"])
        agent = next(iter(ident.policy["agents"]))
        grants: list[str] = []
        out = {"token_checks_per_s": round(rate(lambda: ident.user(token), cfg["loop_s"])),
               "grants_signed_per_s": round(rate(lambda: grants.append(ident.grant(agent, None)), cfg["loop_s"]))}
        g = grants[-1]
        out["grant_checks_per_s"] = round(rate(lambda: ident.check(g), cfg["loop_s"]))
        assert ident.user(token) and ident.check(g)[0], "a valid token or grant was refused"
    finally:
        st.close()
    return out


# ------------------------------------------------------------------------------------------------ report ----
def cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def markdown(res: dict) -> str:
    m = res["meta"]
    out = ["# Host performance", "",
           f"Measured {m['date']} at commit `{m['commit']}` on {m['cpu']} ({m['cpus']} CPUs), {m['platform']}, "
           f"Python {m['python']}.", "",
           "Provenance: " + m["provenance"] + ".", "",
           "## HTTP API (`twig serve --sim 1`, loopback, one request per connection)", "",
           f"Each cell ran {m['settings']['reps']} times for {m['settings']['cell_s']} s, round robin; the table gives "
           "the median of each figure and the range of the request rate.", "",
           "| call | transport | clients | req/s (median) | req/s range | p50 ms | p95 ms | p99 ms | errors |",
           "|---|---|---:|---:|---|---:|---:|---:|---|"]
    for r in res["http"]:
        errs = ", ".join(f"{k}: {v}" for k, v in r["errors"].items()) or "0"
        lo, hi = r["req_per_s_range"]
        out.append(f"| `{r['call']}` | {r['transport']} | {r['clients']} | {r['req_per_s']} | {lo} to {hi} | "
                   f"{r['p50_ms']} | {r['p95_ms']} | {r['p99_ms']} | {errs} |")
    j, lg, ex, au = res["journal"], res["ledger"], res["explain"], res["auth"]
    out += ["", "## In process", "",
            "| what | result |", "|---|---|",
            f"| journal append (hash-chained, one committed SQLite transaction each) | {j['append_per_s']} events/s "
            f"({j['append_ms']} ms each, {j['events']} events, chain ok: {j['chain_ok']}) |",
            f"| journal read back and verify | {j['verify_per_s']} events/s |",
            f"| twigd ledger verify ({lg['ledgers']} committed QNX ledgers, {lg['lines']} lines) | "
            f"{lg['lines_per_s']} lines/s |",
            f"| `twig explain` on `{ex['run']}` ({ex['trace_lines']} kernel-trace lines) | median {ex['median_s']} s "
            f"over {ex['runs']} runs, verdict {ex['verdict']} ({ex['trace_lines_per_s']} trace lines/s) |",
            f"| sign-in token check (SHA-256 digest + one SQLite read) | {au['token_checks_per_s']} /s |",
            f"| agent grant signed (HMAC-SHA256 + one SQLite insert) | {au['grants_signed_per_s']} /s |",
            f"| agent grant checked (HMAC-SHA256 + one SQLite read) | {au['grant_checks_per_s']} /s |"]
    if res["problems"]:
        out += ["", "## Not measured", ""] + [f"- {p}" for p in res["problems"]]
    out += ["", "Regenerate: `python3 scripts/perf.py`. Figures vary from run to run; compare runs on one machine.", ""]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "evidence", "host", "perf"))
    ap.add_argument("--quick", action="store_true", help="every measurement, briefly: a smoke check, not figures")
    ap.add_argument("--no-write", action="store_true", help="print the results only")
    o = ap.parse_args()
    cfg = QUICK if o.quick else FULL
    rows, problems = http(cfg)
    if not rows:
        print(json.dumps({"problems": problems}))
        return 2
    tmp = tempfile.mkdtemp(prefix="twig-perf-")
    try:
        res = {"journal": journal(tmp, cfg), "ledger": ledgers(cfg), "explain": explaining(cfg), "auth": auth(tmp, cfg)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    commit = subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    dirty = subprocess.run(["git", "-C", ROOT, "status", "--porcelain"], capture_output=True, text=True)
    res = {"meta": {"date": time.strftime("%Y-%m-%d", time.gmtime()), "cpu": cpu_model(), "cpus": os.cpu_count(),
                    "platform": f"{platform.system()} {platform.machine()}", "python": platform.python_version(),
                    "commit": (commit.stdout.strip() or "unknown") + ("+changes" if dirty.stdout.strip() else ""),
                    "quick": o.quick, "settings": cfg,
                    "provenance": "the host software (Python) on this machine, load generator and server sharing "
                                  "its CPUs; not QNX or twigd timing"},
           "http": rows, **res, "problems": problems}
    if not o.no_write:
        os.makedirs(o.out, exist_ok=True)
        with open(os.path.join(o.out, "host-perf.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
            f.write("\n")
        with open(os.path.join(o.out, "host-perf.md"), "w", encoding="utf-8") as f:
            f.write(markdown(res))
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
