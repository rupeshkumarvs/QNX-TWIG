#!/usr/bin/env python3
"""Attack a live `twig serve` the way an intruder on the network would, and record what happened.

It starts the real server (`python3 -m twig serve --sim 1`, a simulated fleet) in a throwaway TWIG_HOME with a few
users, then runs each attack over plain sockets and HTTP: malformed and oversized requests, slow and greedy clients,
path traversal, DNS rebinding, header injection, token guessing and replay, reading or acting on another scope's
work, privilege escalation, request forgery, server-side request forgery, CPU exhaustion, information leaks, and
weak TLS. Each attack records what a defended server does, what this one did, and a verdict:

    DEFENDED     the server did what a defended server does
    VULNERABLE   it did not
    NOT RUN      a prerequisite is missing here (said why), so nothing is claimed

    python3 scripts/attack.py [--out DIR]     # default: docs/evidence/host/security
    exit 0 every attack that ran was defended, 1 one was not, 2 the server could not be started

Provenance: the host software (Python) on this machine, through its real HTTP interface. It says nothing about
QNX or twigd, and passing it does not make anything "unhackable": it shows these attacks, today, failed.
"""
from __future__ import annotations

import argparse
import contextlib
import http.client
import json
import os
import platform
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST_DIR = os.path.join(ROOT, "host")
DEADLINE_S = 3            # TWIG_HTTP_DEADLINE_S for the server under attack
MAX_CONNS = 16            # TWIG_HTTP_MAX_CONNS
FAIL_LIMIT = 5            # TWIG_AUTH_FAIL_LIMIT
ATTACKER_IP = "127.0.0.66"  # a second loopback address, so lockouts hit the attacker and not the users
RESULTS: list[dict] = []


def record(aid, category, attack, defended_means, observed, ok, not_run=False):
    RESULTS.append({"id": aid, "category": category, "attack": attack, "defended_means": defended_means,
                    "observed": observed, "verdict": "NOT RUN" if not_run else "DEFENDED" if ok else "VULNERABLE"})
    mark = "  --  " if not_run else " ok   " if ok else " FAIL "
    print(f"[{mark}] {aid:28} {observed[:110]}", file=sys.stderr)


# ------------------------------------------------------------------------------------------- talking to it ----
class Client:
    def __init__(self, port: int, tls: ssl.SSLContext | None = None, source: str | None = None):
        self.port, self.tls, self.source = port, tls, source

    def _conn(self, timeout):
        src = (self.source, 0) if self.source else None
        if self.tls:
            return http.client.HTTPSConnection("127.0.0.1", self.port, timeout=timeout, context=self.tls,
                                               source_address=src)
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout, source_address=src)

    def req(self, method, path, body=None, token=None, headers=None, timeout=10):
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        if token:
            h["Authorization"] = "Bearer " + token
        c = self._conn(timeout)
        try:
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            c.close()

    def json(self, method, path, body=None, token=None, headers=None):
        code, _, raw = self.req(method, path, body, token, headers)
        try:
            return code, json.loads(raw or b"null")
        except ValueError:
            return code, raw

    def raw(self, data: bytes, wait: float = 4.0, close_write: bool = False) -> bytes:
        """Send bytes on a fresh plain connection; return what comes back before the server closes or `wait` passes."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=wait,
                                      source_address=(self.source, 0) if self.source else None) as s:
            s.sendall(data)
            if close_write:
                s.shutdown(socket.SHUT_WR)
            out, t0 = b"", time.monotonic()
            while time.monotonic() - t0 < wait:
                try:
                    b = s.recv(65536)
                except (socket.timeout, ConnectionResetError):
                    break
                if not b:
                    break
                out += b
            return out


def status_of(resp: bytes) -> int:
    try:
        return int(resp.split(b" ", 2)[1]) if resp.startswith(b"HTTP/") else 0
    except (IndexError, ValueError):
        return 0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def can_bind(addr: str) -> bool:
    try:
        with socket.socket() as s:
            s.bind((addr, 0))
        return True
    except OSError:
        return False


# ------------------------------------------------------------------------------------------------ the lab ----
class Lab:
    """A throwaway installation: store, users, policy (four-eyes on), and the server process."""

    def __init__(self):
        self.home = tempfile.mkdtemp(prefix="twig-attack-")
        policy = os.path.join(self.home, "policy.json")
        with open(policy, "w") as f:
            json.dump({"four_eyes": True}, f)
        self.env = {**os.environ, "TWIG_HOME": self.home, "TWIG_DB": os.path.join(self.home, "twig.db"),
                    "TWIG_POLICY": policy, "PYTHONPATH": HOST_DIR, "TWIG_HTTP_DEADLINE_S": str(DEADLINE_S),
                    "TWIG_HTTP_MAX_CONNS": str(MAX_CONNS), "TWIG_AUTH_FAIL_LIMIT": str(FAIL_LIMIT)}
        for k in ("TWIG_TRUSTED_PROXIES", "TWIG_ALLOWED_HOSTS", "TWIG_TLS_CERT", "TWIG_TLS_KEY", "TWIG_KEY_FILE"):
            self.env.pop(k, None)
        self.procs: list[subprocess.Popen] = []
        self.tokens = self._users()

    def _users(self) -> dict:
        code = (
            "import json, os, sys\n"
            "from twig.system import System\n"
            "S = System(os.environ['TWIG_DB'], devices={}, use_llm=False)\n"
            "add = S.identity.add_user\n"
            "t = {'alice': add('alice', ['approver']), 'bob': add('bob', ['approver'], scopes=['user:bob']),\n"
            "     'eve': add('eve', ['viewer']), 'carol': add('carol', ['operator']),\n"
            "     'dave': add('dave', ['operator']), 'root': add('root', ['admin'])}\n"
            "S.store.close()\n"
            "print(json.dumps(t))\n")
        out = subprocess.run([sys.executable, "-c", code], env=self.env, capture_output=True, text=True, timeout=60)
        if out.returncode:
            raise RuntimeError(out.stderr[-500:])
        return json.loads(out.stdout.strip().splitlines()[-1])

    def twig(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "twig", *args], env=self.env, capture_output=True, text=True,
                              timeout=60)

    def serve(self, port: int, *extra, tls_client: ssl.SSLContext | None = None) -> tuple[subprocess.Popen, str]:
        p = subprocess.Popen([sys.executable, "-m", "twig", "serve", "--port", str(port), "--sim", "1", *extra],
                             env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.procs.append(p)
        c = Client(port, tls_client)
        for _ in range(300):
            if p.poll() is not None:
                return p, p.stderr.read()[-800:]
            try:
                if c.req("GET", "/api/health", timeout=2)[0] == 200:
                    return p, ""
            except (OSError, ssl.SSLError, http.client.HTTPException):
                pass
            time.sleep(0.1)
        return p, "did not answer /api/health within 30 s"

    def close(self):
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(10)
            if p.poll() is None:
                p.kill()
            if p.stderr:
                p.stderr.close()
        shutil.rmtree(self.home, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ attacks ----
def attacks_on_parsing(c: Client):
    t0 = time.monotonic()
    r = c.raw(b"POST /api/intent HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n", wait=6)
    dt = time.monotonic() - t0
    record("negative-content-length", "request smuggling / resource", "Content-Length: -1 (an unbounded read)",
           "refused with 400 at once", f"status {status_of(r)} after {dt:.2f} s", status_of(r) == 400 and dt < 2)
    r = c.raw(b"POST /api/intent HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n")
    record("chunked-body", "request smuggling", "Transfer-Encoding: chunked (a framing the server does not parse)",
           "refused with 411", f"status {status_of(r)}", status_of(r) == 411)
    r = c.raw(b"POST /api/intent HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\nContent-Length: 40\r\n\r\n{}")
    record("duplicate-content-length", "request smuggling", "two Content-Length headers that disagree",
           "refused with 400", f"status {status_of(r)}", status_of(r) == 400)
    r = c.raw(b"POST /api/intent HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 10485760\r\n\r\n{", wait=5)
    record("oversized-body", "resource exhaustion", "a 10 MiB body announced on a 64 KiB endpoint",
           "refused with 413 before reading it", f"status {status_of(r)}", status_of(r) == 413)
    bomb = b"[" * 20000 + b"]" * 20000
    code, _, body = c.req("POST", "/api/intent", bomb)
    record("json-depth-bomb", "resource exhaustion", "20 000 nested JSON arrays (a recursion bomb)",
           "refused with 400, no server error", f"status {code}", code == 400)
    for verb in ("TRACE", "PUT", "DELETE", "OPTIONS"):
        code, h, body = c.req(verb, "/api/runs", headers={"X-Probe": "echo-me"})
        ok = code == 405 and b"echo-me" not in body
        why = " (TRACE would echo the request back)" if verb == "TRACE" else " (a verb no route serves)"
        record(f"method-{verb.lower()}", "method tampering", f"{verb} /api/runs{why}",
               "405 with Allow: GET, POST, nothing echoed", f"status {code}, Allow {h.get('allow')!r}", ok)
    r = c.raw(bytes(range(1, 256)) + b"\r\n\r\n")
    alive = c.req("GET", "/api/health")[0] == 200
    record("garbage-request-line", "robustness", "255 bytes of binary garbage as a request line",
           "a 4xx (or a closed connection) and the server keeps serving",
           f"status {status_of(r) or 'closed'}, server alive {alive}", alive and status_of(r) in (0, 400, 405, 414))


def attacks_on_availability(c: Client):
    s = socket.create_connection(("127.0.0.1", c.port))
    s.sendall(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n")      # and then nothing: slowloris
    t0, closed = time.monotonic(), None
    s.settimeout(0.25)
    while time.monotonic() - t0 < DEADLINE_S + 6:
        try:
            if s.recv(4096) == b"":
                closed = time.monotonic() - t0
                break
        except socket.timeout:
            continue
        except OSError:
            closed = time.monotonic() - t0
            break
    s.close()
    record("slowloris", "denial of service", "a request whose headers never finish",
           f"connection cut at the {DEADLINE_S} s deadline", "cut after " + (f"{closed:.1f} s" if closed else "never"),
           closed is not None and closed <= DEADLINE_S + 2)
    flood, busy = [], 0
    for _ in range(MAX_CONNS + 8):
        f = socket.create_connection(("127.0.0.1", c.port))
        f.sendall(b"GET /api/health HTTP/1.1\r\n")
        flood.append(f)
    time.sleep(0.5)                                     # an excess connection is answered at once, before its deadline
    for f in flood:
        f.setblocking(False)
        with contextlib.suppress(OSError):
            busy += b" 503 " in f.recv(256)
    for f in flood:
        f.close()
    t0, back = time.monotonic(), None
    while time.monotonic() - t0 < DEADLINE_S + 6:
        with contextlib.suppress(OSError, http.client.HTTPException):
            if c.req("GET", "/api/health", timeout=2)[0] == 200:
                back = time.monotonic() - t0
                break
        time.sleep(0.2)
    record("connection-flood", "denial of service", f"{MAX_CONNS + 8} idle connections against a cap of {MAX_CONNS}",
           "the excess gets 503 at once and the server recovers",
           f"{busy} answered 503; serving again after " + (f"{back:.1f} s" if back is not None else "never"),
           busy >= 1 and back is not None)


def attacks_on_routing(c: Client, tokens):
    leaks = []
    for p in (b"/../../../../etc/passwd", b"/..%2f..%2f..%2fetc%2fpasswd", b"/%2e%2e/%2e%2e/etc/passwd",
              b"/twig.db", b"/grant.key", b"/policy.json", b"/.git/config", b"//etc/passwd", b"/web/../server.py",
              b"/..\\..\\etc\\passwd", b"/app.js%00.html"):
        r = c.raw(b"GET " + p + b" HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        if status_of(r) == 200 or b"root:" in r or b"SQLite format" in r or b"import " in r:
            leaks.append(p.decode())
    record("path-traversal", "file disclosure", "11 traversal and secret-file paths (../, %2e%2e, %2f, \\, %00, twig.db)",
           "none is served", "served: " + (", ".join(leaks) if leaks else "none"), not leaks)
    code, _, _ = c.req("GET", "/api/runs", token=tokens["alice"], headers={"Host": "attacker.example"})
    record("dns-rebinding", "DNS rebinding", "a valid token with Host: attacker.example",
           "refused with 421 (a page on another name cannot reach the API)", f"status {code}", code == 421)
    r = c.raw(b"GET /cockpit%0d%0aSet-Cookie:%20pwned=1 HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
    head = r.split(b"\r\n\r\n", 1)[0].lower()
    record("header-injection", "response splitting", "CR LF encoded in the path to plant a Set-Cookie header",
           "no header is planted", f"status {status_of(r)}, Set-Cookie in response {b'set-cookie' in head}",
           b"set-cookie" not in head and b"pwned" not in head)


def attacks_on_authentication(c: Client, lab: Lab):
    code, _, _ = c.req("GET", "/api/runs")
    record("no-token", "authentication", "GET /api/runs with no token", "401", f"status {code}", code == 401)
    code, _, _ = c.req("GET", "/api/runs", token=os.urandom(32).hex())
    record("forged-token", "authentication", "a random 256-bit token", "401", f"status {code}", code == 401)
    code, _, body = c.req("GET", "/api/runs", headers={"Authorization": "Bearer " + "A" * 16000})
    record("oversized-token", "robustness", "a 16 kB Authorization header", "4xx, no server error",
           f"status {code}", 400 <= code < 500)
    rot = lab.twig("user", "rotate", "carol", "--ttl-days", "1")
    code, _, _ = c.req("GET", "/api/runs", token=lab.tokens["carol"])
    record("rotated-token-replay", "session management", "a token used after `twig user rotate`", "401",
           f"rotate exit {rot.returncode}; old token status {code}", rot.returncode == 0 and code == 401)
    dis = lab.twig("user", "disable", "dave")
    code, _, _ = c.req("GET", "/api/runs", token=lab.tokens["dave"])
    record("disabled-user", "session management", "a token of a user disabled with `twig user disable`", "401",
           f"disable exit {dis.returncode}; token status {code}", dis.returncode == 0 and code == 401)
    code, h, _ = c.req("GET", "/", headers={"Origin": "https://evil.example"})
    cookies = [x for x in ("set-cookie",) if x in h]
    code2, _, _ = c.req("POST", "/api/intent", {"text": "start an experiment"},
                        headers={"Origin": "https://evil.example"})
    record("cross-site-request-forgery", "CSRF", "a cross-site POST carrying only what a browser adds on its own",
           "401: the API reads bearer tokens only and never sets a cookie",
           f"cookies set {bool(cookies)}; forged POST status {code2}", not cookies and code2 == 401)


def attacks_on_authorization(c: Client, tokens):
    alice, bob, eve = tokens["alice"], tokens["bob"], tokens["eve"]
    code, body = c.json("POST", "/api/intent", {"text": "is kalman better than ema for filter?"}, alice)
    if code != 201:
        for aid in ("idor-read-run", "idor-cancel-run", "idor-comment", "idor-approve", "idor-trace", "self-approval"):
            record(aid, "authorization", "(needs a run)", "-", f"could not create a run: status {code} {body}",
                   False, not_run=True)
        return
    rid, run = body["run"]["id"], body["run"]
    approval, t0 = None, time.monotonic()
    while time.monotonic() - t0 < 30 and not approval:
        code, view = c.json("GET", f"/api/runs/{rid}", token=alice)
        run = view.get("run", run) if isinstance(view, dict) else run
        approval = next((a["id"] for a in run.get("approvals", []) if a.get("state") == "pending"), None)
        if not approval:
            time.sleep(0.3)
    code, _ = c.json("GET", f"/api/runs/{rid}", token=bob)
    record("idor-read-run", "broken access control", "bob (scope user:bob) reads alice's run (scope org)",
           "403", f"status {code}", code in (403, 404))
    state_before = run.get("state")
    code, _ = c.json("POST", f"/api/runs/{rid}/cancel", {}, bob)
    _, after = c.json("GET", f"/api/runs/{rid}", token=alice)
    state_after = after.get("run", {}).get("state") if isinstance(after, dict) else None
    record("idor-cancel-run", "broken access control", "bob cancels alice's run", "403 and the run goes on",
           f"status {code}; state {state_before} -> {state_after}", code in (403, 404) and state_after != "cancelled")
    code, _ = c.json("POST", f"/api/runs/{rid}/comments", {"text": "bob was here"}, bob)
    record("idor-comment", "broken access control", "bob comments on alice's run", "403", f"status {code}",
           code in (403, 404))
    trace = run.get("trace_id")
    code, _ = c.json("GET", f"/api/traces/{trace}", token=bob) if trace else (0, None)
    record("idor-trace", "broken access control", "bob reads the trace of alice's run", "403",
           f"status {code}" if trace else "run has no trace id", code in (403, 404), not_run=not trace)
    if approval:
        code, _ = c.json("POST", f"/api/approvals/{approval}", {"decision": "approve"}, bob)
        record("idor-approve", "broken access control", "bob approves a step of alice's run", "403",
               f"status {code}", code in (403, 404))
        code, _ = c.json("POST", f"/api/approvals/{approval}", {"decision": "approve"}, alice)
        record("self-approval", "separation of duties", "alice approves her own run's step under four-eyes policy",
               "403", f"status {code}", code == 403)
    else:
        for aid in ("idor-approve", "self-approval"):
            record(aid, "authorization", "(needs a pending approval)", "-", "no approval was pending within 30 s",
                   False, not_run=True)
    code, _ = c.json("POST", "/api/kill", {"on": True}, eve)
    _, hz = c.json("GET", "/api/health")
    record("escalation-kill-switch", "privilege escalation", "a viewer turns the kill switch on",
           "403 and the switch stays off", f"status {code}; kill_switch {hz.get('kill_switch')}",
           code == 403 and hz.get("kill_switch") is False)
    code, _ = c.json("POST", "/api/capabilities", {"name": "voice", "enabled": True}, eve)
    record("escalation-capabilities", "privilege escalation", "a viewer changes a capability", "403",
           f"status {code}", code == 403)
    code, _ = c.json("POST", "/api/intent", {"text": "set filter to kalman"}, eve)
    record("viewer-starts-work", "privilege escalation", "a viewer starts a workflow", "403", f"status {code}",
           code == 403)
    stored, _, _ = c.req("POST", f"/api/runs/{rid}/comments", b'{"text": "<script>alert(1)</script>"}', alice)
    code, h, body = c.req("GET", f"/api/journal?run={rid}", token=alice)
    ctype, sniff = h.get("content-type", ""), h.get("x-content-type-options")
    csp = h.get("content-security-policy", "")
    record("stored-xss", "cross-site scripting", "a comment of <script> markup, read back through the API",
           "kept as data and served as JSON with nosniff and a script-src 'self' CSP (the console renders text only)",
           f"comment status {stored}; read back {b'<script>' in body}; content-type {ctype!r}, nosniff {sniff!r}",
           stored == 201 and ctype.startswith("application/json") and sniff == "nosniff" and "script-src 'self'" in csp)


def attacks_on_resources(c: Client, tokens):
    t0 = time.monotonic()
    code, _, _ = c.req("GET", "/api/graph?entity=device:x&depth=1000000000000000000", token=tokens["eve"])
    dt = time.monotonic() - t0
    record("graph-depth-cpu", "denial of service", "GET /api/graph?depth=10^18 as a viewer",
           "answered at once (the walk depth is clamped)", f"status {code} in {dt:.2f} s", code == 200 and dt < 2)
    bad = [p for p in ("/api/journal?after=x", "/api/graph?depth=deep", "/api/cast?n=1e3")
           if c.req("GET", p, token=tokens["eve"])[0] != 400]
    record("bad-number-500", "robustness", "non-numeric paging and depth parameters", "400, never a 500",
           "not 400: " + (", ".join(bad) or "none"), not bad)


def attacks_on_ssrf(c: Client, tokens):
    hits = []
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    srv.settimeout(0.2)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def listen():
        while not stop.is_set():
            with contextlib.suppress(socket.timeout, OSError):
                conn, _ = srv.accept()
                hits.append(1)
                conn.close()
    th = threading.Thread(target=listen, daemon=True)
    th.start()
    codes = []
    for url in (f"https://127.0.0.1:{port}/gist", f"http://127.0.0.1:{port}/", "http://169.254.169.254/latest/meta-data/",
                f"https://gist.github.com@127.0.0.1:{port}/x", "file:///etc/passwd"):
        codes.append(c.json("POST", "/api/exchange/import", {"url": url}, tokens["alice"])[0])
    time.sleep(0.5)
    stop.set()
    th.join(2)
    srv.close()
    record("ssrf-capsule-import", "server-side request forgery",
           "capsule import from internal URLs (loopback, cloud metadata, user@host, file:)",
           "refused before any connection is made", f"statuses {codes}; connections to the trap {len(hits)}",
           not hits and all(400 <= x < 500 for x in codes))


def attacks_on_leaks(c: Client, tokens):
    code, h, body = c.req("GET", "/api/health")
    record("anonymous-health-leak", "information disclosure", "GET /api/health without a token",
           "no device names (only a count)", f"device name in body {b'sim-0' in body}", b"sim-0" not in body)
    server = h.get("server", "")
    code, h2, body = c.req("GET", "/nope.js")
    leak = any(x in body for x in (b"Traceback", b"File \"", b"/home/", b"Python/"))
    record("version-and-trace-leak", "information disclosure", "Server header and an error body",
           "no version numbers, no stack trace, no paths", f"Server: {server!r}; 404 body leaks {leak}",
           server == "twig" and not leak)
    missing = []
    for path in ("/", "/api/health", "/nope"):
        _, hh, _ = c.req("GET", path)
        for k, want in (("x-content-type-options", "nosniff"), ("x-frame-options", "SAMEORIGIN"),
                        ("content-security-policy", "frame-ancestors 'self'"), ("referrer-policy", "no-referrer"),
                        ("cross-origin-opener-policy", "same-origin")):
            if want not in hh.get(k, ""):
                missing.append(f"{path} {k}")
    record("clickjacking-and-sniffing", "browser hardening", "security headers on a page, the API and an error",
           "CSP frame-ancestors 'self', X-Frame-Options, nosniff, no-referrer, COOP on every response",
           "missing: " + (", ".join(missing) or "none"), not missing)


def attacks_on_lockout(lab: Lab, port: int, tokens):
    if not can_bind(ATTACKER_IP):
        record("token-bruteforce", "brute force", "guessing tokens", "-", f"cannot send from {ATTACKER_IP} here",
               False, not_run=True)
        return
    atk, user = Client(port, source=ATTACKER_IP), Client(port)
    codes = [atk.req("GET", "/api/runs", token=os.urandom(32).hex())[0] for _ in range(FAIL_LIMIT + 1)]
    code, h, _ = atk.req("GET", "/api/runs", token=tokens["alice"])
    record("token-bruteforce", "brute force", f"{FAIL_LIMIT + 1} wrong tokens from one address, then a right one",
           "429 with Retry-After once the limit is reached, even for a right token",
           f"statuses {codes}, then {code} (Retry-After {h.get('retry-after')})",
           codes[-1] == 429 and code == 429 and h.get("retry-after"))
    code, _, _ = atk.req("GET", "/api/runs", token=tokens["alice"], headers={"X-Forwarded-For": "203.0.113.9"})
    record("lockout-evasion-xff", "brute force", "the locked-out attacker claims another address in X-Forwarded-For",
           "still 429 (the header is trusted only from a declared proxy)", f"status {code}", code == 429)
    code, _, _ = user.req("GET", "/api/runs", token=tokens["alice"])
    record("lockout-collateral", "denial of service", "a legitimate user on another address during the lockout",
           "served (the lockout is per address, not global)", f"status {code}", code == 200)
    atk2 = Client(port, source="127.0.0.67") if can_bind("127.0.0.67") else None
    if atk2:
        codes = [atk2.req("GET", f"/api/stream?ticket={os.urandom(16).hex()}", timeout=5)[0]
                 for _ in range(FAIL_LIMIT + 1)]
        record("stream-ticket-guessing", "brute force", f"{FAIL_LIMIT + 1} guessed live-stream tickets",
               "429 once the limit is reached", f"statuses {codes}", codes[-1] == 429)
    _, evs = user.json("GET", "/api/journal?after=0", token=tokens["eve"])
    _, evs_admin = user.json("GET", "/api/journal?after=0", token=tokens["root"])
    seen = [e for e in evs if isinstance(e, dict) and e.get("ev") in ("auth_lockout", "api_error")]
    admin_seen = [e for e in evs_admin if isinstance(e, dict) and e.get("ev") == "auth_lockout"]
    record("security-events-admin-only", "information disclosure", "a viewer reads the journal after a lockout",
           "lockouts and server faults are visible to admins only",
           f"viewer sees {len(seen)}, admin sees {len(admin_seen)}", not seen and admin_seen)


def attacks_on_tls(lab: Lab):
    if not shutil.which("openssl"):
        record("tls", "transport security", "(needs the openssl command)", "-", "openssl not installed", False, True)
        return
    d = lab.home
    cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
    mk = subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                         "-nodes", "-keyout", key, "-out", cert, "-days", "2", "-subj", "/CN=localhost",
                         "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"], capture_output=True)
    if mk.returncode:
        record("tls", "transport security", "(needs a test certificate)", "-", "openssl could not make one", False, True)
        return
    os.chmod(key, 0o644)
    port = free_port()
    p, err = lab.serve(port, "--tls-cert", cert, "--tls-key", key)
    refused = p.poll() is not None and "chmod 600" in err
    record("tls-world-readable-key", "key management", "start HTTPS with a private key others can read",
           "the server refuses to start", f"exited {p.poll() is not None}; says chmod 600 {'chmod 600' in err}", refused)
    if p.poll() is None:
        p.terminate()
    os.chmod(key, 0o600)
    good = ssl.create_default_context(cafile=cert)
    port = free_port()
    p, err = lab.serve(port, "--tls-cert", cert, "--tls-key", key, tls_client=good)
    if err:
        record("tls", "transport security", "start the HTTPS server", "-", f"could not start: {err[-200:]}", False, True)
        return
    s = socket.create_connection(("127.0.0.1", port))
    with good.wrap_socket(s, server_hostname="127.0.0.1") as t:
        version = t.version()
    c = Client(port, good)
    code, h, _ = c.req("GET", "/api/health")
    record("tls-version-and-hsts", "transport security", "connect with a modern client",
           "TLS 1.2 or 1.3, and Strict-Transport-Security on responses",
           f"{version}; HSTS {h.get('strict-transport-security')!r}",
           version in ("TLSv1.2", "TLSv1.3") and "max-age" in h.get("strict-transport-security", ""))
    weak = ssl.create_default_context(cafile=cert)
    weak.maximum_version = ssl.TLSVersion.TLSv1_2
    weak.set_ciphers("ECDHE-ECDSA-AES128-SHA:ECDHE-ECDSA-AES256-SHA:ECDHE-RSA-AES128-SHA")
    try:
        with weak.wrap_socket(socket.create_connection(("127.0.0.1", port)), server_hostname="127.0.0.1"):
            pass
        took = True
    except (ssl.SSLError, OSError):
        took = False
    record("tls-cbc-downgrade", "transport security", "offer only TLS 1.2 CBC (non-AEAD) cipher suites",
           "handshake refused", f"handshake {'accepted' if took else 'refused'}", not took)
    old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    old.check_hostname, old.verify_mode = False, ssl.CERT_NONE
    try:
        with warnings.catch_warnings():                 # deprecated on purpose: this is the attack
            warnings.simplefilter("ignore", DeprecationWarning)
            old.minimum_version = ssl.TLSVersion.TLSv1
            old.maximum_version = ssl.TLSVersion.TLSv1_1
        old.set_ciphers("ALL:@SECLEVEL=0")
        with old.wrap_socket(socket.create_connection(("127.0.0.1", port))):
            pass
        record("tls-legacy-versions", "transport security", "offer only TLS 1.0/1.1", "handshake refused",
               "handshake accepted", False)
    except ssl.SSLError as e:
        client_side = "NO_PROTOCOLS_AVAILABLE" in str(e).upper() or "no protocols available" in str(e)
        record("tls-legacy-versions", "transport security", "offer only TLS 1.0/1.1", "handshake refused",
               "this machine's OpenSSL will not offer TLS < 1.2, so the server was not asked" if client_side
               else f"handshake refused ({e.reason or e})", True, not_run=client_side)
    except (ValueError, OSError) as e:
        record("tls-legacy-versions", "transport security", "offer only TLS 1.0/1.1", "-",
               f"the client cannot be set up here: {e}", False, not_run=True)
    r = Client(port).raw(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", wait=3)
    record("tls-plaintext-on-https-port", "transport security", "plain HTTP sent to the HTTPS port",
           "no data served in clear text", f"status {status_of(r) or 'none'}", status_of(r) != 200)


# -------------------------------------------------------------------------------------------------- report ----
def markdown(meta: dict) -> str:
    n = {v: sum(r["verdict"] == v for r in RESULTS) for v in ("DEFENDED", "VULNERABLE", "NOT RUN")}
    ran = n["DEFENDED"] + n["VULNERABLE"]
    lines = [
        "# Attack suite: results",
        "",
        f"`python3 scripts/attack.py` on {meta['date']} ({meta['platform']}, Python {meta['python']}, commit "
        f"`{meta['commit']}`).",
        "",
        f"**{n['DEFENDED']} of {ran} attacks that ran were defended; {n['VULNERABLE']} succeeded; "
        f"{n['NOT RUN']} not run.**",
        "",
        "Provenance: the host software (`twig serve`, Python) on this machine, attacked through its real HTTP "
        "interface. It is not QNX evidence, and a clean run shows that these attacks failed today, not that the "
        "server cannot be broken.",
        "",
        "| # | Attack | Category | A defended server | Observed | Verdict |",
        "|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(RESULTS, 1):
        cells = [str(i), f"`{r['id']}`: {r['attack']}", r["category"], r["defended_means"], r["observed"], r["verdict"]]
        lines.append("| " + " | ".join(x.replace("|", "\\|") for x in cells) + " |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "evidence", "host", "security"))
    ap.add_argument("--no-write", action="store_true", help="print the verdicts only")
    o = ap.parse_args()
    lab = Lab()
    try:
        port = free_port()
        p, err = lab.serve(port)
        if err:
            print(f"attack: the server did not start: {err}", file=sys.stderr)
            return 2
        c = Client(port)
        attacks_on_parsing(c)
        attacks_on_availability(c)
        attacks_on_routing(c, lab.tokens)
        attacks_on_authentication(c, lab)
        attacks_on_authorization(c, lab.tokens)
        attacks_on_resources(c, lab.tokens)
        attacks_on_ssrf(c, lab.tokens)
        attacks_on_leaks(c, lab.tokens)
        attacks_on_lockout(lab, port, lab.tokens)
        attacks_on_tls(lab)
    finally:
        lab.close()
    commit = subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    dirty = subprocess.run(["git", "-C", ROOT, "status", "--porcelain"], capture_output=True, text=True)
    meta = {"date": time.strftime("%Y-%m-%d", time.gmtime()), "platform": f"{platform.system()} {platform.machine()}",
            "python": platform.python_version(),
            "commit": (commit.stdout.strip() or "unknown") + ("+changes" if dirty.stdout.strip() else ""),
            "provenance": "host software (twig serve) on this machine; not QNX evidence"}
    counts = {v: sum(r["verdict"] == v for r in RESULTS) for v in ("DEFENDED", "VULNERABLE", "NOT RUN")}
    if not o.no_write:
        os.makedirs(o.out, exist_ok=True)
        with open(os.path.join(o.out, "attack-suite.json"), "w") as f:
            json.dump({"meta": meta, "counts": counts, "results": RESULTS}, f, indent=1)
            f.write("\n")
        with open(os.path.join(o.out, "attack-suite.md"), "w") as f:
            f.write(markdown(meta))
    print(json.dumps(counts))
    return 1 if counts["VULNERABLE"] else 0


if __name__ == "__main__":
    sys.exit(main())
