# AGENTS.md: how to work in QNX-TWIG (keep this file short; detail lives in docs/)

QNX-TWIG: C target (`target/`), stdlib-only Python host (`host/twig/`), vanilla-JS web console (`host/twig/web/`).
Orient first: read `docs/REPO_MAP.md` (generated, one line per file) instead of exploring the tree.

## Honesty rules (the project's core invariant)
1. Never claim QNX evidence you did not get. No `qcc`, SDP, QEMU or `mkifs` here: those paths must return BLOCKED, never success.
2. Keep provenance distinct: `qnx-target`, `qnx-qemu` (QEMU is not hardware), `linux-sim`, `model` (always MODEL_ONLY_UNVERIFIED), `fixture`, `unknown`.
3. Report only checks you ran: Passed / Failed / Not run / Blocked. Never fabricate output, screenshots or metrics.
4. A voice, model or UI feature adds no authority: anything that changes what a target runs still needs an approver's explicit confirm.

## Work loop (investigate → design → implement → verify → review)
1. Classify the task: contribution, product work, architecture, or review-only (review-only never edits files).
2. Read `docs/REPO_MAP.md`, then only the files on the execution path. Use `grep`/`git log -S` before reading whole files.
3. State acceptance criteria in two or three lines. Reproduce a bug with a failing test first.
4. Fix the root cause with the smallest complete change; follow neighbouring code, not your habits. No placeholders, mocks in production code, dead code, or new dependencies without a reason.
5. Verify (below), then review your own diff (`git diff`) before reporting. Preserve unrelated user changes; never reset, clean or force-push.
6. Turn a recurring mistake into an executable check (a test, a type, or a rule in `scripts/guard.py`), not another paragraph here.

## Commands
| Task | Command |
|---|---|
| Guardrails (1 s) | `python3 scripts/guard.py` |
| Regenerate the repo map | `python3 scripts/repomap.py` |
| Host tests (about 2 min) | `python3 -m pytest -q host/tests` |
| One area (seconds) | `python3 -m pytest -q host/tests/test_workbench.py -k voice` |
| Browser checks | `bash scripts/flightdeck-check.sh`, `bash scripts/ui-exchange-check.sh` (fresh `OUT` dir each run) |
| Target C on Linux | `make -C target PLATFORM=linux-sim check` |
| Explain a deadline miss | `python3 -m twig explain <evidence-dir> -f md` |

## Invariants guarded by `scripts/guard.py` and the tests
- Web code builds DOM with `dom.js` `h()` (textContent only): no `innerHTML`/`eval`; assets are same-origin (CSP `default-src 'self'`).
- Host modules import only the standard library at module scope; optional engines (faster-whisper, piper) import inside functions.
- No model weights or blobs over 4 MB in git (models live in `$TWIG_HOME/models`, via `twig voice pull`); no credential-shaped strings.
- Test counts in README/docs must match the suite (`host/tests/test_docs.py`): update them when you add tests.
- Fail closed: parsers and verifiers return INCONCLUSIVE/BLOCKED on anything unsupported; exit codes 0/1/2 mean pass/finding/inconclusive.

## Token-lean habits
- Prefer `grep -n`, `sed -n 'a,bp'`, and `-k` test selection over reading whole files or running the whole suite.
- Run the full suite and both browser checks once, before the final commit; run narrow checks while iterating.
- Do not re-read a file you just edited. Do not narrate plans: make the change, then report evidence.
- Long output: pipe through `tail`/`grep`. Background anything over about 2 minutes and wait for it once.

## Git
Develop on the branch you were given; commit with a message that explains why; push only when asked or standing-authorised. No PRs unless asked.
Deeper references: `docs/ARCHITECTURE.md`, `docs/TEST_MATRIX.md`, `docs/WORKBENCH.md`, `docs/EXPLAIN.md`, `docs/VOICE.md`.
