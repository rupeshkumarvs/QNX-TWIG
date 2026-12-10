"""The console's HTTP layer under attack (twig/websec.py, twig/server.py).

Each test reproduces one way a client can abuse the server and checks that it
is refused at once, without reading what it should not read, holding what it
should not hold, or saying what it should not say. Real server, real sockets."""
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_system import make  # noqa: E402
from twig import server as srvmod  # noqa: E402
from twig import websec  # noqa: E402
from twig.server import serve  # noqa: E402

HEADERS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "SAMEORIGIN",
           "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
           "Cache-Control": "no-store"}


@pytest.fixture
def srv():
    S, _ = make()
    httpd = serve(S, port=0, deadline_s=2, max_conns=8)
    port = httpd.server_address[1]
    yield f"http://127.0.0.1:{port}", port, S
    httpd.shutdown()
    httpd.server_close()
    S.engine.stop()


def raw(port: int, data: bytes, wait: float = 3.0, close_write: bool = False) -> bytes:
    """Send bytes, return whatever the server answers before it closes (or `wait` passes)."""
    with socket.create_connection(("127.0.0.1", port), timeout=wait) as s:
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


def status(resp: bytes) -> int:
    return int(resp.split(b" ", 2)[1]) if resp.startswith(b"HTTP/") else 0


def req(base, path, method="GET", body=None, token=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    if token:
        h["Authorization"] = "Bearer " + token
    r = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), method=method,
                               headers=h)
    try:
        with urllib.request.urlopen(r, timeout=5) as x:
            return x.status, x.headers, x.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.headers, e.read()
        finally:
            e.close()


# --- request bodies -------------------------------------------------------------------------------------------
def test_negative_content_length_is_refused_at_once(srv):
    # rfile.read(-1) reads until the client closes: an unbounded body from anyone, before sign-in
    _, port, _ = srv
    t0 = time.monotonic()
    r = raw(port, b"POST /api/intent HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n" + b"x" * 4096)
    assert status(r) == 400 and time.monotonic() - t0 < 2


@pytest.mark.parametrize("hdr", [b"Content-Length: abc", b"Content-Length: +5", b"Content-Length: 0x10",
                                 b"Content-Length: 5\r\nContent-Length: 6", b"Transfer-Encoding: chunked",
                                 b"Content-Length: 99999999999999999999"])
def test_malformed_or_ambiguous_bodies_are_refused(srv, hdr):
    _, port, _ = srv
    r = raw(port, b"POST /api/intent HTTP/1.1\r\nHost: 127.0.0.1\r\n" + hdr + b"\r\n\r\n{}", close_write=True)
    assert status(r) in (400, 411, 413), r[:80]
    assert b"Traceback" not in r


def test_deeply_nested_json_is_a_client_error_not_a_crash(srv):
    base, _, _ = srv
    body = b"[" * 20_000 + b"]" * 20_000          # 40 KB: inside the size limit, past the parser's depth
    r = urllib.request.Request(base + "/api/intent", data=body, method="POST", headers={"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(r, timeout=5)
    assert e.value.code == 400
    e.value.close()


def test_internal_errors_do_not_leak_details(srv, monkeypatch):
    base, _, S = srv

    def boom():
        raise RuntimeError("secret detail /home/ops/.twig/twig.db")
    monkeypatch.setattr(srvmod, "modules", boom)
    code, _, body = req(base, "/api/modules")
    assert code == 500
    out = json.loads(body)
    assert "secret" not in body.decode() and "RuntimeError" not in body.decode() and out["incident"]
    row = S.store.one("SELECT prefix FROM journal WHERE kind='api_error' ORDER BY seq DESC LIMIT 1")
    assert out["incident"] in row["prefix"] and "secret detail" in row["prefix"]   # the detail stays on the server


# --- slow and greedy clients ----------------------------------------------------------------------------------
def test_a_slow_client_is_cut_off_and_others_are_served(srv):
    base, port, _ = srv
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n")
    t0, cut = time.monotonic(), False
    try:
        while time.monotonic() - t0 < 6:             # slowloris: one header byte at a time, never finishing
            assert req(base, "/api/health")[0] == 200
            try:
                s.sendall(b"X")
                s.settimeout(0.3)
                if s.recv(1) == b"":
                    cut = True
                    break
            except socket.timeout:
                continue
            except OSError:
                cut = True
                break
    finally:
        s.close()
    assert cut and time.monotonic() - t0 < 4         # the 2 s request deadline, not the client, decides


def test_connections_beyond_the_cap_get_503_and_the_server_recovers():
    S, _ = make()
    httpd = serve(S, port=0, deadline_s=30, max_conns=3)
    port = httpd.server_address[1]
    idle = [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(3)]
    try:
        time.sleep(0.2)
        assert status(raw(port, b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")) == 503
        for s in idle:
            s.close()
        idle = []
        for _ in range(50):
            if status(raw(port, b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")) == 200:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("slots were not released after the idle clients left")
    finally:
        for s in idle:
            s.close()
        httpd.shutdown()
        httpd.server_close()
        S.engine.stop()


def test_signed_in_users_cannot_pin_a_cpu_or_turn_bad_numbers_into_server_errors(srv):
    base, _, S = srv
    tok = S.identity.add_user("reader", ["viewer"])
    t0 = time.monotonic()
    code, _, body = req(base, "/api/graph?entity=device:x&depth=1000000000000000000", token=tok)
    assert code == 200 and time.monotonic() - t0 < 2       # the walk stops at a small depth, not at 10**18
    for path in ("/api/graph?entity=device:x&depth=deep", "/api/journal?after=last", "/api/cast?n=1e3"):
        code, _, body = req(base, path, token=tok)
        assert code == 400, (path, code, body)
    assert not [e for e in S.journal.since(0, None, 5000) if e["ev"] == "api_error"]   # a client's mistake, not a fault


# --- DNS rebinding --------------------------------------------------------------------------------------------
def test_dns_rebinding_host_is_refused_but_ip_and_localhost_are_served(srv):
    _, port, _ = srv
    get = lambda host: status(raw(port, b"GET /api/health HTTP/1.1\r\nHost: " + host + b"\r\n\r\n"))  # noqa: E731
    assert get(b"attacker.example:%d" % port) == 421
    assert get(b"127.0.0.1.attacker.example") == 421
    for ok in (b"127.0.0.1:%d" % port, b"localhost:%d" % port, b"[::1]:%d" % port, b"10.1.2.3"):
        assert get(ok) == 200, ok


def test_host_rules():
    allowed = websec.allowed_hosts("0.0.0.0", extra="console.lab.example, Twig.Local")
    assert websec.host_ok(None, allowed)                          # HTTP/1.0 without Host: no browser, no rebinding
    assert websec.host_ok("console.lab.example:8443", allowed) and websec.host_ok("twig.local", allowed)
    assert not websec.host_ok("evil.example", allowed) and not websec.host_ok("", allowed)
    assert not websec.host_ok("localhost.evil.example", allowed)
    assert websec.host_ok("192.168.1.20:8765", allowed) and websec.host_ok("[fe80::1]:8765", allowed)


# --- what every response says ---------------------------------------------------------------------------------
def test_every_response_carries_the_security_headers(srv):
    base, port, _ = srv
    seen = []
    for path, method in (("/", "GET"), ("/app.js", "GET"), ("/api/health", "GET"), ("/nope.js", "GET"),
                         ("/api/me", "GET"), ("/api/health", "PUT"), ("/api/health", "DELETE")):
        code, h, _ = req(base, path, method)
        seen.append(code)
        for k, v in HEADERS.items():
            assert h.get(k) == v, (path, method, k, h.get(k))
        csp = h.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp and "object-src 'none'" in csp and "frame-ancestors 'self'" in csp
        assert "camera=()" in h.get("Permissions-Policy", "") and "geolocation=()" in h.get("Permissions-Policy", "")
        assert h.get("Server") == "twig", h.get("Server")         # no versions, and no stray trailing space
    assert seen == [200, 200, 200, 404, 401, 405, 405]
    r = raw(port, b"GET /index.html HTTP/1.0\r\n\r\n")             # the redirect
    assert status(r) == 301 and b"X-Frame-Options: SAMEORIGIN" in r and b"nosniff" in r
    r = raw(port, b"BREW / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")    # a method nobody defined
    assert status(r) == 405 and b"nosniff" in r and b"<html" not in r.lower() and b"Python" not in r
    r = raw(port, b"\x16\x03\x01garbage\r\n\r\n")                     # not HTTP at all
    assert b"Python" not in r and b"<html" not in r.lower()


def test_the_csp_lets_the_console_play_synthesised_speech(srv):
    base, _, _ = srv
    # the Voice view plays Piper's answer from a data: URL; default-src alone would block it
    csp = req(base, "/console")[1]["Content-Security-Policy"]
    assert "media-src 'self' data:" in csp and "script-src 'self'" in csp and "'unsafe-eval'" not in csp


# --- sign-in lockout ------------------------------------------------------------------------------------------
def test_repeated_bad_tokens_lock_the_address_out_and_it_is_journaled():
    S, _ = make()
    good = S.identity.add_user("ana", ["viewer"])
    lk = websec.Lockout(limit=3, window_s=60, base_s=1, max_s=4)
    httpd = serve(S, port=0, lockout=lk)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert [req(base, "/api/me", token=f"twu_wrong{i}")[0] for i in range(3)] == [401, 401, 401]
        code, h, _ = req(base, "/api/me", token=good)
        assert code == 429 and int(h["Retry-After"]) >= 1          # locked: even a right token is not looked at
        assert req(base, "/api/health")[0] == 200 and req(base, "/")[0] == 200   # what needs no credential still answers
        ev = S.store.one("SELECT prefix FROM journal WHERE kind='auth_lockout'")
        assert ev and '"addr":"127.0.0.1"' in ev["prefix"]
        time.sleep(1.2)
        assert req(base, "/api/me", token=good)[0] == 200
        for _ in range(3):
            req(base, "/api/me", token="twu_wrong")
        assert lk.remaining("127.0.0.1") > 1.0                      # the second lockout is twice as long
    finally:
        httpd.shutdown()
        httpd.server_close()
        S.engine.stop()


def test_lockout_doubles_caps_forgives_and_is_per_address():
    now = [0.0]
    lk = websec.Lockout(limit=2, window_s=10, base_s=5, max_s=20, clock=lambda: now[0])
    assert lk.fail("a") == 0 and lk.fail("a") == 5 and lk.remaining("a") == 5 and lk.remaining("b") == 0
    now[0] = 6
    assert lk.remaining("a") == 0 and lk.fail("a") == 0 and lk.fail("a") == 10      # doubled
    now[0] = 17
    assert lk.fail("a") == 0 and lk.fail("a") == 20 and lk.fail("b") == 0           # capped; b has its own count
    now[0] = 17 + 20 + 21                                                         # quiet for longer than max_s
    assert lk.fail("a") == 0 and lk.fail("a") == 5                                # forgiven
    now[0] = 100
    assert lk.fail("c") == 0
    now[0] = 111
    assert lk.fail("c") == 0                                                      # failures outside the window age out
    off = websec.Lockout(limit=0, clock=lambda: now[0])
    assert all(off.fail("a") == 0 for _ in range(50)) and off.remaining("a") == 0


def test_guessing_stream_tickets_counts_as_failed_sign_in():
    S, _ = make()
    httpd = serve(S, port=0, lockout=websec.Lockout(limit=2, window_s=60, base_s=30))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert [req(base, f"/api/stream?ticket=tws_guess{i}")[0] for i in range(3)] == [401, 401, 429]
    finally:
        httpd.shutdown()
        httpd.server_close()
        S.engine.stop()


def test_live_streams_are_capped_per_user_and_the_newest_wins():
    S, _ = make()
    tok = S.identity.add_user("ana", ["viewer"])
    httpd = serve(S, port=0, streams_per_user=1)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    ticket = lambda: json.loads(req(base, "/api/stream-ticket", "POST", {}, token=tok)[2])["ticket"]  # noqa: E731
    first = urllib.request.urlopen(f"{base}/api/stream?ticket={ticket()}", timeout=5)
    second = urllib.request.urlopen(f"{base}/api/stream?ticket={ticket()}", timeout=5)
    try:
        assert first.status == 200 and second.status == 200     # a reloaded page is never refused...
        t0 = time.monotonic()
        while first.read(65536):                                  # ...the oldest stream is ended instead
            assert time.monotonic() - t0 < 5
        assert [len(v) for v in httpd_api_streams(httpd).values()] == [1]
        second.close()
        for _ in range(100):                                      # a closed tab gives its slot back in about a second
            if not httpd_api_streams(httpd):
                break
            time.sleep(0.05)
        assert not httpd_api_streams(httpd)
    finally:
        first.close()
        second.close()
        httpd.shutdown()
        httpd.server_close()
        S.engine.stop()


def httpd_api_streams(httpd) -> dict:
    """The live-stream counts of the Api behind this server (white box: the cap's bookkeeping must go back to 0)."""
    for cell in httpd.RequestHandlerClass._route.__closure__ or ():
        obj = cell.cell_contents
        if isinstance(obj, srvmod.Api):
            return obj.streams
    raise AssertionError("no Api found")


# --- TLS ------------------------------------------------------------------------------------------------------
def _self_signed(tmp_path):
    import shutil
    import subprocess
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("openssl is needed to make a test certificate")
    cert, key = str(tmp_path / "cert.pem"), str(tmp_path / "key.pem")
    subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost"], check=True, capture_output=True)
    os.chmod(key, 0o600)
    return cert, key


def test_tls_serves_https_with_hsts_modern_ciphers_only_and_no_plaintext(tmp_path):
    import ssl
    cert, key = _self_signed(tmp_path)
    S, _ = make()
    httpd = serve(S, port=0, tls=(cert, key))
    port = httpd.server_address[1]
    try:
        ctx = ssl.create_default_context(cafile=cert)
        with urllib.request.urlopen(f"https://127.0.0.1:{port}/api/health", context=ctx, timeout=5) as x:
            assert x.status == 200 and x.headers["Strict-Transport-Security"].startswith("max-age=")
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw_sock, \
                ctx.wrap_socket(raw_sock, server_hostname="localhost") as tls_sock:
            assert tls_sock.version() in ("TLSv1.2", "TLSv1.3")
        weak = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        weak.load_verify_locations(cert)
        weak.maximum_version = ssl.TLSVersion.TLSv1_2
        weak.set_ciphers("AES128-SHA:AES256-SHA")          # CBC, no forward secrecy: the server must not agree
        with pytest.raises(ssl.SSLError):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as raw_sock:
                weak.wrap_socket(raw_sock, server_hostname="localhost")
        assert not raw(port, b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", wait=2).startswith(b"HTTP/1.1 200")
    finally:
        httpd.shutdown()
        httpd.server_close()
        S.engine.stop()
    os.chmod(key, 0o644)
    with pytest.raises(PermissionError):
        websec.tls_context(cert, key)                        # a private key others can read is refused
