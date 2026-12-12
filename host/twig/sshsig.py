"""Verify OpenSSH signatures (`ssh-keygen -Y sign`) with the standard library.

The ledger and capsules are hash chains: they prove integrity, not who wrote
them, because anyone who can rewrite a whole chain can forge it. A detached
SSH signature over the file closes that gap with keys people already have:

    ssh-keygen -Y sign -f ~/.ssh/id_ed25519 -n twig-ledger events.jsonl   # writes events.jsonl.sig

and `twig gate` (or `twig sig verify`) checks it against an allowed_signers
file, the same trust file `git` uses for SSH-signed commits. Signing stays in
ssh-keygen, so private keys never pass through this code; verification is
here, standard library only, so it also runs where ssh-keygen is not
installed (CI images, the QNX target's python3).

Supported: ssh-ed25519 keys (RFC 8032, cofactorless check as in OpenSSH's
ref10), SSHSIG version 1, sha512 or sha256 message hash. Anything else
(RSA, ECDSA, security keys, certificates) is reported UNSUPPORTED, never as
valid. Format: openssh-portable PROTOCOL.sshsig and the ALLOWED SIGNERS
section of ssh-keygen(1).
"""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import shlex
from dataclasses import dataclass

# ------------------------------------------------------------- Ed25519 ---
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _add(a, b):
    """Point addition in extended coordinates (X, Y, Z, T), RFC 8032 5.1.4."""
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    aa = (y1 - x1) * (y2 - x2) % _P
    bb = (y1 + x1) * (y2 + x2) % _P
    cc = 2 * t1 * t2 * _D % _P
    dd = 2 * z1 * z2 % _P
    e, f, g, h = bb - aa, dd - cc, dd + cc, bb + aa
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _mul(s: int, pt):
    q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            q = _add(q, pt)
        pt = _add(pt, pt)
        s >>= 1
    return q


def _equal(a, b) -> bool:
    return (a[0] * b[2] - b[0] * a[2]) % _P == 0 and (a[1] * b[2] - b[1] * a[2]) % _P == 0


def _decompress(s: bytes):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    if y >= _P:
        return None
    u = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(u, (_P + 3) // 8, _P)
    if (x * x - u) % _P:
        x = x * _SQRT_M1 % _P
        if (x * x - u) % _P:
            return None
    if x == 0 and sign:
        return None
    if x & 1 != sign:
        x = _P - x
    return (x, y, 1, x * y % _P)


_GY = 4 * pow(5, _P - 2, _P) % _P
_B = _decompress(_GY.to_bytes(32, "little"))


def ed25519_verify(public: bytes, msg: bytes, sig: bytes) -> bool:
    """RFC 8032 Ed25519 verification: [s]B == R + [H(R || A || M)]A."""
    if len(public) != 32 or len(sig) != 64:
        return False
    a = _decompress(public)
    r = _decompress(sig[:32])
    if a is None or r is None:
        return False
    s = int.from_bytes(sig[32:], "little")
    if s >= _L:
        return False
    h = int.from_bytes(hashlib.sha512(sig[:32] + public + msg).digest(), "little") % _L
    return _equal(_mul(s, _B), _add(r, _mul(h, a)))


# ---------------------------------------------------------------- SSHSIG ---
class Unsupported(ValueError):
    """Well-formed input this verifier does not handle: never treated as valid."""


def _strings(buf: bytes, n: int) -> tuple[list[bytes], bytes]:
    out = []
    for _ in range(n):
        if len(buf) < 4:
            raise ValueError("truncated")
        k = int.from_bytes(buf[:4], "big")
        if len(buf) < 4 + k:
            raise ValueError("truncated")
        out.append(buf[4:4 + k])
        buf = buf[4 + k:]
    return out, buf


def _ssh_string(b: bytes) -> bytes:
    return len(b).to_bytes(4, "big") + b


def _ed25519_key(blob: bytes) -> bytes:
    (kt,), rest = _strings(blob, 1)
    if kt != b"ssh-ed25519":
        raise Unsupported(f"key type {kt.decode('ascii', 'replace')} (only ssh-ed25519 is verified here)")
    (pk,), rest = _strings(rest, 1)
    if rest or len(pk) != 32:
        raise ValueError("malformed ssh-ed25519 public key")
    return pk


def fingerprint(key_blob: bytes) -> str:
    """The SHA256:... fingerprint ssh-keygen -l prints."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key_blob).digest()).decode().rstrip("=")


@dataclass
class Signature:
    key_blob: bytes
    namespace: str
    hash_alg: str
    sig: bytes


def parse_signature(armored: str) -> Signature:
    lines = [ln.strip() for ln in armored.strip().splitlines()]
    if len(lines) < 3 or lines[0] != "-----BEGIN SSH SIGNATURE-----" or lines[-1] != "-----END SSH SIGNATURE-----":
        raise ValueError("not an armored SSH signature")
    try:
        blob = base64.b64decode("".join(lines[1:-1]), validate=True)
    except ValueError:
        raise ValueError("signature is not valid base64") from None
    if blob[:6] != b"SSHSIG" or len(blob) < 10:
        raise ValueError("missing SSHSIG preamble")
    if int.from_bytes(blob[6:10], "big") != 1:
        raise Unsupported(f"SSHSIG version {int.from_bytes(blob[6:10], 'big')}")
    (key, ns, _reserved, halg, sigblob), rest = _strings(blob[10:], 5)
    if rest:
        raise ValueError("trailing bytes after the signature")
    (st, raw), rest = _strings(sigblob, 2)
    if rest:
        raise ValueError("trailing bytes in the signature blob")
    if st != b"ssh-ed25519":
        raise Unsupported(f"signature type {st.decode('ascii', 'replace')}")
    if halg not in (b"sha512", b"sha256"):
        raise Unsupported(f"hash algorithm {halg.decode('ascii', 'replace')}")
    return Signature(key, ns.decode("utf-8"), halg.decode("ascii"), raw)


@dataclass
class Signer:
    principals: list[str]
    key_blob: bytes
    namespaces: list[str] | None
    line: int


def parse_allowed_signers(text: str) -> tuple[list[Signer], list[str]]:
    """Entries of an allowed_signers file, and notes on the lines skipped.
    Lines with options this verifier cannot enforce (cert-authority,
    valid-before/after) are skipped, never trusted loosely."""
    out, skipped = [], []
    for n, raw in enumerate(text.splitlines(), 1):
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            continue
        try:
            toks = shlex.split(ln, comments=False, posix=True)
        except ValueError:
            skipped.append(f"line {n}: unparsable")
            continue
        if len(toks) < 3:
            skipped.append(f"line {n}: too few fields")
            continue
        principals, i = toks[0].split(","), 1
        opts: dict[str, str | None] = {}
        if not toks[i].startswith(("ssh-", "ecdsa-", "sk-")):
            for o in toks[i].split(","):
                k, _, v = o.partition("=")
                opts[k.lower()] = v if _ else None
            i += 1
        if len(toks) < i + 2:
            skipped.append(f"line {n}: no key")
            continue
        if set(opts) - {"namespaces"}:
            skipped.append(f"line {n}: option(s) {', '.join(sorted(set(opts) - {'namespaces'}))} not enforced here")
            continue
        try:
            blob = base64.b64decode(toks[i + 1], validate=True)
            kt, _ = _strings(blob, 1)
        except ValueError:
            skipped.append(f"line {n}: key is not valid base64")
            continue
        if kt[0].decode("ascii", "replace") != toks[i]:
            skipped.append(f"line {n}: key type field does not match the key")
            continue
        ns = opts.get("namespaces")
        out.append(Signer(principals, blob, [x.strip() for x in ns.split(",")] if ns else None, n))
    return out, skipped


def verify(data: bytes, armored_sig: str, allowed_signers: str, namespace: str,
           identity: str | None = None) -> dict:
    """{"status": VALID | INVALID | UNTRUSTED | UNSUPPORTED, ...}.
    VALID: the signature is correct for `data` and `namespace` and its key is
    listed for a principal matching `identity` (any principal if None)."""
    try:
        s = parse_signature(armored_sig)
        pk = _ed25519_key(s.key_blob)
    except Unsupported as e:
        return {"status": "UNSUPPORTED", "reason": str(e)}
    except ValueError as e:
        return {"status": "INVALID", "reason": f"malformed signature: {e}"}
    fp = fingerprint(s.key_blob)
    if s.namespace != namespace:
        return {"status": "INVALID", "fingerprint": fp,
                "reason": f"signed for namespace {s.namespace!r}, expected {namespace!r}"}
    h = hashlib.new(s.hash_alg, data).digest()
    signed = (b"SSHSIG" + _ssh_string(s.namespace.encode()) + _ssh_string(b"") +
              _ssh_string(s.hash_alg.encode()) + _ssh_string(h))
    if not ed25519_verify(pk, signed, s.sig):
        return {"status": "INVALID", "fingerprint": fp, "reason": "signature does not match the data"}
    signers, skipped = parse_allowed_signers(allowed_signers)
    for e in signers:
        if e.key_blob != s.key_blob:
            continue
        if e.namespaces is not None and not any(fnmatch.fnmatchcase(namespace, p) for p in e.namespaces):
            continue
        names = [p for p in e.principals if identity is None or fnmatch.fnmatchcase(identity, p)]
        if names:
            return {"status": "VALID", "fingerprint": fp, "principal": identity or names[0], "line": e.line,
                    "hash": s.hash_alg}
    why = "no allowed_signers entry" + (f" for {identity!r}" if identity else "") + \
          f" lists this key ({fp}) for namespace {namespace!r}"
    return {"status": "UNTRUSTED", "fingerprint": fp, "reason": why + (f"; skipped {'; '.join(skipped)}" if skipped else "")}


def main(argv: list[str]) -> int:
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="twig sig", description="verify an `ssh-keygen -Y sign` signature")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify", help="FILE against FILE.sig (exit 0 valid, 1 invalid/untrusted, 2 unsupported)")
    v.add_argument("file")
    v.add_argument("--sig", help="signature file (default FILE.sig)")
    v.add_argument("--allowed-signers", required=True)
    v.add_argument("-I", "--identity", help="principal that must have signed (default: any listed)")
    v.add_argument("-n", "--namespace", default="twig-ledger")
    o = ap.parse_args(argv)
    try:
        with open(o.file, "rb") as f:
            data = f.read()
        with open(o.sig or o.file + ".sig", encoding="utf-8") as f:
            sig = f.read()
        with open(o.allowed_signers, encoding="utf-8") as f:
            allowed = f.read()
    except OSError as e:
        print(f"twig sig: {e}", file=sys.stderr)
        return 2
    r = verify(data, sig, allowed, o.namespace, o.identity)
    detail = r.get("principal") or r.get("reason", "")
    print(f"{r['status']}: {o.file}: {detail}" + (f" ({r['fingerprint']})" if r.get("fingerprint") else ""))
    return {"VALID": 0, "INVALID": 1, "UNTRUSTED": 1}.get(r["status"], 2)
