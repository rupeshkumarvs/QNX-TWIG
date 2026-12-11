# Security policy

## Reporting a vulnerability

Please report suspected vulnerabilities privately, through GitHub's
**Report a vulnerability** button on this repository's Security tab
(private vulnerability reporting), not in a public issue. Include what you
ran, what you expected, what happened, and the commit you tested.

## Scope

In scope:

- `twigd`, `libtwig` and `twigctl` (`target/`): the supervisor's message
  handling, the shared-memory flag table and the guardrail;
- the host tools (`host/twig/`): the console's HTTP server and sessions, the
  Exchange's capsule import, the ledger and signature verifiers, the CI gate,
  and the trace, buildfile and IPC parsers;
- anything that lets a voice, model or UI action change what a target runs
  without an approver's explicit confirmation.

Out of scope: the QNX SDP, QEMU, and third-party engines that are installed
separately (faster-whisper, piper).

## What the project already defends against

The threat model is in [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) and
[docs/EXCHANGE.md](docs/EXCHANGE.md). Parsers fail closed and are fuzzed
(`host/tests/test_fuzz.py`, `scripts/msg-fuzz.sh` under ASan/UBSan in CI).
Ledgers are hash-chained, and can be signed with `ssh-keygen -Y sign` and
checked by `twig gate` (docs/CI_GATE.md, rule TG013).

## Known limits

- The console has no TLS: it binds 127.0.0.1 and expects a reverse proxy for
  anything else (docs/ENGINEERING_FINDINGS.md, H9).
- Capsule import in the Exchange does not check signatures yet.
- No QNX hardware has been tested; QNX evidence comes from QEMU VMs.

## Supported versions

Only the latest commit on `main` receives fixes.
