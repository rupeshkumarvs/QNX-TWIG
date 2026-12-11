"""Deterministic mutation fuzzing of every parser that reads untrusted input
(stdlib only, seeded, a few seconds). Contract: a parser either returns its
normal result or raises its declared error type; it never crashes with an
unexpected exception and never hangs. Seeds are real artefacts from the
repository: a linux-sim capsule, a slice of the real QNX 8.0 kernel trace
(scenario T), the linux-sim ledger and a buildfile.

A failure prints the seed, round and input, so it reproduces exactly:
    pytest host/tests/test_fuzz.py -k <name>
"""
import gzip
import json
import os
import random

import pytest

from twig import buildfile, capsule, ipc, kev, ledger

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EV = os.path.join(ROOT, "docs", "evidence")
ROUNDS = int(os.environ.get("TWIG_FUZZ_ROUNDS", "300"))
TOKENS = [b"", b"\x00", b"\xff\xfe", b"-1", b"0", b"1e309", b"NaN", b"-9223372036854775809",
          b"18446744073709551616", b"0x", b'"', b"\\u0000", b"{", b"}", b"[", b"]", b",", b":", b"=",
          b"null", b"true", b"[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[", b"\n", b"\r\n", b" " * 64, "é".encode(),
          b"CPU:99", b"t:0xffffffff", b"STR:\"twig miss app= win=-1 cyc=0 gen= dur_ns=1e99 budget_ns=0 prio=x\"",
          b"THRUNNING", b"pid:0 tid:0", b"TRACE_CYCLES_PER_SEC:0", b"[perms=", b"{\n", b"= /", b"\"seq\":"]


def mutate(data: bytes, rng: random.Random) -> bytes:
    b = bytearray(data)
    for _ in range(rng.randint(1, 8)):
        op = rng.randrange(7)
        i = rng.randrange(len(b) + 1)
        if op == 0 and b:                                   # flip a byte
            b[min(i, len(b) - 1)] = rng.randrange(256)
        elif op == 1:                                       # insert a token
            b[i:i] = rng.choice(TOKENS)
        elif op == 2 and b:                                 # delete a span
            del b[i:i + rng.randint(1, 64)]
        elif op == 3 and b:                                 # duplicate a span
            j = rng.randrange(len(b))
            b[i:i] = b[j:j + rng.randint(1, 256)]
        elif op == 4:                                       # truncate
            del b[i:]
        elif op == 5:                                       # replace a number
            k = bytes(b).find(b"1", i)
            if k >= 0:
                b[k:k + 1] = rng.choice([b"-1", b"99999999999999999999", b"0", b"1.5", b"nan"])
        else:                                               # swap two lines
            lines = bytes(b).split(b"\n")
            if len(lines) > 2:
                x, y = rng.randrange(len(lines)), rng.randrange(len(lines))
                lines[x], lines[y] = lines[y], lines[x]
                b = bytearray(b"\n".join(lines))
    return bytes(b)


def fuzz(name, seed_bytes, call, allowed=()):
    rng = random.Random(f"twig-fuzz:{name}")
    for r in range(ROUNDS):
        data = mutate(seed_bytes, rng)
        try:
            call(data)
        except allowed:
            pass
        except Exception as e:  # noqa: BLE001 - the point: anything else is a defect
            pytest.fail(f"{name}: round {r}: {type(e).__name__}: {e}\ninput (first 600 bytes): {data[:600]!r}")


def _text(data: bytes) -> str:
    return data.decode("utf-8", "replace")


@pytest.fixture(scope="module")
def capsule_text():
    demo = os.path.join(EV, "sim", "demo-linux-sim", "events.jsonl")
    return capsule.dumps_pretty(capsule.build(demo, "ab-kalman", publisher="fuzz")["capsule"]).encode()


def test_fuzz_capsule_import(capsule_text):
    def call(data):
        c = capsule.parse(data)
        capsule.validate(c)
    fuzz("capsule", capsule_text, call, allowed=(capsule.CapsuleError,))


WEIRD = [None, True, False, 0, -1, 2**63, -2**63, 1e308, float("inf"), "", "x" * 300, "\u202e", [], {}, [None],
         {"": None}, [[[]]], "tc1-" + "0" * 24, "2026-13-45T99:99:99Z", "../../etc/passwd", "<script>"]


def _paths(o, p=()):
    yield p
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _paths(v, p + (k,))
    elif isinstance(o, list):
        for i, v in enumerate(o[:8]):
            yield from _paths(v, p + (i,))


def mutate_json(doc, rng: random.Random):
    """Structure-aware: keep the JSON valid, break the meaning. Replace,
    delete or retype values at random paths, so parsing succeeds and the
    validator, schema and recomputation paths are what get exercised."""
    import copy
    d = copy.deepcopy(doc)
    paths = [p for p in _paths(d) if p]
    for _ in range(rng.randint(1, 4)):
        p = rng.choice(paths)
        parent = d
        try:
            for k in p[:-1]:
                parent = parent[k]
            op = rng.randrange(3)
            if op == 0:
                parent[p[-1]] = rng.choice(WEIRD)
            elif op == 1 and isinstance(parent, dict):
                parent.pop(p[-1], None)
            elif isinstance(parent, dict):
                parent[rng.choice(["extra", "__proto__", p[-1] + "_"])] = rng.choice(WEIRD)
        except (KeyError, IndexError, TypeError):
            continue
    return d


def test_fuzz_capsule_structure(capsule_text):
    doc = json.loads(capsule_text)
    rng = random.Random("twig-fuzz:capsule-structure")
    for r in range(ROUNDS * 2):
        c = mutate_json(doc, rng)
        try:
            capsule.validate(capsule.parse(json.dumps(c)))
        except capsule.CapsuleError:
            pass
        except Exception as e:  # noqa: BLE001
            pytest.fail(f"capsule-structure: round {r}: {type(e).__name__}: {e}")


@pytest.fixture(scope="module")
def trace_slice():
    with gzip.open(os.path.join(EV, "qnx", "twigbench-qnx-x86_64-qemu-T", "T", "trace.txt.gz"), "rt",
                   encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    head = [x for x in lines[:200] if x.startswith("TRACE_") or not x.startswith("t:")]
    k = next(i for i, x in enumerate(lines) if "twig miss" in x)
    return "\n".join(head + lines[max(0, k - 600):k + 50]).encode()


def test_fuzz_kernel_trace(trace_slice):
    fuzz("kev", trace_slice, lambda d: kev.analyze(_text(d).splitlines()))


def test_fuzz_ipc_reconstruction(trace_slice):
    fuzz("ipc", trace_slice, lambda d: ipc.reconstruct(_text(d).splitlines()))


def test_fuzz_ledger_verify():
    with open(os.path.join(EV, "sim", "demo-linux-sim", "events.jsonl"), "rb") as f:
        seed = b"\n".join(f.read().splitlines()[:300])
    fuzz("ledger", seed, lambda d: ledger.verify(_text(d).splitlines()))


def test_fuzz_ledger_structure():
    """Valid JSON lines with broken meaning: wrong types for seq, h, t, ev."""
    with open(os.path.join(EV, "sim", "demo-linux-sim", "events.jsonl"), encoding="utf-8") as f:
        events = [json.loads(x) for x in f.read().splitlines()[:120]]
    rng = random.Random("twig-fuzz:ledger-structure")
    for r in range(ROUNDS):
        evs = mutate_json(events, rng)
        lines = [json.dumps(e) if not isinstance(e, str) else e for e in evs]
        try:
            v = ledger.verify(lines)
            assert isinstance(v, dict) and "ok" in v
            kev.analyze([], events=[e for e in evs if isinstance(e, dict)])
        except Exception as e:  # noqa: BLE001
            pytest.fail(f"ledger-structure: round {r}: {type(e).__name__}: {e}")


BUILDFILE = b"""[virtual=x86_64,bios +compress] .bootstrap = {
 startup-x86 -D8250
 PATH=/proc/boot procnto-smp-instr
}
[+script] .script = {
 procmgr_symlink ../../proc/boot/libc.so /usr/lib/ldqnx-64.so.2
 display_msg "hello"
}
[type=link] /tmp=/dev/shmem
[perms=0755 uid=0 gid=0] /bin/ls = /bin/ls
libc.so
"""


def test_fuzz_buildfile_audit():
    def call(data):
        r = buildfile.audit(_text(data), ["/bin"])
        assert r["verdict"] in ("PASS", "FAIL", "INCONCLUSIVE"), r["verdict"]
    fuzz("buildfile", BUILDFILE, call)


def test_mutator_is_deterministic():
    a = [mutate(b"seed-bytes 123", random.Random("x")) for _ in range(5)]
    b = [mutate(b"seed-bytes 123", random.Random("x")) for _ in range(5)]
    assert a == b and json.dumps([x.hex() for x in a])


SIM = os.path.join(ROOT, "target", "build", "linux-sim")


@pytest.mark.skipif(not os.path.exists(os.path.join(SIM, "msg_fuzz")),
                    reason="build target with PLATFORM=linux-sim first (make -C target PLATFORM=linux-sim check)")
def test_fuzz_twigd_messages():
    """A hostile client sends 3,000 seeded random messages to a real twigd
    (linux-sim); twigd must keep answering, exit cleanly and keep a valid
    ledger. CI runs the same script against the ASan/UBSan build."""
    import subprocess
    r = subprocess.run(["sh", os.path.join(ROOT, "scripts", "msg-fuzz.sh"), SIM, "3000", "5"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    assert '"msg_fuzz":"ok"' in r.stdout and "'ledger_ok': True" in r.stdout
