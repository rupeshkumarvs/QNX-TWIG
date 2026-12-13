# QNX-Twig A/B testing

> **The one feature:** `twig explain` tells you why a real-time deadline was missed (from the QNX kernel trace, with evidence references) and which change removes the miss (checked in a model that must first reproduce the miss). One result, six formats: text, Markdown, JSON, HTML, SARIF, JUnit. See [docs/EXPLAIN.md](docs/EXPLAIN.md).
> **Voice agent:** `twig voice` and the console Voice view: speech in, the same assistant, speech out, from open Hugging Face models (Whisper in ~99 languages, Piper voices in ~40). See [docs/VOICE.md](docs/VOICE.md).

[![ci](https://github.com/victrvondoom/QNX-TWIG/actions/workflows/ci.yml/badge.svg)](https://github.com/victrvondoom/QNX-TWIG/actions/workflows/ci.yml)
![QNX 8.0](https://img.shields.io/badge/QNX-8.0.0-0b3d91)
![SDP](https://img.shields.io/badge/SDP-8.0.6%20qcc-0b3d91)
![targets](https://img.shields.io/badge/ran%20on-x86__64%20VM%20%C2%B7%20aarch64le%20VM-2b6cb0)
![licence](https://img.shields.io/badge/licence-Apache--2.0-555)

**Live, guarded A/B experiments inside hard real-time QNX control loops.**
A new control law is pushed into a running 100 Hz battery-thermal ECU loop on
QNX 8.0. It blows its 2 ms deadline. The QNX target takes it back out by
itself, at the loop's own priority, with no host, network or AI in the loop.
A QNX kernel trace names the thread that caused the miss, and a hash-chained
ledger lets anyone re-check every step.

> **AI proposes. The QNX target decides. Statistics judge.**

| Built with `qcc` | Ran on QNX 8.0 | Scenarios on QNX | Rollback priority | Kernel-trace root cause | Host tests |
|---|---|---|---|---|---|
| SDP 8.0.6, **x86_64 and aarch64le**, 0 warnings | x86_64 VM (QEMU/KVM) and aarch64le VM (emulated) | A–K: **11 PASS**, 1 INCONCLUSIVE, 0 FAIL · T: **PASS** | **= the loop's** (pulse priority inheritance: 50 in the demo, 40 in scenario H) | `twigload` prio 60 ran **3.02 ms** of a 4.31 ms missed cycle | 367, CI green |

> **Evidence status, read this first.** The target code builds with `qcc`
> (QNX SDP 8.0.6) for **x86_64 and aarch64le**, 0 warnings each. The demo has
> run on **QNX 8.0 virtual machines**: x86_64 under QEMU/KVM and aarch64le
> under QEMU with an emulated ARM CPU. On both, the guardrail rejected the
> unsafe treatment on the target, every rollback ran at the loop's priority
> (50) through pulse priority inheritance, and the scorecard reads 15 PASS,
> 0 FAIL, 0 BLOCKED. Scenarios A–K on the x86_64 VM: **11 PASS, 0 FAIL,
> 1 INCONCLUSIVE**, and scenario T, the kernel-trace root cause of a miss:
> **PASS** ([scenario page](docs/DEMO_SCENARIOS.md)). All of it is
> committed in [`docs/evidence/qnx/`](docs/evidence/qnx/). These are virtual
> machines, **not hardware boards**: timings are indicative on x86_64 and
> meaningless on the emulated ARM.
>
> Every other number in this repository comes from the **Linux simulation
> build** (`linux-sim`, the real target C code over an emulation of QNX
> message passing) or from **Monte-Carlo simulation**, and is labelled
> SIMULATION. The security and host-performance figures measure the host
> software (Python) and twigd's C code on Linux, and are labelled that way.
> They say nothing about QNX timing.

### QNX at a glance (for the hackathon form)

| | |
|---|---|
| **QNX version** | QNX 8.0.0 (`uname`: `QNX noname 8.0.0 2026/10/30`), built with **QNX SDP 8.0.6** |
| **Toolchain** | `qcc` with `gcc_ntox86_64` and `gcc_ntoaarch64le` 12.2.0: `source ~/qnx800/qnxsdp-env.sh && make -C target ARCH=x86_64` (or `ARCH=aarch64le`) |
| **Target** | QEMU virtual machines made with `mkqnximage --type=qemu`: x86_64 under KVM, and aarch64le on QEMU `virt` (emulated Cortex-A57). Not a hardware board |
| **Run it on QNX** | `TARGET=root@<qnx-ip> ARCH=x86_64 scripts/evidence.sh` builds, copies and runs the demo on the target and fetches the evidence back. Full setup: [the steps, one at a time](#the-steps-one-at-a-time) and [codelab step 0](docs/codelab.md#0-get-a-qnx-80-target-in-15-minutes-no-board-needed) |
| **Where QNX is used** | `target/twigd/twigd.c` (`name_attach`, `MsgReceive`/`MsgReply`, pulses, `ConnectClientInfo`, timer pulses), `target/libtwig/twig.c` (`MsgSendPulse` with priority inheritance, `ClockCycles`, `TraceEvent`), and the kernel-trace reader `host/twig/kev.py` and `host/twig/kevbin.py`. The full list: [QNX-specific technology used](#qnx-specific-technology-used) |
| **QNX evidence** | [`docs/evidence/qnx/`](docs/evidence/qnx/): build logs, `uname.txt`, ledgers and scorecards fetched back from both VMs |
| **Licence** | Apache-2.0 ([LICENSE](LICENSE)) |

## Contents

1. [Flight Deck and engineering workbench](#flight-deck-and-engineering-workbench-new)
2. [The 60-second story (scenario H, on QNX 8.0)](#the-60-second-story-scenario-h-on-qnx-80)
3. [What is new, and why it matters](#what-is-new-and-why-it-matters)
4. [Architecture](#architecture)
5. [The control laws under test](#the-control-laws-under-test)
6. [The guardrail: a hard limit and an early warning](#the-guardrail-a-hard-limit-and-an-early-warning)
7. [Why did the deadline miss? Kernel trace (scenario T)](#why-did-the-deadline-miss-kernel-trace-scenario-t)
8. [Benchmarks from the QNX runs](#benchmarks-from-the-qnx-runs)
9. [Security: attacked, fuzzed, audited](#security-attacked-fuzzed-audited)
10. [Host performance, measured](#host-performance-measured)
11. [Every scenario, every run](#every-scenario-every-run)
12. [How we brought it up on QNX: software, packages, process](#how-we-brought-it-up-on-qnx-software-packages-process)
13. [Judge it yourself: three ways in](#judge-it-yourself-three-ways-in)
14. [TwigBench, `twig why` and `twig gate`: the developer tools](#twigbench-twig-why-and-twig-gate-the-developer-tools)
15. [TWIG Exchange: share an experiment with its evidence](#twig-exchange-share-an-experiment-with-its-evidence)
16. [The console: ask, approve, see](#the-console-ask-approve-see)
17. [Status, stated plainly](#status-stated-plainly)

---

## Flight Deck and engineering workbench (new)

`/flightdeck` is a 3D replay of a QNX system: a badge derived from the data says whether it is **QNX target data**,
Linux-sim or a **model**; the ledger chain is re-verified; clicking a deadline miss walks the cause (kernel trace, IPC,
rollback, ledger) with source references. Plus host tools: portability scan, IPC reconstruction, architecture
contracts and fail-closed secpol comparison, a deterministic scheduling model, fault campaigns, a supervisor model
checker, expiring-lease verifier and a provenance manifest. Details and honest limits: `docs/FLIGHT_DECK.md`,
`docs/WORKBENCH.md`, `docs/COMPETITIVE_GAP_ANALYSIS.md`, `docs/VERIFICATION_REPORT.md`. None of the new code has run on QNX yet.

## The 60-second story (scenario H, on QNX 8.0)

| | What happens | Proof from the QNX run |
|---|---|---|
| 1 | A live real-time workload: `ecu_thermal`, a 100 Hz SCHED_FIFO battery-thermal loop, 2 ms budget per cycle | [`H/events.jsonl`](docs/evidence/qnx/twigbench-qnx-x86_64-qemu/H/events.jsonl): 53 telemetry windows |
| 2 | Two configurations: the PID law in service, an MPC law under test, switched only at cycle boundaries | `exp_start` (seq 11): `pid` vs `mpc`, 8 randomised blocks |
| 3 | The MPC law is unsafe: its horizon overruns the budget | `rollback` (seq 21–22): `mpc_horizon` 12 876, first deadline miss |
| 4 | **The target detects it**: twigd handles the breach pulse at the loop's priority (pulse priority inheritance) | `detect_us` **73**, `handler_prio` **40** = the ECU's own priority |
| 5 | **The target rolls back with no host command** and latches the bad value | 0 host commands between start and rollback; PID running again **6.7 ms** after the miss, inside one 10 ms period; a retry is refused |
| 6 | **Independent proof**: anyone re-verifies the ledger and recomputes the verdict | hash chain intact and anchored; [scenario H: PASS](docs/evidence/qnx/twigbench-qnx-x86_64-qemu/summary.md#h-automatic-rollback-with-no-host-in-the-loop--pass) |
| 7 | **Why did it miss?** A QNX kernel trace, with TWIG's markers in it, names the culprit | scenario T: `twigload`, priority 60, ran **3.02 ms** of the 4.31 ms cycle while the loop (priority 40) was ready; the rollback markers match their ledger lines. [Evidence](docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/) |

```mermaid
sequenceDiagram
    autonumber
    participant H as Host: TwigBench
    participant D as twigd on QNX
    participant A as ecu_thermal loop, prio 40
    H->>D: exp_start: ctl pid vs mpc, 8 blocks (ledger seq 11)
    Note over H: from here on the host sends nothing
    D-->>A: treatment block: ctl=mpc, mpc_horizon 12 876, applied at the next safe point
    A->>A: the cycle overruns the 2 ms budget: first deadline miss
    A-)D: BREACH pulse, handled at prio 40 (inherited from the loop)
    Note over D: detected in 73 µs, warm-up guard trips
    D->>D: ledger: rollback seq 21–22, bad value latched
    D-->>A: safe flags back at the next safe point: ctl=pid
    Note over A: PID running again 6.7 ms after the miss
    H->>D: try mpc again
    D--xH: refused: the value tripped the guardrail earlier
    H->>H: twig verify: chain intact and anchored, scenario H PASS
```

Run on QNX 8.0 in a QEMU/KVM virtual machine (not a hardware board, so the
timings are indicative). Reproduce it with `python3 -m twig bench run H
--target root@<qnx-ip>`, or every claim at once with
[`scripts/judge.sh`](#judge-it-yourself-three-ways-in).

---

## What is new, and why it matters

Real-time teams often hold two versions of a component (an EMA or a Kalman
filter, a PID or an MPC law, two schedulers) and must pick one. Today that
means offline benchmarks, a redeploy and a guess: the variants are never
measured inside the live workload they will run in. Web-style feature flags
do not fit inside a control loop: a flag can flip in the middle of a cycle,
the flag system knows nothing about deadlines, and a bad variant keeps running
until a person notices.

| The usual tool | What it cannot do inside a hard real-time loop | What TWIG does instead |
|---|---|---|
| Feature-flag services (web) | change at any instant; no notion of a deadline; the server decides | flags change **only at a cycle boundary** (`twig_cycle_begin()`, one atomic load when nothing changed); the **target** decides |
| Offline benchmarks, WCET analysis | measure the variant outside the system it will run in | **switchback A/B inside the live loop**, randomised blocks timed by a QNX timer pulse, washout cycles excluded |
| A watchdog or a person on call | reacts after damage, from outside | a **two-layer guardrail on the target**, run at the loop's own priority through **pulse priority inheritance**, rolls back at the next safe point and **latches** the bad value |
| Logs and dashboards | can be edited; say nothing about whether a verdict follows from the data | a **SHA-256 hash-chained ledger** written by twigd, anchored by the host, from which every verdict is **recomputed** |
| A kernel-trace viewer | shows what ran; does not connect it to an experiment | **TraceEvent markers** for miss, rollback and applied, joined to the ledger by `seq` and hash: `twig why` names the thread that stole the cycle |
| CI test reports | a green tick from a simulation looks the same as one from the target | `twig gate` reads the **platform from the ledger**: a simulation never passes as QNX (SARIF, JUnit, exit code) |
| Sharing a result | a screenshot or a spreadsheet row | a **TWIG Exchange capsule** that carries its own ledger slice: the recipient re-verifies it and reproduces it under their **own** guardrail |
| A web console next to the control loop | an HTTP admin page that is trusted because it is "internal" | a console that **attacks itself on every push** (47 attacks), with native TLS, lockouts and scope checks, and a supervisor **fuzzed under sanitizers** |

The value: a team can try a new control law **on the real system, under real
load, without risking the deadline**, get a statistically valid verdict, know
why any miss happened, and hand that result to someone else in a form they
can check rather than trust. Each piece exists somewhere. As far as we found,
putting them together inside a QNX SCHED_FIFO loop, with the rollback running
at the loop's own priority, is new.

---

## Architecture

```mermaid
flowchart TB
    subgraph TGT["QNX 8.0 target: x86_64 VM, aarch64le VM"]
        direction LR
        subgraph APP["Real-time application, SCHED_FIFO"]
            LOOP["control loop<br/>ecu_thermal 100 Hz · sensorfuse 500 Hz"]
            LIB["libtwig<br/>safe points · ClockCycles · window ring"]
        end
        SHM[("POSIX shm<br/>flag table, read-only to the app")]
        TWIGD["twigd<br/>one-thread MsgReceive server<br/>admission control · switchback blocks"]
        GUARD{{"two-layer guardrail<br/>hard limit + EVT early warning"}}
        LEDGER[("events.jsonl<br/>SHA-256 hash chain")]
        KTR["QNX kernel trace<br/>tracelogger · markers 410–412"]
        CTL["twigctl / host commands"]
        LOOP --- LIB
        SHM -- "flags fixed for the whole cycle" --> LIB
        LIB -- "MsgSendPulse WINDOW / BREACH<br/>priority inherited" --> TWIGD
        CTL -- "MsgSend<br/>sender checked by ConnectClientInfo" --> TWIGD
        TWIGD --> GUARD
        GUARD -- "rollback + latch<br/>at the next safe point" --> SHM
        TWIGD --> LEDGER
        LIB -. "miss marker" .-> KTR
        TWIGD -. "rollback / applied markers" .-> KTR
    end
    subgraph HOST["Host: Linux or WSL2"]
        direction LR
        BENCH["TwigBench<br/>build · deploy · run · fetch"]
        VERIFY["twig verify<br/>hash chain + anchors"]
        STATS["twig_analyze<br/>paired switchback statistics"]
        WHY["twig why<br/>kernel-trace attribution"]
        GATE["twig gate · judge.sh<br/>SARIF · JUnit · scorecard"]
        EXCH["TWIG Exchange<br/>evidence-carrying capsules"]
        AI["AI planner · MCP<br/>proposes only"]
    end
    BENCH == "ssh: binaries in, evidence out" ==> TGT
    LEDGER == "events.jsonl + seq/head anchors" ==> VERIFY
    VERIFY --> STATS --> GATE
    KTR == "trace.kev → traceprinter" ==> WHY
    VERIFY --> EXCH
    AI -. "spec → human approval → admission control" .-> CTL
```

| Component | Language, size | Role |
|---|---|---|
| `target/libtwig` | C11 | client library linked into the real-time app: safe points, `ClockCycles()` timing, telemetry ring in shm, `MsgSendPulse()` on window and breach, fail-safe defaults if twigd is lost |
| `target/twigd` | C11 | the supervisor on the target: `name_attach("twig")`, one `MsgReceive()` loop, admission control, switchback scheduler on a timer pulse, the guardrail, the hash-chained ledger (`sha256.c`), the EVT tail model (`evt.c`), the deterministic guardrail core (`guard.c`, pure, cross-checked with its Python twin) |
| `target/twigctl` | C11 | command-line client on the target; every state change is checked with `ConnectClientInfo()` |
| `target/demo` | C11 | the workloads: `ecu_thermal`, `sensorfuse`, `twigload` ([below](#the-control-laws-under-test)) |
| `target/bench/twigbench` | C11 | safe-point overhead, MsgSend round trip, 50 timed rollbacks |
| `target/sim` | C11 | `linux-sim`: an emulation of QNX message passing so the same C code runs and is tested on Linux (labelled SIMULATION everywhere) |
| `host/twig` | Python 3.10+, standard library only | TwigBench, `verify`, `why` (`kev.py`), `gate`, statistics, report, Exchange, console, agents |

Target C and host Python come to about 15 000 lines. The key mechanisms:

1. **Safe points.** Flags change only at `twig_cycle_begin()`, never in the
   middle of a cycle. When nothing changed, the cost is one atomic load.
2. **Switchback experiments on the target.** Randomised pairs of control and
   treatment blocks, timed by a QNX timer pulse. Washout cycles after each
   switch are left out of the statistics.
3. **Two-layer guardrail, no host in the loop.** A hard deterministic limit
   and a predictive early warning
   ([below](#the-guardrail-a-hard-limit-and-an-early-warning)). A rolled-back
   value is **latched** until an operator clears it.
4. **Admission control.** A spec is accepted whole or rejected with every
   reason, whoever sent it: a person, a script or an AI planner.
5. **Fail-safe.** If twigd dies or hangs, the application reverts to the safe
   defaults it declared (scenarios F and F2).
6. **Valid statistics.** Per-pair block differences: a paired t-test, an
   always-valid mSPRT p-value, and p99 latency non-inferiority.
7. **Tamper-evident evidence.** Ledger lines carry `seq` and a SHA-256 chain
   hash. Replies carry `{seq, head}`, which the host anchors, so `twig verify`
   detects edits, insertions, reordering, deletions and later truncation.
8. **Sender authorisation.** State changes are accepted only from root,
   twigd's uid or a `-G` group, checked with `ConnectClientInfo()`.

### QNX-specific technology used

| QNX facility | Where | Why |
|---|---|---|
| `name_attach()` / `name_open()` | `target/twigd/twigd.c` `main()`, `target/libtwig/twig.c` | service discovery without a config file |
| `MsgReceive()` / `MsgReply()` / `MsgError()` | `twigd.c` | one single-writer server, no locks |
| `MsgSendPulse()` with sender priority | `twig.c` `publish()` | non-blocking telemetry; the guardrail is handled at the real-time loop's priority |
| `_PULSE_CODE_DISCONNECT` | `twigd.c` `main()` | detects a client that died; aborts its experiment, reclaims its slot (scenario J) |
| `timer_create()` + `SIGEV_PULSE_INIT` | `twigd.c` `start_tick_timer()` | block boundaries and heartbeat as pulses into the same receive loop |
| `ClockCycles()` + `SYSPAGE_ENTRY(qtime)->cycles_per_sec` | `twig.c`, `target/bench/twigbench.c` | cycle-accurate per-cycle timing |
| `sched_param.sched_curpriority` | `twigd.c` `handler_prio()` | records the inherited priority in every rollback, as evidence |
| `ConnectClientInfo()` | `twigd.c` `authorized()` | kernel-reported sender credentials for state-changing commands (scenario K) |
| `TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT)` | `twig.c`, `twigd.c`, `target/include/twig/trace.h` | miss, rollback and applied markers in the kernel trace (scenario T); compiled away if the SDP lacks the names |
| `tracelogger` / `traceprinter` | scenario T script, `host/twig/kev.py` | record the kernel trace and print it for attribution |
| `ThreadCtl(_NTO_TCTL_RUNMASK)` | `target/demo/ecu_thermal.c`, `twigload.c` | CPU pinning for the demo and the interference generator |
| `pidin`, `on -u` | demo, scenario K | the real system map; run a command as another uid |
| POSIX shm, `SCHED_FIFO`, `clock_nanosleep(TIMER_ABSTIME)` | all | a deterministic periodic loop and zero-copy telemetry |

---

## The control laws under test

Each workload declares its flags once (`twig_decl_t FLAGS[]`), reads them at
the start of each cycle, and never sees a change in the middle of one. The
plants are simulated inside the process: nothing real is being controlled.

### `ecu_thermal`: battery thermal management, PID vs MPC

100 Hz, 2 ms compute budget, SCHED_FIFO priority 40 in the scenarios.
Quality metric per cycle: squared cell-temperature error plus a small
fan-energy term, `(T − T_set)² + 0.05·u²`; lower is better.

| Flag | Type | Default | What it switches |
|---|---|---|---|
| `ctl` | enum `pid` \| `mpc` | `pid` | the control law |
| `mpc_horizon` | int 4 … 2 000 000 | 32 | MPC prediction horizon; cost grows linearly with it |
| `fan_curve` | enum `eco` \| `std` \| `boost` | `std` | actuator gain 0.6 / 1.0 / 1.6 |
| `telemetry` | bool | false | an extra per-cycle statistic (cheap) |

- **PID** (in service): `u = g·(0.8·e + 0.05·∫e + 0.3·de/dt)`, integral
  clamped to ±50, output clamped to the fan duty range [0, 1].
- **MPC** (under test): tries 32 candidate fan duties, simulates the plant
  over `mpc_horizon` steps for each, and keeps the cheapest. Work is
  `32 × horizon` plant steps, so a long horizon overruns the budget by
  construction. `ecu_thermal -H PCT` measures the cost on **this** machine and
  prints the horizon that takes `PCT` % of the budget, so "overruns" means the
  same thing on a CI runner, a VM or a board.
- **Fault injection.** `-T α` makes the MPC work heavy-tailed (Pareto, shape
  α, capped at 40×), modelling data-dependent re-solves (scenario E). `-c CPU`
  pins the loop so a competing load really interferes (scenarios D and T).

### `sensorfuse`: radar range fusion, EMA vs Kalman vs particle filter

500 Hz, 1500 µs budget, SCHED_FIFO priority 50 in the demo. It estimates the
range to a lead vehicle from a noisy radar with multipath outliers. Quality
metric: squared range error (m²).

| Flag | Type | Default | What it switches |
|---|---|---|---|
| `filter` | enum `ema` \| `kalman` \| `particle` | `ema` | the estimator |
| `pf_particles` | int 64 … 400 000 | 1000 | particle count; cost grows linearly |
| `gate` | bool | false | Kalman innovation gate (outlier rejection) |
| `ema_alpha` | int ‰ 10 … 900 | 150 | EMA smoothing |
| `kf_q` | int ×10, 1 … 1000 | 40 | Kalman process noise (acceleration density) |

The demo runs **EMA vs Kalman** as a switchback A/B (the safe comparison),
then **EMA vs a particle filter sized to about 200 % of the budget** with
`sensorfuse -b 1500 -H 200` (the unsafe one, which the guardrail must reject).

| Experiment | QNX x86_64 VM | QNX aarch64le VM (emulated) | linux-sim (SIMULATION) |
|---|---|---|---|
| `ab-kalman` (EMA → Kalman, 10 pairs) | error **−65.4 %**, p = 0.0022, always-valid p = 0.0006; **BETTER_BUT_LATENCY_UNPROVEN** | −57.0 %, p = 0.029; **BETTER_BUT_LATENCY_UNPROVEN** | −50.0 %, p = 0.0043; SHIP_TREATMENT |
| `guard-pf` (EMA → particle, ~200 % of budget) | **REJECT_TREATMENT_GUARDRAIL**, rolled back in 3.68 ms, latched | **REJECT_TREATMENT_GUARDRAIL**, 4.50 ms, latched | REJECT_TREATMENT_GUARDRAIL, 2.40 ms |

"Better but latency unproven" is the honest verdict: the Kalman filter's
error is much lower, but its p99 cycle time was not shown to stay within the
non-inferiority margin on that run, so TWIG does not tell you to ship it.

### `twigload`: controlled interference

Spins for `-b` µs every `-i` ms at priority `-p`, pinned to a CPU, with
random jitter so it does not phase-lock with the loop (scenarios D and T). In
pulse mode it floods twigd with pulses from a connection that owns no client
slot (scenario G: 400 000 forged pulses, all rejected).

---

## The guardrail: a hard limit and an early warning

```mermaid
stateDiagram-v2
    [*] --> Control: experiment admitted
    Control --> Treatment: block boundary, timer pulse
    Treatment --> Control: block boundary, timer pulse
    state Treatment {
        [*] --> Warmup
        Warmup --> Steady: 12 windows without a miss
    }
    Treatment --> RolledBack: layer 1, hard limit
    Treatment --> RolledBack: layer 2, early warning
    RolledBack --> Latched: safe defaults at the next safe point, experiment aborted
    Latched --> [*]: operator runs twigctl clear
    Control --> [*]: all blocks done, verdict computed on the host
```

Each telemetry window of a non-default configuration goes through two
layers (`target/twigd/twigd.c`).

**1. Deterministic: the hard limit.** Always on; its thresholds can be set
but never below 1. It rolls back when any of these happens:
- `guard` misses in one window (default 3);
- any miss during warm-up (the first 12 windows of a new configuration);
- `miss_budget` misses in the last 64 windows (default 3);
- windows with a miss more often than `miss_rate_ppm` allows (default 1000,
  0.1 % of windows): a CUSUM rate test, so sporadic misses that never
  reach a fixed count are still caught (`rate_h_milli`, default 4500, is its
  alarm threshold; `docs/STATISTICAL_VALIDATION.md` has its error rates).

This layer is the guarantee. Step 4 of the demo and scenarios C, D, H and T
are this layer.

**2. Predictive tail-risk early warning.** Optional (`tail_risk_ppm 0`
turns it off).
- **Method.** A Gumbel extreme-value fit to the last 64 window maxima
  (`target/twigd/evt.c`). It rolls back when the lower confidence bound of
  P(next window's max > budget) exceeds 1e-3. This can be **before the first
  missed deadline**, which layer 1 cannot do.
- **Assumptions.** Window maxima are independent, identically distributed
  within a configuration, and light-tailed. The runs test, lag-1
  autocorrelation and the shape estimate ξ ≤ 0.2 reject obvious violations,
  but they are weak on short samples and prove nothing. When a check fails,
  the model **stands down**: the `tail` event records `model` and `acts`, and
  layer 1 alone protects the loop (scenario E on QNX: ξ up to 0.49, the model
  stood down, as designed).
- **Not a certified WCET bound.** The `pwcet_1e6_ns` and `pwcet_1e9_ns`
  fields are 1e-6 and 1e-9 quantiles **extrapolated** far beyond 64
  samples. They are logged for inspection and drive no decision.

**Measured in SIMULATION** (400 runs per case, Wilson 95 % CIs, both layers):

| Case | Result |
|---|---|
| Safe variant | rolled back in 0/400 runs |
| Risky variant | caught in 391/400 runs, 329 of them before any miss; layer 1 alone catches 11/400 within 300 windows |
| Borderline variant (a third of the risk threshold) | rolled back in 34/400 runs |
| Heavy tail, Pareto α = 3: **the main limitation** | caught in 206/400 runs within 300 windows |

Full tables: [docs/STATISTICAL_VALIDATION.md](docs/STATISTICAL_VALIDATION.md).

---

## Why did the deadline miss? Kernel trace (scenario T)

![CPU 0 during the missed cycle: the loop ran 1.28 ms, twigload ran 3.02 ms while the loop was ready, procnto 0.02 ms; the cycle took 4.31 ms against a 2 ms budget](docs/images/why-scenario-t.svg)

TWIG already **detects**, **rolls back** and **records**. Scenario T adds
**explain**: when a cycle misses on QNX, the kernel trace shows which threads
ran on the loop's CPU instead of the loop, at what priority and for how long,
and the explanation is tied to the ledger line by `seq` and hash.

```mermaid
flowchart LR
    subgraph QNX["On the QNX target"]
        M1["libtwig: cycle over budget<br/>USREVENT 410 'twig miss … dur_ns budget_ns'"]
        M2["twigd: rollback ledger line written<br/>USREVENT 411 'twig rollback … seq h'"]
        M3["twigd: safe variant applied<br/>USREVENT 412 'twig applied … latency_us'"]
        TL["tracelogger -w -n 0 -s 9"]
        TP["traceprinter -n"]
        M1 & M2 & M3 --> TL --> TP
    end
    subgraph HOSTW["On the host: twig why"]
        P1["parse THRUNNING / THREADY / USREVENT<br/>per-CPU run timeline"]
        P2["missed cycle = t − dur_ns … t<br/>on the CPU that wrote the marker"]
        P3["rank threads by time run<br/>while the loop was READY"]
        P4["cause: preemption · overrun · blocked · undetermined"]
        P5["join markers to ledger lines<br/>by seq + hash prefix; verify chain"]
        P1 --> P2 --> P3 --> P4
        P1 --> P5
    end
    TP -- "trace.txt" --> P1
```

On QNX 8.0 (x86_64 VM): `ecu_thermal` at priority 40 ran its MPC feature
while `twigload` ran 3 ms bursts at priority 60 on the same CPU. One cycle
took **4.31 ms** against 2 ms. The trace held 83 069 events on 2 CPUs and all
four TWIG markers. `twig why` reported:

> `pid 757785 (twigload) tid 1 prio 60 ran 3.02 ms of the 4.31 ms cycle (budget 2.00 ms) while the loop (prio 40) was ready`

An independent 20-line count over the raw `THRUNNING` lines gives the same
split (twigload 3.021 ms, ecu_thermal 1.277 ms, procnto 0.016 ms). All three
rollback markers match their ledger lines, the guardrail had the safe values
running 5.7 ms after the miss, and the ledger verifies.

**As run, the scenario said FAIL**: the parser had been written from the
documentation's one example and did not accept the real `USREVENT` line
(padded fields, then the string's 32-bit words). After the fix the same
committed files judge PASS; both verdicts are kept, and a test now pins the
real line format against the real trace. Details:
[docs/KERNEL_TRACE.md](docs/KERNEL_TRACE.md) ·
[evidence](docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/).

---

## Benchmarks from the QNX runs

All charts are drawn from the committed evidence by
[`scripts/gen_readme_charts.py`](scripts/gen_readme_charts.py): no number is
typed in by hand. Virtual-machine timings are indicative; the emulated ARM
VM's timings say nothing about ARM hardware.

![Safe-point overhead, MsgSend round trip and rollback latency on QNX x86_64 VM, QNX aarch64le emulated VM and linux-sim](docs/images/bench-platforms.svg)

| Measured by `twigbench` | QNX 8.0 x86_64 VM (KVM) | QNX 8.0 aarch64le VM (emulated) | linux-sim (SIMULATION) |
|---|---|---|---|
| Timer source | `ClockCycles()`, 3.41 GHz | `ClockCycles()`, 62.5 MHz | `CLOCK_MONOTONIC` |
| Safe-point overhead p50 / p99 (n = 200 000) | **21 ns** / 464 ns | 240 ns / 6.1 µs | 134 ns / 1.6 µs |
| MsgSend round trip p50 / p99 (n = 10 000) | **1.9 µs** / 42.8 µs | 103 µs / 342 µs | 31.6 µs / 74.7 µs |
| Timed rollbacks (first miss → safe variant running) | **50/50**, p50 1.59 ms, max 1.67 ms | 50/50, p50 2.52 ms, max 2.87 ms | 50/50, p50 0.58 ms, max 1.58 ms |
| Rollback `handler_prio` | **50 = the loop's**, on all 52 rollbacks | **50**, on all 52 | 0 (no priority inheritance) |
| `guard-pf` rollback latency | 3.68 ms | 4.50 ms | 2.40 ms |
| Ledger | ok, anchored | ok, anchored, 1 362 events | ok, anchored |

![Longest control cycle per scenario on QNX 8.0 against the 2 ms budget](docs/images/bench-scenarios-qnx.svg)

---

## Security: attacked, fuzzed, audited

The console can change what a real-time target runs, so it is treated as an attack surface of its own. A live
server is attacked the way an intruder on the network would attack it. twigd's message handling is fuzzed under
sanitizers. Every weakness found was fixed, with a regression test. None of this ran on QNX: the attacks hit the
host software (Python), and the fuzzing ran on the linux-sim build of twigd.

| Check | Result | Re-run it |
|---|---|---|
| **Attack suite**: 47 attacks on a live `twig serve` | **47 DEFENDED, 0 VULNERABLE, 0 NOT RUN** ([scorecard](docs/evidence/host/security/attack-suite.md)) | `python3 scripts/attack.py`; CI runs it on every push |
| **Fuzzing twigd** (libFuzzer, ASan + UBSan, 7 invariants checked after every step) | **3,208,276 inputs in 15 min: 0 crashes, 0 timeouts**; the campaign's 2,631 inputs reach 768 of twigd.c's 862 lines: every line but 6 outside startup, which the harness skips ([campaign](docs/evidence/sim/fuzz-twigd/)) | `make -C target PLATFORM=linux-sim fuzz`; CI fuzzes for a minute and replays the committed inputs |
| **Posture of an installation** | `twig secaudit` runs 12 to 14 checks (file modes, the signing key, the journal chain, admins, token age and expiry, four-eyes, approvals, the kill switch, lockout, TLS, exposure). Each finding comes with the command that fixes it | `cd host && python3 -m twig secaudit --host 0.0.0.0` |

| Attacks, by kind | Defended |
|---|---|
| Malformed and smuggled requests | 11 of 11 |
| Denial of service and resource exhaustion | 6 of 6 |
| Path traversal, rebinding and information leaks | 6 of 6 |
| Authentication, sessions and token guessing | 7 of 7 |
| CSRF, stored XSS and SSRF | 3 of 3 |
| Authorization: other scopes, escalation, four-eyes | 9 of 9 |
| TLS and key handling | 5 of 5 |

What the pass found, all fixed (details, tests and status labels in
[docs/ENGINEERING_FINDINGS.md](docs/ENGINEERING_FINDINGS.md), T17–T19 and H9–H21):

| Where | Found | Fixed with |
|---|---|---|
| twigd (C) | a message shorter than its own header was dispatched on what the previous message left in the receive buffer (libFuzzer, 6 executions in) | `EBADMSG` |
| twigd | an enum variant name that filled its field with no terminator passed the name check (the harness's invariant, after 75 870 executions) | each name checked against its own field |
| twigd | `abort` read an unterminated experiment id past the message and into the ledger (code review, confirmed by ASan) | a bounded copy |
| console | a policy file could weaken the policy: empty the approval list, give viewers `admin`, turn four-eyes off | a merge that can only narrow |
| console | another scope's traces were readable, and its runs could be cancelled, commented on and approved | scope checks on every run route |
| console | `Content-Length: -1` read to the end of the stream; chunked bodies were ignored; a JSON depth bomb dropped the connection; 500s carried exception text | framing checks; incident ids |
| console | slow clients and connection floods could hold every thread; token guessing was unlimited; any `Host` was served (DNS rebinding) | deadline, connection cap, lockout, `Host` allow-list |
| console | `/api/graph?depth=10**18` kept a CPU busy after the connection had closed | depth limit |
| console | `twig.db` was created readable by other local users; no TLS | 0600 files in a 0700 directory; native TLS 1.2+ (forward-secret AEAD suites only), HSTS |

Passing these shows that these attacks failed against this code, today. It does not make the software
unbreakable. The threat model and every control: [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md).

---

## Host performance, measured

Measured with [`scripts/perf.py`](scripts/perf.py) on a 4-CPU cloud VM (Intel(R) Xeon(R) Processor @ 2.30GHz, Python 3.13.18),
with the load generator on the same machine (one process per client). Each figure is the median of 3 runs of
3 s; the full results give the ranges ([host-perf.md](docs/evidence/host/perf/host-perf.md)). These are
the Python host's figures on this VM, not QNX or real-time timing.

| Request (one per connection) | 1 client | 4 clients | 16 clients |
|---|---|---|---|
| `GET /api/health`, anonymous | 1,928 req/s, p99 0.73 ms | 1,638 req/s, p99 4.88 ms | 1,620 req/s, p99 30.13 ms |
| `GET /api/me`, signed in | 1,743 req/s, p99 0.88 ms | 1,325 req/s, p99 5.04 ms | 1,392 req/s, p99 26.81 ms |
| `GET /api/me` over TLS (a handshake per request) | 606 req/s, p99 2.37 ms | 1,015 req/s, p99 6.74 ms | 853 req/s, p99 41.36 ms |

| In process | Rate |
|---|---|
| Journal append (hash-chained; each a committed SQLite transaction) | 7,481 events/s |
| Journal read back and verified | 158,489 events/s |
| twigd ledger verified (the 12 committed QNX scenario ledgers) | 264,693 lines/s |
| `twig explain` on the real QNX miss (83,474 kernel-trace lines) | 4.34 s (median of 3) |
| Sign-in token check / agent grant signed / grant checked | 124,102 / 9,415 / 78,582 per s |

Measuring found a bottleneck. `GET /api/me` read the capabilities one row at a time: 31 queries per request for
the capability list alone, each taking the store lock. With 4 clients its rate fell to 720 req/s from 1,429
with one, while the anonymous health check held steady. It now reads twice (H21). In alternating runs on the same
machine (2 runs of the old code, 2 of the new, averaged), it went from 720 to 1,282 req/s at 4 clients and from
700 to 1,345 req/s at 16, and the 16-client p99 fell from 48.9 to 28.8 ms
([the four runs](docs/evidence/host/perf/before-after-caps-fix/)).

---

## Every scenario, every run

### Scenarios A–K and T

Each scenario runs on the target and is judged only from the target's own
ledger, criterion by criterion. Full criteria and evidence:
[docs/DEMO_SCENARIOS.md](docs/DEMO_SCENARIOS.md).

| | Scenario | What it proves | QNX 8.0 (x86_64 VM) | linux-sim |
|---|---|---|---|---|
| A | Normal operation | 30 windows, 0 misses, 0 loss, 0 rollbacks; max cycle 13 µs | **PASS** | PASS |
| B | Feature enablement at a cycle boundary | the new configuration ran from the first cycle that began after the set (6.5 ms later, period 10 ms); 0 mid-cycle view changes | **PASS** | PASS |
| C | Gradual performance degradation | MPC horizon raised step by step; rolled back by the target, PID restored, re-apply refused | **PASS** | PASS |
| D | Burst interference | `twigload` at a higher priority causes a real miss under SCHED_FIFO; warm-up layer rolls back | **PASS** | PASS |
| E | Heavy-tail stress | 1 miss in 64 windows, inside the miss budget: no rollback due; the EVT model saw ξ up to 0.49 and stood down | INCONCLUSIVE | PASS |
| F | Supervisor failure (twigd killed) | SIGKILL twigd mid-experiment: the app detects it without blocking, reverts every flag to its declared default, keeps running | **PASS** | PASS |
| F2 | Supervisor hang (twigd stopped) | twigd alive but silent (SIGSTOP): its heartbeat goes stale and the app falls back to its defaults | **PASS** | PASS |
| G | IPC pressure | 400 000 forged pulses rejected, coalesced into 401 ledger lines; twigd answered 5/5 status calls during the flood | **PASS** | PASS |
| H | Automatic rollback, no host in the loop | detected in 73 µs, rollback at `handler_prio` 40, PID back 6.7 ms after the miss, 0 host commands | **PASS** | PASS |
| I | Cycle-boundary correctness | 300 flag flips, 120 safe-point changes, **0** mid-cycle view changes | **PASS** | PASS |
| J | Application exits during an experiment | twigd sees the disconnect (`_PULSE_CODE_DISCONNECT`), aborts the experiment with the reason recorded, frees the slot | **PASS** | PASS |
| K | Command authorisation by sender credentials | another uid's commands refused (`last_uid` 65534) via `ConnectClientInfo()` | INCONCLUSIVE in the full run (no uid switch); **PASS** on re-run after the fix (`on -u`) | PASS |
| T | Kernel-trace root cause of a miss | `twig why` names `twigload` (prio 60, 3.02 ms of 4.31 ms); markers match the ledger | **PASS** (re-judged; FAIL as run) | INCONCLUSIVE by design (no kernel trace) |

Totals: **QNX A–K 11 PASS, 1 INCONCLUSIVE, 0 FAIL** (counting K's re-run) and
**T PASS**; **linux-sim 12/12 PASS** in the committed run. On shared CI
runners K is INCONCLUSIVE (switching uid needs root) and D can be (no
real-time preemption); that job reports but does not gate.

### Run log: every run on QNX

| # | Run | Target | Commit | Result | Evidence |
|---|---|---|---|---|---|
| 1 | `qcc` build, x86_64 | SDP 8.0.6, `gcc_ntox86_64` 12.2.0 | `321e461` | pass, 0 warnings, after fixes Q1 (`msg_t` clashed with a QNX type) and Q2 (signed/unsigned compare) | `demo-qnx-x86_64-qemu/build.log` |
| 2 | Demo evidence package | QNX 8.0.0 x86_64, QEMU/KVM, 2 vCPU, 1 GB | `321e461` | all checks pass: `handler_prio` 50 on all 52 rollbacks; `guard-pf` rejected and latched; ledger ok and anchored | [`demo-qnx-x86_64-qemu/`](docs/evidence/qnx/demo-qnx-x86_64-qemu/) |
| 3 | `scripts/judge.sh` scorecard | same VM | `321e461` | **15 PASS, 0 FAIL, 0 BLOCKED** (browser row skipped) | [`scorecard/`](docs/evidence/qnx/scorecard/) |
| 4 | Scenarios A–K | same VM | `a017b5e` | 10 PASS, 2 INCONCLUSIVE (E, K); 12/12 ledgers re-verified | [`twigbench-qnx-x86_64-qemu/`](docs/evidence/qnx/twigbench-qnx-x86_64-qemu/) |
| 5 | Scenario K re-run | same VM | `d03a994` | **PASS**: another uid refused | [`…-K-rerun/`](docs/evidence/qnx/twigbench-qnx-x86_64-qemu-K-rerun/) |
| 6 | `qcc` build, aarch64le | SDP 8.0.6, `gcc_ntoaarch64le` 12.2.0 | `5fb819a` | pass, 0 warnings, no source changes | `demo-qnx-aarch64le-qemu/build.log` |
| 7 | Demo evidence package | QNX 8.0.0 aarch64le, QEMU `virt`, emulated Cortex-A57 (TCG), 2 CPUs, 1 GB | `5fb819a` | all checks pass: `handler_prio` 50 on all 52 rollbacks; ledger ok and anchored, 1 362 events | [`demo-qnx-aarch64le-qemu/`](docs/evidence/qnx/demo-qnx-aarch64le-qemu/) |
| 8 | `scripts/judge.sh` scorecard | the ARM VM | `5fb819a` | **15 PASS, 0 FAIL, 0 BLOCKED** (browser row skipped) | [`scorecard-aarch64le/`](docs/evidence/qnx/scorecard-aarch64le/) |
| 9 | Scenario T, kernel trace | the x86_64 VM | `82e532d` | FAIL as run (parser), **PASS** re-judged on the same files | [`twigbench-qnx-x86_64-qemu-T/`](docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/) |

Every QNX run's `uname.txt` reads `QNX noname 8.0.0 2026/10/30 … x86pc x86_64`
or `… QEMU_virt aarch64le`, and twigd itself writes `platform: qnx` into every
ledger, so a QNX run cannot be mistaken for a simulation, or the other way
round. In the committed text logs the author's home directory is replaced by
`$HOME`; the ledgers are byte-for-byte as fetched. The result log with every
detail: [docs/QNX_TARGET_VERIFICATION.md](docs/QNX_TARGET_VERIFICATION.md).

### Checks that run on every push (CI, no QNX needed)

| CI job | What it checks |
|---|---|
| `target-linux-sim` (gcc, clang) | target C builds with `-Werror`; unit and EVT golden-vector tests; again under ASan/UBSan; the committed fuzz corpus replayed through twigd under ASan/UBSan |
| `fuzz` | libFuzzer on twigd's message dispatcher for a minute, ASan + UBSan, from the committed corpus; a finding fails the job |
| `guard` | repository guardrails: no HTML sinks in the console, same-origin assets only, a stdlib-only host core, no model weights or secrets, the AGENTS.md budget, a current repo map |
| `host` | the 367 host tests, with resource warnings as errors; among them the live attack suite (47 attacks on a running server); the Exchange walkthrough; the benchmark script, briefly |
| `twigbench-linux-sim` | scenarios A–K on linux-sim |
| `gate` | `twig gate` through the local GitHub Action: a guarded run passes; the **committed QNX evidence** passes `--require-platform qnx`; the linux-sim evidence **fails** it (exit 1) |
| `exchange-ui` | the console and Exchange in headless Chromium |
| `judge` | `scripts/judge.sh` from clean, and the Docker image's scorecard |

---

## How we brought it up on QNX: software, packages, process

```mermaid
flowchart TD
    A["myQNX account with a QNX SDP 8.0 licence"] --> B["QNX Software Center<br/>install QNX SDP 8.0.6 to ~/qnx800"]
    B --> C["QSC → Available → filter 'Virtualization Drivers'<br/>+ com.qnx.qnx800.target.qemuvirt"]
    W["Windows + WSL2<br/>Ubuntu 24.04"] --> D["apt: build-essential git python3 python3-pytest<br/>openssh-client qemu-system-x86 qemu-utils<br/>bridge-utils net-tools qemu-system-arm"]
    C --> E["source ~/qnx800/qnxsdp-env.sh<br/>make -C target ARCH=x86_64 / aarch64le"]
    D --> E
    E --> F["mkqnximage --type=qemu --arch=…<br/>--ssh-ident=~/.ssh/id_ed25519.pub --run"]
    F --> G["QNX 8.0 boots in QEMU<br/>x86_64 on KVM · aarch64le emulated"]
    G --> H["QNX console: ifconfig vtnet0 172.31.1.2<br/>host bridge br0 = 172.31.1.1/24"]
    H --> I["ssh -o BatchMode=yes root@172.31.1.2 true"]
    I --> J1["TARGET=root@… scripts/evidence.sh<br/>demo + evidence package"]
    I --> J2["twig bench run all / T<br/>scenarios A–K, T"]
    I --> J3["TARGET=root@… scripts/judge.sh<br/>scorecard"]
    J1 & J2 & J3 --> K["fetched back to the host:<br/>twig verify · bench report · twig why · twig gate"]
    K --> L["redact $HOME in text logs<br/>commit to docs/evidence/qnx/"]
```

### Software used

| Layer | What | Version, detail |
|---|---|---|
| Host OS | Windows with **WSL2** | WSL2 kernel 6.6.87.2-microsoft-standard |
| Linux | **Ubuntu 24.04 LTS** in WSL (`wsl -d Ubuntu-24.04`) | glibc 2.39; the default "Ubuntu" distro did not have the SDP |
| QNX installer | **QNX Software Center** (QSC) | installs the SDP and its optional packages |
| QNX SDK | **QNX SDP 8.0.6**, installed at `~/qnx800` | `qcc` with `gcc_ntox86_64` and `gcc_ntoaarch64le` 12.2.0 |
| Target OS | **QNX 8.0.0** (`2026/10/30` build), `procnto-smp-instr` | images made by `mkqnximage`, which ships with SDP 8.0 |
| Virtual machines | **QEMU**: `qemu-system-x86_64` with KVM; `qemu-system-aarch64`, `virt` board, Cortex-A57, TCG (no KVM) | 2 vCPUs, 1 GB each |
| Kernel tracing | `tracelogger` (on the image at `/system/bin/tracelogger`), `traceprinter` (SDP `target/qnx/x86_64/usr/bin/`) | scenario T |
| Host tooling | Python 3.10+ (standard library only), `pytest`, OpenSSH | TwigBench, `twig why`, `twig gate`, tests |

### QNX Software Center packages installed

The x86_64 VM needed only the base SDP 8.0.6. The ARM VM needed more. In QSC
these are on the **Available** tab; filtering by "virtio" finds nothing, so
filter by **"Virtualization Drivers"**.

| Package | Why |
|---|---|
| `com.qnx.qnx800.target.qemuvirt` | `startup-qemu-virt`: boots QNX on QEMU's `virt` ARM board |
| `com.qnx.qnx800.target.driver.virtio.devb` | `devb-virtio`: without it the ARM image boots but cannot mount `/dev/hd0` |
| `com.qnx.qnx800.target.driver.virtio` | the virtio driver set ("QNX SDP 8.0 Virtualization Drivers") |
| `com.qnx.qnx800.target.driver.virtio.startup` | installed with that group |
| `com.qnx.qnx800.target.driver.virtio.devc` | installed with that group |
| `com.qnx.qnx800.target.hypervisor.libhyp` | installed with that group |

### Ubuntu packages installed

| Packages | For |
|---|---|
| `build-essential git python3 python3-pytest openssh-client` | build the linux-sim target code, run the host tools and tests, reach the VM |
| `qemu-system-x86 qemu-utils bridge-utils net-tools` | run the x86_64 VM under KVM, its disk image, the `br0` bridge |
| `qemu-system-arm` | `qemu-system-aarch64` for the ARM VM |

### The steps, one at a time

```bash
source ~/qnx800/qnxsdp-env.sh
```

```bash
make -C target ARCH=x86_64
```

```bash
mkdir -p ~/qnxvm && cd ~/qnxvm && mkqnximage --type=qemu --arch=x86_64 --ssh-ident=$HOME/.ssh/id_ed25519.pub --run
```

On the QNX console, after every boot (there was no DHCP server on the bridge,
so the VM fell back to 169.254.x.x; `ifconfig` printing nothing means it
worked):

```bash
ifconfig vtnet0 172.31.1.2 netmask 255.255.255.0
```

Back on the host:

```bash
ssh -o BatchMode=yes root@172.31.1.2 true
```

```bash
TARGET=root@172.31.1.2 ARCH=x86_64 scripts/evidence.sh
```

```bash
cd host && python3 -m twig bench run all --target root@172.31.1.2 --arch x86_64
```

```bash
cd host && python3 -m twig bench run T --target root@172.31.1.2 --arch x86_64
```

```bash
TARGET=root@172.31.1.2 scripts/judge.sh
```

For ARM, the same with `--arch=aarch64le` in `~/qnxvm-arm` and
`ARCH=aarch64le`. Switching between the two VMs on one address needs
`ssh-keygen -R 172.31.1.2`. Stop a VM with `pkill -f qemu-system-x86_64` (or
`qemu-system-aarch64`).

### What went wrong on the way, and the fix

| Problem | Fix |
|---|---|
| First `qcc` build: `msg_t` clashed with QNX's own type; a signed/unsigned compare | renamed; fixed the compare (findings Q1, Q2 in [ENGINEERING_FINDINGS.md](docs/ENGINEERING_FINDINGS.md)) |
| VM got 169.254.x.x, no DHCP on `br0` | static address on the QNX console, as above |
| `~/qnx800` "not found" | the wrong WSL distro: use `wsl -d Ubuntu-24.04` |
| ARM image booted but could not mount `/dev/hd0`: `devb-virtio` missing | installed `driver.virtio.devb` (with `target.qemuvirt` for `startup-qemu-virt`) from QSC; rebuilt the image in a clean directory |
| Scenario K could not switch uid on QNX (it only knew Linux's `setpriv`) | use `on -u` on QNX; re-run passed (finding recorded) |
| `summary.md` recorded the compiler as the first line of `qcc -V` | fixed (finding Q4); the build log has the real compiler |
| Scenario T: the parser did not accept the real `USREVENT` line | parser fixed and pinned by a test on the real trace; both verdicts committed |
| Trace markers might not exist in another SDP | they compile away (`TWIG_HAVE_KTRACE` 0) instead of breaking the build |

---

## Judge it yourself: three ways in

```mermaid
flowchart LR
    EV["evidence dir<br/>events.jsonl · twigbench.json · uname · provenance"] --> V["twig verify<br/>SHA-256 chain + anchored head"]
    V --> P["platform read from the ledger<br/>qnx or linux-sim"]
    P --> R["verdicts recomputed<br/>from the ledger"]
    R --> S1["judge.sh → SCORECARD.md<br/>PASS / FAIL / SKIPPED / BLOCKED"]
    R --> S2["twig gate → exit 0/1/2<br/>SARIF · JUnit"]
    R --> S3["Exchange capsule<br/>digest · chain · recomputed verdict"]
    V -. "edit one number" .-> X["verify ok=False:<br/>hash mismatch, detected"]
```

| | Command | What you get |
|---|---|---|
| **1. The scorecard** (about 2 min, Linux with gcc and Python 3.10+) | `scripts/judge.sh` | Builds the target code from clean with `-Werror`, runs the C tests and the host suite, produces the evidence package, re-verifies its hash-chained ledger, **edits one number in a copy to show the edit is detected**, reads the guardrail's rollbacks and verdicts, tries three capsule forgeries, and drives the console in a headless browser if Playwright is installed. Writes `results/judge/SCORECARD.md`: each claim PASS, FAIL, SKIPPED or BLOCKED, next to the file that proves it. With `TARGET=root@<qnx-ip>` and the SDP sourced, it builds with `qcc` and runs on the QNX target. |
| **2. The live console** (1 min) | `scripts/console-demo.sh` | Opens <http://localhost:8765/> against one simulated target, prints three sign-in tokens (approver, operator, viewer), and leaves **a real experiment the AI planned waiting for your approval**. Nothing is approved for you. |
| **3. Any OS, with Docker** | `docker build -t twig .`<br>`docker run --rm twig`<br>`docker run --rm -it -p 127.0.0.1:8765:8765 twig console` | The same scorecard and console on Windows, macOS or Linux. Add `-v "$PWD/results:/twig/results"` to keep the scorecard. |

The committed scorecard from the QNX x86_64 VM
([`docs/evidence/qnx/scorecard/SCORECARD.md`](docs/evidence/qnx/scorecard/SCORECARD.md)),
abridged:

```
✔ PASS    Target builds with -Werror (twigd, twigctl, sensorfuse, twigbench)
✔ PASS    C unit tests and EVT golden vectors pass
✔ PASS    Evidence package is produced (qnx)
✔ PASS    The target's ledger is an intact hash chain, ending at the head twigd reported
           1875 events, 1 chain, anchored=True
✔ PASS    Editing one number in the ledger is detected
           line 938: t 1117252746145 -> 1117252746146: verify ok=False (hash mismatch)
✔ PASS    On-target rollback: the guardrail puts the safe variant back every time
           50/50 rollbacks succeeded, 0 failed
✔ PASS    A treatment that blows the deadline is rejected by the guardrail, not by an agent
           guard-pf verdict: REJECT_TREATMENT_GUARDRAIL
✔ PASS    The tripped treatment stays latched: the target refuses to run it again
✔ PASS    The package says where it ran
           provenance.txt: platform=qnx
✔ PASS    Forgeries are refused: edited verdict, resealed digest, simulation relabelled as QNX
✔ PASS    The same demo, built with qcc, runs on a QNX 8.0 target
15 PASS · 0 FAIL · 1 SKIPPED (browser) · 0 BLOCKED
```

On a Linux machine without QNX the same command runs everything on linux-sim
and the QNX row reads BLOCKED: it turns PASS only when the evidence package
says `platform=qnx`.

### For judges: where to look

| | |
|---|---|
| **Category** | **Developer Tooling & Host Tools** (primary). Bonus target: **Best Use of QNX-Specific Technologies**. |
| **What is shown on QNX** | Built with `qcc` (0 warnings) for x86_64 and aarch64le, run on **QNX 8.0 virtual machines**: the unsafe treatment is rejected by the target's guardrail and latched, 50/50 timed rollbacks succeed, every rollback runs at the application's own priority through pulse priority inheritance (50 in the demo, 40 in scenario H), timing comes from `ClockCycles()`, the ledgers verify, scenarios A–K give 11 PASS, 0 FAIL, 1 INCONCLUSIVE, and the kernel trace names the cause of a miss (T). [`docs/evidence/qnx/`](docs/evidence/qnx/) |
| **What is shown in the simulation** | In the Linux simulation build the full demo runs end to end, the scenarios pass 12/12 on linux-sim, the host has 367 tests, and CI is green. |
| **What is not shown** | QNX on **hardware**: the timings are a VM's, and the ARM ones are emulated. A real GitHub Gist publish: that transport is tested against a mock only. |
| **Committed QNX runs** | [`docs/evidence/qnx/`](docs/evidence/qnx/): the packages fetched back from QNX 8.0, their scorecards, scenarios A–K and T |
| **Committed rehearsal** | [`docs/evidence/sim/demo-linux-sim/`](docs/evidence/sim/demo-linux-sim/), every file, labelled SIMULATION |
| **Each claim with its evidence** | [docs/HACKATHON_EVIDENCE.md](docs/HACKATHON_EVIDENCE.md) |

<table><tr>
<td width="50%"><a href="docs/SCREENSHOTS.md"><img src="docs/screenshots/02-landing-loop.jpg" alt="The public landing page walking through the experiment procedure in swimlanes: agents, a person, the target and the statistics"></a></td>
<td width="50%"><a href="docs/SCREENSHOTS.md"><img src="docs/screenshots/06-experiment-awaits-approval.jpg" alt="An experiment the planner proposed, stopped at the approval step: nothing touches the target until a person approves"></a></td>
</tr><tr>
<td><sub>The landing page reads the engine's real procedures and shows, step by step, who holds control.</sub></td>
<td><sub>Inside the console: the AI proposed an experiment; nothing reaches the target until a person approves. (Simulated target.)</sub></td>
</tr></table>

### Try it without QNX (Linux, about 5 minutes)

Needs gcc or clang and Python 3.10 or newer, with no other dependencies.

```bash
scripts/evidence.sh
```

This runs the full demo and evidence package, as SIMULATION. For the rest:
- `make -C target PLATFORM=linux-sim check` runs the C unit tests;
- `python3 -m pytest -q host/tests` runs the 367 host tests;
- `python3 scripts/attack.py --no-write` attacks a live console 47 ways and
  prints what held (under 10 seconds: 6.5 s on a 4-CPU VM);
- `make -C target PLATFORM=linux-sim fuzz-replay` replays the fuzz corpus
  through twigd under ASan/UBSan;
- `cd host && python3 -m twig bench run all --platform linux-sim` runs
  scenarios A–K;
- `scripts/exchange-demo.sh` runs the TWIG Exchange walkthrough (about a
  minute).

Every result says `platform: "linux-sim"`. The simulation has no priority
inheritance, so its timings say nothing about QNX.

### The evidence package

`TARGET=root@<ip> ARCH=x86_64 scripts/evidence.sh` writes
`results/evidence-qnx-<stamp>/`:

| File | What it proves |
|---|---|
| `build.log` | the `qcc` build (`-Wall -Wextra -Wformat=2`) |
| `uname.txt`, `pidin-info.txt` | the system it ran on |
| `twigbench.json` | safe-point overhead, MsgSend round trip, 50 timed on-target rollbacks |
| `events.jsonl` | twigd's hash-chained ledger of the whole demo |
| `ledger.json` | `twig verify` result, plus a check that the head twigd reported is in the file with the same hash |
| `report.md`, `report.html` | per-experiment verdicts, p-values, latency, rollbacks; a per-application breakdown |
| `provenance.txt` | platform, git commit, modified-file count, build command, compiler, SHA-256 of every binary, run id |
| `console.txt`, `calibration.jsonl`, `final_status.json` | everything the demo printed; the particle-filter sizing; twigd's last reply |

With no `TARGET` set, the same script runs the Linux simulation and
`provenance.txt` carries `NOTE=SIMULATION`. The video script follows the
demo's steps: [docs/demo-script.md](docs/demo-script.md).

---

## TwigBench, `twig why` and `twig gate`: the developer tools

Run from `host/` as `python3 -m twig ...`, or install the host tools (standard
library only, Python 3.10+) with `pip install .` from the repository root and
run `twig ...` anywhere; TwigBench (`twig bench`) still needs a checkout,
because it builds `target/`. Changes are listed in [CHANGELOG.md](CHANGELOG.md);
to report a vulnerability, see [SECURITY.md](SECURITY.md).

| Command | What it does |
|---|---|
| `twig bench doctor --target root@<ip>` | checks the toolchain, ssh, the target and its trace tools before a run |
| `twig bench build --platform qnx --arch x86_64` | builds the target binaries with `qcc` and records provenance |
| `twig bench run all --target root@<ip>` | copies the binaries, runs scenarios A–K on the target, fetches raw evidence with provenance |
| `twig bench run T --target root@<ip>` | records a QNX kernel trace around a miss and explains it |
| `twig bench run all --platform linux-sim` | the same, locally, on the simulation |
| `twig bench report DIR` / `compare A B` | PASS / FAIL / INCONCLUSIVE per criterion, read only from the target's ledger; a QNX vs simulation diff |
| `twig why trace.txt --events events.jsonl --names pids.txt` | kernel-trace attribution of every miss, joined to the ledger ([docs/KERNEL_TRACE.md](docs/KERNEL_TRACE.md)); `--chrome-trace t.json` exports the timeline for Perfetto |
| `twig gate DIR --require-platform qnx --sarif gate.sarif` | CI gate: re-verify, read the platform from the ledger, recompute verdicts, apply a policy; exit 0 / 1 / 2, SARIF and JUnit; also a GitHub Action in [`action.yml`](action.yml) ([docs/CI_GATE.md](docs/CI_GATE.md)) |
| `twig verify events.jsonl --device D` | hash-chain and anchor check |
| `twig sig verify events.jsonl --allowed-signers F` | checks an `ssh-keygen -Y sign` signature, standard library only; `twig gate` does the same for ledgers (TG013) |
| `twig_analyze.py events.jsonl --follow` | a live verdict with an always-valid p-value |
| `twig_analyze.py events.jsonl --markdown --plan-effect 5` | confidence intervals, effect size, the smallest effect the run could detect, and the pairs a 5 % effect needs |
| `twig report events.jsonl -o report.html` | a self-contained HTML report |

---

## TWIG Exchange: share an experiment with its evidence

An experiment leaves the machine as a **capsule**: one JSON file that carries
a *selectively disclosed slice* of the hash-chained ledger twigd wrote (about
50 of 5 000 lines in the demo; raw telemetry left out by default). The
recipient's installation checks it, and someone else's result never becomes
local evidence.

| Checks | How | Refuses |
|---|---|---|
| the file is unchanged | SHA-256 over canonical JSON; the capsule id derives from it | any edit after sealing |
| the evidence is consistent | recomputes the hash chain from its root to the head, with sequence numbers | an edited, dropped or reordered ledger line |
| the verdict follows from it | re-runs the same statistics on the disclosed events | a rewritten verdict, even with the digest resealed |
| where it ran | reads `qnx` or `linux-sim` from the ledger itself | a simulation relabelled as QNX |
| one history per ledger | indexes disclosed lines by position | two conflicting capsules cut from one ledger |

```mermaid
flowchart LR
    I["IMPORTED"] --> N["INSPECTED"] --> C["COMPATIBILITY_CHECKED"] --> R["REPRODUCED<br/>an ordinary run: human approver,<br/>own admission control, own guardrail"] --> L["LOCALLY_VALIDATED"]
```

Nothing in a capsule is ever executed: nothing starts, changes a flag, clears
a latch or deploys on its own. A capsule shows that its evidence is
*consistent*, not who produced it; a detached `ssh-keygen -Y sign` signature
checked with `twig sig verify` (namespace `twig-capsule`) can show that, but
import does not check one yet. Transports: a file,
always; a GitHub Gist link (tested against a mock of GitHub's API only). A
voice or typed assistant in English, Hindi and Tamil drives it; anything
consequential is previewed and runs only after the same person says yes.

```bash
scripts/exchange-demo.sh
```

```
3. anyone: verify it without importing (digest, hash chain, verdict recomputed from the evidence)
  ok=True  integrity=ok  chain=verified  recomputed=match  ran on=linux_sim
5. three forgeries, all refused
  REFUSED (verdict edited): integrity digest does not match the content ...
  REFUSED (verdict edited AND digest resealed): statistical_result.verdict disagrees with a
          recomputation from the evidence (claimed KEEP_CONTROL, recomputed SHIP_TREATMENT)
  REFUSED (simulation relabelled as QNX): capsule says source 'qnx_target' but its ledger says 'linux_sim'
```

| | |
|---|---|
| Capsules, import, trust lifecycle, reproduction, assistant | **verified on host**: 115 tests, using linux-sim evidence and simulated targets |
| Console | **browser-checked** in headless Chromium (`scripts/ui-exchange-check.sh`, CI job `exchange-ui`); speech input in that check is scripted |
| GitHub Gist transport | tested against a **mock** of GitHub's API only; nothing has been published to GitHub |
| A capsule from a QNX target | **not yet made**: the QNX evidence exists, no capsule has been cut from it |

Capsule format, trust model, threat model and limits:
[docs/EXCHANGE.md](docs/EXCHANGE.md). The console (`python3 -m twig serve`:
landing page, sign-in, dashboard, Cast of every character the journal
recorded, command palette, high-contrast mode) is shown in
[docs/SCREENSHOTS.md](docs/SCREENSHOTS.md).

### Supporting capabilities

These run on the host and **only propose**. Each target's twigd still
validates every change.

- **MCP server.** Agents and IDEs can read targets. Writes are opt-in and
  still pass twigd's admission control; latch release and rollout are never
  offered to an agent.
- **Knowledge graph and experiment memory.** Verdicts with provenance,
  cited to the ledger head they came from.
- **LLM planner and grounded QNX Q&A** (Sarvam), voice in English, Hindi and
  Tamil (browser speech), and **multi-agent durable workflows** with human
  approvals.
- **Fleet tools.** AI-SRE incident reports, flag debt, and gated rollout
  with automatic revert.

These are tested against a simulated twigd (`host/twig/sim.py`). The live
Sarvam and Flagsmith paths were not re-checked in the latest pass. Commands:
[docs/HOST_TOOLS.md](docs/HOST_TOOLS.md). Design:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## The console: ask, approve, see

`scripts/console-demo.sh` serves it at <http://localhost:8765/> against a simulated target. The server
composes every view from a fixed catalogue of components, and the browser builds it as text, never as
HTML. Every figure comes from the server's journal, store or the target's ledger.

| Where | What a person sees |
|---|---|
| A run | Its state, a progress bar with one segment per step, how many steps are done and what is waiting. Replay in Cast; Cancel run asks for a second press. |
| An approval | What the agent wants to do, in words. For an experiment, the flag with its control and treatment. The request's fields as a readable grid, with the exact JSON one click away. Approve or Reject, with an optional reason. Nothing reaches the target until a person approves, and the target can still refuse. |
| A verdict | The outcome in plain words (for example *Ship the treatment*), what decided it, and the readouts behind it: Δ metric, paired-t and always-valid p-values, paired blocks, guardrail trips. |
| Approvals | Everything waiting for a person, oldest first, with the step, the run and how long it has waited. |
| Discussion | Notes that stay with the run; Ctrl/⌘ + Enter sends. |
| Activity | Journal events as they happen, marked by kind: waiting on a person, failed, reached the target, finished. |
| Sign-in | The token can be shown to check a paste, and is masked again when it is sent. |

Each view has its own address (`/console#/approvals`, `/console#/run/<id>`), so a refresh or a bookmark
returns to it. While a view loads, its outline shows instead of an empty card. The Contrast button
switches to high contrast, the system's reduced-motion setting stops every animation, and the layout works
on a phone. Every view, as screenshots: [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md).

---

## Status, stated plainly

| Item | Status |
|---|---|
| Target C builds `-Werror` with gcc and clang; tests pass under ASan/UBSan | **verified on host** (CI) |
| Target C builds with `qcc` | **verified on QNX SDP 8.0.6** for x86_64 and aarch64le (0 warnings each) |
| Demo and evidence package | **verified on QNX 8.0 virtual machines**, x86_64 (QEMU/KVM) and aarch64le (emulated ARM) ([`docs/evidence/qnx/`](docs/evidence/qnx/)), not on hardware; also verified on linux-sim |
| Scorecard (`scripts/judge.sh`) on QNX | **15 PASS, 0 FAIL, 0 BLOCKED** on both VMs (browser row skipped) |
| Scenarios A–K | **on QNX 8.0 (VM): 11 PASS, 0 FAIL, 1 INCONCLUSIVE** (E: the heavy tail stayed inside the miss budget; K passed on re-run after the fix). **12/12 PASS on linux-sim** in the committed run |
| Scenario T (kernel-trace root cause) | **on QNX 8.0 (VM): PASS**, re-judged on the host after a parser fix (FAIL as run); confirmed by an independent count. Not run on aarch64le or hardware. INCONCLUSIVE on linux-sim by design |
| Guardrail and analyser statistics | validated by Monte-Carlo against ground truth (SIMULATION) |
| Host tests | 367/367 pass (252 core tests, including 38 for security, 10 for the CI gate, 16 for the kernel-trace parser, 13 for the `.kev` reader, 5 for the Cast, 2 for the pages and 1 that keeps these counts true, plus 115 Exchange tests), with resource warnings as errors |
| Console security | **verified on host**: 47 attacks on a live server, 47 DEFENDED, 0 VULNERABLE; the 12 weaknesses the pass found (H9–H20 in ENGINEERING_FINDINGS) fixed, each with a regression test. Not a claim that it cannot be broken |
| twigd memory safety | **fuzzed on linux-sim** (libFuzzer, ASan + UBSan): 3 bugs found and fixed, then 3 208 276 inputs with 0 crashes. Not fuzzed on QNX |
| CI gate and GitHub Action | **verified in CI**: committed QNX evidence passes `--require-platform qnx`, linux-sim evidence fails it. Upload of the SARIF to GitHub code scanning not tested |
| TWIG Exchange | **verified on host** with linux-sim evidence; browser-checked; Gist transport against a mock only |
| Live Sarvam and Flagsmith | not re-checked in the latest pass |
| QNX on hardware (e.g. Raspberry Pi 4) | **not done** |
| Video | not recorded yet |

Every defect found and fixed is listed with a status label in
[docs/ENGINEERING_FINDINGS.md](docs/ENGINEERING_FINDINGS.md).

### Repository map

```
target/            C11, builds with qcc (QNX) or for linux-sim
  include/twig/    public API: twig.h, trace.h (kernel-trace markers)
  libtwig/         client library linked into the real-time app
  twigd/           supervisor: guardrail core (guard.c), ledger (sha256.c), EVT model (evt.c)
  twigctl/         command-line client
  demo/            ecu_thermal, sensorfuse, twigload
  bench/           twigbench
  fuzz/            libFuzzer harness for twigd's dispatcher, its corpus and replayer
  sim/             linux-sim: emulation of QNX message passing (SIMULATION)
host/twig/         Python: TwigBench, verify, why (kev.py), gate, stats, Exchange, console,
                   Flight Deck replays, workbench tools, voice agent
host/tests/        the 367 host tests
scripts/           evidence.sh, judge.sh, demo.sh, ci-gate.sh, gen_readme_charts.py, attack.py, perf.py, …
docs/evidence/qnx/ every run fetched back from QNX 8.0, as committed evidence
docs/evidence/sim/ the linux-sim rehearsal, Monte-Carlo studies and the twigd fuzz campaign
docs/evidence/host/ the attack suite's scorecard and the host benchmarks (this machine, not QNX)
action.yml         the twig gate GitHub Action
```

## How this was built

This project was built with AI-assisted development. The author directed
the work: they set the requirements, priorities, category strategy and
acceptance criteria, and reviewed the results. The code, tests and
documents were written in Claude Code (Anthropic's coding agent) sessions,
and every commit in this repository is attributed to Claude. The author set
up the QNX side by hand: the QNX licence and Software Center, the SDP and
packages, the WSL2 host and the virtual machines, and ran every QNX run in
the logs above on their own machine.

The git history has not been rewritten. The evidence files record the exact
commit they came from.

<!-- AUTHOR: add here, in your own words, the technical decisions you made
     yourself and what you would defend in a Q&A. Do not let anyone else
     write this part for you. -->

## Documents

| Document | For |
|---|---|
| [docs/HACKATHON_EVIDENCE.md](docs/HACKATHON_EVIDENCE.md) | each claim, with its evidence and what is not claimed |
| [docs/QNX_TARGET_VERIFICATION.md](docs/QNX_TARGET_VERIFICATION.md) | the QNX checklist and its result log |
| [docs/KERNEL_TRACE.md](docs/KERNEL_TRACE.md) | scenario T: markers, capture, attribution, what was settled |
| [docs/CI_GATE.md](docs/CI_GATE.md) | `twig gate` and the GitHub Action |
| [docs/DEMO_SCENARIOS.md](docs/DEMO_SCENARIOS.md) | scenarios A–K and T, QNX and linux-sim results |
| [docs/codelab.md](docs/codelab.md) | tutorial: add guarded experiments to your own QNX loop |
| [docs/STATISTICAL_VALIDATION.md](docs/STATISTICAL_VALIDATION.md) | guardrail and analyser validation, with assumptions |
| [docs/ENGINEERING_FINDINGS.md](docs/ENGINEERING_FINDINGS.md) | defects found, fixes, status labels |
| [docs/TEST_MATRIX.md](docs/TEST_MATRIX.md) | what each test proves, and what it does not |
| [docs/EXCHANGE.md](docs/EXCHANGE.md) | TWIG Exchange: capsule format, trust model, threat model |
| [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) | threat model, every control with its status, and how each is checked |
| [docs/evidence/host/security/attack-suite.md](docs/evidence/host/security/attack-suite.md), [docs/evidence/sim/fuzz-twigd/](docs/evidence/sim/fuzz-twigd/) | the attack suite's latest scorecard; the twigd fuzz campaign |
| [docs/evidence/host/perf/host-perf.md](docs/evidence/host/perf/host-perf.md) | host benchmarks: HTTP, journal, ledger, explain, tokens |
| [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md) | every console dashboard |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/HOST_TOOLS.md](docs/HOST_TOOLS.md) | design and repository map; host tool reference |
| [docs/demo-script.md](docs/demo-script.md) | the video script |
| [docs/DEVPOST_SUBMISSION.md](docs/DEVPOST_SUBMISSION.md) | draft text for the Devpost form |

## Licence

Apache-2.0.
