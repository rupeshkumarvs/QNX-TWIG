# comp-D: the trace and timing field, and what TWIG changed in answer (2026-12-11)

Scope and limits, stated first:
- Hackathon: QNX Global Hackathon 2026 on Devpost (qnx.devpost.com). The search result excerpt gives the deadline as Dec 15, 2026 11:00 PST, with 4,594 participants. TWIG is entered in Developer Tooling & Host Tools.
- GitHub: `search/repositories?q=qnx hackathon` reported 235 repositories. 150 were fetched (sorted by last push) before the run was stopped. The other 85 were **not seen**, so this list is not exhaustive.
- Source code was read only for the four clones listed under "Read". Every other row comes from the GitHub description alone, and the confidence column says so.
- Social: one web search, on 2026-12-11. LinkedIn, X and the Devpost project gallery were **not searched**; this session's network allows code and package hosts only, and its web search tool was used once.
- The earlier audits are in `competitors-A.md`, `competitors-B.md` and `competitors-C.md` (Blueprint, Replygate, DeltaX, QNXray, RTCollector and others).

## Table A: host-side trace and timing tools (direct competitors)
| Repository | Last push | What it says it does | What was checked here | Confidence |
|---|---|---|---|---|
| [YamaTro/kevscope](https://github.com/YamaTro/kevscope) | 12-06 | Host-side kernel-trace analyser and anomaly diagnoser; a demo video shows Perfetto timelines | Clone: tests read `traceprinter` text; no binary `.kev` decoder found (no header or `struct` parsing in the Python) | Medium |
| [mevlanayalcin/qtraceguard-qnx8](https://github.com/mevlanayalcin/qtraceguard-qnx8) | 12-10 | C11 fail-closed `.kev` verifier, SARIF, HTML5 studio, "AI patch copilot" | Clone: a C `.kev` reader (`src/host/qtg_kev.c`) and five real QNX 8 captures. Its test against `traceprinter` uses a hand-written fixture; no comparison with `traceprinter` on a real capture was found | Medium |
| [ml13c/resiliencelab](https://github.com/ml13c/resiliencelab) | 12-10 | Deadline-miss analysis for message passing from kernel traces | Clone: the analyzer needs `traceprinter` output; no binary decoder found | Medium |
| [masboyalexandria/qnx-trace-lens](https://github.com/masboyalexandria/qnx-trace-lens) | 11-28 | Per-thread CPU/ready/blocked time, ready-latency percentiles | Clone: reads `traceprinter` text; no `.kev` files | Medium |
| [beaaan/qnxtrace-studio](https://github.com/beaaan/qnxtrace-studio) | 12-02 | Binary `.kev` / traceprinter profiler, MsgSendv latency, priority inversion | Description only | Low |
| [creatorops-studio/tracesage-qnx](https://github.com/creatorops-studio/tracesage-qnx) | 12-11 | Finds real-time scheduling problems in QNX 8.0 kernel traces | Description only | Low |
| [dorithesky/schedproof](https://github.com/dorithesky/schedproof) | 12-10 | Proves fixed-priority timing before deployment | Description only | Low |
| [Luando-tester/qnx-traceguard](https://github.com/Luando-tester/qnx-traceguard) | 12-10 | IPC wait graph and priority-inversion auditor | Description only | Low |
| [Omooii/QNX-Trace-Analyzer](https://github.com/Omooii/QNX-Trace-Analyzer) | 12-09 | Worst-case scheduling latency, inversions, ISR/DPC | Description only | Low |
| [alina-dev626/qnx-trace-workbench](https://github.com/alina-dev626/qnx-trace-workbench) | 12-08 | Builds an image, boots it in QEMU, captures and analyses a trace | Description only | Low |
| [stokacc989-lang/rt-lens-qnx](https://github.com/stokacc989-lang/rt-lens-qnx) | 12-05 | Trace analysis host tool plus a target probe | Description only | Low |
| [azkamahvin88/qnx-deadline-watch](https://github.com/azkamahvin88/qnx-deadline-watch) | 12-01 | Deadline and jitter watchdog that reads traceprinter output | Description only | Low |
| [Legrege/tracelatch](https://github.com/Legrege/tracelatch) | 12-01 | Flight recorder triggered by a deadline miss | Description only | Low |
| [TheDub-lab/qnx-detlab](https://github.com/TheDub-lab/qnx-detlab) | 11-27 | Determinism regression harness with CI gates | Description only | Low |
| [Gary029/orbitrace](https://github.com/Gary029/orbitrace), [ahmedalsharqwi2-gif/chronoshield-rt](https://github.com/ahmedalsharqwi2-gif/chronoshield-rt), [AnshPatel2007/FaultLab](https://github.com/AnshPatel2007/FaultLab), [caelum0x/latchproof](https://github.com/caelum0x/latchproof), [jason-1991/rtping-lab](https://github.com/jason-1991/rtping-lab), [AbdoulayeSowq/qnx-sentinel](https://github.com/AbdoulayeSowq/qnx-sentinel) | 12-03 to 12-11 | Timing forensics, fault injection, deadline proofs, latency probes, IPC watchdog | Description only | Low |

## Table B: claims checked against TWIG (only the four clones read)
| Capability | kevscope | qtraceguard | resiliencelab | trace-lens | TWIG (this change) |
|---|---|---|---|---|---|
| Reads the binary `.kev` without `traceprinter` | not found | yes (C) | not found | no | yes, `twig.kevbin`, stdlib |
| Decoder compared with QNX `traceprinter` on a real capture | n/a | not found | n/a | n/a | yes: 83,069 events, same 83,474 lines |
| Lost-buffer detection that blocks a verdict | not checked | grep hits for loss (not read) | grep hits for loss (not read) | no grep hits | yes: a miss inside a gap is undetermined |
| QNX 8.0 `MSG_SEND_PULSE` kept apart from sends | not checked | not found | not found | mentioned | yes (it was a TWIG bug: 7 false unanswered sends) |
| Perfetto timeline | yes (from its video) | not checked | not checked | not checked | yes, `twig why --perfetto`, miss slice with cause |
| Ties the miss to a hash-chained ledger line | not checked | not checked | not checked | not checked | yes (since before this change) |

## Table C: social and public posts found (one search, excerpts only)
| Where | What | Link |
|---|---|---|
| YouTube | "QNX Trace Analyzer: Kernel Trace Analysis Tool", 5 views | https://www.youtube.com/watch?v=4dRtOa1vhiw |
| YouTube | "PulseGuard RT: Real-Time Performance Intelligence for QNX 8.0" | https://www.youtube.com/watch?v=HXBaztZVK-s |
| YouTube | "kevscope: QNX 8.0 kernel traces as Perfetto timelines" | https://www.youtube.com/watch?v=d3WG5kz5NG0 |
| Blog | Basekick Labs on rtcollector-qnx (audited in comp-A/B) | https://basekick.net/blog/rtcollector-qnx-hackathon |
| Reddit | r/QNX launch post for the hackathon | https://www.reddit.com/r/QNX/comments/1xm1bod/introducing_the_qnx_global_hackathon/ |
| dev.to (mirror) | Tutorial: run QNX 8.0 on WSL2 and capture a first kernel trace | https://practicaldev-herokuapp-com.freetls.fastly.net/adedayoke/run-qnx-80-on-windows-with-wsl2-and-capture-your-first-kernel-trace-5ekg |

## Table D: what TWIG changed in answer
| Gap | Change | Evidence |
|---|---|---|
| `.kev` needed `traceprinter` (Blueprint, qtraceguard and qnxtrace-studio read it directly) | `host/twig/kevbin.py`; `twig why`, `ipc`, `investigate`, `deck` and the studio take `trace.kev` | `test_kevbin.py`: oracle against QNX's own `traceprinter` on the committed capture |
| QNX 8.0 pulses counted as unanswered sends | `ipc._kind` matches `MSG_SEND_PULSE` | real trace: 0 unanswered, 413 pulses (was 7 unanswered, 0 pulses) |
| Interrupt time reported as 0 ms when the trace has no INT_ENTR/INT_EXIT | reported as "not traced" | `twig why` on the real trace |
| No trace-loss check | buffer sequence gaps found in the `.kev` and in the text; a miss inside a gap is undetermined | synthetic `.kev` test |
| No timeline viewer export (kevscope has one) | `twig why --perfetto` | real-trace test: same culprit, same 3.02 ms |
| The fuzz test found two crashes in `twig why` (damaged `dur_ns`; a trace with only control events) | both fixed: the result is undetermined, or span is null | seeded fuzz test, 300 inputs |

## Table E: still behind, or not checked
| Item | Status |
|---|---|
| qtraceguard ships five real captures (healthy, pulse storm, deadlock, inversion, cap); TWIG has one real capture (scenario T) | behind |
| `.kev` from QNX 7.x, big-endian targets, or format minor versions other than 2.01 | refused, not supported |
| 85 of 235 search results, the Devpost gallery, LinkedIn and X | not seen |
| Hardware runs (TWIG and every competitor read here use QEMU) | not done |
