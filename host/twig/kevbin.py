"""Read a QNX kernel trace (.kev) as tracelogger wrote it: no traceprinter, no SDP.

  python3 -m twig kev print TRACE.kev [-o trace.txt]   the events, in traceprinter's line layout
  python3 -m twig kev check TRACE.kev                  buffers, lost buffers, torn or cut events

Every twig trace reader (`why`, `explain`, `ipc`, the console, TwigBench) also
takes the .kev itself: twig.kev.read_lines() decodes it here. The output keeps
traceprinter's line layout, one line per event in the same order, as
"t:0x<time> CPU:<nn> <CLASS> :<NAME> <args>", with the same header block and
the same blank line after each buffer mark, so a line number names the same
event in both. host/tests/test_kevbin.py holds the decoder to that on the
committed QNX 8.0 capture of scenario T: every one of its 83,069 events, against
QNX's traceprinter output of the same file.

Layout, as read from that capture (QNX 8.0.0, TRACE_VER 2.01, little-endian,
"16 byte events"):
  "TRACE_HEADER_BEGIN::" then KEY::value pairs up to "TRACE_HEADER_END::",
  then TRACE_SYSPAGE_LEN bytes of system page, then events of four 32-bit words:
    header  bits 31-30 part (0 whole event, 1 first, 2 middle, 3 last part),
            bits 29-24 CPU, bit 16 string payload, bits 14-10 class, bits 9-0 event;
    data[0] the low 32 bits of ClockCycles(); data[1], data[2] payload.
  A multi-part event's payload is the data[1..2] of its parts, joined per CPU.
  CONTROL :TIME carries the high 32 bits of the clock and CONTROL :BUFFER the
  CPU's buffer sequence number; the CPUs' events are merged by time.
Arguments are decoded for what twig reads: thread states (pid, tid, priority,
policy), process and thread names, CONTROL, interrupts, user string events,
and the message-passing kernel calls (coid, rcvid, sparts, rparts, info->pid,
info->tid). Every other event prints its payload as raw: words. A header of
another kind (another major version, big-endian, another event size) is
refused with KevError, never guessed at.
"""
from __future__ import annotations

import argparse
import gzip
import json
import pathlib
import re
import struct
import sys
from collections import Counter
from dataclasses import dataclass, field

MAGIC = b"TRACE_HEADER_BEGIN::"
_END = b"TRACE_HEADER_END::"
_KEY = re.compile(rb"(TRACE_[A-Z0-9_]+)::")

CONTROL, KERCALL, INTERRUPT, PRTH, SYSTEM, USER, COMM = 1, 2, 3, 4, 5, 6, 7
TIME, BUFFER, BUFFER_END = 1, 2, 4
_CLASS = {CONTROL: "CONTROL", INTERRUPT: "INTERRUPT", SYSTEM: "SYSTEM", USER: "USREVENT", COMM: "COMM"}
_NAMES = {
    CONTROL: {TIME: "TIME", BUFFER: "BUFFER", BUFFER_END: "BUFFER_END"},
    INTERRUPT: {7: "INT_DELIVER"},
    SYSTEM: {2: "PATHMGR_OPEN", 6: "MMAP", 7: "MUNMAP", 12: "SLOG2", 18: "TIMER", 21: "MAPNAME_64",
             29: "IST_ATTACH", 528: "IPI_64", 544: "SEND_IPI_64"},
    COMM: {0: "SND_MESSAGE", 1: "SND_PULSE", 2: "REC_MESSAGE", 3: "REC_PULSE", 4: "SND_PULSE_EXE",
           5: "SND_PULSE_DIS", 9: "SIGNAL", 10: "REPLY_MESSAGE", 11: "MSG_ERROR"},
}
_PROCESS = {64: "PROCCREATE", 128: "PROCDESTROY", 192: "PROCCREATE_NAME", 320: "PROCTHREAD_NAME"}
# Thread events below 64 are the <sys/states.h> states; 3, 4, 7-9 and 18-20 are not in the reference capture.
_STATES = ("DEAD", "RUNNING", "READY", "STOPPED", "SEND", "RECEIVE", "REPLY", "STACK", "WAITTHREAD", "WAITPAGE",
           "SIGSUSPEND", "SIGWAITINFO", "NANOSLEEP", "MUTEX", "CONDVAR", "JOIN", "INTR", "SEM", "WAITCTX",
           "NET_SEND", "NET_REPLY")
_THREAD = {24: "CREATE", 25: "DESTROY", 26: "MUON_MUTEX", 27: "TRACEBUFFER", 30: "SEND_NOTIFY"}
# Kernel calls: event bits 6-0 are the call number, bit 7 marks the exit, bit 9 the wide (more data) form.
_KCALL = {1: "TRACE_EVENT", 4: "SYS_SRANDOM", 7: "SYS_CPUPAGE_GET", 8: "SYS_CPUPAGE_SET", 11: "MSG_SENDV",
          12: "MSG_SENDVNC", 13: "MSG_ERROR", 14: "MSG_RECEIVEV", 15: "MSG_REPLYV", 16: "MSG_READV",
          17: "MSG_WRITEV", 19: "MSG_INFO", 20: "MSG_SEND_PULSE", 24: "MSG_RECEIVEPULSEV", 27: "SIGNAL_RETURN",
          29: "SIGNAL_ACTION", 30: "SIGNAL_PROCMASK", 31: "SIGNAL_SUSPEND", 32: "SIGNAL_WAITINFO",
          39: "CONNECT_ATTACH", 40: "CONNECT_DETACH", 41: "CONNECT_SERVER_INFO", 42: "CONNECT_CLIENT_INFO",
          43: "CONNECT_FLAGS", 46: "THREAD_CREATE", 47: "THREAD_DESTROY", 50: "THREAD_JOIN", 52: "THREAD_CTL",
          53: "THREAD_CTLEXT", 60: "INTERRUPT_UNMASK", 65: "CLOCK_TIME", 72: "TIMER_SETTIME", 73: "TIMER_INFO",
          75: "TIMER_TIMEOUT", 77: "SYNC_RWLOCK", 78: "SYNC_CREATE", 80: "SYNC_MUTEX_LOCK", 81: "SYNC_MUTEX_UNLOCK",
          82: "SYNC_CONDVAR_WAIT", 83: "SYNC_CONDVAR_SIGNAL", 84: "SYNC_SEM_POST", 85: "SYNC_SEM_WAIT",
          88: "SCHED_GET", 89: "SCHED_SET", 91: "SCHED_INFO", 104: "SYNC_TYPE_DESTROY"}
_KEXIT = {83: "SYNC_CONDVAR_SIG"}                 # traceprinter's shorter exit name
# (exit, call, wide) -> argument format over u (unsigned) and s (signed) payload words; sparts and
# rparts are 64-bit (two words), so MSG_SENDV's rparts is word 3
_KARGS = {
    (0, 11, 1): "coid:0x{u[0]:08x} sparts:{s[1]} rparts:{s[3]}",
    (0, 12, 1): "coid:0x{u[0]:08x} sparts:{s[1]} rparts:{s[3]}",
    (0, 13, 0): "rcvid:0x{u[0]:08x} err:{s[1]}",
    (0, 14, 1): "chid:0x{u[0]:08x} rparts:{s[1]}",
    (1, 14, 1): "rcvid:0x{u[0]:08x} info->nd:{s[4]} info->srcnd:{s[5]} info->pid:{s[6]} info->tid:{s[7]} "
                "info->chid:{s[8]} info->scoid:{s[9]} info->coid:{s[10]}",
    (0, 15, 1): "rcvid:0x{u[0]:08x} sparts:{s[1]}",
    (0, 20, 1): "coid:0x{u[0]:08x} priority:{s[1]} code:0x{u[2]:08x} value:0x{u[3]:08x}",
}


class KevError(ValueError):
    """Not a .kev this reader decodes; the message says why."""


@dataclass
class Kev:
    header: dict
    events: list                          # (t, cpu, cls, ev, is_string, words), merged by time
    stats: dict = field(default_factory=dict)


def _i32(x: int) -> int:
    return x - (1 << 32) if x & 0x80000000 else x


def _raw(path) -> bytes:
    p = pathlib.Path(path)
    return gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()


def is_kev(path) -> bool:
    """True when the file (or its gzip content) starts with a .kev header."""
    try:
        with (gzip.open(path, "rb") if str(path).endswith(".gz") else open(path, "rb")) as f:
            return f.read(len(MAGIC)) == MAGIC
    except (OSError, EOFError):
        return False


def _header(data: bytes) -> tuple[dict, int]:
    if not data.startswith(MAGIC):
        raise KevError("not a .kev: it does not start with TRACE_HEADER_BEGIN")
    end = data.find(_END)
    if end < 0:
        raise KevError("the .kev header has no TRACE_HEADER_END")
    body, hdr = data[len(MAGIC):end], {}
    keys = list(_KEY.finditer(body))
    for k, nxt in zip(keys, keys[1:] + [None]):
        hdr[k.group(1).decode()] = body[k.end():nxt.start() if nxt else len(body)].decode("utf-8", "replace").strip()
    if hdr.get("TRACE_VER_MAJOR") != "2":
        raise KevError(f"TRACE_VER {hdr.get('TRACE_VER_MAJOR')}.{hdr.get('TRACE_VER_MINOR')}: only version 2 is read")
    if hdr.get("TRACE_LITTLE_ENDIAN", "").upper() != "TRUE":
        raise KevError("a big-endian .kev is not read")
    if hdr.get("TRACE_ENCODING") != "16 byte events":
        raise KevError(f"encoding {hdr.get('TRACE_ENCODING')!r}: only '16 byte events' is read")
    try:
        syspage = int(hdr.get("TRACE_SYSPAGE_LEN", "0"))
    except ValueError:
        raise KevError("TRACE_SYSPAGE_LEN is not a number") from None
    start = end + len(_END) + syspage
    if syspage < 0 or start > len(data):
        raise KevError("the .kev ends inside its system page")
    return hdr, start


def decode(data: bytes) -> Kev:
    hdr, start = _header(data)
    n, cut = divmod(len(data) - start, 16)
    msb: dict[int, int] = {}
    last: dict[int, int] = {}
    open_: dict[int, list] = {}
    seq: dict[int, int] = {}
    events, lost, torn, buffers = [], [], 0, Counter()
    for h, d0, d1, d2 in struct.iter_unpack("<4I", data[start:start + 16 * n]):
        part, cpu, cl, ev = h >> 30, (h >> 24) & 0x3F, (h >> 10) & 0x1F, h & 0x3FF
        if cl == CONTROL and ev == TIME and part == 0:
            msb[cpu] = d1
        elif cpu in last and d0 < last[cpu] and last[cpu] - d0 > 1 << 31:
            msb[cpu] = msb.get(cpu, 0) + 1                # the low word wrapped since this CPU's last event
        last[cpu] = d0
        t = msb.get(cpu, 0) << 32 | d0
        if part == 0:
            events.append((t, cpu, cl, ev, bool(h & 0x10000), [d1, d2]))
            if cl == CONTROL and ev == BUFFER:
                buffers[cpu] += 1
                if cpu in seq and d1 != seq[cpu] + 1:
                    lost.append({"cpu": cpu, "after_seq": seq[cpu], "seq": d1, "t": t})
                seq[cpu] = d1
            continue
        if part == 1:
            torn += cpu in open_                          # a first part while another event was open
            open_[cpu] = [t, cpu, cl, ev, bool(h & 0x10000), [d1, d2]]
            continue
        cur = open_.get(cpu)
        if cur is None or (cur[2], cur[3]) != (cl, ev):
            torn += 1                                     # a middle or last part with no first part
            open_.pop(cpu, None)
            continue
        cur[5] += [d1, d2]
        if part == 3:
            events.append(tuple(open_.pop(cpu)))
    torn += len(open_)                                    # first parts whose last part never came
    events.sort(key=lambda e: e[0])                       # stable: equal times keep file order
    stats = {"events": len(events), "slots": n, "cpus": sorted(buffers), "buffers": dict(sorted(buffers.items())),
             "lost_buffers": lost, "torn_events": torn, "truncated_bytes": cut,
             "layout_verified": hdr.get("TRACE_VER_MINOR") == "01"}
    return Kev(hdr, events, stats)


def read(path) -> Kev:
    return decode(_raw(path))


def _text(words: list, skip: int = 0) -> str:
    b = struct.pack(f"<{len(words) - skip}I", *words[skip:])
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


def _labels(words: list, *names: str) -> str:
    return " ".join(f"{k}:{_i32(w)}" for k, w in zip(names, words))


def _raw_words(words: list) -> str:
    return ("raw:" + " ".join(f"0x{w:08x}" for w in words[:8]) + (" ..." if len(words) > 8 else "")) if words else ""


def name(cl: int, ev: int) -> tuple[str, str]:
    """(class, event) as traceprinter prints them; unknown codes say UNKNOWN."""
    if cl == KERCALL:
        call, ex = ev & 0x7F, ev & 0x80
        nm = (_KEXIT.get(call) if ex else None) or _KCALL.get(call, "UNKNOWN")
        return ("KER_EXIT" if ex else "KER_CALL"), f"{nm}/{call:02d}"
    if cl == PRTH:
        if ev < 64:
            st = _STATES[ev] if ev < len(_STATES) else _THREAD.get(ev)
            return "THREAD", f"TH{st}" if st else f"UNKNOWN_{ev}"
        return "PROCESS", _PROCESS.get(ev, f"UNKNOWN_{ev}")
    if cl == USER:
        return "USREVENT", f"EVENT:{ev}"
    return _CLASS.get(cl, f"CLASS_{cl}"), _NAMES.get(cl, {}).get(ev, f"UNKNOWN_{ev}")


def args(cl: int, ev: int, is_string: bool, w: list) -> str:
    """The event's arguments in traceprinter's notation, or raw: words."""
    if cl == CONTROL:
        if ev == TIME:
            return f"msb:0x{w[0]:08x} lsb(offset):0x{w[1]:08x}"
        if ev == BUFFER:
            return f"sequence = {w[0]}, num_events = {w[1]}"
        if ev == BUFFER_END:
            return f"cookie1 = {w[0]:08x}, cookie2 = {w[1]:08x}"
    elif cl == PRTH:
        nm = _PROCESS.get(ev)
        if ev < 64:
            return _labels(w, "pid", "tid", "priority", "policy")
        if nm in ("PROCCREATE", "PROCDESTROY"):
            return _labels(w, "ppid", "pid")
        if nm in ("PROCCREATE_NAME", "PROCTHREAD_NAME") and len(w) >= 2:
            return _labels(w, *(("ppid", "pid") if nm == "PROCCREATE_NAME" else ("pid", "tid"))) + f" name:{_text(w, 2)}"
    elif cl == INTERRUPT and ev == 7:
        return f"intr_id:0x{w[0]:x}({w[0]})"
    elif cl == USER:
        d = " ".join(f"d{i}:0x{x:08x}" for i, x in enumerate(w))
        return f'STR:"{_text(w)}", {d}' if is_string else d
    elif cl == KERCALL:
        fmt = _KARGS.get((bool(ev & 0x80), ev & 0x7F, bool(ev & 0x200)))
        if fmt:
            try:
                return fmt.format(u=w, s=[_i32(x) for x in w])
            except IndexError:
                pass                                      # shorter payload than this call's wide form
    return _raw_words(w)


def lines(k: Kev):
    """traceprinter's layout: banner, header block, one line per event, a blank line after each buffer mark."""
    yield " -- TWIG .kev reader (twig.kevbin), not QNX traceprinter -- "
    yield " -- decoded from the binary trace; line layout follows traceprinter 1.02 -- "
    yield " -- HEADER FILE INFORMATION -- "
    for key, v in k.header.items():
        yield f"{key:>22}:: {v}"
    yield " -- KERNEL EVENTS -- "
    for t, cpu, cl, ev, s, w in k.events:
        c, n = name(cl, ev)
        yield f"t:0x{t:x} CPU:{cpu:02d} {c:<16}:{n:<18} {args(cl, ev, s, w)}".rstrip()
        if cl == CONTROL and ev in (BUFFER, BUFFER_END):
            yield ""


def check(k: Kev) -> dict:
    """The trace's own integrity: verdict PASS, FINDING (lost, torn or cut events) or INCONCLUSIVE."""
    s = k.stats
    unknown = Counter(f"{c}:{n}" for _, _, cl, ev, _, _ in k.events for c, n in [name(cl, ev)] if "UNKNOWN" in c + n)
    problems = [f"{len(s['lost_buffers'])} buffer sequence gap(s)"] * bool(s["lost_buffers"]) + \
               [f"{s['torn_events']} torn multi-part event(s)"] * bool(s["torn_events"]) + \
               [f"file cut {s['truncated_bytes']} bytes into an event"] * bool(s["truncated_bytes"])
    verdict = "INCONCLUSIVE" if not s["events"] else "FINDING" if problems else "PASS"
    return {"verdict": verdict, "problems": problems, "sysname": k.header.get("TRACE_SYSNAME"),
            "release": k.header.get("TRACE_SYS_RELEASE"), "cycles_per_sec": k.header.get("TRACE_CYCLES_PER_SEC"),
            "unknown_kinds": dict(unknown.most_common(20)), **s}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="twig kev", description="read a QNX .kev kernel trace without traceprinter")
    sub = ap.add_subparsers(dest="op", required=True)
    p = sub.add_parser("print", help="the events in traceprinter's line layout")
    p.add_argument("trace")
    p.add_argument("-o", "--out", help="write here instead of stdout")
    c = sub.add_parser("check", help="buffers, lost buffers, torn or cut events (exit 0 pass, 1 finding, 2 inconclusive)")
    c.add_argument("trace")
    o = ap.parse_args(argv)
    try:
        k = read(o.trace)
    except (OSError, EOFError, KevError) as e:
        print(f"twig kev: {e}", file=sys.stderr)
        return 2
    if o.op == "check":
        r = check(k)
        print(json.dumps(r, indent=2))
        return {"PASS": 0, "FINDING": 1}.get(r["verdict"], 2)
    out = open(o.out, "w", encoding="utf-8") if o.out else sys.stdout
    try:
        for line in lines(k):
            out.write(line + "\n")
    finally:
        if o.out:
            out.close()
    return 0
