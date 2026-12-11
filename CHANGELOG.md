# Changelog

All notable changes. Dates are UTC. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/) (`host/twig/__init__.py`,
`TWIG_PROTO` in `target/include/twig/twig.h` for the target protocol).

## [Unreleased]

### Added
- Release-time deadlines: `twig_cycle_begin_at()` and `twig_app_t.deadline_ns`
  judge a cycle by its response time from release as well as its execution
  time; windows carry `timed`, `late`, `rel_max_ns`, `resp_max_ns`
  (`TWIG_PROTO` 3). Opt-in per application (`ecu_thermal -D`).
- Guardrail "rate" layer: a Bernoulli CUSUM on the miss rate
  (`miss_rate_ppm`, `rate_h_milli`) catches sporadic heavy-tail misses the
  window and budget layers let through.
- `twig why --chrome-trace OUT.json`: the kernel-trace timeline as Trace
  Event Format JSON for Perfetto and chrome://tracing.
- Analyser estimates: confidence intervals of the metric difference and the
  p99 ratio, d_z, the smallest detectable effect, and `--plan-effect` sample
  sizes from the exact noncentral t.
- Ledger signatures: `twig sig verify` and gate rule TG013 check
  `ssh-keygen -Y sign` signatures (Ed25519) with the standard library.
- Fuzzing: seeded mutation tests for the Python parsers and a hostile-client
  message fuzzer for twigd under ASan/UBSan.
- Packaging: `pyproject.toml` (`pip install .` gives `twig` and
  `twig-analyze`), a CI job that installs the wheel and runs it, pinned ruff
  lint for bug-shaped findings, SECURITY.md and this changelog.

### Changed
- twigd's deterministic guardrail is a pure C core (`target/twigd/guard.c`)
  with a Python twin cross-checked against it; the statistical study uses the
  twin, so the study and twigd cannot drift apart.
- The knowledge notes and eval suites moved from `host/kb` and `host/evals`
  to `host/twig/data/` so that they ship in the package.

### Fixed
- Capsule validation crashed on a non-object `execution_status` (found by
  the fuzzer).
- The linux-sim pulse emulation leaked one allocation per pulse (found under
  ASan by the message fuzzer).

## [0.1.0]

The QNX 8.0 hackathon release: twigd, libtwig and twigctl; TwigBench
scenarios A–K and T with committed QNX VM evidence (x86_64 and aarch64le);
`twig gate`, `twig why`, the console and TWIG Exchange. Not tagged in git.
