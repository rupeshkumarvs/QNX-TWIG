"""Cross-check: twigd's deterministic guardrail core (target/twigd/guard.c,
run by target/tests/guard_test.c) and its Python twin (twig/guard.py) must
give the same answer for every window of the same sequences: the observe
bits, the layer that trips, the sliding budget, the warm-up count, the miss
count, the effective guard and the rate CUSUM (bit for bit: the rate steps
come from C, so libm differences cannot hide a logic difference). Skipped when the C build is absent."""
import json
import pathlib
import subprocess

import pytest

from twig import guard

ROOT = pathlib.Path(__file__).resolve().parents[2]
BIN = ROOT / "target/build/linux-sim/guard_test"


@pytest.mark.skipif(not BIN.exists(), reason="build target with PLATFORM=linux-sim first")
def test_c_guard_core_and_python_twin_agree_window_by_window():
    out = subprocess.run([str(BIN)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stdout[-2000:]
    rows = [json.loads(x) for x in out.stdout.splitlines() if x.startswith('{"seq"')]
    assert len(rows) >= 2000
    seen, state = set(), {}
    for r in rows:
        cfg = guard.Config(*r["cfg"], *r["rate"])
        g, last_tgen = state.get(r["seq"], (None, None))
        if g is None:
            g = guard.Guard()
            g.new_table_gen()
        if last_tgen is not None and r["table_gen"] != last_tgen:
            g.new_table_gen()          # the C driver applied a new table generation in between
        o = g.observe(cfg, r["gen"], r["table_gen"], r["misses"], r["cycles"])
        mode = g.decide(cfg, r["pub"], bool(r["breach"]), r["misses"], bool(r["safe"]))
        got = {"observe": o, "mode": mode, "sum": g.sum, "warm_n": g.warm_n, "gen_misses": g.gen_misses,
               "effective": g.effective(cfg, bool(r["safe"])), "cusum": g.cusum}
        want = {k: r[k] for k in got}
        assert got == want, (r["seq"], r["step"], got, want)
        seen.add(mode)
        state[r["seq"]] = (g, r["table_gen"])
    assert seen == {"none", "reactive", "warmup", "budget", "rate"}, seen     # every layer exercised


def test_twin_golden_cases():
    cfg = guard.Config()
    g = guard.Guard()
    assert g.effective(cfg, False) == 1 and g.effective(cfg, True) == 3
    for _ in range(11):
        assert g.observe(cfg, 5, 5, 0, 20) == guard.FULL
    assert g.observe(cfg, 5, 5, 0, 20) == guard.FULL | guard.WARM_END
    assert g.observe(cfg, 5, 5, 1, 7) == 0 and g.sum == 1          # short: counted, not warm-up
    g.observe(cfg, 5, 5, 1, 20)
    g.observe(cfg, 5, 5, 1, 20)
    assert g.decide(cfg, 3, False, 1, False) == "budget"
    assert g.decide(cfg, 3, False, 1, True) == "none"
    for _ in range(guard.KEEP):
        g.observe(cfg, 5, 5, 0, 20)
    assert g.sum == 0 and g.gen_misses == 3


def test_twin_rate_layer_catches_sporadic_misses_a_fixed_count_misses():
    cfg = guard.rate_params(guard.Config(miss_budget=1000), 1e-3, 4.5)
    assert guard.rate_params(cfg, 0.5, 4.5) is None and guard.rate_params(cfg, 0, 4.5).rate_up == 0
    g, seen = guard.Guard(warm_n=100), []
    for _ in range(3):                          # three misses, 100 clean windows apart
        g.observe(cfg, 9, 9, 1, 20)
        seen.append(g.decide(cfg, 3, False, 1, False))
        assert g.decide(cfg, 3, False, 1, True) == "none"        # a safe configuration is never rolled back
        for _ in range(100):
            g.observe(cfg, 9, 9, 0, 20)
    assert seen == ["none", "none", "rate"]      # 100 windows apart, the 64-window budget held 1 at most
    assert g.cusum > 0
    g.observe(cfg, 10, 10, 0, 20)
    assert g.cusum == 0                         # a new generation starts afresh
