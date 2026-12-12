# Devpost submission text (draft)

Text to paste into the QNX Global Hackathon form on Devpost. Every claim
here is one the README and [HACKATHON_EVIDENCE.md](HACKATHON_EVIDENCE.md)
back with a committed file. Read it through and change anything you would
not say yourself before you paste it. The lines marked **(yours)** are
yours to write or confirm.

## Project name

QNX-Twig

## Elevator pitch (under 200 characters)

Live, guarded A/B experiments inside hard real-time QNX 8.0 control loops:
the target rolls a bad change back by itself, and a kernel trace says why it
missed.

## Category

Developer Tooling & Host Tools. **(yours: pick it on the form; if you also
enter Best Codelab/Tutorial, add the codelab link below)**

## Links

| Field | Value |
|---|---|
| Repository | https://github.com/victrvondoom/QNX-TWIG (must be **public** before you submit) |
| Demo video | **(yours: the public YouTube link, under 3 minutes)** |
| Codelab, if you enter Best Codelab/Tutorial | https://github.com/victrvondoom/QNX-TWIG/blob/main/docs/codelab.md |

## About the project

### What it does

QNX-Twig lets an engineer try a new control law inside a running hard
real-time loop on QNX 8.0 without risking the loop. The application declares
its own feature flags and safe values. `twigd`, a single-threaded QNX
message-passing server, switches variants only between two control cycles,
in randomised paired blocks, and judges the result with statistics.

If a treatment blows its deadline, the QNX target puts the safe variant back
on its own, with no host, network or AI in the loop, and the rollback runs at
the loop's own priority through pulse priority inheritance. The bad value
stays latched until an operator clears it. A QNX kernel trace, with Twig's
markers inserted into it, names the thread that caused the miss, and every
step is written to a hash-chained ledger that anyone can re-verify.

On top of that sit host tools for developers: `twigbench` scenarios A–K and
T, `twig why` and `twig explain` (why a deadline was missed, from the kernel
trace), `twig gate` for CI with SARIF and JUnit output, a binary `.kev` trace
reader with a Perfetto timeline export, and a web console where an AI may
propose an experiment but a person approves it and the target's guardrail
decides.

> AI proposes. The QNX target decides. Statistics judge.

### Where the QNX connection is

- **Target code built with `qcc`** (QNX SDP 8.0.6, `gcc_ntox86_64` and
  `gcc_ntoaarch64le` 12.2.0), 0 warnings for both architectures.
- **Run on QNX 8.0 virtual machines**: x86_64 under QEMU/KVM and aarch64le
  under QEMU `virt` (emulated Cortex-A57), both made with `mkqnximage`. Not a
  hardware board.
- **QNX facilities used**: `name_attach`/`name_open`, `MsgReceive`/`MsgReply`,
  `MsgSendPulse` with sender priority (priority inheritance for the
  rollback), `_PULSE_CODE_DISCONNECT`, timer pulses, `ClockCycles`,
  `ConnectClientInfo` for kernel-reported sender credentials, `TraceEvent`
  user events in the kernel trace, `tracelogger`/`traceprinter`, `ThreadCtl`
  run masks, `SCHED_FIFO` and `clock_nanosleep(TIMER_ABSTIME)`.
- **Where to look**: `target/twigd/twigd.c`, `target/libtwig/twig.c`,
  `host/twig/kev.py`, `host/twig/kevbin.py`, and the README section "QNX at a
  glance". The evidence fetched back from QNX is in `docs/evidence/qnx/`.

### Results on QNX 8.0 (virtual machines)

- Scorecard (`scripts/judge.sh`): 15 PASS, 0 FAIL, 0 BLOCKED on both VMs.
- The unsafe treatment was rejected by the target's guardrail and latched;
  50 of 50 timed rollbacks succeeded, each at the loop's priority (50).
- Scenarios A–K on the x86_64 VM: 11 PASS, 0 FAIL, 1 INCONCLUSIVE.
- Scenario T: the kernel trace showed `twigload` at priority 60 running
  3.02 ms of a 4.31 ms missed cycle while the loop at priority 40 was ready.

Timings are a virtual machine's: indicative on x86_64, meaningless on the
emulated ARM. Everything not run on QNX is labelled SIMULATION in the repo.

### How we built it

The target side is C (QNX message passing, POSIX shared memory, a
deterministic guardrail core with tests cross-checked against a Python
model). The host side is standard-library Python with a vanilla-JavaScript
console. CI builds the C code with gcc and clang under ASan and UBSan, runs
the host tests, replays a committed fuzz corpus through `twigd`, and attacks
a live console.

The project was built with AI-assisted development: the code, tests and
documents were written in Claude Code sessions, and every commit is
attributed to Claude. **(yours: say in your own words what you decided and
directed, and that you set up the QNX licence, SDP, WSL2 host and VMs and
ran every QNX run yourself, if that is accurate.)**

### Challenges

- `msg_t` clashed with a QNX type, and a signed/unsigned compare only `qcc`
  flagged; both fixed before the first QNX run.
- Scenario T first failed as run because of a parser bug; it was re-judged
  on the same trace files after the fix and confirmed by an independent count.
- Release jitter on a Linux host without real-time scheduling tripped a CI
  guardrail, so release timing is opt-in per application.

**(yours: add the challenges you remember from setting up QNX.)**

### Accomplishments

Every QNX claim in the README points to a committed file from a real QNX
run, and the scorecard turns a claim PASS only when the evidence package
says `platform=qnx`. Editing one number in a ledger is detected.

### What we learned

**(yours)**

### What's next

Running on QNX hardware (for example a Raspberry Pi 4), which has not been
done yet, and running scenario T on aarch64le.

## Built with

c, python, javascript, qnx, qnx-sdp-8.0, qcc, qemu, perfetto, github-actions

## Existing project?

The repository was created on 3 December 2026, inside the submission period,
and is a new repository, not a fork. **(yours: confirm on the form)**

## Before you press Submit

- The repository is public, with the Apache-2.0 licence visible.
- The video is public on YouTube, under 3 minutes, in English, with no
  copyrighted music.
- Every teammate, if any, has accepted the Devpost invitation.
- The "How this was built" note in the README has your own words in place of
  the AUTHOR comment.
