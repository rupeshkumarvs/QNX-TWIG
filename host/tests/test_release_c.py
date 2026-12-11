"""Release timing (ENGINEERING_FINDINGS T15), end to end on the Linux
simulation build: a real twigd, and a client (target/tests/release_test.c)
that states its release times, so the outcome does not depend on preemption.
A cycle whose execution fits the budget but which ends after release +
deadline must be counted as a miss, and the window must say why."""
import json
import os
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SIM = ROOT / "target/build/linux-sim"


@pytest.mark.skipif(not (SIM / "release_test").exists(),
                    reason="build target with PLATFORM=linux-sim first (make -C target PLATFORM=linux-sim check)")
def test_a_late_cycle_is_a_miss_even_when_its_execution_fits(tmp_path):
    env = dict(os.environ, TWIG_NAME=f"twigrel{os.getpid()}")
    ev = tmp_path / "events.jsonl"
    with open(tmp_path / "twigd.log", "w") as log:
        d = subprocess.Popen([str(SIM / "twigd"), "-n", env["TWIG_NAME"], "-o", str(ev)],
                             stdout=log, stderr=subprocess.STDOUT, env=env)
    try:
        subprocess.run([str(SIM / "twigctl"), "wait", "2000"], env=env, check=True, capture_output=True, timeout=10)
        r = subprocess.run([str(SIM / "release_test")], env=env, capture_output=True, text=True, timeout=10)
        assert r.returncode == 0, r.stderr
        subprocess.run([str(SIM / "twigctl"), "wait", "300"], env=env, capture_output=True, timeout=10)
    finally:
        d.terminate()
        d.wait(timeout=10)
    wins = [e for e in map(json.loads, ev.read_text().splitlines())
            if e.get("ev") == "window" and e.get("app") == "release_test"]
    assert len(wins) == 1, wins
    w = wins[0]
    assert (w["cycles"], w["timed"], w["late"], w["misses"]) == (4, 3, 1, 1), w
    assert w["rel_max_ns"] >= 9_000_000 and w["resp_max_ns"] >= 9_000_000, w
    assert w["max_ns"] < 2_000_000, "the late cycle's own execution fitted the budget"
