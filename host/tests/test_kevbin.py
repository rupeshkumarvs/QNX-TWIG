"""twig.kevbin: the binary .kev, read without traceprinter.

The REAL tests read the committed QNX 8.0 capture of scenario T
(docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/T): trace.kev as tracelogger
wrote it, and trace.txt.gz, QNX's traceprinter output of that same file. The
decoder is held to traceprinter there, event by event. Every other .kev in
this file is SYNTHETIC, built here from the layout in twig/kevbin.py, and says
so in its header (TRACE_SYSNAME synthetic-fixture).
"""
import json
import pathlib
import random
import re
import shutil
import struct

import pytest

from twig import investigate, ipc, kev, kevbin, studio

ROOT = pathlib.Path(__file__).resolve().parents[2]
REAL_T = ROOT / "docs" / "evidence" / "qnx" / "twigbench-qnx-x86_64-qemu-T" / "T"
real = pytest.mark.skipif(not (REAL_T / "trace.kev").exists(), reason="committed QNX evidence of scenario T not present")
_PREFIX = re.compile(r"t:0x([0-9a-f]+) CPU:(\d+) (\w+)\s*:(\S+)")
_KV = re.compile(r'([A-Za-z_][\w()>-]*):("[^"]*"|\S+)')


# ------------------------------------------------------------ REAL trace --
@real
def test_REAL_kev_decodes_to_the_lines_traceprinter_printed_for_the_same_file():
    ours = kev.read_lines(REAL_T / "trace.kev")
    theirs = kev.read_lines(REAL_T / "trace.txt.gz")
    assert len(ours) == len(theirs) == 83474             # same layout: a line number names the same event
    same = fields = raw = 0
    for a, b in zip(ours, theirs):
        if not b.startswith("t:"):
            assert (a.strip() == "") == (b.strip() == ""), (a, b)
            if "::" in b:
                assert a.split() == b.split()           # header block
            continue
        pa, pb = _PREFIX.match(a), _PREFIX.match(b)
        assert pa and pb and pa.groups() == pb.groups(), (a, b)  # time, CPU, class, event name
        if " raw:" in a:
            raw += 1
        elif a.split() == b.split():
            same += 1
        else:                                          # partly decoded: every value given equals traceprinter's
            mine, tp = dict(_KV.findall(a[pa.end():])), dict(_KV.findall(b[pb.end():]))
            assert mine and all(tp.get(k) == v for k, v in mine.items()), (a, b)
            assert pa.group(3) in ("KER_CALL", "KER_EXIT"), a
            fields += 1
    assert same + fields + raw == 83069 and same > 49000 and fields > 4000


@real
def test_REAL_why_and_ipc_read_from_the_kev_equal_the_traceprinter_text():
    events = [json.loads(x) for x in (REAL_T / "events.jsonl").read_text().splitlines()]
    names = kev.read_names(REAL_T / "pids.txt")
    a = kev.analyze(kev.read_lines(REAL_T / "trace.kev"), events, None, names)
    b = kev.analyze(kev.read_lines(REAL_T / "trace.txt.gz"), events, None, names)
    assert a["misses"] == b["misses"] and a["rollbacks"] == b["rollbacks"] and a["summary"] == b["summary"]
    assert a["misses"][0]["cause"]["kind"] == "preemption" and a["misses"][0]["cause"]["culprit"]["prio"] == 60
    assert a["trace"]["printer"] == "twig.kevbin" and b["trace"]["printer"] == "traceprinter 1.02"
    assert a["trace"]["lost_buffers"] == b["trace"]["lost_buffers"] == 0
    assert a["misses"][0]["interrupts_ns"] is None    # QNX 8.0 traced INT_DELIVER only: not measured, not "0 ms"
    cps = a["trace"]["cycles_per_sec"]
    assert ipc.reconstruct(kev.read_lines(REAL_T / "trace.kev"), cps) == \
        ipc.reconstruct(kev.read_lines(REAL_T / "trace.txt.gz"), cps)   # line references included


@real
def test_REAL_pulses_are_counted_as_pulses_not_unanswered_sends():
    """QNX 8.0 prints MsgSendPulse as MSG_SEND_PULSE; it once matched MSG_SEND and became 7 unanswered sends."""
    L = kev.read_lines(REAL_T / "trace.txt.gz")
    r = ipc.reconstruct(L, 3593482827)
    assert r["pulses"] == sum(1 for x in L if "KER_CALL" in x and ":MSG_SEND_PULSE/" in x) == 413
    assert r["unanswered"] == [] and r["stats"]["transactions"] == 1360
    assert not any("MSG_SEND_PULSE" in L[n - 1] for tx in r["transactions"] for n in tx["lines"])


@real
def test_REAL_check_passes_and_a_run_with_only_the_kev_is_investigated_the_same(tmp_path):
    k = kevbin.read(REAL_T / "trace.kev")
    c = kevbin.check(k)
    assert c["verdict"] == "PASS" and c["buffers"] == {0: 133, 1: 59} and c["unknown_kinds"] == {}
    assert c["layout_verified"] and c["torn_events"] == c["truncated_bytes"] == 0
    only_kev = tmp_path / "T"
    shutil.copytree(REAL_T, only_kev, ignore=shutil.ignore_patterns("trace.txt.gz"))
    a, b = investigate.investigate(str(only_kev)), investigate.investigate(str(REAL_T))
    assert a["verdict"] == b["verdict"] == "DIAGNOSED" and a["misses"]
    assert {"file": "trace.kev", "line": None} in a["misses"][0]["locations"]    # it cites the file it read
    norm = lambda r: json.loads(json.dumps(r["misses"]).replace("trace.kev", "trace.txt.gz"))
    assert norm(a) == norm(b)


# ------------------------------------------------- synthetic .kev builder --
def _hdr(**over) -> bytes:
    h = {"TRACE_DATE": "synthetic", "TRACE_VER_MAJOR": "2", "TRACE_VER_MINOR": "01",
         "TRACE_LITTLE_ENDIAN": "TRUE", "TRACE_ENCODING": "16 byte events", "TRACE_CYCLES_PER_SEC": "1000000000",
         "TRACE_CPU_NUM": "1", "TRACE_SYSNAME": "synthetic-fixture", "TRACE_SYSPAGE_LEN": "8"} | over
    return kevbin.MAGIC + "".join(f"{k}::{v}" for k, v in h.items()).encode() + b"TRACE_HEADER_END::" + b"\0" * 8


def _slots(t, cl, ev, words, cpu=0, string=False):
    head = lambda part: part << 30 | cpu << 24 | (string << 16) | cl << 10 | ev
    if len(words) <= 2:
        return [struct.pack("<4I", head(0), t, *(list(words) + [0, 0])[:2])]
    w = list(words) + [0] * (len(words) % 2)
    n = len(w) // 2
    return [struct.pack("<4I", head(1 if i == 0 else 3 if i == n - 1 else 2), t, w[2 * i], w[2 * i + 1]) for i in range(n)]


def _str_words(s):
    b = s.encode() + b"\0"
    b += b"\0" * (-len(b) % 4)
    return struct.unpack(f"<{len(b) // 4}I", b)


def _run(t, pid, tid, prio):
    return _slots(t, kevbin.PRTH, 1, [pid, tid, prio, 1])


def _miss_trace(second_seq):
    """CPU 0: loop pid 10 (prio 40) runs, is READY while pid 20 (prio 60) runs 2 ms, runs again;
    a buffer mark at 2 ms carries sequence `second_seq` (2: complete, 3: one buffer lost); the miss
    marker at 4.5 ms closes a 4 ms cycle with a 2 ms budget."""
    s = (_slots(0, 1, 1, [0, 0]) + _slots(0, 1, 2, [1, 100]) + _run(1000, 10, 1, 40)
         + _slots(1_000_000, kevbin.PRTH, 2, [10, 1, 40, 1]) + _run(1_000_000, 20, 1, 60)
         + _slots(2_000_000, 1, 1, [0, 2_000_000]) + _slots(2_000_000, 1, 2, [second_seq, 100])
         + _run(3_000_000, 10, 1, 40)
         + _slots(4_500_000, kevbin.USER, 410, _str_words(
             "twig miss app=x win=1 cyc=1 gen=1 dur_ns=4000000 budget_ns=2000000 prio=40"), string=True))
    return _hdr() + b"".join(s)


def _why(data, tmp_path):
    p = tmp_path / "t.kev"
    p.write_bytes(data)
    return kev.analyze_path(p)["misses"][0]


def test_synthetic_kev_is_explained_and_a_lost_buffer_inside_the_cycle_fails_closed(tmp_path):
    ok = _why(_miss_trace(2), tmp_path)
    assert ok["cause"]["kind"] == "preemption" and ok["cause"]["culprit"]["pid"] == 20
    lost = _why(_miss_trace(3), tmp_path)
    assert lost["cause"]["kind"] == "undetermined" and "lost buffer" in lost["cause"]["text"]
    assert lost["trace_loss"][0]["after_seq"] == 1 and lost["trace_loss"][0]["seq"] == 3
    c = kevbin.check(kevbin.decode(_miss_trace(3)))
    assert c["verdict"] == "FINDING" and c["lost_buffers"][0]["seq"] == 3
    (tmp_path / "gap.kev").write_bytes(_miss_trace(3))
    assert kevbin.main(["check", str(tmp_path / "gap.kev")]) == 1


@pytest.mark.parametrize("over, why", [
    ({"TRACE_VER_MAJOR": "3"}, "only version 2"),
    ({"TRACE_LITTLE_ENDIAN": "FALSE"}, "big-endian"),
    ({"TRACE_ENCODING": "32 byte events"}, "only '16 byte events'"),
    ({"TRACE_SYSPAGE_LEN": "99999"}, "inside its system page"),
])
def test_a_header_it_was_not_read_from_is_refused_not_guessed(over, why, tmp_path):
    with pytest.raises(kevbin.KevError, match=re.escape(why)):
        kevbin.decode(_hdr(**over))
    (tmp_path / "x.kev").write_bytes(_hdr(**over))
    assert kevbin.main(["check", str(tmp_path / "x.kev")]) == 2 and kev.main([str(tmp_path / "x.kev")]) == 2
    assert studio.main("ipc", [str(tmp_path / "x.kev")]) == 2           # exit 2 (inconclusive), not a traceback
    with pytest.raises(kevbin.KevError):
        kevbin.decode(b"TRACE_HEADER_BEGIN::TRACE_VER_MAJOR::2")      # no TRACE_HEADER_END


def test_cut_and_torn_events_are_reported():
    full = _miss_trace(2)
    c = kevbin.check(kevbin.decode(full[:-5]))          # cut inside the last slot of the marker
    assert c["truncated_bytes"] == 11 and c["torn_events"] == 1 and c["verdict"] == "FINDING"
    assert kevbin.check(kevbin.decode(full))["verdict"] == "PASS"


@real
def test_REAL_perfetto_timeline_puts_the_miss_over_the_thread_that_took_the_cpu(tmp_path):
    """twig why --perfetto on the real trace: every run segment becomes a slice, and inside the missed
    cycle's slice the CPU track shows the same culprit and the same 3.02 ms that the text report gives."""
    out = tmp_path / "t.json"
    assert kev.main([str(REAL_T / "trace.kev"), "--names", str(REAL_T / "pids.txt"), "--perfetto", str(out)]) == 0
    ev = json.loads(out.read_text())["traceEvents"]
    tr = kev.parse(kev.read_lines(REAL_T / "trace.kev"))
    runs = [e for e in ev if e.get("cat") == "run"]
    assert len(runs) == sum(map(len, tr.segments.values())) and all(e["dur"] >= 0 for e in runs)
    (miss,) = [e for e in ev if e.get("cat") == "miss"]
    w0, w1, ran = miss["ts"], miss["ts"] + miss["dur"], {}
    for e in runs:
        if e["tid"] == miss["args"]["cpu"]:
            key = (e["args"]["name"], e["args"]["prio"])
            ran[key] = ran.get(key, 0) + max(0.0, min(w1, e["ts"] + e["dur"]) - max(w0, e["ts"]))
    (name, prio), us = max(ran.items(), key=lambda kv: kv[1])
    assert (name, prio) == ("twigload", 60) and abs(us - 3020) < 10
    assert "twigload" in miss["args"]["cause"]["text"] and "3.02 ms" in miss["args"]["cause"]["text"]


def test_a_damaged_miss_marker_is_undetermined_not_a_crash():
    """Found by the fuzz test below: a marker whose dur_ns is not a number raised TypeError in twig why."""
    lines = ["TRACE_CYCLES_PER_SEC:: 1000000000",
             't:0x10 CPU:00 THREAD          :THRUNNING          pid:10 tid:1 priority:40 policy:1',
             't:0x20 CPU:00 USREVENT        :EVENT:410          STR:"twig miss app=x win=1 dur_ns=4x00 budget_ns=2000000"']
    m = kev.analyze(lines)["misses"][0]
    assert m["cause"]["kind"] == "undetermined" and "not a number" in m["cause"]["text"]


def test_fuzzed_kev_never_crashes_the_decoder_or_the_parser():
    """Random byte flips and cuts (fixed seed): the decoder returns or raises KevError; what it returns parses."""
    rnd, base = random.Random(20261211), bytearray(_miss_trace(2))
    for _ in range(300):
        b = bytearray(base)
        for _ in range(rnd.randint(1, 12)):
            b[rnd.randrange(len(b))] = rnd.randrange(256)
        if rnd.random() < 0.3:
            b = b[:rnd.randrange(len(b))]
        try:
            k = kevbin.decode(bytes(b))
        except kevbin.KevError:
            continue
        kevbin.check(k)
        kev.analyze(list(kevbin.lines(k)))
