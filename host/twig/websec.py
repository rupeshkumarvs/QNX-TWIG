"""HTTP security for the console (`twig serve`): what a request must look like before the API sees it, and what every response says about itself.

Standard library only. Every check fails closed: a request it cannot judge is refused with a JSON error, never passed on.

  deadline      a client gets `deadline_s` for its whole request (slowloris), and each socket read times out
  connections   at most `max_conns` at once; one more is answered 503 and closed, so a flood cannot take every thread
  body framing  one Content-Length of ASCII digits within the route's limit; no Transfer-Encoding (no chunked, no smuggling)
  JSON          must parse inside the parser's depth limit, and be an object
  Host          an IP literal, localhost, this machine's name, or a name in TWIG_ALLOWED_HOSTS: a DNS-rebinding page is refused
  sign-in       bad tokens from one address lock it out with doubling backoff; while locked, no credential is even looked at
  headers       CSP, nosniff, framing, COOP/CORP, permissions, no-store on every response (HSTS under TLS); no versions in Server
  TLS           optional and native: TLS 1.2+ with forward-secret AEAD suites (twig serve --tls-cert/--tls-key)
  errors        a 500 names an incident id; the detail stays in the journal
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import ThreadingHTTPServer

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; "
       "media-src 'self' data:; object-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'")
# the console embeds /flightdeck (same origin) and records the Voice view from the microphone; nothing else is allowed
PERMISSIONS = ("camera=(), geolocation=(), microphone=(self), payment=(), usb=(), serial=(), bluetooth=(), midi=(), "
               "magnetometer=(), gyroscope=(), accelerometer=(), display-capture=()")


def headers(tls: bool) -> list[tuple[str, str]]:
    """The security headers of every response: pages, assets, API answers, errors and redirects alike."""
    h = [("X-Content-Type-Options", "nosniff"), ("Content-Security-Policy", CSP), ("Referrer-Policy", "no-referrer"),
         ("X-Frame-Options", "SAMEORIGIN"), ("Cross-Origin-Opener-Policy", "same-origin"),
         ("Cross-Origin-Resource-Policy", "same-origin"), ("Permissions-Policy", PERMISSIONS),
         ("X-Permitted-Cross-Domain-Policies", "none"), ("Cache-Control", "no-store")]
    if tls:
        h.append(("Strict-Transport-Security", "max-age=31536000"))
    return h


class Refused(Exception):
    """A request refused before the API saw it: the HTTP status, a message that echoes nothing the client sent, and an
    optional Retry-After."""

    def __init__(self, code: int, msg: str, retry: float = 0.0):
        super().__init__(msg)
        self.code, self.msg, self.retry = code, msg, retry


# ------------------------------------------------------------------ requests ---
_DIGITS = re.compile(r"[0-9]{1,12}")


def body_length(hdrs, limit: int) -> int:
    """The body's length from its one Content-Length. Anything else is refused: a negative or non-decimal length (which
    would make the server read until the client hangs up), two lengths, or Transfer-Encoding (chunked bodies and the
    request-smuggling ambiguity between the two)."""
    if hdrs.get("Transfer-Encoding") is not None:
        raise Refused(411, "send the body with a Content-Length; Transfer-Encoding is not accepted")
    vals = hdrs.get_all("Content-Length") or []
    if not vals:
        return 0
    if len(vals) > 1:
        raise Refused(400, "send exactly one Content-Length")
    v = vals[0].strip()
    if not _DIGITS.fullmatch(v):
        raise Refused(400, "Content-Length must be a non-negative decimal number")
    n = int(v)
    if n > limit:
        raise Refused(413, "body too large")
    return n


def parse_json(raw: bytes) -> dict:
    """A request body as a JSON object. Too deep a nesting is a client error, not a crash of the request thread."""
    try:
        body = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        raise Refused(400, "invalid JSON") from None
    if not isinstance(body, dict):
        raise Refused(400, "the request body must be a JSON object")
    return body


# ---------------------------------------------------------------------- Host ---
def _is_ip(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def _host_name(host: str) -> str:
    h = host.strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else ""
    if h.count(":") == 1:
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def allowed_hosts(bind: str, extra: str | None = None) -> frozenset[str]:
    """Names this console answers to besides IP literals: localhost, this machine's name, the name it was bound to, and
    TWIG_ALLOWED_HOSTS (comma-separated)."""
    names = {"localhost", socket.gethostname().lower()}
    extra = os.environ.get("TWIG_ALLOWED_HOSTS", "") if extra is None else extra
    names |= {x.strip().lower().rstrip(".") for x in extra.split(",") if x.strip()}
    if bind and not _is_ip(bind):
        names.add(bind.lower())
    return frozenset(n for n in names if n)


def host_ok(host: str | None, allowed: frozenset[str]) -> bool:
    """DNS rebinding makes a browser send a request for an attacker's name to this server; the Host header still carries
    that name. An IP literal cannot be rebound, so only names need to be on the list. No Host header at all (HTTP/1.0)
    comes from a tool, not a browser page."""
    if host is None:
        return True
    name = _host_name(host)
    return bool(name) and (_is_ip(name) or name in allowed)


def client_addr(peer: str, forwarded: str | None, trusted: frozenset[str]) -> str:
    """The client's address. X-Forwarded-For counts only when the peer is a trusted proxy (TWIG_TRUSTED_PROXIES), and then
    the right-most hop that is not itself a trusted proxy is the client."""
    if peer not in trusted or not forwarded:
        return peer
    for hop in reversed([x.strip() for x in forwarded.split(",") if x.strip()]):
        if hop not in trusted:
            return hop
    return peer


# ------------------------------------------------------------------- sign-in ---
class Lockout:
    """Failed sign-ins per client address. `limit` failures inside `window_s` lock the address out for `base_s`, doubling
    with each further lockout up to `max_s`; the doubling is forgotten after a quiet `max_s`. While an address is locked,
    every request from it that carries a credential is refused before the credential is looked at, so a guesser learns
    nothing and pays for every try. limit 0 turns it off (TWIG_AUTH_FAIL_LIMIT=0)."""

    def __init__(self, limit: int = 10, window_s: float = 60.0, base_s: float = 30.0, max_s: float = 900.0,
                 clock=time.monotonic):
        self.limit, self.window, self.base, self.max, self.clock = limit, window_s, base_s, max_s, clock
        self.lock = threading.Lock()
        self.fails: dict[str, list[float]] = {}
        self.until: dict[str, float] = {}
        self.strikes: dict[str, int] = {}

    def remaining(self, addr: str) -> float:
        if not self.limit:
            return 0.0
        with self.lock:
            return max(0.0, self.until.get(addr, 0.0) - self.clock())

    def fail(self, addr: str) -> float:
        """Record a failed sign-in. Returns the lockout (seconds) this failure started, else 0."""
        if not self.limit:
            return 0.0
        now = self.clock()
        with self.lock:
            if len(self.fails) + len(self.until) > 20_000:
                self._prune(now)
            if now - self.until.get(addr, now) > self.max:
                self.strikes.pop(addr, None)                      # a quiet period forgives earlier lockouts
            q = [t for t in self.fails.get(addr, []) if now - t < self.window]
            q.append(now)
            if len(q) < self.limit:
                self.fails[addr] = q
                return 0.0
            k = self.strikes.get(addr, 0)
            secs = min(self.max, self.base * (2 ** k))
            self.strikes[addr] = k + 1
            self.until[addr] = now + secs
            self.fails.pop(addr, None)
            return secs

    def _prune(self, now: float) -> None:
        self.fails = {a: q for a, q in self.fails.items() if q and now - q[-1] < self.window}
        self.until = {a: t for a, t in self.until.items() if now - t < self.max}
        self.strikes = {a: k for a, k in self.strikes.items() if a in self.until}


# ----------------------------------------------------------------------- TLS ---
def tls_context(cert: str, key: str) -> ssl.SSLContext:
    """TLS 1.2 or later; TLS 1.2 limited to forward-secret AEAD suites (TLS 1.3's are all of that kind). The private key
    must not be readable by group or others, like the grant key."""
    if os.stat(key).st_mode & 0o077:
        raise PermissionError(f"{key} must not be readable by group or others (chmod 600)")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("ECDHE+AESGCM:ECDHE+CHACHA20")
    ctx.options |= ssl.OP_NO_COMPRESSION | ssl.OP_CIPHER_SERVER_PREFERENCE
    ctx.load_cert_chain(cert, key)
    return ctx


# -------------------------------------------------------------------- config ---
def _env_num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Config:
    allowed: frozenset
    deadline_s: float = 30.0
    max_conns: int = 64
    streams_per_user: int = 4
    lockout: Lockout = field(default_factory=Lockout)
    trusted_proxies: frozenset = frozenset()
    ssl_ctx: ssl.SSLContext | None = None

    @property
    def tls(self) -> bool:
        return self.ssl_ctx is not None

    @property
    def read_timeout_s(self) -> float:
        return max(0.5, min(15.0, self.deadline_s))

    @classmethod
    def build(cls, bind: str, *, tls: tuple[str, str] | None = None, deadline_s: float | None = None,
              max_conns: int | None = None, allowed_hosts_extra: str | None = None, lockout: Lockout | None = None,
              streams_per_user: int | None = None) -> "Config":
        """Arguments win over the environment (TWIG_HTTP_DEADLINE_S, TWIG_HTTP_MAX_CONNS, TWIG_AUTH_FAIL_LIMIT,
        TWIG_ALLOWED_HOSTS, TWIG_TRUSTED_PROXIES, TWIG_TLS_CERT and TWIG_TLS_KEY), which win over the defaults."""
        if tls is None and os.environ.get("TWIG_TLS_CERT") and os.environ.get("TWIG_TLS_KEY"):
            tls = (os.environ["TWIG_TLS_CERT"], os.environ["TWIG_TLS_KEY"])
        limit = int(_env_num("TWIG_AUTH_FAIL_LIMIT", 10))
        return cls(allowed=allowed_hosts(bind, allowed_hosts_extra),
                   deadline_s=deadline_s if deadline_s is not None else _env_num("TWIG_HTTP_DEADLINE_S", 30.0),
                   max_conns=max(2, int(max_conns if max_conns is not None else _env_num("TWIG_HTTP_MAX_CONNS", 64))),
                   streams_per_user=streams_per_user if streams_per_user is not None else 4,
                   lockout=lockout or Lockout(limit=max(0, limit)),
                   trusted_proxies=frozenset(x.strip() for x in os.environ.get("TWIG_TRUSTED_PROXIES", "").split(",")
                                             if x.strip()),
                   ssl_ctx=tls_context(*tls) if tls else None)


# -------------------------------------------------------------------- server ---
def busy_response(tls: bool) -> bytes:
    body = b'{"error":"server busy, retry shortly"}'
    head = "".join(f"{k}: {v}\r\n" for k, v in headers(tls))
    return (f"HTTP/1.1 503 Service Unavailable\r\nServer: twig\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nRetry-After: 1\r\nConnection: close\r\n{head}\r\n").encode() + body


class Reaper:
    """One thread enforces every connection's deadline (instead of one timer thread per request): a connection still
    open when its time is up has its socket shut down, which ends whatever read or write its handler is blocked in."""

    def __init__(self, tick: float = 0.2):
        self.lock = threading.Lock()
        self.live: dict = {}
        self.tick = tick
        self.stopped = threading.Event()
        threading.Thread(target=self._run, daemon=True, name="twig-http-reaper").start()

    def watch(self, sock, seconds: float) -> None:
        with self.lock:
            self.live[sock] = time.monotonic() + seconds

    def done(self, sock) -> None:
        with self.lock:
            self.live.pop(sock, None)

    def stop(self) -> None:
        self.stopped.set()

    def _run(self) -> None:
        while not self.stopped.wait(self.tick):
            now = time.monotonic()
            with self.lock:
                dead = [s for s, t in self.live.items() if t <= now]
                for s in dead:
                    del self.live[s]
            for s in dead:
                try:
                    socket.socket.shutdown(s, socket.SHUT_RDWR)     # the plain-socket call: safe under TLS too
                except OSError:
                    pass


class Server(ThreadingHTTPServer):
    """ThreadingHTTPServer with a connection cap, per-connection deadlines and optional TLS (the handshake runs in the
    connection's own thread, under its deadline, never in the accept loop)."""
    daemon_threads = True
    request_queue_size = 128     # socketserver's default listen backlog is 5: a burst would wait on SYN retries

    def __init__(self, addr, handler, cfg: Config):
        self.cfg = cfg
        self.slots = threading.BoundedSemaphore(cfg.max_conns)
        self.reaper = Reaper()
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = self.socket.accept()
        if self.cfg.ssl_ctx is not None:
            sock = self.cfg.ssl_ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        return sock, addr

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self._busy(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        self.reaper.watch(request, self.cfg.deadline_s)
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.reaper.done(request)
            self.slots.release()

    def _busy(self, request) -> None:
        try:
            if not isinstance(request, ssl.SSLSocket):        # no handshake in the accept loop: a TLS client is just closed
                request.setblocking(False)
                try:
                    request.recv(65536)                       # what already arrived, so closing does not reset the reply
                except OSError:
                    pass
                request.settimeout(0.5)
                request.sendall(busy_response(False))
        except OSError:
            pass
        self.shutdown_request(request)

    def handle_error(self, request, client_address):
        import sys
        if not isinstance(sys.exc_info()[1], (OSError, ssl.SSLError)):   # a client that vanished is not news
            super().handle_error(request, client_address)

    def server_close(self):
        self.reaper.stop()
        super().server_close()


def phrase(code: int) -> str:
    try:
        return HTTPStatus(code).phrase.lower()
    except ValueError:
        return "error"
