# Statistical validation

Everything on this page is **SIMULATION**: synthetic cycle times or synthetic
pair differences, generated on a Linux host. None of it is a QNX measurement.
It validates the *decision rules* (the guardrail's trip logic and the
analyser's tests) against known ground truth. Whether real QNX workloads
look like these models is exactly what a QNX run has to establish
(QNX_TARGET_VERIFICATION.md).

All numbers below are copied from committed evidence files, and each file
can be regenerated with the command shown. Runs are seeded, so regeneration
gives identical output.

## 1. The two-layer guardrail

twigd decides on rollback per telemetry window (`target/twigd/twigd.c`).
`host/twig/evt_study.py` applies the same rules in the same order (predictive,
then deterministic), with the same code twice over: the deterministic layers
are `host/twig/guard.py`, the twin of `target/twigd/guard.c`, and the fit is
`host/twig/evt.py`, the twin of `target/twigd/evt.c`. Each twin is checked
against its C original on shared vectors (`test_guard_c.py`, `test_evt_c.py`).
Before the guard core existed the study kept its own copy of these rules and
evaluated the deterministic layer first; switching to the shared core changed
no rollback count, only which layer is credited when both trip in the same
window (a handful of runs per scenario).

**Layer 1, deterministic** (always on, cannot be disabled):
- *window guard*: a window with ≥ `guard` misses rolls back (default 3);
- *warm-up guard*: while a non-default configuration has fewer than
  `tail_min` (12) full windows, a window with ≥ `warmup_guard` (1) miss rolls back;
- *miss budget*: ≥ `miss_budget` (3) misses within the last 64 windows rolls back;
- *miss-rate test*: a one-sided Bernoulli CUSUM on "this window had a miss".
  The allowed rate is p0 = `miss_rate_ppm` (1000, the same 0.1 % per window as
  the predictive threshold) against p1 = 10 p0: each window with a miss adds
  ln(p1/p0) = 2.303, each clean window adds ln((1−p1)/(1−p0)) = −0.00905,
  the sum never drops below 0, and it rolls back at h = `rate_h_milli`/1000
  (4.5). In plain terms: two misses within about 11 windows, or three within
  about 265. It resets with the budget when the generation changes,
  and `miss_rate_ppm 0` turns it off.

**Layer 2, predictive tail-risk early warning** (optional: `tail_risk_ppm 0` turns it off):
- fit a Gumbel distribution to the last 64 window maxima (method of moments);
- act only if the model checks pass: runs test, lag-1 autocorrelation
  |r1| < 2/√n, PWM GEV shape ξ ≤ 0.2, and non-zero variance;
- roll back when the k-sigma lower bound of P(window max > budget) exceeds
  `tail_risk_ppm` (default 1000 ppm, i.e. 1e-3 per window).

The predictive layer can only roll back *earlier* than layer 1. It never
prevents a deterministic rollback.

### What the predictive layer is, and what it is not

It is an **early warning**: "at the rate this variant's worst cycles are
growing, a deadline miss is likely soon". It lets twigd roll back *before*
the first miss, which the deterministic layer by definition cannot do.

It is **not** a certified worst-case execution time, and nothing in this
project should be read as a timing guarantee. In particular:

- The fit sees at most 64 window maxima. The `pwcet_1e6_ns` and
  `pwcet_1e9_ns` fields in `tail` events (names kept for ledger
  compatibility) are the model's 1e-6 and 1e-9 quantiles. They are
  **extrapolations** many orders of magnitude beyond the data, and are only
  as good as the assumptions below. They are logged for inspection; no
  decision uses them. The decision uses `p_exceed_lo` at the 1e-3 level,
  which is within reach of 64 samples.
- **Assumptions:** window maxima are (1) independent and (2) identically
  distributed within a configuration, and (3) their tail is light enough for a
  Gumbel model (GEV shape ξ ≤ 0). The checks for (1) and (3) are the runs
  test, |r1| < 2/√n and PWM ξ ≤ 0.2. They are weak on short samples: passing
  them removes obvious violations but proves nothing. Nothing checks (2)
  beyond restarting the fit when the flag generation changes.
- **When assumptions fail it stands down** (`model` ≠ `ok`, `acts: false` in
  the `tail` event), and only the deterministic layer acts. Scenario E and
  the `heavy_tail` study row show this.
- The **hard guarantee** is layer 1: a configuration that misses deadlines
  is rolled back after at most `guard` misses in a window, one miss during
  warm-up, `miss_budget` misses in 64 windows, or a miss rate the CUSUM
  shows is above `miss_rate_ppm`, whatever the model says.

Measurement-based probabilistic timing analysis (MBPTA) inspired the
method. Certified MBPTA needs controlled measurement protocols, hardware
randomisation or i.i.d. evidence, and far more samples. None of those are
claimed here.

### Ground truth

Each scenario has a generating model with a known, or simulated, probability
that a window's worst cycle exceeds the 1.5 ms budget (50 cycles per window).
A scenario "should roll back" when that probability is above the 1e-3 risk
threshold. Detection is measured on scenarios that should roll back, false
rollbacks on those that should not. Rates carry Wilson 95 % intervals.

### Default configuration (k = 1)

`cd host && python3 -m twig.evt_study --runs 400 --windows 300 --jobs 8 --out ../docs/evidence/sim/guardrail_study_k1.json`

| Scenario | True P(window max > budget) | Should roll back | Rollbacks | 95 % CI | Before first miss | By layer |
|---|---|---|---|---|---|---|
| safe | 1.53e-05 | no | 0/400 | 0.0000–0.0095 | 0 | – |
| borderline_safe | 3.07e-04 | no | 34/400 | 0.061–0.116 | 18 | predictive 33, warmup 1 |
| risky | 2.27e-03 | yes | 391/400 | 0.958–0.988 | 329 | predictive 382, rate 1, warmup 8 |
| very_risky | 2.73e-02 | yes | 400/400 | 0.991–1.000 | 254 | predictive 283, rate 4, warmup 113 |
| heavy_tail | 1.21e-02 | yes | **311/400** (was 206) | 0.734–0.816 | 20 | budget 36, predictive 47, rate 171, warmup 57 |
| dependent | < 1.5e-4 (0 of 20 000 simulated windows) | no | 0/400 | 0.0000–0.0095 | 0 | – |
| drift | rises to ≈ 1 (drift ends above budget) | yes | 400/400 | 0.991–1.000 | 275 | budget 15, predictive 360, rate 24, warmup 1 |

### Stricter predictive bound (k = 2)

`... --k 2 --out ../docs/evidence/sim/guardrail_study_k2.json`

| Scenario | True P(window max > budget) | Should roll back | Rollbacks | 95 % CI | Before first miss | By layer |
|---|---|---|---|---|---|---|
| safe | 1.53e-05 | no | 0/400 | 0.0000–0.0095 | 0 | – |
| borderline_safe | 3.07e-04 | no | 3/400 | 0.003–0.022 | 0 | warmup 3 |
| risky | 2.27e-03 | yes | 159/400 | 0.351–0.446 | 47 | budget 1, predictive 146, rate 1, warmup 11 |
| very_risky | 2.73e-02 | yes | 400/400 | 0.991–1.000 | 151 | budget 1, predictive 278, rate 11, warmup 110 |
| heavy_tail | 1.21e-02 | yes | **283/400** (was 168) | 0.661–0.750 | 0 | budget 45, rate 187, warmup 50 |
| dependent | < 1.5e-4 (0 of 20 000 simulated windows) | no | 0/400 | 0.0000–0.0095 | 0 | – |
| drift | rises to ≈ 1 (drift ends above budget) | yes | 400/400 | 0.991–1.000 | 153 | budget 29, predictive 317, rate 54 |

### Ablation: deterministic layer only

`... --no-predictive --out ../docs/evidence/sim/guardrail_study_deterministic_only.json`

| Scenario | True P(window max > budget) | Should roll back | Rollbacks | 95 % CI | Before first miss | By layer |
|---|---|---|---|---|---|---|
| safe | 1.53e-05 | no | 0/400 | 0.0000–0.0095 | 0 | – |
| borderline_safe | 3.07e-04 | no | 3/400 | 0.003–0.022 | 0 | warmup 3 |
| risky | 2.27e-03 | yes | 27/400 | 0.047–0.096 | 0 | budget 1, rate 15, warmup 11 |
| very_risky | 2.73e-02 | yes | 394/400 | 0.968–0.993 | 0 | budget 95, rate 182, warmup 117 |
| heavy_tail | 1.21e-02 | yes | **283/400** (was 168) | 0.661–0.750 | 0 | budget 45, rate 188, warmup 50 |
| dependent | < 1.5e-4 (0 of 20 000 simulated windows) | no | 0/400 | 0.0000–0.0095 | 0 | – |
| drift | rises to ≈ 1 (drift ends above budget) | yes | 400/400 | 0.991–1.000 | 0 | budget 191, rate 207, reactive 2 |

### What this shows, and what it does not

- **Safe variants are not rolled back**: 0/400 in every configuration (CI
  upper bound 0.95 %). The `dependent` scenario (AR(1) load, true risk below
  threshold) is never rolled back either.
- **The predictive layer is what stops risky variants early.** With k = 1,
  391/400 risky runs are rolled back, 329 of them *before any deadline was
  missed*. With the deterministic layer alone, only 27/400 are rolled back
  within 300 windows, and none before a miss.
- **The cost is false rollbacks near the threshold.** The `borderline_safe`
  variant (true risk 3.1e-4, a third of the threshold) is rolled back in
  34/400 runs (8.5 %, CI 6.2–11.6 %) at k = 1. k = 2 reduces that to 3/400,
  but detects only 158/400 risky runs. k = 1 is the default because a
  needless rollback costs an experiment, while a missed one costs deadlines.
  This is a policy choice, and it is configurable (`tail_k_milli`).
- **Heavy tails: the miss-rate test closes most of the gap.** For Pareto(α = 3)
  cycle times, the model correctly reports `heavy_tail` and stands down 78 %
  of the time. The fixed budget (3 in 64 windows) alone caught 206/400 runs
  (51.5 %) within 300 windows, because rare misses spaced more than 64 windows
  apart never add up. With the CUSUM rate test, 311/400 (77.8 %, CI 73.4–81.6 %)
  are rolled back, 171 of them by the rate test. With the predictive layer off,
  the figure rises from 168 to 283. The remaining runs are limited by the data:
  in 300 windows a heavy-tail run has about 3.6 windows with a miss on average,
  and no test can tell two isolated misses at that rate from bad luck at the
  allowed rate. The safe, `borderline_safe` and `dependent` rows did not change
  (0, 34 and 0 rollbacks at k = 1; 0, 3 and 0 deterministic-only), so the test
  added no false rollbacks in this study.
- **The rate test's own error rates** (`python3 -m twig.evt_study --rate-arl`,
  `docs/evidence/sim/guardrail_rate_arl.json`, independent windows): mean
  windows until the rate test alone rolls back a configuration whose windows
  miss with probability p: 8.1·10^8 at p = 1e-5, 560 000 at p = 3e-4 (31 hours
  of 0.2 s windows), 28 700 at p = p0 = 1e-3 (1.6 hours), 4 000 at 2.3e-3,
  255 at 1.2e-2, 101 at 2.7e-2. A configuration that misses at exactly the
  allowed rate is eventually rolled back. That is the limit doing its job,
  because a CUSUM has no "accept" state; `rate_h_milli` trades that horizon
  against detection speed.
- **Gradual degradation** (drift) is always caught, 274/400 times before the
  first miss.
- The runs and autocorrelation tests are weak on 12–64 samples. Passing them
  does not prove independence; it only removes obvious violations.

## 2. The analyser's tests

`host/twig_analyze.py` judges experiments on per-pair differences between
adjacent control and treatment blocks (switchback). It reports a paired
t-test and an always-valid mSPRT p-value. A p-value is never reported as 0:
it is floored at 1e-300 and displayed as `< 1e-300`.

Beside the tests it reports estimates (`effect` in the JSON, a second table
in `--markdown`); they never change a verdict:

- the (1 − α) t interval of the mean pair difference, also in % of the
  control mean, and the standardised effect d_z = mean / sd of the differences;
- `mde_80`: the smallest true difference this many pairs detect with 80 %
  power. An INCONCLUSIVE run with a large `mde_80` was underpowered, not a
  sign that the treatment does nothing;
- the interval of the treatment/control p99 ratio (geometric mean of
  per-pair ratios), which shows how much the latency non-inferiority test
  had to work with;
- with `--plan-effect PCT [--power 0.8]`: the pairs (two blocks each) needed
  to detect a PCT % change, using this run's spread as the pilot estimate.

Power is computed from the noncentral t distribution (numerical integration
over the chi distribution, standard library only), not from the
shifted-central-t shortcut, which at 5 pairs gives 0.095 where simulation
gives 0.13. Checks (`host/tests/test_analyze.py`): t quantiles match scipy to
1e-7; pairs needed match the standard tables (d = 0.5 → 34, d = 1 → 10,
d = 0.2 at 90 % → 265); power matches 20,000 simulated experiments at 5 pairs
within 0.008 and the power row below at 50 pairs; the 95 % interval covers
the true difference in 95 % of 3,000 simulated runs (±1.2 %).

On the committed evidence (`python3 host/twig_analyze.py EVENTS --markdown
--plan-effect 5`), `ab-kalman` cuts the metric by 30–100 % (95 % CI) on every
platform, but its p99 ratio interval on the x86_64 QEMU VM is 0.26–7.7,
which is why that run is BETTER_BUT_LATENCY_UNPROVEN; ten pairs can only
detect changes of about ±40–70 %, and a ±5 % effect would need 549–1511 pairs.

Monte-Carlo calibration, 4000 replications per cell, α = 0.05:

`cd host && python3 -m twig.calibration > ../docs/evidence/sim/analyser_calibration.json`

| Case | Pairs | t-test rejects (95 % CI) | mSPRT rejects (95 % CI) |
|---|---|---|---|
| AA_normal | 5 | 0.049 (0.043–0.056) | 0.043 (0.037–0.049) |
| AA_normal | 15 | 0.054 (0.047–0.061) | 0.020 (0.016–0.025) |
| AA_normal | 50 | 0.049 (0.042–0.056) | 0.017 (0.013–0.021) |
| AA_heavy_t3 | 5 | 0.031 (0.026–0.037) | 0.028 (0.023–0.033) |
| AA_heavy_t3 | 15 | 0.046 (0.040–0.053) | 0.014 (0.011–0.018) |
| AA_heavy_t3 | 50 | 0.041 (0.035–0.048) | 0.034 (0.029–0.040) |
| AA_aa_lognormal_blocks | 5 | 0.028 (0.023–0.033) | 0.020 (0.016–0.025) |
| AA_aa_lognormal_blocks | 15 | 0.035 (0.029–0.041) | 0.016 (0.012–0.020) |
| AA_aa_lognormal_blocks | 50 | 0.040 (0.034–0.046) | 0.043 (0.037–0.050) |
| AA_aa_drift_random_order | 5 | 0.050 (0.044–0.057) | 0.044 (0.038–0.051) |
| AA_aa_drift_random_order | 15 | 0.047 (0.041–0.054) | 0.020 (0.016–0.025) |
| AA_aa_drift_random_order | 50 | 0.057 (0.050–0.064) | 0.023 (0.019–0.028) |
| AA_skewed_exp | 5 | 0.124 (0.114–0.135) | 0.116 (0.106–0.126) |
| AA_skewed_exp | 15 | 0.088 (0.080–0.098) | 0.046 (0.040–0.053) |
| AA_skewed_exp | 50 | 0.074 (0.066–0.083) | 0.047 (0.041–0.054) |
| power_normal | 5 | 0.133 (0.122–0.143) | 0.116 (0.107–0.127) |
| power_normal | 15 | 0.435 (0.419–0.450) | 0.238 (0.226–0.252) |
| power_normal | 50 | 0.934 (0.926–0.942) | 0.732 (0.718–0.745) |

- **A/A false-positive rate.** Under the null, a pair difference is the
  difference of two identically distributed blocks, so it is symmetric. This
  holds for skewed metrics (`aa_lognormal_blocks`) and for drift with the
  in-pair order randomised (`aa_drift_random_order`, which twigd does). In
  all these cases the t-test rejects at or below 5 % within its CI. The
  mSPRT p-value is conservative (≈ 2–4 %).
- **Stress case, outside the design.** Strongly skewed *differences*
  (`skewed_exp`) inflate the t-test to 12 % at 5 pairs. Such differences
  cannot arise from a randomised A/A switchback. They would indicate a
  carry-over effect, which washout cycles are there to prevent. mSPRT is
  also above α at 5 pairs. Use at least 15 pairs.
- **Power.** For an effect of 0.5 SD of the pair difference, the t-test
  has 43 % power at 15 pairs and 93 % at 50. mSPRT pays for being valid at
  any stopping time: 24 % and 73 %. Small experiments miss small effects.
  A result of `INCONCLUSIVE` means exactly that.

## 3. Not validated

- No QNX measurement of real cycle-time distributions. The guardrail's
  defaults are tuned on synthetic models only.
- No validation of the EVT fit's *timing* on target (a closed-form fit with
  no allocation, but unmeasured on QNX).
- Release jitter is not measured at all (ENGINEERING_FINDINGS.md T15).
- The A/A experiments on a real target, which would calibrate the whole
  pipeline end to end, have not been run.
