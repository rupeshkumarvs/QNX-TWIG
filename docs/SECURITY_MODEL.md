# Security model

Status labels are as in ENGINEERING_FINDINGS.md. Target-side controls are
verified only in the Linux simulation build unless stated otherwise.

## Assets

1. **Real-time behaviour of the target application.** The application must
   keep meeting its deadlines whatever the host, an agent or an operator does.
2. **Integrity of the flag state** on the target: which variant runs.
3. **Integrity of the evidence**: twigd's ledger and the host journal.
4. **Host credentials**: user tokens, the grant-signing key, and API keys
   (Sarvam, Flagsmith).

## Trust boundaries

```
 browser / CLI / MCP client ──(token in Authorization header)──► host console (twig serve)
                                                                     │  gateway: grants, approvals,
                                                                     │  schemas, budgets, rate limit
                                                                     ▼
                                                          ssh (operator's keys) ──► QNX target
                                                                                       │
                     other local processes ──(QNX message passing)──► twigd ◄── registered RT apps
```

**Before sign-in** a browser can reach only the landing and sign-in pages,
their assets, `/api/health` (whether the server is up, the kill switch, a
count of targets; device names need a token) and `/api/procedures` (step
ids, agents, skills and gates of each procedure; never arguments, device
names or request text). Every response, error pages included, carries the
same headers (`websec.headers`): CSP `default-src 'self'` with no inline
script, `frame-ancestors 'self'` and `X-Frame-Options: SAMEORIGIN` (the console
frames its own Flight Deck; no other site can frame either), `base-uri
'none'`, `form-action 'self'`, `Referrer-Policy: no-referrer`, COOP and CORP
`same-origin`, a Permissions-Policy that allows only the microphone and only
to this origin, `no-store`, and HSTS when served over TLS. The `Server`
header says `twig`, with no versions. The console page itself is static:
hiding it from someone without a token is a convenience, the API's token
check is the boundary.

**The target is the final authority.** Every request, whoever sends it
(a person, a script or an AI planner), passes twigd's admission control:
- declared schema;
- the guardrail cannot be disabled;
- latched values cannot be re-applied until cleared;
- whole-spec accept or reject.

Nothing on the host can bypass this.

## Controls on the target (twigd)

| Control | Mechanism | Status |
|---|---|---|
| Who may change state | SET, START, ABORT, CLEAR and CONFIG need root, twigd's effective uid, or the effective gid given with `-G`. Credentials come from `ConnectClientInfo()` on the sender's `scoid` (kernel-reported, not from the message). STATUS and VALIDATE are read-only and open. Refusals return `EPERM` and are logged as `command_denied` with the uid. | **FIXED BUT NOT TARGET-VERIFIED** (scenario K in linux-sim) |
| Schema enforcement | Values outside the application's declaration are refused, including on registration (duplicate or invalid declarations) | **FIXED BUT NOT TARGET-VERIFIED** |
| Guardrail cannot be turned off | `guard ≥ 1`, `warmup_guard ≥ 1`, `miss_budget ≥ 1`. Only the *predictive* layer can be disabled (`tail_risk_ppm 0`). | **FIXED BUT NOT TARGET-VERIFIED** |
| Latch | A rolled-back value is refused until an operator runs `clear`. Agents can never call `target.clear` (`never_agents`). | **FIXED BUT NOT TARGET-VERIFIED** (scenario H) |
| Forged telemetry pulses | Accepted only from the registered client's `scoid` for its slot. Others are counted and logged once per tick. | **FIXED BUT NOT TARGET-VERIFIED** (scenario G) |
| Log injection | Client-supplied strings are escaped before they enter the ledger | **FIXED BUT NOT TARGET-VERIFIED** |
| Malformed messages | A message shorter than its own header is refused with `EBADMSG`. Each client-supplied name is checked against the size of its own field. An experiment id is copied with a bound before it is compared or logged. These are the three bugs fuzzing found | **FIXED BUT NOT TARGET-VERIFIED** (fuzzed on linux-sim, [`evidence/sim/fuzz-twigd/`](evidence/sim/fuzz-twigd/)) |
| Evidence integrity | SHA-256 hash chain with per-line `seq`; heads anchored by the host (see below) | **FIXED BUT NOT TARGET-VERIFIED** |
| Supervisor loss | A client falls back to its declared defaults when twigd dies or hangs | **FIXED BUT NOT TARGET-VERIFIED** (scenarios F, F2) |
| Shared memory | `/twig` is created 0644 (read-only to clients); per-client rings 0660 | written; not audited against QNX shm permission semantics |
| Name squatting | A process that registers `twig` before twigd receives clients' messages. Not prevented: start twigd early from the system startup script and/or use a non-default `-n` name. | **NOT IMPLEMENTED** |
| Abilities (`procmgr_ability`) | twigd does not drop abilities after startup | **NOT IMPLEMENTED** |

## Controls on the host (`host/twig/`)

| Control | Mechanism | Status |
|---|---|---|
| Users | Tokens from `twig user add`, stored as SHA-256 hashes; roles map to permissions (`security.load_policy`) | **FIXED AND VERIFIED ON HOST** |
| Tokens never in URLs | Only `Authorization: Bearer`. The live stream uses a single-use, 60 s, hashed ticket from `POST /api/stream-ticket`. | **FIXED AND VERIFIED ON HOST** (H5) |
| Agent grants | HMAC-SHA256-signed, run-scoped, expiring, with call budgets; revoked when the run ends or is cancelled | **FIXED AND VERIFIED ON HOST** |
| Signing key | A file (`$TWIG_KEY_FILE` or `grant.key` beside the DB), 0600, never in the database. Group- or world-readable files are refused. | **FIXED AND VERIFIED ON HOST** (H4) |
| Approvals | `target.start`, `target.set`, `target.abort` and `rollout.stage` need a human approval, optionally four-eyes | **FIXED AND VERIFIED ON HOST** |
| Never-agent tools | `target.clear`, `policy.edit`, `capability.set`. A policy override can only narrow agent permissions. | **FIXED AND VERIFIED ON HOST** |
| Rate limiting | Per principal per minute, in the store, shared by all processes | **FIXED AND VERIFIED ON HOST** (H6) |
| Timeouts | A cancel event is checked before side effects; unknown outcomes are reconciled or dead-lettered, never blindly retried; late completions are journaled | **FIXED AND VERIFIED ON HOST** (H3) |
| Untrusted target output | Marked untrusted and scanned for injection text; it cannot trigger actions | **FIXED AND VERIFIED ON HOST** |
| Redaction | Secrets redacted from tool outputs; PII scrubbed from human comments | **FIXED AND VERIFIED ON HOST** |
| Kill switch | `twig kill on` denies every tool call | **FIXED AND VERIFIED ON HOST** |
| Journal | Hash-chained; also records every target ledger anchor | **FIXED AND VERIFIED ON HOST** |
| Web headers | as listed above, on every response; 64 KiB body limit, static path allow-list | **FIXED AND VERIFIED ON HOST** |
| Request framing | One `Content-Length` of ASCII digits within the route's limit. `Transfer-Encoding`, duplicate or negative lengths, bodies over the limit, JSON nested past the parser's depth limit, and methods other than GET/POST are refused (400, 411, 413, 405) before any handler runs | **FIXED AND VERIFIED ON HOST** (attack suite) |
| Slow and greedy clients | Each connection gets `TWIG_HTTP_DEADLINE_S` (30 s) for its whole request, enforced by one reaper thread, and each read times out. At most `TWIG_HTTP_MAX_CONNS` (64) connections are served at once; the next is answered 503 and closed. The listen backlog is 128 | **FIXED AND VERIFIED ON HOST** (attack suite: slowloris, connection flood) |
| DNS rebinding | The `Host` header must be an IP literal, `localhost`, this machine's name, or a name in `TWIG_ALLOWED_HOSTS`; anything else is refused before routing | **FIXED AND VERIFIED ON HOST** (attack suite) |
| Token guessing | `TWIG_AUTH_FAIL_LIMIT` (10) bad tokens or stream tickets from one address within 60 s lock that address out for 30 s, doubling to 15 min. While it is locked, no credential from it is even looked up. `X-Forwarded-For` counts only from addresses in `TWIG_TRUSTED_PROXIES`. Lockouts are journaled for admins | **FIXED AND VERIFIED ON HOST** (attack suite: brute force, header spoofing, no lockout of other users) |
| Token lifetime | `twig user add/rotate NAME --ttl-days N` sets an expiry; `twig user rotate` stops the old token at once, and so do live streams opened with it; `twig user disable` stops a person's sign-ins and streams | **FIXED AND VERIFIED ON HOST** |
| Scope checks | A run, its traces, comments, cancel and approvals are open only within the user's scopes. Reading or acting on another scope's run is refused with 403; an unknown run or trace is a 404. Under four-eyes, no one approves their own request | **FIXED AND VERIFIED ON HOST** (attack suite: IDOR, self-approval) |
| Resource limits | `/api/graph` walks at most 6 hops; a malformed number in a query is a 400, never a server error | **FIXED AND VERIFIED ON HOST** (attack suite: graph-depth CPU) |
| Server errors | A 500 names an incident id; the exception stays in the journal (`api_error`), never in the response | **FIXED AND VERIFIED ON HOST** |
| Files at rest | `twig.db` (and its `-wal`/`-shm`) and backups are created 0600 in a 0700 directory | **FIXED AND VERIFIED ON HOST** |
| TLS | Native: `twig serve --tls-cert CERT --tls-key KEY` (or `TWIG_TLS_CERT`/`TWIG_TLS_KEY`). TLS 1.2 or 1.3 with forward-secret AEAD suites only, so CBC, TLS 1.0 and 1.1 are refused. The server will not start with a key file that others can read. Without TLS it binds `127.0.0.1` by default; for remote access use TLS, or a TLS-terminating proxy on this machine | **FIXED AND VERIFIED ON HOST** (attack suite: downgrade, weak ciphers, key permissions) |
| Standalone `twig mcp --allow-writes` | Calls twigctl directly. twigd admission applies, but there is no host approval step. Prefer system mode (`TWIG_TARGET` set, through the gateway). | **NOT IMPLEMENTED** (documented duplication, H8) |

## How the controls are checked

| Check | What it does | Where |
|---|---|---|
| Attack suite | `python3 scripts/attack.py` starts a real `twig serve` and attacks it over sockets and HTTP(S) the way an intruder on the network would, in 47 attacks across 9 categories. The latest run: **47 DEFENDED, 0 VULNERABLE, 0 NOT RUN**. A test runs it on every push | [`docs/evidence/host/security/`](evidence/host/security/), `host/tests/test_attack.py` |
| Posture check | `twig secaudit [--host H] [--tls-cert C --tls-key K]` checks an installation's own settings: file permissions, the journal's hash chain, admins, token ages and expiry, four-eyes, approvals, lockout, TLS, and network exposure. Each finding comes with the command that fixes it. Exit 0 no finding, 1 finding, 2 inconclusive | `host/twig/secaudit.py`, `host/tests/test_secaudit.py` |
| Fuzzing twigd | libFuzzer with ASan and UBSan on twigd's message dispatcher; 3,208,276 executions, 0 crashes, after three memory-safety bugs were found and fixed (linux-sim) | [`docs/evidence/sim/fuzz-twigd/`](evidence/sim/fuzz-twigd/), `target/fuzz/` |

Passing these shows that these attacks failed against this code, today. It does
not make the software unbreakable, and none of it has run on QNX.

## Independent anchoring of the target ledger

A hash chain alone cannot stop someone who can rewrite the whole file. Every
twigctl reply therefore includes `ledger: {seq, head}`. The host records each
new head as a `ledger_anchor` event in its own journal (a separate machine
and a separate chain) and in the `anchors` table. To check a log later:

```bash
cd host && python3 -m twig verify events.jsonl --device car-17
```

The check fails if any head the host saw is missing from the file. This
detects truncation and rewriting after the fact. It cannot detect tampering
that happened *before* the host first looked; only frequent status polling
narrows that window.

## Secrets

- No secret is committed. `.gitignore` covers `*.db` and `grant.key`.
- API keys are read from the environment only: `SARVAM_API_KEY`,
  `TWIG_LLM_KEY` and `FLAGSMITH_ENVIRONMENT_KEY`.
- The browser never sees an API key. Voice uses the browser's own speech
  engine; no microphone audio is sent to the twig server or to third parties
  by twig itself. The browser vendor's speech service may process audio
  according to its own policy, and the UI should say so before first use.
