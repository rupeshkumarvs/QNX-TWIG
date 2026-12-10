# Fuzzing twigd's message dispatcher (Linux simulation)

**This is not QNX evidence.** twigd was compiled for the Linux simulation of QNX message passing
(`target/sim/qnxsim.c`) and fuzzed on a 4-CPU x86_64 Linux VM. It shows what twigd's own code does with hostile
messages. It does not show how QNX's kernel delivers them.

The harness, [`target/fuzz/fuzz_twigd.c`](../../../../target/fuzz/fuzz_twigd.c), feeds twigd's real dispatcher
the messages a client could send: registrations, commands, windows, ticks, disconnects, and raw messages and
pulses of any length. It runs under AddressSanitizer and UndefinedBehaviorSanitizer, and it poisons the bytes
after each message, so any read past the end of a message crashes. After every step it also checks seven
invariants. For example, every message gets exactly one answer, every name in twigd's tables ends inside its
field, and the shared-memory seqlock is even.

## The campaign (2026-12-10, [`campaign.json`](campaign.json))

| | |
|---|---|
| Time | 904 s, 3 libFuzzer workers, clang 18.1.3 |
| Executions | **3,208,276** (3,549 per second) |
| Crashes, timeouts, out-of-memory | **0, 0, 0** |
| twigd.c lines run by the corpus | **768 of 862 (89.1 %)**; branches 559 of 646 (86.5 %); functions 44 of 47 |
| twigd.c lines not run | 94. Of these, 88 are startup code (`main`, the tick timer, the signal handler), which the harness skips because it calls the dispatcher directly. That leaves 6 unrun lines in message handling, out of 774 |
| The 12 committed inputs alone | 634 of 862 lines (73.6 %), 335 of 646 branches |

Coverage was measured by replaying the corpus through a clang source-coverage build (`fuzz/replay.c`) and
reading the result with llvm-cov 18.

## Bugs it found, now fixed

| Bug | Found by | Fix | Reproducer (in the committed corpus) |
|---|---|---|---|
| A message shorter than its own header was dispatched on its `type` field. That field then held whatever the previous message had left in the receive buffer | libFuzzer, after 6 executions | twigd answers `EBADMSG` | `repro-message-shorter-than-header` |
| An enum variant name that filled its 16-byte field with no NUL passed the name check, which was bounded by the larger key size. Later string reads then ran past the field | the harness's invariant check, after 75,870 executions | each name is checked against the size of its own field | `repro-enum-variant-fills-its-field` |
| `abort` compared and logged the experiment id as a C string. An id that filled its field was read past the message and into the ledger | reading the code; an ASan reproducer confirmed it | the id is copied with a bound first | `repro-abort-unterminated-id` |

Each reproducer crashes a build with its fix reverted and passes on the fixed code.

## Run it yourself

    make -C target PLATFORM=linux-sim fuzz-replay                   # the 12 committed inputs, gcc or clang, ASan + UBSan
    make -C target PLATFORM=linux-sim fuzz FUZZ_SECONDS=900         # a campaign: needs clang with libFuzzer

CI replays the committed inputs and fuzzes for a minute on every push.

libFuzzer's own `cov:` figure depends on how it runs: the campaign above ran with `-fork=3` from a 2,240-input
starting corpus (`campaign.json` records the 4039 it printed), and a single-process run from the 12 committed
inputs prints a count gathered another way (a one-minute run on the same VM: 627,989 inputs, `cov: 647`). To
compare two runs, replay their corpora through the coverage build, as above.
