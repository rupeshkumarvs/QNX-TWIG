"""`twig secaudit`: the security posture of this installation, checked.

What it looks at: the store's and the grant key's file modes, the journal's hash chain, the users and their
tokens (names and dates only, never a token or a digest), the policy, the sign-in lockout, and how `twig serve`
is (to be) run: the address it binds and its TLS certificate and key. Each check says what it found and the
command that fixes it. Verdict: 0 no finding, 1 a finding (FAIL), 2 something could not be checked (BLOCKED).
WARN is advice and does not change the verdict.

It checks configuration, not code: the attack suite (scripts/attack.py) is what tries the running server."""
from __future__ import annotations

import ipaddress
import os
import ssl
import stat
import time

TOKEN_MAX_AGE_DAYS = 90
ADMINS_MAX = 3


def _mode(path: str) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def _loopback(host: str) -> bool:
    if host in ("localhost", "localhost."):
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _int(env, name: str, default: int) -> int | None:
    try:
        return int(float(env.get(name, default)))
    except (TypeError, ValueError):
        return None


def audit(S, host: str = "127.0.0.1", tls: tuple[str, str] | None = None, env=None, now: float | None = None) -> list[dict]:
    env = os.environ if env is None else env
    now = time.time() if now is None else now
    out: list[dict] = []

    def add(check, status, detail, fix=""):
        out.append({"check": check, "status": status, "detail": detail, "fix": fix})

    # --- files ---------------------------------------------------------------------------------------------------
    db = S.store.path
    if db == ":memory:":
        add("store file private", "OK", "in-memory store: nothing on disk")
    else:
        try:
            files = [p for p in (db, db + "-wal", db + "-shm") if os.path.exists(p)]
            loose = [f"{p} ({oct(_mode(p))})" for p in files if _mode(p) & 0o077]
            add("store file private", "FAIL" if loose else "OK",
                ("readable or writable by group or others: " + ", ".join(loose)) if loose
                else f"{db}: owner only (it holds token digests, the journal and every comment)",
                f"chmod 600 {' '.join(files)}" if loose else "")
            d = os.path.dirname(os.path.abspath(db))
            m = _mode(d)
            if m & 0o022:
                add("store directory", "FAIL", f"{d} ({oct(m)}) is writable by group or others: they could replace the store",
                    f"chmod 700 {d}")
            elif m & 0o077:
                add("store directory", "WARN", f"{d} ({oct(m)}) can be listed by group or others", f"chmod 700 {d}")
            else:
                add("store directory", "OK", f"{d}: owner only")
        except OSError as e:
            add("store file private", "BLOCKED", f"cannot stat the store: {e}", "run as the user who runs twig serve")
        key = env.get("TWIG_KEY_FILE") or os.path.join(os.path.dirname(os.path.abspath(db)), "grant.key")
        try:
            m = _mode(key)
            add("grant key private", "FAIL" if m & 0o077 else "OK",
                f"{key} ({oct(m)})" + (" is readable by group or others: they could mint grants" if m & 0o077 else ""),
                f"chmod 600 {key}" if m & 0o077 else "")
        except OSError as e:
            add("grant key private", "BLOCKED", f"cannot stat {key}: {e}", "run as the user who runs twig serve")

    # --- journal -------------------------------------------------------------------------------------------------
    try:
        v = S.journal.verify()
        n = S.store.one("SELECT COUNT(*) n FROM journal")["n"]
        if v.get("ok"):
            add("journal hash chain", "OK", f"{n} events, chain intact")
        else:
            add("journal hash chain", "FAIL", f"broken at line {v.get('line')}: {v.get('error')}",
                "the store was edited outside twig: keep it for investigation and restore a backup "
                "(twig journal export FILE shows the chain)")
    except Exception as e:  # noqa: BLE001 - a store this audit cannot read is a result, not a crash
        add("journal hash chain", "BLOCKED", f"cannot read the journal: {type(e).__name__}: {e}")

    # --- users and tokens ----------------------------------------------------------------------------------------
    rows = S.store.q("SELECT name, roles, created, token_expires, token_issued, disabled FROM principals "
                     "WHERE kind='human'")
    live = [r for r in rows if not r["disabled"]]
    admins = [r["name"] for r in live if '"admin"' in (r["roles"] or "")]
    if not admins:
        add("admins", "WARN", "no enabled admin: nobody can turn the kill switch or capabilities on from the console",
            "twig user add NAME --role admin --ttl-days 30")
    elif len(admins) > ADMINS_MAX:
        add("admins", "WARN", f"{len(admins)} admins ({', '.join(sorted(admins))}); keep admin to a few people",
            "twig user disable NAME, then twig user add NAME --role approver")
    else:
        add("admins", "OK", f"{len(admins)}: {', '.join(sorted(admins))}")
    forever = sorted(r["name"] for r in live if r["token_expires"] is None)
    add("token expiry", "WARN" if forever else "OK",
        f"tokens that never expire: {', '.join(forever)}" if forever else f"all {len(live)} enabled users' tokens expire",
        "twig user rotate NAME --ttl-days 90" if forever else "")
    old = sorted(r["name"] for r in live if now - (r["token_issued"] or r["created"] or now) > TOKEN_MAX_AGE_DAYS * 86400)
    add("token age", "WARN" if old else "OK",
        f"tokens issued more than {TOKEN_MAX_AGE_DAYS} days ago: {', '.join(old)}" if old
        else f"no token older than {TOKEN_MAX_AGE_DAYS} days",
        "twig user rotate NAME --ttl-days 90" if old else "")
    expired = sorted(r["name"] for r in live if r["token_expires"] is not None and r["token_expires"] <= now)
    if expired:
        add("expired tokens", "INFO", f"enabled users whose token has expired (they cannot sign in): {', '.join(expired)}",
            "twig user rotate NAME --ttl-days 90, or twig user disable NAME")

    # --- policy --------------------------------------------------------------------------------------------------
    pol = S.identity.policy
    add("four-eyes approval", "OK" if pol.get("four_eyes") else "WARN",
        "a run must be approved by someone other than the person who started it" if pol.get("four_eyes")
        else "the person who started a run may approve it",
        "" if pol.get("four_eyes") else 'set {"four_eyes": true} in the file named by $TWIG_POLICY')
    gated = sorted(pol.get("approval_required", []))
    add("approval before target changes", "OK" if gated else "FAIL",
        f"human approval required for: {', '.join(gated)}" if gated else "no tool needs approval",
        "" if gated else "remove the override that emptied approval_required")
    add("kill switch", "INFO", "on: every agent tool call is refused" if S.gateway.killed() else "off",
        "twig kill on" if not S.gateway.killed() else "")

    # --- the server ----------------------------------------------------------------------------------------------
    limit = _int(env, "TWIG_AUTH_FAIL_LIMIT", 10)
    if limit is None:
        add("sign-in lockout", "FAIL", "TWIG_AUTH_FAIL_LIMIT is not a number", "unset TWIG_AUTH_FAIL_LIMIT (default 10)")
    elif limit <= 0:
        add("sign-in lockout", "WARN", "off (TWIG_AUTH_FAIL_LIMIT=0): token guessing is never slowed down",
            "unset TWIG_AUTH_FAIL_LIMIT (default: 10 failures a minute, then a doubling lockout)")
    else:
        add("sign-in lockout", "OK", f"{limit} failed sign-ins a minute from one address, then a doubling lockout")
    proxies = [x.strip() for x in env.get("TWIG_TRUSTED_PROXIES", "").split(",") if x.strip()]
    if tls:
        try:
            from . import websec
            websec.tls_context(*tls)
            add("TLS certificate and key", "OK", f"{tls[0]} loads; TLS 1.2+ with forward-secret AEAD suites only")
        except PermissionError as e:
            add("TLS certificate and key", "FAIL", str(e), f"chmod 600 {tls[1]}")
        except (OSError, ssl.SSLError, ValueError) as e:
            add("TLS certificate and key", "FAIL", f"cannot load: {e}", "check the PEM files given to --tls-cert/--tls-key")
    if tls:
        add("network exposure", "OK", f"{host}: HTTPS")
    elif _loopback(host):
        add("network exposure", "OK", f"{host}: this machine only" + (f", behind the proxy at {', '.join(proxies)}"
                                                                       if proxies else ""))
    else:
        add("network exposure", "FAIL", f"{host}: plain HTTP on a network address; tokens and data would cross the "
                                        "network unencrypted",
            "twig serve --tls-cert CERT --tls-key KEY, or bind 127.0.0.1 behind a TLS proxy (TWIG_TRUSTED_PROXIES)")
    return out


def verdict(res: list[dict]) -> int:
    if any(r["status"] == "FAIL" for r in res):
        return 1
    return 2 if any(r["status"] == "BLOCKED" for r in res) else 0


def report(res: list[dict]) -> dict:
    v = verdict(res)
    return {"verdict": {0: "no findings", 1: "findings", 2: "inconclusive"}[v],
            "counts": {s: sum(r["status"] == s for r in res) for s in ("OK", "WARN", "FAIL", "BLOCKED", "INFO")},
            "checks": res}
