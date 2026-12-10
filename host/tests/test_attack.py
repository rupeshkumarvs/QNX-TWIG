"""The attack suite (scripts/attack.py) against a live `twig serve` process: every attack that runs is defended.

It is black-box: the real CLI starts the real server, and the attacks go over sockets and HTTP only. Attacks that
cannot run on a machine (no openssl, no second loopback address) are reported NOT RUN, never passed."""
import json
import os
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def test_every_attack_on_a_live_server_is_defended(tmp_path):
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "attack.py"), "--out", str(tmp_path)],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-4000:]
    res = json.loads((tmp_path / "attack-suite.json").read_text())
    assert res["counts"]["VULNERABLE"] == 0
    ran = {x["id"] for x in res["results"] if x["verdict"] == "DEFENDED"}
    assert {"negative-content-length", "slowloris", "connection-flood", "path-traversal", "dns-rebinding",
            "idor-approve", "self-approval", "escalation-kill-switch", "ssrf-capsule-import",
            "graph-depth-cpu"} <= ran
    assert "Provenance" in (tmp_path / "attack-suite.md").read_text()
