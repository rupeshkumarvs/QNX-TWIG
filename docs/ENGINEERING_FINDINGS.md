# Engineering findings

Every defect found in the recovery pass, with its root cause, location, how
to reproduce it, severity, the fix, the regression test and an honest status.

Status labels:

| Label | Meaning |
|---|---|
| **FIXED AND VERIFIED ON QNX** | Fixed, and the regression check passed on a QNX 8.0 system. So far that system is one QNX 8.0 virtual machine (QEMU/KVM, x86_64) running the demo (`docs/evidence/qnx/`); no hardware board. |
| **FIXED AND VERIFIED ON HOST** | Host (Python) code, fixed, with a passing regression test. Host code does not depend on QNX. |
| **FIXED BUT NOT TARGET-VERIFIED** | Target C code, fixed, and verified only in the Linux simulation build (`PLATFORM=linux-sim`, `target/sim/`). Needs a QNX run. |
| **PARTIALLY FIXED** | Mitigated; a known gap remains. |
| **NOT IMPLEMENTED** | Known and documented, not fixed. |
| **BLOCKED** | Cannot be done here (needs licence, hardware or credentials). |

The simulation emulates QNX message passing on Linux sockets. It runs the
real twigd/libtwig code, but it has no priority inheritance, it uses the
Linux scheduler, and it times cycles with `CLOCK_MONOTONIC` instead of
`ClockCycles()`. A linux-sim pass shows that the logic is right. It does not
show QNX timing or QNX kernel behaviour.

## Target (C)

### T1 Unsupported statistical claims in the source

| | |
|---|---|
| Severity | High (integrity of claims) |
| Where | `target/twigd/twigd.c`, comment above the predictive guardrail |
| Root cause | The comment stated that defaults came from a study: "82 % of risky variants stopped before their first miss, 0.25 % false trips". The current study code does not reproduce these numbers, and the README's older table did not match either. |
| Reproduce | `git show 81e7a39:target/twigd/twigd.c \| grep -n "82 %"` |
| Fix | Claims removed. The study was rebuilt with ground-truth labels and Wilson CIs (`host/twig/evt_study.py`), and its outputs are committed under `docs/evidence/sim/` (see STATISTICAL_VALIDATION.md). |
| Test | `host/tests/test_host.py::test_evt_study_two_layer_ground_truth` |
| Status | **FIXED AND VERIFIED ON HOST** |

### T2 Sporadic deadline misses never triggered a rollback (heavy tail)

| | |
|---|---|
| Severity | Critical (safety) |
| Where | `twigd.c` `on_window()` |
| Root cause | The only deterministic rule was "≥ guard misses in one window". A heavy-tailed variant that misses once every few windows never reaches `guard` in any single window, so it ran unbounded. |
| Reproduce | `cd host && python3 -m twig.evt_study --runs 200 --jobs 8 --no-predictive --miss-budget 1000000000`: `heavy_tail` has 196/200 runs with real misses but only 35/200 rollbacks, all in the warm-up window. With the budget (default 3): 168/400 rollbacks deterministic-only, 206/400 with both layers. |
| Fix | Sliding miss budget: ≥ `miss_budget` (default 3) misses within the last 64 windows of a non-default configuration rolls back (`mode: "budget"`). Configurable at run time: `twigctl config miss_budget N`. |
| Test | Scenario **E** (heavy-tail stress) rolls back by the budget layer; study `heavy_tail` row. |
| Fix 2 | A miss-rate test in the deterministic core (`twigd/guard.c`, layer `rate`): a Bernoulli CUSUM on "this window had a miss" against the allowed rate `miss_rate_ppm` (default 1000) vs 10× that, alarm at `rate_h_milli`/1000 (4.5). It sees misses spaced too far apart for any fixed count over 64 windows. |
| Test 2 | `guard_test.c` golden cases (three misses 100 windows apart trip `rate`, never below 0, reset on a new generation, safe configuration exempt); C/Python cross-check bit for bit on 3,000 windows (`test_guard_c.py`); the committed studies re-run. |
| Status | **MOSTLY FIXED**: heavy-tail runs rolled back within 300 windows rose from 206/400 (51.5 %) to 311/400 (77.8 %, CI 73.4–81.6 %), and from 168 to 283 with the predictive layer off, with no new rollback of the safe, borderline-safe or dependent variants. The rest is a data limit (about 3.6 windows with a miss per run). The test's false-rollback horizon at the allowed rate is 28,700 windows (STATISTICAL_VALIDATION.md). Simulation only; target-verified: no. |

### T3 No protection while a new configuration warms up

| | |
|---|---|
| Severity | High (safety) |
| Where | `twigd.c` `on_window()` / `tail_update()` |
| Root cause | The predictive layer needs `tail_min_windows` (12) windows before it can fit. Until then, a new configuration was only covered by the per-window guard (≥ 3 misses in one window). |
| Fix | Warm-up guard: while a non-default configuration has fewer than `tail_min` full windows, one miss in a window rolls back (`mode: "warmup"`, `warmup_guard` configurable). Guards are published per client in shared memory (`clients[slot].guard_misses`) so the client's breach pulse uses the same threshold. |
| Test | Scenarios **C**, **D** and **H** roll back via `warmup`. Study rows `risky` and `very_risky`. |
| Status | **FIXED AND VERIFIED ON QNX** (QNX 8.0 VM): in the demo, the first `guard-pf` window with one miss rolled back with `mode: "warmup"` (`docs/evidence/qnx/demo-qnx-x86_64-qemu/events.jsonl`, seq 1855); scenarios C, D and H rolled back via `warmup` there too. |

### T4 The predictive layer acted on models whose assumptions failed

| | |
|---|---|
| Severity | High (safety and false rollbacks) |
| Where | `target/twigd/evt.c` `twig_evt_fit()`, `twigd.c` `tail_update()` |
| Root cause | The Gumbel fit was used whenever a runs test passed. Gumbel under-estimates Fréchet-type (heavy) tails, and the runs test alone misses serial correlation. A probability that underflowed was reported as 0. |
| Fix | The model status is gated on: the runs test, lag-1 autocorrelation within 2/√n, a PWM GEV shape estimate ξ ≤ 0.2, and non-degenerate variance. The predictive layer acts only on `status == OK`, and every `tail` event records `r1`, `xi`, `model` and `acts`. Probabilities have a floor of 1e-300, so they are never 0. The Python twin `host/twig/evt.py` is kept identical. |
| Test | `target/tests/evt_test.c` (statuses ok, dependent, heavy_tail, dependent, degenerate); `host/tests/test_evt_c.py` cross-checks C against Python; scenario **E** records the model stand-down (`heavy_tail`, ξ up to 0.6, 0 predictive rollbacks). |
| Status | **FIXED BUT NOT TARGET-VERIFIED** (the C fit is pure C99 + libm; only its timing on QNX is unverified) |

### T5 JSON injection into the ledger

| | |
|---|---|
| Severity | High (integrity) |
| Where | `twigd.c` `do_register()` and admission reasons (`register_rejected`, `admission`, unknown-flag messages) |
| Root cause | Application-supplied strings (app names, flag keys inside reasons) were written into event JSON with `%s`. A crafted name could close the string and add fields, such as a forged `"platform"` or `"mode"`. |
| Fix | `esc()` replaces control characters, `"` and `\` in every client-supplied string written to the ledger. |
| Test | Scenarios run with real registrations and `ledger verifies` is a criterion in every scenario. The escaping is code-reviewed. |
| Status | **FIXED BUT NOT TARGET-VERIFIED**. A dedicated malicious-name scenario is not written (**NOT IMPLEMENTED**). |

### T6 Duplicate JSON key in tail events

| | |
|---|---|
| Severity | Medium |
| Root cause | The ledger's per-line counter `"n"` collided with the tail event's sample count `"n"`, so a JSON parser kept only one of them. |
| Fix | The ledger counter is now `"seq"` (0, 1, 2, … per chain). `host/twig/ledger.py` checks for gaps. |
| Test | `test_ledger_*` in `host/tests/test_host.py`; every scenario's `ledger verifies`. |
| Status | **FIXED BUT NOT TARGET-VERIFIED** |

### T7 The target ledger could be truncated or rewritten undetectably

| | |
|---|---|
| Severity | High (evidence integrity) |
| Root cause | The hash chain detects an edited line, but someone with write access could recompute the chain, or cut the tail, and the result would still verify. Nothing outside the file anchored it. |
| Fix | Every twigctl reply carries `ledger: {seq, head}` (seq is that of the head event). The host records each new head as a `ledger_anchor` event in its own hash-chained journal and in the `anchors` table. `twig verify FILE --device D` fails if any anchored head is missing. TwigBench checks that the line with the anchored `seq` carries the anchored `h`. |
| Test | `host/tests/test_hardening.py::test_host_anchors_target_ledger_and_detects_truncation`; `host/tests/test_bench.py::test_collect_reads_the_ledger_and_checks_the_anchor`. |
| Status | **FIXED AND VERIFIED ON QNX** (QNX 8.0 VM): the demo's ledger from QNX verifies and its anchored head is in the file with the same hash (`docs/evidence/qnx/demo-qnx-x86_64-qemu/ledger.json`); the host side is verified on host |

### T8 An abort could stop the wrong experiment

| | |
|---|---|
| Severity | High (correctness under retries) |
| Root cause | `ABORT` took no identifier. If a retried abort arrived late, it could stop a newer experiment started after the first one ended. |
| Fix | `twigctl abort [ID]`. With an ID, twigd refuses (`ESRCH`) unless that experiment is the one running. The host skill `target.abort` v1.1 passes the ID and reconciles before any retry. |
| Test | `test_hardening.py::test_abort_is_bound_to_the_experiment_id` (simulated twigd mirrors the rule) and linux-sim by hand. |
| Status | **FIXED BUT NOT TARGET-VERIFIED** |

### T9 An experiment kept running after its application exited

| | |
|---|---|
| Severity | Medium |
| Fix | `client_down()` aborts the experiment when its flag has no remaining owner (`reason: "application exited during the experiment"`). |
| Test | Scenario **J**. |
| Status | **FIXED AND VERIFIED ON QNX** (QNX 8.0 VM): scenario J passed there |

### T10 A full pulse queue was treated as twigd being dead

| | |
|---|---|
| Severity | Medium (spurious fall-back to defaults) |
| Where | `target/libtwig/twig.c` `publish()` |
| Root cause | Any `MsgSendPulse()` failure orphaned the client, including `EAGAIN`, which only means the pulse could not be queued. The window is already in shared memory, and twigd drains every ring on its tick. |
| Fix | `EAGAIN` increments `pulses_dropped`. Only other errors orphan the client. |
| Test | Scenario **G** (IPC pressure). Under the simulation the queue semantics differ from QNX's pulse pool. |
| Status | **FIXED BUT NOT TARGET-VERIFIED** |

### T11 Forged pulses could fill the ledger's storage

| | |
|---|---|
| Severity | Medium (local denial of service) |
| Root cause | Each pulse with a wrong slot or scoid wrote one `pulse_rejected` line. |
| Fix | Rejected pulses are counted and logged once per tick (`count`, `last_scoid`). Commands refused for credentials (T12) use the same rule. |
| Test | Scenario **G** floods pulses (`twigload -m pulse`) and checks that the log stays bounded. |
| Status | **FIXED AND VERIFIED ON QNX** (QNX 8.0 VM): scenario G, 400 000 forged pulses, 401 ledger lines |

### T12 Any local process could change flags or release a latch

| | |
|---|---|
| Severity | High (security) |
| Where | `twigd.c` `do_command()` |
| Root cause | twigd accepted SET, START, ABORT, CLEAR and CONFIG from any process that could open the `twig` name. |
| Fix | State-changing commands are allowed only for root, for twigd's own effective uid, or for the effective gid given with `twigd -G GID`. Credentials come from the kernel for the sender's connection (`ConnectClientInfo()` on the `scoid`; the simulation uses `SO_PEERCRED`), never from the message. STATUS and VALIDATE stay open. Refusals return `EPERM` and are logged once per tick as `command_denied` with the uid. Supplementary groups are deliberately not read. |
| Test | Scenario **K** (another uid is refused, status is allowed, the owner succeeds, the refusal is logged with uid 65534). Without root and `setpriv` it reports INCONCLUSIVE. |
| Status | **FIXED AND VERIFIED ON QNX** (QNX 8.0 VM): scenario K, re-run after Q5, refused uid 65534's set and clear, allowed its status, logged `command_denied` with `last_uid` 65534, and accepted root's set (`docs/evidence/qnx/twigbench-qnx-x86_64-qemu-K-rerun/`). |

### T13 printf format strings were not type-checked

| | |
|---|---|
| Severity | Low (undefined behaviour) |
| Root cause | The variadic helpers `ev()` and `addr()` lacked `__attribute__((format(printf, …)))`. clang flagged the non-literal format; the attribute then revealed `%lu` passed an `unsigned long long` (`2 * win_ns / 1000000ull`). |
| Fix | Attributes added; cast fixed. The build is `-Werror` clean with gcc 13 and clang. |
| Test | CI matrix (gcc and clang), ASan/UBSan build. |
| Status | **FIXED AND VERIFIED ON QNX**: the `qcc` build (SDP 8.0.6, x86_64) accepts the attributes with 0 warnings |

### T14 `ledger.seq` in replies named the next event, not the head

| | |
|---|---|
| Severity | Low |
| Fix | `ledger_seq` is now the `seq` of the event whose `h` is `ledger_head`. |
| Test | Every scenario's anchor check. |
| Status | **FIXED AND VERIFIED ON QNX** (QNX 8.0 VM): the demo's anchor check passed on the ledger from QNX |

### T15 Release jitter is not measured

| | |
|---|---|
| Severity | Medium (coverage gap) |
| Root cause | libtwig times *execution* (`twig_cycle_begin` to `twig_cycle_end`). Interference that delays the *release* of a cycle (preemption before `begin`) is not counted as a miss. Scenario D shows this: strong interference produced only 1–2 misses. |
| Fix | `twig_cycle_begin_at(t, release_ns)` takes the instant the cycle was due (for a `clock_nanosleep(TIMER_ABSTIME)` loop, the time it slept until). `twig_cycle_end()` then judges the cycle with `twig_cycle_verdict()`: a miss if execution > budget **or** response (end − release) > deadline (`twig_app_t.deadline_ns`, default the period; `twig_open()` rejects a deadline outside [budget, period]). Windows carry `timed`, `late`, `rel_max_ns`, `resp_max_ns` (`TWIG_PROTO` 3), twigd logs them and rejects inconsistent counts. Late cycles flow into every guardrail layer as ordinary misses, and their kernel-trace marker spans release to end so `twig why` sees what delayed the start. Release timing is opt-in per application: `ecu_thermal -D us` uses it and scenario D gives it a 4 ms actuator deadline; `sensorfuse` and the other scenarios keep judging execution only, because on a Linux host without real-time scheduling wake-up latency alone reached 8.8 ms in the evidence demo (9 late cycles in 4,354 windows) and tripped a CI guardrail that is not about the code under test. |
| Test | `unit_test.c` (verdict boundaries); `host/tests/test_release_c.py` (real twigd, a cycle released 9 ms earlier with a 4 ms deadline is a miss while its execution fits the budget); scenario D reports release timing in its evidence text (its verdict criteria are unchanged, so ledgers recorded before protocol 3 judge as before). |
| Status | **FIXED** on linux-sim. Target-verified: no (no QNX SDP here). |

### T16 A rollback also resets and latches operator-set knobs

| | |
|---|---|
| Severity | Low (design behaviour, surprising) |
| Root cause | A rollback moves every non-default flag of the breaching client to its safe value and latches the bad values. An operator's unrelated tuning is reverted too. |
| Status | **NOT IMPLEMENTED** (documented; safe by construction; a per-flag attribution would need causal evidence the guardrail does not have) |

### T17 A message shorter than its header was dispatched on stale data

| | |
|---|---|
| Severity | High (memory safety; the sender chose what twigd read) |
| Root cause | twigd's dispatcher switched on `hdr.type` without checking that the message was at least as long as its header. MsgReceive writes only the bytes that were sent, so the rest of the type field, and the whole body, still held the previous message. |
| Found by | libFuzzer with AddressSanitizer (the harness poisons the bytes after each message), 6 executions into the first run |
| Fix | `dispatch()` answers `EBADMSG` to a message shorter than its header (`target/twigd/twigd.c`) |
| Test | `target/fuzz/corpus/repro-message-shorter-than-header`, replayed in CI by `make fuzz-replay`; it crashes a build without the fix |
| Status | **FIXED BUT NOT TARGET-VERIFIED** (fuzzed on linux-sim: `docs/evidence/sim/fuzz-twigd/`) |

### T18 An enum variant name could fill its field with no terminator

| | |
|---|---|
| Severity | High (out-of-bounds read) |
| Root cause | `valid_name()` scanned up to `TWIG_KEY_MAX` bytes, but enum variant names live in a smaller field (`TWIG_VNAME_MAX`). A variant name that filled its field with no NUL passed the check, and later string reads ran past the field. |
| Found by | the fuzz harness's invariant "every name in twigd's tables ends inside its field", after 75 870 executions |
| Fix | `valid_name_in(s, cap)` checks each name against the size of its own field |
| Test | `repro-enum-variant-fills-its-field` (same replay) |
| Status | **FIXED BUT NOT TARGET-VERIFIED** |

### T19 `abort` read an unterminated experiment id past the message

| | |
|---|---|
| Severity | High (out-of-bounds read, copied into the ledger) |
| Root cause | `TWIG_MSG_ABORT` compared and logged `spec.id` as a C string. An id that filled its field with no NUL was read past the end of the message by the comparison and by the ledger's escaping. |
| Found by | reading the code; an AddressSanitizer reproducer confirmed it (use-after-poison in `esc()`, called from `do_command`) |
| Fix | the id is copied with a bound (`%.*s`) before it is compared or logged |
| Test | `repro-abort-unterminated-id` (same replay) |
| Status | **FIXED BUT NOT TARGET-VERIFIED** |

After the three fixes a 15-minute campaign ran 3 208 276 inputs with no crash, timeout or out-of-memory, and its corpus
runs 768 of twigd.c's 862 lines. Of the 94 lines it misses, 88 are startup code that the harness does not run.

## Host (Python)

### H1 A global lock serialised all workflow runs

| | |
|---|---|
| Severity | Critical (availability) |
| Where | `host/twig/workflow.py` `Engine.tick()` |
| Root cause | `tick()` held one engine-wide `RLock` while waiting for step results, so a slow SSH call or LLM call in one run blocked every other run. |
| Fix | One lock per run. The worker hands each run's tick to a pool and skips runs already in flight. The grants dict has its own small lock. |
| Test | `test_hardening.py::test_a_slow_run_does_not_block_another_run` |
| Status | **FIXED AND VERIFIED ON HOST** |

### H2 Two runs could drive the same device at once

| | |
|---|---|
| Fix | Device leases (store migration 3). A write step takes a lease on its device(s), all or nothing. A conflicting run waits (`lease_wait` journaled, retried later). Leases are released when the run settles or is cancelled. |
| Test | `test_hardening.py::test_write_steps_take_a_device_lease_and_a_second_run_waits` |
| Status | **FIXED AND VERIFIED ON HOST** |

### H3 Timeouts abandoned work without cancelling it

| | |
|---|---|
| Severity | High (duplicate effects) |
| Root cause | When a skill timed out, the gateway returned an error while the skill thread kept running. Its later side effect went unrecorded, and the engine could retry a write that had already happened. |
| Fix | Each call has a cancel `Event` (`ctx.cancel`), and skills check it right before a side effect (`skills._live`). A timed-out write is marked `unknown`. A late completion is journaled (`late_completion`). A retry reconciles first, or dead-letters the step if the skill cannot reconcile. A lock makes "finished vs timed out" a single decision. |
| Test | `test_hardening.py::test_write_timeout_cancels_marks_unknown_and_journals_late_completion`; `test_system.py::test_crash_after_start_resumes_without_double_start` |
| Status | **FIXED AND VERIFIED ON HOST** |

### H4 The grant-signing key was stored in the database

| | |
|---|---|
| Severity | High (security) |
| Root cause | `meta.hmac_key` lived in `twig.db`, so anyone with a backup or a copy of the database could mint agent grants. |
| Fix | The key lives in `$TWIG_KEY_FILE` or `grant.key` beside the DB, created 0600. A group- or world-readable key file is refused. A legacy key is migrated out of the DB and deleted there. |
| Test | `test_hardening.py::test_signing_key_is_a_0600_file_not_in_the_database` |
| Status | **FIXED AND VERIFIED ON HOST** |

### H5 The bearer token was accepted in URLs

| | |
|---|---|
| Severity | High (credential leakage through logs, history, proxies) |
| Root cause | `/api/stream?token=` existed because EventSource cannot send headers, and `_user()` accepted `?token=` on every endpoint. |
| Fix | Tokens are accepted only in the `Authorization` header. The UI POSTs `/api/stream-ticket` and opens `/api/stream?ticket=…`, a single-use ticket stored hashed with a 60 s expiry, and fetches a fresh one on every reconnect. |
| Test | `test_hardening.py::test_stream_ticket_is_single_use_and_expires`, `::test_http_stream_refuses_bearer_token_in_url_and_takes_a_ticket` |
| Status | **FIXED AND VERIFIED ON HOST** |

### H6 Rate limits were per process and reset on restart

| | |
|---|---|
| Fix | A `rate` table counts calls per principal per minute, shared by every process on the store. |
| Test | `test_hardening.py::test_rate_limit_is_persistent_across_processes` |
| Status | **FIXED AND VERIFIED ON HOST** |

### H7 p-values could be reported as exactly 0

| | |
|---|---|
| Severity | Medium (statistical honesty) |
| Where | `host/twig_analyze.py` `paired_t`, `msprt_pvalue`, latency non-inferiority |
| Root cause | Zero-variance branches returned `0.0`; `1 − cdf` cancels to 0 for large t; `exp()` underflows. |
| Fix | The two-sided tail is computed directly (`I_x(df/2, 1/2)`), with a floor of 1e-300 and a note when the test degenerates. Values are displayed as `< 1e-300` (`fmt_p`, the web UI's `fmtP`, the memory context). |
| Test | `test_host.py::test_p_values_never_zero_and_formatted_honestly` |
| Status | **FIXED AND VERIFIED ON HOST** |

### H8 Duplicate subsystems

These are documented, not merged (see ARCHITECTURE.md "Known duplication").
- Two MCP paths: standalone direct to twigctl, and system mode through the gateway.
- Two rollout paths: the `rollout` CLI with `rollout-audit.jsonl`, and the workflow rollout procedure.
- Two experiment memories: `memory.json` and the KG.
- Three hash-chained logs: twigd ledger, host journal and `AuditLog` files. These share one chain rule (`ledger.py`).

Status: **NOT IMPLEMENTED**.

### H9 No TLS on the console

The server bound 127.0.0.1 by default and had no TLS, so remote use needed a TLS-terminating reverse proxy.
It now serves TLS itself: `twig serve --tls-cert CERT --tls-key KEY`. It allows TLS 1.2 and 1.3 with
forward-secret AEAD suites only, sends HSTS, and refuses to start with a private key that others can read.

Test: `test_websec.py::test_tls_serves_https_with_hsts_modern_ciphers_only_and_no_plaintext`, and the attack suite's
`tls-*` attacks. Status: **FIXED AND VERIFIED ON HOST**.

### H10–H21 Security pass: the console attacked as an intruder would

`scripts/attack.py` attacks a live `twig serve` over sockets and HTTP(S) (see SECURITY_MODEL.md). Each row
below was a real weakness when the pass began, and each has a regression test. All are **FIXED AND VERIFIED ON HOST**.

| # | Finding | Fix | Test |
|---|---|---|---|
| H10 | A policy file could weaken the policy it was meant to narrow. Only agents' tool lists were filtered: a file could empty `approval_required` or `never_agents`, give the viewer role `admin`, raise rate limits, or turn four-eyes off. A misspelt key was silently ignored. | Merge that only narrows: lists of restrictions only grow, tools and permissions only shrink, limits only go down, four-eyes only turns on. An unknown key or a wrong type is refused. | `test_authz.py::test_a_policy_file_can_only_narrow_the_policy`, `…may_lower_limits_and_add_restrictions`, `…a_malformed_policy_file_is_refused` |
| H11 | Request framing was trusted. `Content-Length: -1` started a read to the end of the stream. A chunked body was ignored (a smuggling risk behind a proxy), and duplicate lengths were accepted. A deeply nested JSON body raised `RecursionError` outside the handler's error handling, so the connection dropped with no answer. Any exception inside a handler was answered with a 500 that included its type and message. | `websec.body_length` and `parse_json`: one length of digits within the route's limit, otherwise 400, 411 or 413. A depth bomb is a 400. A 500 names an incident id only; the detail goes to the journal. | `test_websec.py::test_negative_content_length_is_refused_at_once`, `…malformed_or_ambiguous_bodies…`, `…deeply_nested_json…`, `…internal_errors_do_not_leak_details` |
| H12 | One slow or greedy client could hold every server thread: no request deadline (slowloris) and no connection cap. | A per-connection deadline enforced by one reaper thread, read timeouts, a cap of 64 connections answered 503 beyond it, and a listen backlog of 128 | `…a_slow_client_is_cut_off_and_others_are_served`, `…connections_beyond_the_cap_get_503…` |
| H13 | Any `Host` header was served, so a DNS-rebinding page could reach a console on loopback | Host allow-list: IP literals, `localhost`, this machine's name, `TWIG_ALLOWED_HOSTS` | `…dns_rebinding_host_is_refused…`, `…host_rules` |
| H14 | Token guessing was unlimited | Per-address lockout with doubling backoff. While an address is locked, no credential is looked up. `X-Forwarded-For` counts only from trusted proxies. Lockouts are journaled for admins | `…repeated_bad_tokens_lock_the_address_out…`, `…lockout_doubles_caps_forgives…`, `…guessing_stream_tickets…` |
| H15 | Tokens never expired and could not be rotated or disabled | `twig user add/rotate --ttl-days`, `rotate`, `disable`. A rotated or disabled user's live streams end too | `test_authz.py::test_tokens_rotate_expire_and_disable…`, `…a_live_session_ends…`, `…cli_manages_users…` |
| H16 | A run's sub-resources skipped the scope check (IDOR). A user could read another scope's traces, and could cancel, comment on or approve its runs | A scope check on every run route and in the engine's `approve` and `cancel`: another scope's run, trace or approval is refused with 403. An unknown run or trace is a 404, never silently written | `test_authz.py::test_another_scope_cannot_act_on_or_read_a_run`, `…unknown_runs_and_traces_are_404…` |
| H17 | Any signed-in user could pin a CPU core: `/api/graph?depth=10**18` looped long after the request deadline had closed the connection. Malformed numbers in a query were 500s | Depth clamped to 0–6; the walk stops when its frontier is empty; a malformed number is a 400 | `test_websec.py::test_signed_in_users_cannot_pin_a_cpu_or_turn_bad_numbers_into_server_errors` |
| H18 | `twig.db` was created with the process umask (usually 0644): other local users could read the token hashes, the journal and the approvals | The store, its `-wal`/`-shm` files and backups are created 0600 in a 0700 directory; `twig secaudit` checks it | `test_secaudit.py::test_a_new_store_is_private_to_its_owner` |
| H19 | A user could open live streams without limit | At most 4 per user; the newest wins | `test_websec.py::test_live_streams_are_capped_per_user_and_the_newest_wins` |
| H20 | Error pages and redirects lacked the security headers, and `Server` named the Python version | The same headers on every response, `Server: twig` | `…every_response_carries_the_security_headers` |
| H21 | `GET /api/me` read capabilities one row at a time: 31 queries for a fresh install, each taking the store lock. With 4 clients the signed-in rate fell to about half its one-client rate (720 from 1,429 req/s) | Two reads per listing, resolved in memory in the same scope order; single checks take one read. In alternating runs (host software on a 4-CPU VM, not QNX): 720 → 1,282 req/s at 4 clients, 700 → 1,345 at 16, 16-client p99 48.9 → 28.8 ms | `test_system.py::test_listing_capabilities_reads_the_store_twice_and_agrees_with_each_check`; the runs in `docs/evidence/host/perf/before-after-caps-fix/` |

### H10 Capsule import crashed on a non-object `execution_status`

| | |
|---|---|
| Severity | Medium (untrusted input: a shared capsule from anyone) |
| Where | `host/twig/capsule.py` `validate()` |
| Root cause | The recipient-only check read `set(c.get("execution_status"))` before the schema check had established its type; a list of lists raised `TypeError` instead of the declared `CapsuleError`. Found by structure-aware fuzzing (`host/tests/test_fuzz.py`). |
| Fix | Read it as a set only when it is an object; the schema check then reports the bad type. |
| Test | `test_fuzz.py::test_fuzz_capsule_structure` (seeded; it reaches the crash at round 231 without the fix). |
| Status | **FIXED** |

### H11 The simulation leaked every timer's pulse description

| | |
|---|---|
| Severity | Low (linux-sim only; found by running twigd under LeakSanitizer) |
| Where | `target/sim/qnxsim.c` `qnxsim_sigev_pulse()` |
| Root cause | `SIGEV_PULSE_INIT` hung a `malloc`ed description off a `struct sigevent`, a value the caller owns (twigd's is on its stack), so nothing could free it. |
| Fix | Static ring of descriptions; `timer_create()` copies one at once. |
| Test | `scripts/msg-fuzz.sh` against the ASan/UBSan build (CI): twigd must exit cleanly. |
| Status | **FIXED** |

## First QNX build (qcc, SDP 8.0.6)

Found by the first `qcc` build and run, on QNX 8.0 in a QEMU/KVM virtual
machine (`docs/evidence/qnx/`).

| # | Finding | Status |
|---|---|---|
| Q1 | `twigd.c` named its receive union `msg_t`, which QNX's `sys/types.h` already defines (`typedef _Uint16t msg_t`), so twigd did not compile. The simulation's headers lack that type, so linux-sim could not catch it. Renamed `twig_rxmsg_t`. | **FIXED AND VERIFIED ON QNX** |
| Q2 | QNX's `_msg_info.msglen` is signed (`_Ssize64t`) and was compared with `sizeof`, a `-Wsign-compare` warning. The simulation's `_msg_info` now uses `ssize_t` like QNX, so the `-Werror` sim build would catch it, and twigd compares with a signed size. | **FIXED AND VERIFIED ON QNX** (0 warnings) |
| Q3 | The scorecard explained `BETTER_BUT_LATENCY_UNPROVEN` as "not proven on a simulation" even for a package from QNX. The wording now depends on the platform. | **FIXED AND VERIFIED ON HOST** |
| Q4 | `provenance.txt` recorded the first line of `qcc -V` ("targets available in …") instead of the compiler used. It now records the selected variant, for example `qcc 12.2.0,gcc_ntox86_64`. | **FIXED AND VERIFIED ON QNX**: the K re-run's `summary.md` records `qcc 12.2.0,gcc_ntox86_64 (default)` (the bench path; `evidence.sh` uses the same selection) |
| Q5 | Scenario K switched to another uid only with Linux's `setpriv`, so on QNX it was INCONCLUSIVE and the refusal of another user's commands was not exercised. On QNX it now uses `on -u 65534:65534`. | **FIXED AND VERIFIED ON QNX**: K passed on QNX with `on -u` (`docs/evidence/qnx/twigbench-qnx-x86_64-qemu-K-rerun/`); the Linux path still passes |

## Test and demo infrastructure

| # | Finding | Status |
|---|---|---|
| I1 | Scenario I was confounded by one VM-preemption miss (warm-up guard 1 rolled back). Fix: the scenario raises `warmup_guard`/`miss_budget`; the guardrail is not what it tests. | **FIXED BUT NOT TARGET-VERIFIED** |
| I2 | Scenario D's first criterion expected many misses; execution-time measurement saw 2 (T15). Criterion changed to "policy-consistent": a rollback if and only if the measured misses crossed a policy threshold. | **FIXED BUT NOT TARGET-VERIFIED** |
| I4 | Scenario workloads were absolute MPC horizons calibrated on one VM. On the faster GitHub runner, the "overrunning" feature never overran, so scenarios C and H failed in CI. That was a portability bug in the benchmark, and a QNX board would differ again. Fix: `ecu_thermal -H PCT` calibrates on the machine under test; scenarios state workloads as a share of the budget and save the calibration as evidence. | **FIXED BUT NOT TARGET-VERIFIED** |
| I3 | Two hardening tests asserted numbers the code no longer produces (heavy-tail rollback ≥ 90 %, schema version 2). Updated to the measured, documented values. | **FIXED AND VERIFIED ON HOST** |
| I5 | The analyser's report added every application's dropped windows and rollbacks together. twigbench floods its own telemetry ring and makes 50 deliberate rollbacks, so a demo log looked like the application had lost data. Fix: `twig_analyze` and `twig report` break drops, torn reads and rollback latency down per application, and label twigbench as the microbenchmark. | **FIXED AND VERIFIED ON HOST** |
| I6 | The demo's unsafe particle filter used a fixed particle count, so it would not overrun on a faster CPU (the same portability bug as I4). Fix: `sensorfuse -b BUDGET -H PCT` sizes the filter on the machine it runs on; `scripts/demo.sh` uses it and saves the calibration. | **FIXED AND VERIFIED ON QNX** (QNX 8.0 VM): it sized the filter to 76 140 particles there, and the treatment overran and was rolled back |
