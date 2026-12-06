# Explain a deadline miss: the one feature

TWIG answers one question: **why was this real-time deadline missed, and what change would remove the miss?**
Everything else in the repository (Flight Deck, Evidence Spine, scheduling model) exists to support that answer.

One computation (`explain.explain`): verify the run and its hash-chained ledger → measure the cause from the kernel trace
(overrun, preemption, IPC server delay, nested wait, blocking, interrupt) with evidence references → for measured
preemption, build a model from those measurements and **only if it reproduces the observed miss** evaluate fixes.
Weak evidence ⇒ `INCONCLUSIVE`. No language model takes part. Advice is `MODEL_ONLY_UNVERIFIED`.

Same result, six formats (`twig explain PATH -f FORMAT`), plus three entry points:

| Variant | Use |
|---|---|
| `text` | terminal |
| `md` | pull-request comment |
| `json` | scripts, MCP (`twig_explain`, read-only) |
| `html` | standalone dossier, no scripts, no network |
| `sarif` | GitHub code scanning (location = the ledger line of the missed window) |
| `junit` | CI test report: a diagnosed miss is a failure, inconclusive is an error |
| Flight Deck | click the miss, "what-if", pick a format, "export" |
| API | `/api/deck/explain?source=ev:...&format=...` |

CI exit codes: `0` no misses · `1` misses diagnosed · `2` inconclusive (missing trace or weak evidence never passes).
Example on the committed QNX 8.0 (QEMU) run: `twigload` (prio 60) preempted the loop (prio 40) for 3.02 ms of a 4.31 ms
cycle; the model reproduces 4.30 ms; lowering `twigload` below the loop removes the miss in the model.
