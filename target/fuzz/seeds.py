#!/usr/bin/env python3
"""Write the hand-made seed inputs for fuzz_twigd.c into fuzz/corpus/.

Each seed is a short script in the harness's input format (see the ops in
fuzz_twigd.c): it registers an application, starts an experiment, publishes
telemetry windows and so on, so the fuzzer starts from the deep states a
random byte string rarely reaches. Re-run it after changing the input format:

    python3 target/fuzz/seeds.py

Files named repro-* are reproducers of bugs the fuzzer found; they are kept
in the corpus so `make fuzz-replay` re-checks every fix."""

import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS = os.path.join(HERE, "corpus")

# fuzz_twigd.c name(): a selector below 200 picks known[sel % len(known)]
KNOWN = ["app", "loop", "mode", "gain", "filter", "exp1", "exp2", "ema",
         "kalman", "pid", "mpc", "guard_misses", "tick_ms", "tail_risk_ppm",
         "tail_min_windows", "tail_k_milli", "warmup_guard", "miss_budget"]
OPS = {"register": 0, "command": 1, "windows": 3, "tick": 4, "disconnect": 5}
CMDS = ["SET", "VALIDATE", "START", "ABORT", "CLEAR", "STATUS", "CONFIG"]
TYPES = {"bool": 0, "int": 1, "enum": 2}          # d->type = 1 + b % 4


def name(s):
    """A known name, or bytes already in name()'s format (see brim)."""
    return s if isinstance(s, bytes) else bytes([KNOWN.index(s)])


def brim(letter="a"):                             # selector 200..227: field filled, no NUL
    return bytes([200 + ord(letter) - ord("a")])


def value(v):                                     # value(): s % 8 - 2 for s < 240
    assert -2 <= v <= 5
    return bytes([v + 2])


def sender(root=True, scoid=0):                   # who, short-message flag, scoid
    return bytes([0 if root else 2, 0, scoid])


def register(app, flags, period_b=0, budget_b=1, window_b=9, scoid=0):
    """period 1 ms, budget 0.5 ms, 10 cycles per window by default."""
    out = bytes([OPS["register"], 0]) + name(app) + bytes([period_b, budget_b, window_b, 0, len(flags)])
    for i in range(8):
        key, typ, variants, lo, span, default = flags[i] if i < len(flags) else ("app", "bool", [], 0, 0, 0)
        out += name(key) + bytes([TYPES[typ], len(variants)]) + value(lo) + bytes([span]) + value(default)
        names = (variants + ["app"] * 4)[:4]
        out += b"".join(name(v) for v in names)
    return out + sender(scoid=scoid)


def command(cmd, key="app", val=0, exp_id="exp1", exp_key="mode", control=0, treatment=1,
            block_b=50, blocks=2, washout=0, guard=1, fill=0, root=True):
    """block_ms = 10 * block_b (500 ms by default)."""
    return (bytes([OPS["command"], CMDS.index(cmd)]) + name(key) + value(val) + name(exp_id) + name(exp_key)
            + value(control) + value(treatment) + bytes([block_b, blocks, washout, guard])
            + struct.pack("<Q", 42) + bytes([fill]) + sender(root))


def windows(slot=0, count=3, max_b=64, breach=False):
    """count well-formed windows; max_b/128 of the budget as the worst cycle."""
    mode = 0x11 if breach else 0x01               # gen current, no misses read, metric kept
    one = bytes([mode]) + struct.pack("<H", 16) + bytes([max_b, 5, 10])
    return bytes([OPS["windows"], slot, count - 1]) + one * count + bytes([0, 1 if breach else 0])


def tick(ms):
    return bytes([OPS["tick"]]) + struct.pack("<H", ms - 1)


LOOP = register("loop", [("mode", "bool", [], 0, 0, 0)])
FILTER = register("app", [("filter", "enum", ["ema", "kalman", "pid"], 0, 0, 0)])
RUN = LOOP + command("START")
BLOCKS = b"".join(windows() + tick(250) for _ in range(6))

SEEDS = {
    "seed-register": LOOP,
    "seed-start": RUN,
    "seed-experiment-to-the-end": RUN + BLOCKS + tick(1000) + tick(1000),
    "seed-breach-rolls-back": RUN + windows(max_b=255, breach=True) + tick(10),
    "seed-abort": RUN + windows() + command("ABORT"),
    "seed-enum-experiment": FILTER + command("START", exp_key="filter", control=0, treatment=2) + BLOCKS,
    "seed-set-clear-config": LOOP + command("SET", key="mode", val=1) + command("CLEAR", key="mode")
                             + command("CONFIG", key="guard_misses", val=3)
                             + command("CONFIG", key="tick_ms", val=5) + command("STATUS", root=False),
    "seed-unprivileged-start": LOOP + command("START", root=False),
    "seed-disconnect-mid-experiment": RUN + windows() + bytes([OPS["disconnect"], 0]) + tick(10),
    # Reproducers of bugs the fuzzer found (each crashed twigd before its fix):
    # an ABORT whose spec.id runs, without a NUL, to the end of the message
    # was escaped with a 320-byte bound and read past the message;
    "repro-abort-unterminated-id": RUN + command("ABORT", fill=255),
    # a 16-byte enum variant name with no NUL was checked against the 24-byte
    # key bound, accepted, and left unterminated in the shared flag table;
    "repro-enum-variant-fills-its-field": register("app", [("filter", "enum", [brim("a"), "kalman"], 0, 0, 0)]),
    # a message shorter than its header was dispatched on the previous message's type.
    "repro-message-shorter-than-header": bytes([6, 0, 0]) + sender(),
}


def main():
    os.makedirs(CORPUS, exist_ok=True)
    for fname, data in SEEDS.items():
        with open(os.path.join(CORPUS, fname), "wb") as f:
            f.write(data)
    print(f"wrote {len(SEEDS)} seeds to {os.path.relpath(CORPUS)}")


if __name__ == "__main__":
    main()
