"""Workbench modules: IPC reconstruction, scheduling model, contracts, portability, faults, leases, provenance, Flight Deck data."""
import gzip
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from twig import contract as C, deck, faults, ipc, lease, portability as P, provenance, schedmodel as M, studio, vehicle  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
QNX_T = ROOT / "docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T"


def tp(t, cpu, cls, name, rest=""):
    return f"t:0x{t:x} CPU:{cpu:02d} {cls:<14}:{name} {rest}"


def synthetic_trace():
    return [
        tp(1, 0, "THREAD", "THRUNNING", "pid:10 tid:1 priority:30 policy:2"),
        tp(2, 0, "KER_CALL", "MSG_SENDV/11", "coid:0x00000005"),
        tp(3, 0, "THREAD", "THRUNNING", "pid:20 tid:1 priority:10 policy:2"),
        tp(4, 0, "KER_EXIT", "MSG_RECEIVEV/14", "rcvid:0x00000007 rmsg[0]:\"\" info->pid:10 info->tid:1 info->chid:1"),
        tp(9, 0, "KER_CALL", "MSG_REPLYV/15", "rcvid:0x00000007"),
        tp(12, 0, "THREAD", "THRUNNING", "pid:10 tid:1 priority:30 policy:2"),
        tp(13, 0, "KER_CALL", "MSG_SENDV/11", "coid:0x00000006"),       # never answered
    ]


def test_ipc_reconstructs_transaction_with_line_references():
    r = ipc.reconstruct(synthetic_trace())
    assert r["stats"] == {"transactions": 1, "unanswered": 1, "nested": 0}
    tx = r["transactions"][0]
    assert (tx["client"]["pid"], tx["server"]["pid"]) == (10, 20)
    assert (tx["queue_wait"], tx["server_hold"], tx["reply_latency"]) == (2, 5, 7)
    assert tx["lines"] == [2, 4, 5] and tx["inherited"] is False
    assert r["unanswered"][0]["lines"] == [7]


def test_ipc_on_committed_qnx_trace():
    with gzip.open(QNX_T / "T/trace.txt.gz", "rt", errors="replace") as f:
        L = f.read().splitlines()
    r = ipc.reconstruct(L, 3593482827)
    assert r["stats"]["transactions"] > 1000 and r["unit"] == "ns"
    assert all(t["t_reply"] >= t["t_recv"] >= t["t_send"] for t in r["transactions"])


def test_model_is_deterministic_and_inheritance_matters():
    cfg = vehicle.sched_config("fusion_overrun")
    a, b = M.simulate(cfg, 100), M.simulate(cfg, 100)
    assert a["kpi"] == b["kpi"] and a["trace"] == b["trace"]
    assert M.audit(a)["verdict"] == "FAIL" and M.audit(a)["provenance"] == "model"
    inv = {"cpus": 1, "inherit": False, "threads": [
        {"name": "ctl", "prio": 30, "period_us": 10000, "steps": [["cpu", 1000], ["call", "srv", 2000]]},
        {"name": "srv", "prio": 10, "server": True}, {"name": "hog", "prio": 20, "period_us": 10000, "steps": [["cpu", 6000]]}]}
    assert M.simulate(inv, 100)["kpi"]["inversion_us"] > 0
    inv["inherit"] = True
    assert M.simulate(inv, 100)["kpi"]["inversion_us"] == 0


def test_model_rejects_invalid_configs():
    with pytest.raises(ValueError):
        M.simulate({"cpus": 1, "threads": [{"name": "a", "prio": 300, "period_us": 1000, "steps": []}]})
    with pytest.raises(ValueError):
        M.simulate({"cpus": 1, "threads": [{"name": "a", "prio": 5, "policy": "SPORADIC", "period_us": 1000, "steps": []}]})


def test_autopilot_respects_constraints_and_is_labelled_unverified():
    cfg = {"cpus": 1, "inherit": False, "threads": [
        {"name": "ctl", "prio": 30, "period_us": 10000, "steps": [["cpu", 1000], ["call", "srv", 2000]], "deadline_us": 4000},
        {"name": "srv", "prio": 10, "server": True}, {"name": "hog", "prio": 20, "period_us": 10000, "steps": [["cpu", 7000]]}]}
    r = M.autopilot(cfg, ["ctl", "srv", "hog"], keep_above=[("ctl", "hog")], budget=30)
    assert r["status"] == "MODEL_ONLY_UNVERIFIED" and r["improved"]
    pr = {t["name"]: t["prio"] for t in r["config"]["threads"]}
    assert pr["ctl"] > pr["hog"]
    assert any("must stay above" in x["reason"][0] for x in r["rejected"])


def test_contract_checks_and_never_passes_on_nothing():
    con = vehicle.contract()
    assert C.check(con, {"processes": [], "edges": []})["verdict"] == "INCONCLUSIVE"
    ok = C.check(con, {"processes": [{"name": "fusion", "prio": 46}], "edges": [{"from": "fusion", "to": "sensor_gw", "max_latency_us": 100}]})
    assert ok["verdict"] == "FAIL" and {f["rule"] for f in ok["findings"]} == {"PROCESS_MISSING"}
    bad = C.check(con, {"edges": [{"from": "advisor_ai", "to": "arbiter"}, {"from": "fusion", "to": "arbiter"}, {"from": "fusion", "to": "sensor_gw", "max_latency_us": 9000}]})
    rules = [f["rule"] for f in bad["findings"]]
    assert "ISOLATION_VIOLATION" in rules and "UNAUTHORISED_IPC" in rules and "REPLY_BUDGET_EXCEEDED" in rules


def test_contract_flags_advisory_outranking_critical():
    con = vehicle.contract()
    con["processes"][5]["prio"] = 99
    assert "ADVISORY_OUTRANKS_CRITICAL" in [f["rule"] for f in C.check(con, {"processes": [{"name": "fusion"}]})["findings"]]


def test_secpol_fails_closed_on_unsupported_syntax():
    con = vehicle.contract()
    gen = C.generate_policy(con)
    assert "REVIEW REQUIRED" in gen
    assert C.compare_policy(con, gen)["verdict"] == "PASS"
    weird = gen + "\nallow_attach fusion_t { ability };\n"
    r = C.compare_policy(con, weird)
    assert r["verdict"] == "INCONCLUSIVE" and r["findings"][0]["rule"] == "POLICY_UNSUPPORTED_SYNTAX"
    extra = gen + "allow advisor_ai_t arbiter_t:channel { connect };\n"
    assert any(f["rule"] == "POLICY_EXTRA_ALLOW" for f in C.compare_policy(con, extra)["findings"])


SRC = """#include <sys/epoll.h>
// epoll_create1 in a comment
const char *s = "sysinfo(x)";
#ifdef __linux__
#include <linux/futex.h>
#endif
#if defined(__QNX__)
int ok(void) { return 1; }
#else
int x = sysinfo(0);
#endif
#ifdef VENDOR_FLAG
int y = syscall(1);
#endif
"""


def test_scanner_is_preprocessor_and_comment_aware():
    f = {(x["rule"], x["line"]): x for x in P.scan_text("a.c", SRC)}
    assert set(f) == {("QP001", 1), ("QP003", 13)}
    assert f[("QP001", 1)]["confidence"] == "high" and f[("QP003", 13)]["confidence"] == "low"
    assert all(x["verification"] == "unverified" for x in f.values())      # nothing was compiled


def test_scanner_build_flags_and_safe_fix(tmp_path):
    mk = tmp_path / "Makefile"
    mk.write_text("LDLIBS += -lrt -lpthread\n")
    assert [x["rule"] for x in P.scan_text(str(mk), mk.read_text())] == ["QP014"]
    ch = P.apply_safe_fixes(str(mk))
    assert ch and "-lrt" not in mk.read_text() and "-lpthread" not in mk.read_text()


def test_project_macros_and_own_target_code_scan_clean():
    r = P.scan_path(str(ROOT / "target"), ["QNXSIM"])
    assert not [x for x in r["findings"] if x["severity"] == "error"]
    assert P.sarif(r)["version"] == "2.1.0"


def test_qcc_verification_never_claims_without_toolchain(monkeypatch):
    monkeypatch.setattr(P.shutil, "which", lambda n: None)
    assert P.verify_with_qcc({"snippet": "#include <sys/epoll.h>"})["status"] == "unverified"


def test_fault_campaign_expectations_and_replay():
    r = faults.run_campaign([{"fault": "cpu_hog", "expect": "detect"}, {"fault": "process_crash", "target": "advisor_ai", "expect": "tolerate"},
                             {"fault": "cpu_hog", "expect": "tolerate"}])
    assert [x["outcome"] for x in r["results"]] == ["PASS", "PASS", "FAIL"] and r["verdict"] == "FAIL"
    assert faults.run_campaign([{"fault": "bogus"}])["results"][0]["outcome"] == "ERROR"
    pkg = faults.replay_package({"fault": "fusion_overrun"})
    assert faults.replay_matches(pkg)
    pkg["kpi"]["deadline_misses"] += 1
    assert not faults.replay_matches(pkg)


def test_supervisor_model_checker_passes_and_finds_counterexample_in_mutant():
    ok = faults.check_supervisor(3)
    assert ok["verdict"] == "PASS" and ok["independent_implementations"] == 2
    bad = faults.check_supervisor(3, step=faults.mutant_step)
    assert bad["verdict"] == "FAIL" and bad["counterexample"]


def test_lease_expiry_tamper_replay_and_scope():
    k = b"k" * 32
    L = lease.issue(k, "set", "mpc_horizon", 4450, "ana", 30, now=100)
    seen = set()
    assert lease.verify(k, L, "set", "mpc_horizon", 4450, now=110, seen=seen)[0]
    assert lease.verify(k, L, "set", "mpc_horizon", 4450, now=110, seen=seen) == (False, "replayed")
    assert lease.verify(k, L, "set", "mpc_horizon", 4450, now=131) == (False, "expired")
    assert lease.verify(k, L, "set", "mpc_horizon", 9999, now=110)[1] == "lease is for a different action"
    assert lease.verify(b"x" * 32, L, "set", "mpc_horizon", 4450, now=110)[1] == "bad signature"
    assert lease.verify(k, dict(L, value=1), "set", "mpc_horizon", 1, now=110)[1] == "bad signature"
    with pytest.raises(ValueError):
        lease.issue(k, "set", "a", 1, "ana", 99999)


def test_provenance_manifest_detects_modification(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"x")
    m = provenance.manifest(str(tmp_path), ["a.bin", "nope"], {"platform": "linux-sim"})
    assert m["claims"] == {"qnx_target_evidence": False, "hardware_attestation": False}
    assert provenance.verify_manifest(str(tmp_path), m) == ["nope: missing"]
    (tmp_path / "a.bin").write_bytes(b"y")
    assert "a.bin: hash mismatch" in provenance.verify_manifest(str(tmp_path), m)
    assert provenance.spdx(m)["packages"][0]["licenseConcluded"] == "Apache-2.0"


def test_deck_from_qnx_evidence_keeps_provenance_and_budget():
    d = deck.from_evidence(str(QNX_T))
    assert d["provenance"] == "qnx-qemu" and d["ledger"]["ok"] and d["budget"]["ecu_thermal"]["budget_ns"] == 2000000
    kinds = [m["kind"] for m in d["markers"]]
    assert "deadline_miss" in kinds and "rollback" in kinds and "rollback_applied" in kinds
    assert d["why"]["misses"] and d["ipc"]["stats"]["transactions"] > 1000


def test_deck_detects_tampered_ledger(tmp_path):
    src = (QNX_T / "T/events.jsonl").read_text().splitlines()
    src[5] = src[5].replace('"misses":0', '"misses":9')
    (tmp_path / "events.jsonl").write_text("\n".join(src) + "\n")
    assert deck.from_evidence(str(tmp_path))["ledger"]["ok"] is False


def test_deck_linux_sim_is_not_labelled_qnx():
    d = deck.from_evidence(str(ROOT / "docs/evidence/sim/demo-linux-sim"))
    assert d["provenance"] == "linux-sim"


def test_model_replay_is_labelled_model_and_has_rollback_chain():
    d = deck.from_model("fusion_overrun")
    assert d["provenance"] == "model" and d["ledger"] is None
    k = [m["kind"] for m in d["markers"]]
    assert k.index("deadline_miss") < k.index("rollback_requested") < k.index("rollback_applied")


def test_sources_are_ids_not_paths():
    with pytest.raises(KeyError):
        studio.load_source("ev:../../etc")
    with pytest.raises(KeyError):
        studio.load_source("/etc/passwd")


def test_deck_api_requires_a_token_and_serves_replays(tmp_path):
    from twig.server import serve
    from twig.system import System
    os.environ["TWIG_HOME"], os.environ["TWIG_DB"] = str(tmp_path), str(tmp_path / "t.db")
    S = System()
    tok = S.identity.add_user("ana", ["approver"])
    srv = serve(S, port=0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        def get(p, t=None):
            req = urllib.request.Request(base + p, headers={"Authorization": "Bearer " + t} if t else {})
            try:
                with urllib.request.urlopen(req) as x:
                    return x.status, json.loads(x.read())
            except urllib.error.HTTPError as e:
                with e:                                   # an HTTP error holds the open response
                    return e.code, json.loads(e.read())
        assert get("/api/deck/sources")[0] == 401
        st, src = get("/api/deck/sources", tok)
        assert st == 200 and any(s["id"] == "model:cpu_hog" for s in src)
        st, rep = get("/api/deck/replay?source=model:cpu_hog", tok)
        assert st == 200 and rep["provenance"] == "model"
        assert get("/api/deck/replay?source=ev:../../..", tok)[0] == 404
        with urllib.request.urlopen(base + "/flightdeck") as x:
            page = x.read()
            assert b"Flight Deck" in page and b'href="app.css"' in page      # same stylesheet as the console
        st, mods = get("/api/modules")                                       # public, built from the code on disk
        assert st == 200 and any(m["id"] == "flightdeck" and m["href"] == "/flightdeck" for m in mods["modules"])
        by = {m["id"]: m for m in mods["modules"]}
        assert by["portability"]["facts"]["rules"] == len(P.RULES) and len(mods["console"]) == 6 and mods["modules"][0]["id"] == "explain"
        with urllib.request.urlopen(base + "/") as x:
            assert b"<li><b>Ask" not in x.read()                              # the landing list is not typed into the page
    finally:
        srv.shutdown()
        srv.server_close()
        S.engine.stop()
        S.store.close()


# ------------------------------------------------------------ Evidence Spine ---
import shutil  # noqa: E402
from twig import build as B, buildfile as BF, investigate as INV, spine as SP  # noqa: E402


def test_manifest_classifies_qemu_runs_and_limits_claims():
    m = SP.manifest(str(QNX_T))
    assert m["schema"] == "twig.run/1" and m["provenance_class"] == "qnx-qemu" and m["target"]["execution"] == "qemu"
    assert m["target"]["qnx_release"] == "8.0.0" and m["target"]["address"] is None and m["ledger"]["ok"]
    assert any("QEMU" in x for x in m["limitations"]) and "trace.txt.gz" in m["files"]
    assert SP.manifest(str(ROOT / "docs/evidence/sim/demo-linux-sim"))["provenance_class"] == "linux-sim"


def test_manifest_verify_detects_every_kind_of_tampering(tmp_path):
    d = tmp_path / "qemu-run"
    shutil.copytree(QNX_T / "T", d)
    m = SP.manifest(str(d))
    assert SP.verify(str(d), m) == []
    ev = (d / "events.jsonl")
    lines = ev.read_text().splitlines()
    lines[5] = lines[5].replace('"misses":0', '"misses":9')
    ev.write_text("\n".join(lines) + "\n")
    bad = SP.verify(str(d), m)
    assert any("sha256 differs" in x for x in bad) and any("hash chain" in x for x in bad)
    (d / "trace.txt.gz").write_bytes(b"x")
    assert any("trace.txt.gz" in x for x in SP.verify(str(d), m))


def test_run_registry_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("TWIG_HOME", str(tmp_path))
    m = SP.register(str(QNX_T))
    assert [r["manifest"]["run_id"] for r in SP.runs()] == [m["run_id"]]


def test_events_put_trace_items_on_the_ledger_clock_with_provenance():
    e = SP.events(str(QNX_T))
    assert e["alignment"]["aligned"] and e["alignment"]["spread_ns"] < 1_000_000      # < 1 ms between three marker pairs
    kinds = {x["kind"] for x in e["events"]}
    assert {"ledger", "ipc", "trace_marker:miss"} <= kinds or {"window", "ipc"} <= kinds
    assert all(x["provenance"] == "qnx-qemu" and x["ref"] for x in e["events"])
    ts = [x["t_ns"] for x in e["events"] if x["t_ns"] is not None]
    assert ts == sorted(ts)


def test_investigator_names_the_cause_with_evidence_and_never_guesses(tmp_path):
    r = INV.investigate(str(QNX_T))
    mi = r["misses"][0]
    assert r["verdict"] == "DIAGNOSED" and mi["primary"] == "preemption"
    c = mi["causes"][0]
    assert c["thread"]["name"] == "twigload" and c["share"] >= 0.9 and "above the loop" in c["config_hint"] and c["evidence"]
    # no trace at all: INCONCLUSIVE, with the reason
    d = tmp_path / "ledger-only"
    d.mkdir()
    shutil.copy(QNX_T / "T/events.jsonl", d)
    r2 = INV.investigate(str(d))
    assert r2["verdict"] == "INCONCLUSIVE" and "not WHY" in r2["reason"]


def test_deck_lanes_are_aligned_real_segments_or_withheld(tmp_path):
    d = deck.from_evidence(str(QNX_T))
    L = d["lanes"]
    assert L["available"] and L["segments"] and all(s["t1"] >= s["t0"] for s in L["segments"])
    miss = next(m["t_ms"] for m in d["markers"] if m["kind"] == "deadline_miss")
    assert any(s["t0"] <= miss <= s["t1"] for s in L["segments"] if s["cpu"] == 0)
    assert d["investigation"]["verdict"] == "DIAGNOSED" and d["manifest"]["run_id"].startswith("run-")


def test_build_plan_and_honest_status_without_a_qnx_toolchain(monkeypatch):
    monkeypatch.setattr(B.shutil, "which", lambda n: None)
    sdp = B.detect_sdp({})
    assert not sdp["ready_to_build"] and "qcc" in sdp["problems"][0]
    p = B.plan(str(ROOT / "target"), "aarch64le")
    assert p["commands"][0][:2] == ["make", "-C"] and "ARCH=aarch64le" in p["commands"][0] and p["qcc_target"] == "gcc_ntoaarch64le"
    r = B.run(p)
    assert r["status"] == "BLOCKED" and r["artifacts"] == []
    with pytest.raises(ValueError):
        B.plan(str(ROOT / "target"), "mips")


def test_cmake_plan_generates_a_qnx_toolchain_file(tmp_path):
    (tmp_path / "CMakeLists.txt").write_text("project(x C)\n")
    p = B.plan(str(tmp_path), "x86_64")
    tc = next(iter(p["files"].values()))
    assert "CMAKE_SYSTEM_NAME QNX" in tc and "gcc_ntox86_64" in tc and p["build_system"] == "cmake"


def test_host_compiler_build_is_never_labelled_qnx(tmp_path, monkeypatch):
    (tmp_path / "Makefile").write_text("all:\n\tgcc -o hello hello.c\n")
    (tmp_path / "hello.c").write_text("int main(void){return 0;}\n")
    p = B.plan(str(tmp_path), "x86_64")
    r = B.run(p, {"allow_host": True})
    assert r["status"] == "BUILT_HOST_NOT_QNX" and "NOT a QNX build" in r["note"]
    assert r["artifacts"] and r["artifacts"][0]["elf_machine"] == "x86_64"


def test_diagnostics_parser_on_real_gcc_output_adds_qnx_hints(tmp_path):
    import subprocess
    c = tmp_path / "a.c"
    c.write_text("#include <nothere.h>\nint main(void){ return undefined_fn(); }\n")
    o = subprocess.run(["gcc", str(c), "-o", str(tmp_path / "a")], capture_output=True, text=True)
    ds = B.parse_diagnostics(o.stderr)
    assert any(d["kind"] == "compiler" and d["severity"] == "error" and d["line"] == 1 for d in ds)
    h = B.parse_diagnostics("main.c:3:10: fatal error: sys/epoll.h: No such file or directory\n/usr/bin/ld: cannot find -lrt\n")
    assert h[0]["rule"] == "QP001" and h[1]["kind"] == "linker" and h[1]["rule"] == "QP014"


GOOD_BF = "[virtual=x86_64,bios +compress] .bootstrap = {\n  startup-x86 -v\n  PATH=/proc/boot procnto\n}\n[+script] .script = {\n  ls\n}\n/bin/ls = /bin/ls\n"


def test_buildfile_audit_findings_and_fail_closed():
    ok = BF.audit(GOOD_BF, ["/bin"])
    assert ok["verdict"] == "PASS" and ok["arch"] == "x86_64" and ok["bytes"] > 0
    bad = BF.audit(GOOD_BF + "[perms=0777] /bin/x = /bin/ls\n/bin/ls = /bin/cat\n[virtual=aarch64le] /bin/y = /bin/ls\n", ["/bin"], budget_bytes=10)
    assert {"BF003", "BF005", "BF006"} <= {f["rule"] for f in bad["findings"]} and bad["verdict"] == "FAIL"
    weird = BF.audit(GOOD_BF + "frobnicate ?? now\n", ["/bin"])
    assert weird["verdict"] == "INCONCLUSIVE" and weird["unsupported"][0]["line"] == 9
    assert "BF001" in [f["rule"] for f in BF.audit("/bin/ls = /bin/ls\n", ["/bin"])["findings"]]
    assert "BF007" in [f["rule"] for f in BF.audit(".script = {\n ls\n")["findings"]]


def test_elf_arch_check_flags_mismatch(tmp_path):
    ls = shutil.which("ls")
    bf = f"[virtual=aarch64le,bios] .bootstrap = {{\n startup\n}}\n/bin/ls = {ls}\n"
    r = BF.audit(bf)
    assert any(f["rule"] == "BF004" for f in r["findings"]) or BF_elf(ls) is None


def BF_elf(p):
    return B.elf_machine(p)


def test_spine_api_endpoints(tmp_path):
    from twig.server import serve
    from twig.system import System
    os.environ["TWIG_HOME"], os.environ["TWIG_DB"] = str(tmp_path), str(tmp_path / "t.db")
    S = System()
    tok = S.identity.add_user("ana", ["approver"])
    srv = serve(S, port=0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    sid = "ev:docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/T"
    try:
        def get(p, t=tok):
            req = urllib.request.Request(base + p, headers={"Authorization": "Bearer " + t})
            try:
                with urllib.request.urlopen(req) as x:
                    return x.status, json.loads(x.read())
            except urllib.error.HTTPError as e:
                with e:                                   # an HTTP error holds the open response
                    return e.code, json.loads(e.read())
        st, inv = get("/api/deck/investigate?source=" + sid)
        assert st == 200 and inv["verdict"] == "DIAGNOSED"
        assert get("/api/deck/manifest?source=" + sid)[1]["provenance_class"] == "qnx-qemu"
        assert get("/api/deck/manifest?source=ev:../../..")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()
        S.engine.stop()
        S.store.close()


# ------------------------------------------------ what-if, dossier, doctor, compare ---
from twig import dossier as DOS, doctor as DOC, whatif as WIF  # noqa: E402


def test_whatif_reproduces_the_observed_miss_before_advising():
    r = WIF.whatif(str(QNX_T))
    assert r["verdict"] == "PROPOSAL" and r["status"] == "MODEL_ONLY_UNVERIFIED" and r["provenance"] == "model"
    assert abs(r["model_response_us"] - r["observed_cycle_us"]) <= 0.05 * r["observed_cycle_us"]      # model matches the real 4.31 ms cycle
    assert r["baseline_misses"] > 0 and r["recommended"]["thread"] == "twigload" and r["recommended"]["to"] < 40
    assert all(o["model_misses"] == 0 for o in r["options"])


def test_whatif_refuses_when_it_cannot_explain_the_observation(tmp_path, monkeypatch):
    d = tmp_path / "ledger-only"
    d.mkdir()
    shutil.copy(QNX_T / "T/events.jsonl", d)
    assert WIF.whatif(str(d))["verdict"] == "INCONCLUSIVE"                       # no trace -> no diagnosis -> no advice
    assert WIF.whatif(str(QNX_T), 5)["verdict"] == "INCONCLUSIVE"                # no such miss
    monkeypatch.setattr(WIF, "TOL", 0.0001)
    monkeypatch.setattr(WIF.schedmodel, "TICK_US", 500)
    assert WIF.whatif(str(QNX_T))["verdict"] == "INCONCLUSIVE"                   # a coarse model that does not reproduce the miss may not advise


def test_dossier_is_standalone_and_escaped():
    h = DOS.build(str(QNX_T))
    assert "<script" not in h and "twigload" in h and "run-8dc05a764f3e" in h and "qnx-qemu" in h and "MODEL" in h.upper()
    assert "http://" not in h and "https://" not in h


def test_compare_refuses_across_provenance_and_flags_regressions(tmp_path):
    sim = str(ROOT / "docs/evidence/sim/demo-linux-sim")
    assert SP.compare(str(QNX_T), sim)["verdict"] == "INCONCLUSIVE"
    assert SP.compare(str(QNX_T), str(QNX_T))["verdict"] == "SAME"
    worse = tmp_path / "w"
    shutil.copytree(QNX_T / "T", worse)
    (worse / "twig-run.json").write_text(json.dumps({"execution": "qemu"}))
    lines = (worse / "events.jsonl").read_text().splitlines()
    out = []
    for l in lines:
        e = json.loads(l)
        if e.get("ev") == "window":
            e["misses"] = 1
        out.append(l if e.get("ev") != "window" else json.dumps(e))
    (worse / "events.jsonl").write_text("\n".join(out) + "\n")
    r = SP.compare(str(QNX_T), str(worse))
    assert r["verdict"] == "INCONCLUSIVE" and "hash chain" in r["reason"]        # an edited ledger cannot be compared


def test_doctor_never_reports_missing_qnx_tools_as_ok(monkeypatch):
    monkeypatch.setattr(DOC.build.shutil, "which", lambda n: None)
    res = {c["check"]: c for c in DOC.checks()}
    assert res["QNX SDP (qcc, QNX_TARGET)"]["status"] == "BLOCKED" and res["mkifs"]["status"] == "MISSING" and res["mkifs"]["fix"]
    assert "mkifs" in DOC.summary(list(res.values()))["blocked_for_qnx"]


# ------------------------------------------------ one feature, many formats ---
import xml.etree.ElementTree as ET  # noqa: E402
from twig import explain as EXP  # noqa: E402


def test_every_format_carries_the_same_finding():
    r = EXP.explain(str(QNX_T))
    assert r["exit_code"] == 1 and r["verdict"] == "DIAGNOSED" and r["advice"]["status"] == "MODEL_ONLY_UNVERIFIED"
    out = {f: EXP.render(str(QNX_T), r, f) for f in EXP.FORMATS}
    assert all("twigload" in t for f, t in out.items())
    assert json.loads(out["json"])["run_id"] == r["run_id"]
    sarif = json.loads(out["sarif"])
    res = sarif["runs"][0]["results"]
    assert len(res) == 1 and res[0]["ruleId"] == "TWIG-MISS-PREEMPTION" and res[0]["level"] == "error"
    loc = res[0]["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"] == "events.jsonl" and loc["region"]["startLine"] >= 1       # a real file and line
    ts = ET.fromstring(out["junit"])
    assert ts.get("tests") == "1" and ts.get("failures") == "1" and ts.find("testcase/failure") is not None
    assert "<script" not in out["html"] and "MODEL_ONLY_UNVERIFIED" in out["md"] and "qnx-qemu" in out["text"]
    with pytest.raises(ValueError):
        EXP.render(str(QNX_T), r, "pdf")


def test_explain_exit_codes_never_pass_on_missing_evidence(tmp_path):
    assert EXP.explain(str(ROOT / "docs/evidence/qnx/twigbench-qnx-x86_64-qemu/A"))["exit_code"] == 0      # windows show no miss
    d = tmp_path / "ledger-only"
    d.mkdir()
    shutil.copy(QNX_T / "T/events.jsonl", d)                       # a miss in the ledger, no trace: THAT, not WHY
    r = EXP.explain(str(d))
    assert r["exit_code"] == 2 and r["verdict"] == "INCONCLUSIVE"
    assert ET.fromstring(EXP.render(str(d), r, "junit")).get("errors") == "1"


def test_explain_cli_and_api_and_mcp(tmp_path):
    import subprocess
    p = subprocess.run([sys.executable, "-m", "twig", "explain", str(QNX_T), "-f", "md"], capture_output=True, text=True, cwd=str(ROOT / "host"))
    assert p.returncode == 1 and "DIAGNOSED" in p.stdout
    from twig.ledger import AuditLog
    from twig.mcp import Server
    from twig.system import System
    os.environ["TWIG_HOME"], os.environ["TWIG_DB"] = str(tmp_path), str(tmp_path / "t.db")
    S = System()
    try:
        srv = Server(None, audit=AuditLog(str(tmp_path / "a.jsonl")), system=S)
        tool, _, write = srv.tools["twig_explain"]
        assert write is False and tool["annotations"]["readOnlyHint"] is True
        ok = srv.call("twig_explain", {"source": "ev:docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/T", "format": "md"})
        assert not ok.get("isError") and "DIAGNOSED" in json.dumps(ok)
        bad = srv.call("twig_explain", {"source": "/etc/passwd"})                       # ids only, never paths
        assert bad.get("isError") or "unknown source" in json.dumps(bad)
    finally:
        S.engine.stop()
        S.store.close()


def test_portability_and_faults_are_console_views_behind_sign_in():
    from twig.server import Api
    api = Api(type("S", (), {"engine": None, "identity": type("I", (), {"can": lambda s, u, p: True})()})())
    user = {"name": "t", "scopes": [], "perms": []}
    st, r = api.handle("POST", "/api/deck/port", {}, {"text": "#include <sys/neutrino.h>\nint main(){fork();}"}, user)
    assert st == 200 and r["rules"] >= 14 and r["findings"]
    assert api.handle("POST", "/api/deck/port", {}, {"text": " "}, user)[0] == 400
    st, f = api.handle("GET", "/api/deck/faults", {}, {}, user)
    assert st == 200 and f["supervisor"]["verdict"] == "PASS" and "fusion_overrun" in f["catalog"]
    assert api.handle("GET", "/api/deck/faults", {}, {}, None)[0] == 401


def test_voice_catalog_engines_and_agent_never_fake_a_missing_model(tmp_path, monkeypatch):
    from twig import voice
    monkeypatch.setattr(voice, "MODELS", str(tmp_path / "m"))
    cat = {m["id"]: m for m in voice.catalog()}
    assert "whisper-large-v3-turbo-ct2" in cat and cat["whisper-tiny-q5_1-cpp"]["engine"] == "whisper.cpp" and len(voice.WHISPER_LANGS) >= 99
    assert cat["kokoro-82m"]["adapter"] is False                       # downloadable, but no adapter: said so
    assert voice.installed() == {}
    assert "blocked" in voice.transcribe(b"RIFF....")                  # no model installed -> blocked, not a made-up transcript
    assert "blocked" in voice.synthesize("hello", "en")
    with pytest.raises(KeyError):
        voice.find("not-a-model")
    with pytest.raises(ValueError):
        voice.transcribe(b"x" * (11 * 1024 * 1024))
    assert voice.remove("../../etc") is False
    # typed turn: the same assistant as typing, journalled without audio; other languages are answered in English and say so
    from twig.system import System
    monkeypatch.setenv("TWIG_HOME", str(tmp_path)); monkeypatch.setenv("TWIG_DB", str(tmp_path / "t.db"))
    S = System()
    user = S.identity.user(S.identity.add_user("ana", ["approver"]))
    r = voice.turn(S, user, text="what is the status of the runs", lang="en", speak=False)
    assert r["heard"]["engine"] == "typed" and r["reply"]["say"] and r["note"] is None
    r = voice.turn(S, user, text="bonjour", lang="fr", speak=True)    # French: no lexicon, no installed voice -> English answer, said so, no audio invented
    assert r["assistant_lang"] == "en" and "fr" in r["note"] and "speech" not in r
    assert voice.turn(S, user, audio=b"RIFFxxxx")["stage"] == "speech-to-text"
    ev = [e for e in S.journal.tail(50) if e.get("kind") == "voice_turn"] if hasattr(S.journal, "tail") else []
    assert all(e.get("audio_stored") is False for e in ev)


def test_voice_api_routes_are_behind_sign_in(tmp_path, monkeypatch):
    from twig import voice
    from twig.server import Api
    monkeypatch.setattr(voice, "MODELS", str(tmp_path / "m"))
    api = Api(type("S", (), {"engine": None, "identity": type("I", (), {"can": lambda s, u, p: True})()})())
    assert api.handle("GET", "/api/voice/status", {}, {}, None)[0] == 401
    user = {"name": "t", "scopes": [], "perms": []}
    st, r = api.handle("GET", "/api/voice/status", {}, {}, user)
    assert st == 200 and len(r["stt_languages"]) >= 99 and r["installed"] == {}
    st, r = api.handle("GET", "/api/voice/models", {}, {"kind": "stt"}, user)
    assert st == 200 and r["total"] >= 12
    st, r = api.handle("POST", "/api/voice/speak", {}, {"text": "hello", "lang": "en"}, user)
    assert st == 409 and "no installed voice" in r["blocked"]
    assert api.handle("POST", "/api/voice/turn", {}, {"audio_b64": "!!notbase64"}, user)[0] == 400
