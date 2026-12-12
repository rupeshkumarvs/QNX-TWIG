"""Why did the deadline miss? Attribute TWIG deadline misses from a QNX kernel trace.

  python3 -m twig why TRACE.txt|TRACE.kev [--events events.jsonl] [--names pids.txt] [--markdown]
                                [--chrome-trace timeline.json]

Input is the TEXT that QNX's `traceprinter` prints for a `.kev` file written
by `tracelogger` (docs/KERNEL_TRACE.md has the commands), or the `.kev`
itself, which twig.kevbin decodes into the same text on any host. libtwig and twigd
insert user string events into that trace when a cycle misses its deadline
and when a rollback is decided or completes (target/include/twig/trace.h):

    t:0x4f854140 CPU:00 USREVENT:EVENT:410 STR:"twig miss app=ecu_thermal win=12 cyc=7 gen=5 dur_ns=6213000 ..."

and, as QNX 8.0's traceprinter really prints it (padded fields, then the
string's words):

    t:0xd2a641e08c CPU:00 USREVENT        :EVENT:410          STR:"twig miss ...", d0:0x67697774 d1:...

For every miss marker this module takes the window the missed cycle ran in,
[t - dur_ns, t] on the CPU that wrote the marker (the loop thread wrote it,
so the thread running there at t is the loop), rebuilds who ran on that CPU
from the THREAD :THRUNNING events, and ranks the other threads by the time
they ran inside the window, separating time when the loop was READY
(preempted) from time it was blocked (e.g. SEND/REPLY: IPC). With
--events it ties each marker to its ledger line (window id, rollback seq and
hash prefix), so the explanation points at a hash-chained record.

Line format, from the QNX 8.0 documentation (qnx.com/developers/docs/8.0):
  - traceprinter: default format "t:0x%08c CPU:%02C %-16Z:%-18z"; header lines
    "KEY:: value" (TRACE_CYCLES_PER_SEC, TRACE_CPU_NUM, TRACE_SYSNAME, ...)
    (com.qnx.doc.neutrino.utilities/topic/t/traceprinter.html);
  - event lines such as "THREAD  :THRUNNING     pid:1511472 tid:1",
    "CONTROL :TIME msb:0x000037b0 lsb(offset):0x4f81e014",
    "KER_CALL:MSG_SENDV/11 coid:0x00000000 ...", "INT_ENTR:0x00000000 (0) ...",
    and PROCCREATE_NAME with "ppid:", "pid:", "name:" on indented lines
    (com.qnx.doc.sat/topic/datainterpretation_Using_traceprinter.html);
  - USREVENT:EVENT:12 STR:"My Event" (com.qnx.doc.neutrino.sys_arch/topic/trace_PROACTIVE.html);
  - thread state events carry "pid, tid" in fast mode and "pid, tid,
    priority, policy" in wide mode (com.qnx.doc.sat/topic/kercall_table_Events.html).
    How traceprinter LABELS the wide-mode priority is not shown in the docs:
    "prio:", "priority:" and "pri:" are accepted; otherwise priority is
    reported as unknown (the loop's own priority still comes from its marker).

The parser is tolerant: lines it does not understand are counted and
ignored, never guessed at. This module reads text; it never claims where the
text came from. The tests feed it SYNTHETIC fixtures written from the format
above, and one real QNX 8.0 trace: the committed evidence of scenario T
(docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T, docs/KERNEL_TRACE.md).
"""
from __future__ import annotations

import argparse
import bisect
import gzip
import io
import json
import pathlib
import re
import sys
from dataclasses import dataclass, field

from . import kevbin
from . import ledger as ledger_mod

MISS, ROLLBACK, APPLIED = 410, 411, 412          # target/include/twig/trace.h
IPC_STATES = {"SEND", "REPLY", "RECEIVE"}

_HDR = re.compile(r"^\s*(TRACE_[A-Z0-9_]+)::\s*(.*?)\s*$")
_LINE = re.compile(r"^t:0x([0-9a-fA-F]+)\s+CPU:\s*(\d+)\s+(.*?)\s*$")
_USR_STR = re.compile(r'^USREVENT\s*:\s*EVENT:\s*(\d+)\s*,?\s*STR:\s*"([^"]*)"(?:\s*,.*)?$')
_CLASS = re.compile(r"^([A-Z][A-Z_]*)\s*:\s*(\S+)\s*(.*)$")
_KV = re.compile(r'([A-Za-z_][\w()]*):("[^"]*"|\S+)')
_MSB = re.compile(r"msb:0x([0-9a-fA-F]+)")
_SEQ = re.compile(r"sequence\s*=\s*(\d+)")


def _int(v, default=None):
    if v is None:
        return default
    try:
        return int(str(v).strip('",'), 0)
    except ValueError:
        return default


def _kv(text: str) -> dict:
    return {k: v.strip('"').rstrip(",") for k, v in _KV.findall(text)}


def _prio(args: dict):
    for k in ("prio", "priority", "pri"):
        if k in args:
            return _int(args[k])
    return None


@dataclass
class Trace:
    header: dict = field(default_factory=dict)
    lines: int = 0
    events: int = 0
    ignored: int = 0
    ignored_examples: list = field(default_factory=list)
    segments: dict = field(default_factory=dict)      # cpu -> [(start, end, pid, tid, prio)]
    interrupts: dict = field(default_factory=dict)    # cpu -> [(start, end)]
    states: dict = field(default_factory=dict)        # (pid, tid) -> [(t, state)]
    prio: dict = field(default_factory=dict)          # (pid, tid) -> last priority seen
    names: dict = field(default_factory=dict)         # pid -> process name
    thread_names: dict = field(default_factory=dict)  # (pid, tid) -> thread name
    kercalls: list = field(default_factory=list)      # (t, cpu, call)
    user: list = field(default_factory=list)          # (t, cpu, code, text)
    starts: dict = field(default_factory=dict)        # cpu -> segment start times (bisect index)
    kertimes: list = field(default_factory=list)      # kercall times (bisect index)
    lost: list = field(default_factory=list)          # buffer sequence gaps: {cpu, after_seq, seq, from_t, to_t}
    int_events: int = 0                               # INT_ENTR/INT_EXIT lines: 0 means interrupts were not traced
    printer: str | None = None                        # who turned the .kev into text, from the banner
    first_t: int | None = None
    last_t: int | None = None

    @property
    def cps(self) -> int:
        return _int(self.header.get("TRACE_CYCLES_PER_SEC"), 0) or 0

    def ns(self, cycles: float) -> float:
        return cycles * 1e9 / self.cps if self.cps else float("nan")


# ------------------------------------------------------------------ parse --
class _Clock:
    """traceprinter prints the low 32 bits of ClockCycles(); CONTROL :TIME
    events give the high 32 bits. Between them, a wrap is a large backwards
    step (events are printed in timestamp order unless tracelogger ran -u)."""

    def __init__(self):
        self.msb, self.last = 0, None

    def at(self, lsb: int) -> int:
        t = (self.msb << 32) | lsb
        if self.last is not None and t < self.last - (1 << 31):
            self.msb += 1
            t += 1 << 32
        self.last = t
        return t


def open_text(path):
    """traceprinter text, plain or gzipped (committed evidence keeps trace.txt.gz), or the binary
    .kev itself, decoded by twig.kevbin into the same line layout (raises kevbin.KevError if unreadable)."""
    if kevbin.is_kev(path):
        return io.StringIO("\n".join(kevbin.lines(kevbin.read(path))) + "\n")
    if str(path).endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, encoding="utf-8", errors="replace")


def read_lines(path) -> list[str]:
    """The lines of a kernel trace: traceprinter text (plain or .gz) or a binary .kev."""
    with open_text(path) as f:
        return f.read().splitlines()


def parse(lines) -> Trace:
    tr, clk = Trace(), _Clock()
    seqs: dict[int, int] = {}                 # cpu -> last CONTROL :BUFFER sequence number
    last_on: dict[int, int] = {}              # cpu -> time of its last event
    running: dict[int, tuple] = {}            # cpu -> (start, pid, tid, prio)
    in_int: dict[int, list] = {}              # cpu -> stack of INT_ENTR times
    last_args: dict | None = None
    pending_name: dict | None = None

    def ignore(line):
        tr.ignored += 1
        if len(tr.ignored_examples) < 5:
            tr.ignored_examples.append(line[:160])

    def flush_name():
        nonlocal pending_name
        a, pending_name = pending_name, None
        if not a or "name" not in a or _int(a.get("pid")) is None:
            return
        pid, name = _int(a["pid"]), a["name"]
        if _int(a.get("tid")) is not None:
            tr.thread_names[(pid, _int(a["tid"]))] = name
        else:
            tr.names[pid] = name.rsplit("/", 1)[-1]

    for raw in lines:
        tr.lines += 1
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        m = _HDR.match(line)
        if m:
            tr.header[m.group(1)] = m.group(2)
            continue
        m = _LINE.match(line)
        if not m:
            if line[:1].isspace() and last_args is not None and _KV.search(line):
                last_args.update(_kv(line))             # continuation of a multi-line event
            elif line.startswith("TRACEPRINTER version") or line.startswith(" -- TWIG .kev reader"):
                tr.printer = tr.printer or ("twig.kevbin" if "TWIG" in line else "traceprinter " + line.split()[-1])
            elif not (line.startswith("TRACEPRINTER") or line.strip().startswith("--")):
                ignore(line)
            continue
        flush_name()
        last_args = None
        cpu, rest = int(m.group(2)), m.group(3)
        tr.events += 1
        if rest.startswith("CONTROL"):
            # buffer bookkeeping, not a moment of the timeline; :TIME sets the high bits
            mm = _MSB.search(rest)
            if mm:
                clk.msb, clk.last = int(mm.group(1), 16), None
            sq = _SEQ.search(rest)
            if sq:                                # a gap in a CPU's buffer sequence: its events in between are lost
                t, n = clk.at(int(m.group(1), 16)), int(sq.group(1))
                if cpu in seqs and n != seqs[cpu] + 1:
                    tr.lost.append({"cpu": cpu, "after_seq": seqs[cpu], "seq": n,
                                    "from_t": last_on.get(cpu, tr.first_t or 0), "to_t": t})
                seqs[cpu] = n
            continue
        t = clk.at(int(m.group(1), 16))
        tr.first_t = t if tr.first_t is None else min(tr.first_t, t)
        tr.last_t = t if tr.last_t is None else max(tr.last_t, t)
        last_on[cpu] = t
        u = _USR_STR.match(rest)
        if u:
            tr.user.append((t, cpu, int(u.group(1)), u.group(2)))
            continue
        c = _CLASS.match(rest)
        if not c:
            ignore(line)
            continue
        cls, name, tail = c.group(1), c.group(2), c.group(3)
        args = last_args = _kv(tail)
        if "NAME" in name:
            pending_name = args                  # PROCCREATE_NAME, thread names; may continue below
        elif cls == "THREAD" and name.startswith("TH"):
            if not _thread_event(tr, running, t, cpu, name[2:], args):
                ignore(line)                     # a thread event without a usable pid/tid
        elif cls.startswith("INT_ENTR"):
            tr.int_events += 1
            in_int.setdefault(cpu, []).append(t)
        elif cls.startswith("INT_EXIT"):
            tr.int_events += 1
            if in_int.get(cpu):
                start = in_int[cpu].pop()
                if not in_int[cpu]:
                    tr.interrupts.setdefault(cpu, []).append((start, t))
        elif cls == "KER_CALL":
            tr.kercalls.append((t, cpu, name.split("/")[0]))
    flush_name()
    for cpu, (start, pid, tid, prio) in running.items():   # the last thread runs to the end of the trace
        tr.segments.setdefault(cpu, []).append((start, tr.last_t, pid, tid, prio))
    for cpu, segs in tr.segments.items():
        segs.sort(key=lambda s: s[0])
        tr.starts[cpu] = [s[0] for s in segs]
    tr.kercalls.sort(key=lambda k: k[0])
    tr.kertimes = [k[0] for k in tr.kercalls]
    return tr


def _thread_event(tr: Trace, running: dict, t: int, cpu: int, state: str, args: dict) -> bool:
    pid, tid = _int(args.get("pid")), _int(args.get("tid"))
    if pid is None or tid is None:
        return False
    p = _prio(args)
    if p is not None:
        tr.prio[(pid, tid)] = p
    tr.states.setdefault((pid, tid), []).append((t, state))
    if state == "RUNNING":
        prev = running.get(cpu)
        if prev:
            tr.segments.setdefault(cpu, []).append((prev[0], t, *prev[1:]))
        running[cpu] = (t, pid, tid, p)
    return True


# ---------------------------------------------------------------- markers --
def _fields(text: str) -> dict:
    out = {}
    for tok in text.split()[2:]:
        k, sep, v = tok.partition("=")
        if sep:
            iv = _int(v) if k != "h" else None
            out[k] = iv if iv is not None else v
    return out


def markers(tr: Trace) -> list[dict]:
    """TWIG user string events: 'twig <verb> k=v ...' with a TWIG code."""
    out = []
    for t, cpu, code, text in tr.user:
        words = text.split()
        if code not in (MISS, ROLLBACK, APPLIED) or len(words) < 2 or words[0] != "twig":
            continue
        out.append({"kind": words[1], "code": code, "t": t, "cpu": cpu, **_fields(text)})
    return out


# ------------------------------------------------------------ attribution --
def _overlap(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _in_window(tr: Trace, cpu: int, w0: float, w1: float) -> list[tuple]:
    """Run segments of one CPU clipped to [w0, w1]: (start, end, pid, tid, prio)."""
    segs = tr.segments.get(cpu, [])
    i = max(0, bisect.bisect_right(tr.starts.get(cpu, []), w0) - 1)
    out = []
    for s in segs[i:]:
        if s[0] >= w1:
            break
        if s[1] > w0:
            out.append((max(s[0], w0), min(s[1], w1), *s[2:]))
    return out


def _running_at(tr: Trace, cpu: int, t: int):
    """(pid, tid, prio) of the thread running on cpu at t, or None."""
    i = bisect.bisect_right(tr.starts.get(cpu, []), t) - 1
    s = tr.segments[cpu][i] if i >= 0 else None
    return s[2:] if s and s[1] >= t else None


def _state_intervals(tr: Trace, th, w0, w1) -> list[tuple]:
    """(start, end, state) of a thread inside [w0, w1], from its state events."""
    out, cur, start = [], None, w0
    for t, st in tr.states.get(th, []):
        if t <= w0:
            cur = st
            continue
        if t >= w1:
            break
        if cur is not None:
            out.append((start, t, cur))
        cur, start = st, t
    if cur is not None:
        out.append((start, w1, cur))
    return out


def _who(tr: Trace, pid, tid, prio, names: dict) -> dict:
    return {"pid": pid, "tid": tid, "name": names.get(pid) or tr.names.get(pid),
            "thread": tr.thread_names.get((pid, tid)), "prio": prio}


def _label(w: dict) -> str:
    s = f"pid {w['pid']}" + (f" ({w['name']})" if w.get("name") else "") + f" tid {w['tid']}"
    return s + (f" prio {w['prio']}" if w.get("prio") is not None else " prio unknown")


def _ms(ns) -> str:
    return f"{ns / 1e6:.2f} ms"


def explain_miss(tr: Trace, mk: dict, names: dict) -> dict:
    """Who ran on the loop's CPU during the missed cycle, and in which state
    the loop was meanwhile. The window is [marker - dur_ns, marker]."""
    cps, t1, cpu = tr.cps, mk["t"], mk["cpu"]
    dur, budget = mk.get("dur_ns") or 0, mk.get("budget_ns") or 0
    res = {k: mk.get(k) for k in ("app", "win", "cyc", "gen", "dur_ns", "budget_ns")}
    if not (isinstance(dur, int) and isinstance(budget, int)):   # a damaged marker: say so, never crash
        res.update({"cpu": cpu, "cause": {"kind": "undetermined", "text": "the miss marker's dur_ns or budget_ns is not a number"}})
        return res
    res.update({"cpu": cpu, "t_s": round(t1 / cps, 6) if cps else None, "excess_ns": dur - budget})
    if not cps:
        res["cause"] = {"kind": "undetermined", "text": "no TRACE_CYCLES_PER_SEC header: cannot place the cycle"}
        return res
    w0 = t1 - dur * cps / 1e9
    win = t1 - w0
    gaps = [g for g in tr.lost if g["from_t"] < t1 and g["to_t"] > w0]
    if gaps:                                     # fail closed: events of this cycle may be missing
        res["trace_loss"] = gaps
        res["cause"] = {"kind": "undetermined", "text": f"the trace lost buffer(s) on CPU "
                        f"{', '.join(str(g['cpu']) for g in gaps)} inside the cycle: events are missing, so no cause is claimed"}
        return res
    cur = _running_at(tr, cpu, t1)
    if cur is None:
        res["cause"] = {"kind": "undetermined", "text": f"no THRUNNING event covers CPU {cpu} at the marker"}
        return res
    loop = cur[:2]
    who = _who(tr, *loop, cur[2] if cur[2] is not None else mk.get("prio"), names)
    res["loop"] = who
    segs = _in_window(tr, cpu, w0, t1)
    states = _state_intervals(tr, loop, w0, t1)
    ready = [(a, b) for a, b, st in states if st == "READY"]
    ran: dict[tuple, list] = {}                  # (pid, tid) -> [ran, ran while loop ready, max prio]
    for s0, s1, pid, tid, prio in segs:
        r = ran.setdefault((pid, tid), [0.0, 0.0, None])
        r[0] += s1 - s0
        r[1] += sum(_overlap(s0, s1, a, b) for a, b in ready)
        if prio is not None:
            r[2] = prio if r[2] is None else max(r[2], prio)
    by_state: dict[str, float] = {}
    for a, b, st in states:
        by_state[st] = by_state.get(st, 0.0) + (b - a)
    res["coverage"] = round(sum(s1 - s0 for s0, s1, *_ in segs) / win, 3) if win else None
    res["loop_running_ns"] = round(tr.ns(ran.get(loop, [0.0])[0]))
    res["loop_states_ns"] = {k: round(tr.ns(v)) for k, v in sorted(by_state.items()) if k != "RUNNING"}
    others = [{**_who(tr, pid, tid, r[2] if r[2] is not None else tr.prio.get((pid, tid)), names),
               "ran_ns": round(tr.ns(r[0])), "ran_while_loop_ready_ns": round(tr.ns(r[1])) if states else None,
               "share_of_cycle": round(r[0] / win, 3) if win else None}
              for (pid, tid), r in ran.items() if (pid, tid) != loop]
    others.sort(key=lambda x: (-(x["ran_while_loop_ready_ns"] or 0), -x["ran_ns"]))
    res["others"] = others[:10]
    res["interrupts_ns"] = (round(tr.ns(sum(_overlap(a, b, w0, t1) for a, b in tr.interrupts.get(cpu, []))))
                            if tr.int_events else None)     # None: no INT_ENTR/INT_EXIT in the trace, not "0 ms"
    calls: dict[str, int] = {}
    k = bisect.bisect_left(tr.kertimes, w0)
    for t, c, call in tr.kercalls[k:]:
        if t > t1:
            break
        if c == cpu and (_running_at(tr, c, t) or (None, None))[:2] == loop:
            calls[call] = calls.get(call, 0) + 1
    res["loop_kernel_calls"] = calls
    res["cause"] = _cause(res, who, others, bool(states))
    return res


def _cause(r: dict, loop: dict, others: list, have_states: bool) -> dict:
    dur, budget, own = r["dur_ns"] or 0, r["budget_ns"] or 0, r["loop_running_ns"]
    cyc = f"the {_ms(dur)} cycle (budget {_ms(budget)})"
    lp = f"the loop ({'prio ' + str(loop['prio']) if loop.get('prio') is not None else 'prio unknown'})"
    if (r.get("coverage") or 0) < 0.9:
        return {"kind": "undetermined",
                "text": f"the trace covers only {100 * (r.get('coverage') or 0):.0f} % of {cyc} on CPU {r['cpu']}"}
    if own > budget:
        extra = f"; other threads ran {_ms(sum(o['ran_ns'] for o in others))} on top" if others else ""
        return {"kind": "overrun", "text": f"{lp} itself ran {_ms(own)} of {cyc}: its own work overran{extra}"}
    blocked = {k: v for k, v in r["loop_states_ns"].items() if k != "READY"}
    top = others[0] if others else None
    pre = (top["ran_while_loop_ready_ns"] if have_states else top["ran_ns"]) if top else 0
    if top and pre > 0 and pre >= sum(blocked.values()):
        tail = f"while {lp} was ready" if have_states else \
            f"while {lp} was not running (the loop's state events are not in the trace)"
        return {"kind": "preemption", "culprit": {k: top[k] for k in ("pid", "tid", "name", "prio")},
                "text": f"{_label(top)} ran {_ms(pre)} of {cyc} {tail}"}
    if blocked:
        st, ns = max(blocked.items(), key=lambda kv: kv[1])
        what = "blocked in IPC" if st in IPC_STATES else "blocked"
        return {"kind": "blocked", "state": st, "text": f"{lp} was {what} ({st}) for {_ms(ns)} of {cyc}"}
    return {"kind": "undetermined", "text": f"{lp} ran {_ms(own)} of {cyc}; nothing else in the trace explains it"}

# ----------------------------------------------------------------- ledger --
def load_ledger(path) -> tuple[list[dict], dict]:
    lines = pathlib.Path(path).read_text(encoding="utf-8").splitlines()
    evs = []
    for l in lines:
        try:
            evs.append(json.loads(l))
        except ValueError:
            pass
    return evs, ledger_mod.verify(lines) if lines else {"ok": False, "error": "empty ledger"}


def _tie_miss(m: dict, evs: list[dict]) -> dict:
    w = [e for e in evs if e.get("ev") == "window" and e.get("app") == m.get("app") and e.get("id") == m.get("win")]
    if m.get("gen") is not None:
        w = [e for e in w if e.get("gen") == m["gen"]] or w
    if not w:
        return {"window": None, "note": "no ledger window with this app and id"}
    e = w[-1]
    rb = next((r for r in evs if r.get("ev") == "rollback" and r.get("app") == m.get("app")
               and (r.get("seq") or 0) > (e.get("seq") or 0)), None)
    return {"window": {"seq": e.get("seq"), "h": (e.get("h") or "")[:16], "misses": e.get("misses"),
                       "max_ns": e.get("max_ns")},
            "consistent": (e.get("misses") or 0) >= 1,
            "next_rollback": {k: rb.get(k) for k in ("seq", "key", "mode")} | {"h": rb.get("h", "")[:16]} if rb else None}


def _tie_marker(mk: dict, evs: list[dict]) -> dict:
    want = "rollback" if mk["kind"] == "rollback" else "rollback_applied"
    same = [e for e in evs if e.get("seq") == mk.get("seq")]
    hit = [e for e in same if str(e.get("h", "")).startswith(str(mk.get("h", "")) or "\0")
           and e.get("ev") == want and e.get("app") == mk.get("app")]
    if hit:
        return {"match": True, "seq": hit[0]["seq"], "h": hit[0]["h"][:16], "ev": want}
    return {"match": False, "note": f"no {want} line with seq {mk.get('seq')} and h {mk.get('h')} in this ledger"}


# ---------------------------------------------------------------- analyse --
def read_names(path) -> dict:
    """'PID NAME' lines written by the scenario script (the shell's own $!)."""
    out = {}
    p = pathlib.Path(path)
    if p.exists():
        for l in p.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = l.split()
            if len(parts) >= 2 and parts[0].isdigit():
                out[int(parts[0])] = parts[1]
    return out


def analyze(lines, events: list[dict] | None = None, ledger_check: dict | None = None,
            names: dict | None = None) -> dict:
    return analyze_trace(parse(lines), events, ledger_check, names)


def analyze_trace(tr: Trace, events: list[dict] | None = None, ledger_check: dict | None = None,
                  names: dict | None = None) -> dict:
    names = names or {}
    mks = markers(tr)
    misses = [explain_miss(tr, m, names) for m in mks if m["kind"] == "miss"]
    rbs = [{k: v for k, v in m.items() if k not in ("code", "t")} | {"t_s": round(m["t"] / tr.cps, 6) if tr.cps else None}
           for m in mks if m["kind"] in ("rollback", "applied")]
    if events is not None:
        for m in misses:
            m["ledger"] = _tie_miss(m, events)
        for r in rbs:
            r["ledger"] = _tie_marker(r, events)
    res = {"trace": {"cycles_per_sec": tr.cps, "cpus": _int(tr.header.get("TRACE_CPU_NUM")),
                     "sysname": tr.header.get("TRACE_SYSNAME"), "release": tr.header.get("TRACE_SYS_RELEASE"),
                     "lines": tr.lines, "events": tr.events, "ignored_lines": tr.ignored,
                     "ignored_examples": tr.ignored_examples, "twig_markers": len(mks),
                     "printer": tr.printer, "lost_buffers": len(tr.lost),
                     "span_s": round((tr.last_t - tr.first_t) / tr.cps, 6) if tr.cps and tr.first_t is not None else None},
           "ledger": ledger_check, "misses": misses, "rollbacks": rbs}
    res["summary"] = _summary(res)
    return res


def analyze_path(trace_txt, events_path=None, names_path=None, chrome_trace_out=None) -> dict:
    """Analyse a trace file; with chrome_trace_out also write the timeline
    there (Trace Event Format) from the same single parse."""
    evs, chk = load_ledger(events_path) if events_path and pathlib.Path(events_path).exists() else (None, None)
    names = read_names(names_path) if names_path else {}
    with open_text(trace_txt) as f:
        tr = parse(f)
    res = analyze_trace(tr, evs, chk, names)
    if chrome_trace_out:
        try:
            doc = chrome_trace(tr, res, names)
        except ValueError as e:                  # fail closed: no time base, no file
            res["chrome_trace"] = {"written": False, "reason": str(e)}
            return res
        with open(chrome_trace_out, "w", encoding="utf-8") as f:
            json.dump(doc, f, separators=(",", ":"))
        res["chrome_trace"] = {"written": True, "path": str(chrome_trace_out), "events": len(doc["traceEvents"])}
    return res


def _summary(res: dict) -> str:
    ms = res["misses"]
    if not res["trace"]["events"]:
        return "no trace events in this file"
    if not ms:
        return "no TWIG deadline-miss marker in this trace"
    first = next((m for m in ms if m["cause"]["kind"] != "undetermined"), ms[0])
    return f"{len(ms)} deadline miss(es) in the trace; first explained: root cause: {first['cause']['text']}"


# --------------------------------------------------------------- markdown --
def markdown(res: dict) -> str:
    t = res["trace"]
    out = ["# Why did the deadline miss? (kernel trace)", "",
           f"Trace: {t['events']} events on {t['cpus'] or '?'} CPU(s), {t['cycles_per_sec'] or '?'} cycles/s, "
           f"sysname `{t['sysname']}`, {t['ignored_lines']} unparsed lines ignored, {t['twig_markers']} TWIG markers"
           f"; text from {t.get('printer') or 'an unnamed printer'}, {t.get('lost_buffers', 0)} lost buffer(s).",
           ""]
    lc = res.get("ledger")
    if lc is not None:
        out += [f"Ledger: hash chain {'verifies' if lc.get('ok') else 'DOES NOT verify: ' + str(lc.get('error'))}"
                f" ({lc.get('events')} events).", ""]
    out += [f"**{res['summary']}**", ""]
    for i, m in enumerate(res["misses"], 1):
        out.append(f"## Miss {i}: {m.get('app')} window {m.get('win')} cycle {m.get('cyc')} (gen {m.get('gen')}), CPU {m['cpu']}")
        out.append(f"- root cause ({m['cause']['kind']}): {m['cause']['text']}")
        if m.get("loop"):
            out.append(f"- loop: {_label(m['loop'])}; ran {_ms(m['loop_running_ns'])}, "
                       f"other states {json.dumps(m['loop_states_ns'])}, trace coverage {m.get('coverage')}")
            irq = "not traced (no INT_ENTR/INT_EXIT events)" if m["interrupts_ns"] is None else _ms(m["interrupts_ns"])
            out.append(f"- interrupts on CPU {m['cpu']} in the cycle: {irq}; "
                       f"loop kernel calls: {json.dumps(m['loop_kernel_calls'])}")
        if m.get("others"):
            out += ["", "| Thread | Priority | Ran in the cycle | While the loop was ready |", "|---|---|---|---|"]
            for o in m["others"]:
                rr = "?" if o["ran_while_loop_ready_ns"] is None else _ms(o["ran_while_loop_ready_ns"])
                out.append(f"| pid {o['pid']} ({o['name'] or '?'}) tid {o['tid']} | "
                           f"{'?' if o['prio'] is None else o['prio']} | {_ms(o['ran_ns'])} | {rr} |")
            out.append("")
        lg = m.get("ledger")
        if lg:
            w = lg.get("window")
            out.append(f"- ledger: window seq {w['seq']} h {w['h']}… records {w['misses']} miss(es)" if w else
                       f"- ledger: {lg.get('note')}")
            if lg.get("next_rollback"):
                r = lg["next_rollback"]
                out.append(f"- followed by rollback seq {r['seq']} h {r['h']}… ({r['key']}, {r['mode']})")
        out.append("")
    if res["rollbacks"]:
        out.append("## Rollback markers")
        for r in res["rollbacks"]:
            tie = r.get("ledger")
            tag = "" if tie is None else (" — ledger line matches" if tie["match"] else f" — {tie['note']}")
            out.append(f"- {r['kind']} {r.get('app')} {r.get('key', '')} mode {r.get('mode', '-')} "
                       f"seq {r.get('seq')} h {r.get('h')}{tag}")
    return "\n".join(out) + "\n"


# -------------------------------------------------------------------- cli --
# ------------------------------------------------------- standard export --
def chrome_trace(tr: Trace, res: dict, names: dict | None = None) -> dict:
    """The parsed timeline in the Trace Event Format (JSON) that Perfetto
    (ui.perfetto.dev) and chrome://tracing open, so anyone can check this
    module's attribution against the raw schedule in a standard viewer.

    One track per CPU with every running segment (thread name, pid/tid and
    priority in args), one interrupt track per CPU, the twig markers as
    instants, and per explained miss a span over the window it examined with
    the attributed cause. Times are microseconds from the trace's first
    event, converted with TRACE_CYCLES_PER_SEC; nothing is inferred that the
    trace did not contain. Without TRACE_CYCLES_PER_SEC there is no time base,
    so the export is refused (ValueError) rather than guessed."""
    if not tr.cps or tr.first_t is None:
        raise ValueError("no TRACE_CYCLES_PER_SEC header or no events: no time base to export")
    names = names or {}
    t0, cps = tr.first_t, tr.cps

    def us(t):
        return round((t - t0) * 1e6 / cps, 3)

    ev = [{"name": "process_name", "ph": "M", "pid": 1, "tid": 0, "args": {"name": "CPUs (QNX kernel trace)"}},
          {"name": "process_name", "ph": "M", "pid": 2, "tid": 0, "args": {"name": "twig"}},
          {"name": "thread_name", "ph": "M", "pid": 2, "tid": 1, "args": {"name": "deadline misses (explained)"}},
          {"name": "thread_name", "ph": "M", "pid": 2, "tid": 2, "args": {"name": "twig markers"}}]
    for cpu in sorted(set(tr.segments) | set(tr.interrupts)):
        ev.append({"name": "thread_name", "ph": "M", "pid": 1, "tid": 2 * cpu + 1, "args": {"name": f"CPU {cpu}"}})
        ev.append({"name": "thread_name", "ph": "M", "pid": 1, "tid": 2 * cpu + 2,
                   "args": {"name": f"CPU {cpu} interrupts"}})
    for cpu, segs in sorted(tr.segments.items()):
        for a, b, pid, tid, prio in segs:
            w = _who(tr, pid, tid, prio, names)
            ev.append({"name": _label(w), "ph": "X", "pid": 1, "tid": 2 * cpu + 1, "ts": us(a),
                       "dur": max(0.0, round(us(b) - us(a), 3)), "cat": "run",
                       "args": {"pid": pid, "tid": tid, "name": w["name"], "prio": prio}})
    for cpu, ints in sorted(tr.interrupts.items()):
        for a, b in ints:
            ev.append({"name": "interrupt", "ph": "X", "pid": 1, "tid": 2 * cpu + 2, "ts": us(a),
                       "dur": max(0.0, round(us(b) - us(a), 3)), "cat": "interrupt"})
    for m in markers(tr):
        ev.append({"name": f"twig {m['kind']}", "ph": "i", "s": "g", "pid": 2, "tid": 2, "ts": us(m["t"]),
                   "args": {k: v for k, v in m.items() if k not in ("t", "code")}})
    for mk, r in zip([m for m in markers(tr) if m["kind"] == "miss"], res.get("misses") or [], strict=True):
        if not isinstance(r.get("dur_ns"), int):
            continue                              # a damaged marker has no window to draw
        dur_us = r["dur_ns"] / 1e3
        ev.append({"name": f"miss: {(r.get('cause') or {}).get('kind', 'undetermined')}", "ph": "X", "pid": 2,
                   "tid": 1, "cat": "miss", "ts": round(us(mk["t"]) - dur_us, 3), "dur": round(dur_us, 3),
                   "args": {"cause": (r.get("cause") or {}).get("text"), "app": r.get("app"), "win": r.get("win"),
                            "cpu": r.get("cpu"), "budget_ns": r.get("budget_ns"), "dur_ns": r.get("dur_ns")}})
    if tr.lost:                                    # where the trace itself has holes, show them, do not hide them
        ev.append({"name": "thread_name", "ph": "M", "pid": 2, "tid": 3, "args": {"name": "trace loss (events missing)"}})
        ev += [{"name": f"CPU {g['cpu']} lost buffers {g['after_seq'] + 1}..{g['seq'] - 1}", "ph": "X", "pid": 2,
                "tid": 3, "cat": "loss", "ts": us(g["from_t"]), "dur": max(0.0, round(us(g["to_t"]) - us(g["from_t"]), 3)),
                "args": g} for g in tr.lost]
    meta = {"source": "QNX kernel trace (traceprinter text or binary .kev), parsed by twig.kev", "cycles_per_sec": cps,
            "sysname": tr.header.get("TRACE_SYSNAME"), "release": tr.header.get("TRACE_SYS_RELEASE"),
            "events_parsed": tr.events, "lines_ignored": tr.ignored, "lost_buffers": len(tr.lost)}
    return {"traceEvents": ev, "displayTimeUnit": "ns", "metadata": meta}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="twig why", description=__doc__.split("\n\n")[0])
    ap.add_argument("trace", help="traceprinter text output (trace.txt[.gz]) or the binary trace.kev itself")
    ap.add_argument("--events", help="twigd ledger (events.jsonl) to tie markers to ledger lines")
    ap.add_argument("--names", help="'PID NAME' lines (e.g. pids.txt from scenario T)")
    ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--chrome-trace", "--perfetto", dest="chrome_trace", metavar="OUT.json",
                    help="also write the timeline as Trace Event Format JSON (open in ui.perfetto.dev)")
    o = ap.parse_args(argv)
    try:
        res = analyze_path(o.trace, o.events, o.names, o.chrome_trace)
    except (OSError, ValueError) as e:            # KevError is a ValueError
        print(f"twig why: {e}", file=sys.stderr)
        return 2
    print(markdown(res) if o.markdown else json.dumps(res, indent=2))
    ct = res.get("chrome_trace")
    if ct and not ct["written"]:
        print(f"twig why: timeline not written: {ct['reason']}", file=sys.stderr)
        return 2
    return 0 if res["misses"] or res["trace"]["events"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
