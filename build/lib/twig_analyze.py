#!/usr/bin/env python3
"""Analyse a twigd events.jsonl captured on a QNX target.

Statistics are computed on *blocks* of the paired switchback schedule, never
on individual cycles, because consecutive cycles of a control loop are
autocorrelated. Each pair of adjacent blocks holds one control and one
treatment block in random order, so per-pair differences are independent.

Per experiment:
  * quality metric (lower is better by default): paired t-test on per-pair
    differences, plus an always-valid mSPRT p-value (Johari et al., 2017) so
    the result stays valid even if someone watched it while it ran;
  * latency: one-sided paired non-inferiority test on block p99, margin 10 %
    of the control p99;
  * estimates beside the tests (under "effect", so the tested fields keep
    their meaning): the (1 - alpha) confidence interval of the mean paired
    difference, also in % of the control mean, the standardised effect d_z,
    the smallest difference this many pairs could detect with 80 % power, and
    the confidence interval of the treatment/control p99 ratio;
  * with --plan-effect PCT: the pairs (and blocks) needed to detect a PCT %
    change with the chosen power, from the variance this run observed;
  * guardrail trips and measured on-target rollback latency.

Standard library only, so it also runs with python3 on the QNX target.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field

ALPHA = 0.05
# A p-value is never reported as 0: below this it is reported as "< 1e-300"
# (an exact 0 would claim certainty no finite sample gives).
P_FLOOR = 1e-300


def fmt_p(p) -> str:
    if not isinstance(p, (int, float)) or p != p:
        return "–"
    return "< 1e-300" if p <= P_FLOOR else f"{p:.1e}" if p < 1e-4 else f"{p:.3g}"
NONINF_MARGIN = 0.10


# ------------------------------------------------------------ distributions --

def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c if abs(c) > 1e-300 else 1e300
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c if abs(c) > 1e-300 else 1e300
        de = d * c
        h *= de
        if abs(de - 1.0) < 1e-14:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbt) * _betacf(b, a, 1.0 - x) / b


def t_ppf(q: float, df: float) -> float:
    """Quantile of Student's t (inverse of t_cdf) by bisection: t_cdf is
    monotone, so 200 halvings of a bracketing interval reach double precision."""
    if not 0.0 < q < 1.0:
        raise ValueError("t_ppf needs 0 < q < 1")
    if q < 0.5:
        return -t_ppf(1.0 - q, df)
    lo, hi = 0.0, 1.0
    while t_cdf(hi, df) < q:
        lo, hi = hi, hi * 2.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if t_cdf(mid, df) < q:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1e-12 * max(1.0, hi):
            break
    return 0.5 * (lo + hi)


def _phi(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def nct_sf(x: float, df: float, ncp: float, steps: int = 2000) -> float:
    """P(T > x) for the noncentral t with df degrees of freedom and
    noncentrality ncp. T = (Z + ncp) / W with W = sqrt(chi2_df / df), so
    P(T > x) = E_W[Phi(ncp - x W)]; the expectation is integrated with
    Simpson's rule over W within 12 of its standard deviations of 1."""
    sw = 1.0 / math.sqrt(2.0 * df)
    lo, hi = max(0.0, 1.0 - 12.0 * sw), 1.0 + 12.0 * sw
    h = (hi - lo) / steps
    k = df / 2.0
    lc = math.log(2.0 * df) - math.lgamma(k) - k * math.log(2.0)

    def f(w):
        if w <= 0.0:
            return 0.0 if df > 1 else math.exp(lc) * _phi(ncp)   # df = 1: W = |Z| has density 2*phi(0) at 0
        v = df * w * w                                            # density of W from the chi-square of v
        dens = math.exp(lc + math.log(w) + (k - 1.0) * math.log(v) - v / 2.0)
        return dens * _phi(ncp - x * w)
    acc = f(lo) + f(hi)
    for i in range(1, steps):
        acc += (4.0 if i % 2 else 2.0) * f(lo + i * h)
    return min(1.0, max(0.0, acc * h / 3.0))


def power_paired(n: int, effect: float, sd_d: float, alpha: float) -> float:
    """Exact power of the two-sided paired t-test with n pairs against a true
    mean difference `effect` when pair differences have sd `sd_d`, from the
    noncentral t (checked against simulation and power tables in the tests)."""
    if n < 2 or sd_d <= 0:
        return float("nan")
    df, ncp = n - 1, abs(effect) * math.sqrt(n) / sd_d
    tc = t_ppf(1.0 - alpha / 2.0, df)
    return nct_sf(tc, df, ncp) + (1.0 - nct_sf(-tc, df, ncp))


def pairs_needed(effect: float, sd_d: float, alpha: float, power: float = 0.8, cap: int = 10**7):
    """Smallest number of pairs whose paired t-test reaches `power` for a true
    difference `effect`. None when the effect is zero or the cap is passed."""
    if effect == 0 or sd_d <= 0 or not 0 < power < 1:
        return None
    hi = 2
    while power_paired(hi, effect, sd_d, alpha) < power:
        hi *= 2
        if hi > cap:
            return None
    lo = max(2, hi // 2)
    while lo < hi:                               # power grows with n: binary search
        mid = (lo + hi) // 2
        if power_paired(mid, effect, sd_d, alpha) >= power:
            hi = mid
        else:
            lo = mid + 1
    return lo


def mde(n: int, sd_d: float, alpha: float, power: float = 0.8) -> float:
    """Smallest true |difference| that n pairs detect with `power`: power
    grows with the effect, so bisection inverts power_paired."""
    lo, hi = 0.0, sd_d
    while power_paired(n, hi, sd_d, alpha) < power:
        lo, hi = hi, hi * 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if power_paired(n, mid, sd_d, alpha) < power:
            lo = mid
        else:
            hi = mid
    return hi


def mean_ci(d: list[float], alpha: float) -> tuple[float, float]:
    """(1 - alpha) t interval of the mean of d."""
    m, h = mean(d), t_ppf(1.0 - alpha / 2.0, len(d) - 1) * sd(d) / math.sqrt(len(d))
    return m - h, m + h


def t_cdf(t: float, df: float) -> float:
    x = df / (df + t * t)
    tail = 0.5 * betainc(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def mean(v):
    return sum(v) / len(v)


def sd(v):
    m = mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def paired_t(d: list[float]) -> tuple[float, float]:
    """Two-sided paired t-test on differences d. Returns (t, p), p >= P_FLOOR.
    The two-sided tail is I_x(df/2, 1/2) computed directly (1 - cdf would
    cancel to 0 for large t). Zero variance with a non-zero mean has t = inf:
    p is reported at the floor, and analyse() notes that the test degenerated."""
    n = len(d)
    if n < 2:
        return 0.0, 1.0
    s = sd(d)
    if s == 0.0:
        return (0.0, 1.0) if mean(d) == 0.0 else (math.copysign(math.inf, mean(d)), P_FLOOR)
    t = mean(d) / (s / math.sqrt(n))
    df = n - 1
    return t, min(1.0, max(P_FLOOR, betainc(df / 2.0, 0.5, df / (df + t * t))))


def msprt_pvalue(d: list[float]) -> float:
    """Always-valid p-value for H0: E[d] = 0 with a N(0, tau^2) mixture,
    tau^2 = sigma^2 (plug-in sample variance of all pairs)."""
    if len(d) < 2:
        return 1.0
    var = sd(d) ** 2
    if var == 0.0:
        return 1.0 if mean(d) == 0.0 else P_FLOOR
    tau2, log_lam_max, s = var, 0.0, 0.0
    for n, x in enumerate(d, 1):
        s += x
        dbar = s / n
        log_lam = 0.5 * math.log(var / (var + n * tau2)) + \
            n * n * tau2 * dbar * dbar / (2.0 * var * (var + n * tau2))
        log_lam_max = max(log_lam_max, log_lam)
    return max(P_FLOOR, math.exp(-log_lam_max))   # log space: strong effects overflow exp()


# ---------------------------------------------------------------- analysis --

@dataclass
class Experiment:
    id: str
    spec: dict = field(default_factory=dict)
    blocks: list[dict] = field(default_factory=list)
    end: dict | None = None
    rollbacks: list[dict] = field(default_factory=list)


def load(path: str) -> tuple[dict[str, Experiment], list[dict], list[dict]]:
    exps: dict[str, Experiment] = {}
    applied: list[dict] = []
    other: list[dict] = []
    current: Experiment | None = None
    with open(path, encoding="utf-8") as f:
        for ln, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path}:{ln}: invalid JSON: {exc}") from None
            kind = e.get("ev")
            if kind == "exp_start":
                current = exps.setdefault(e["id"], Experiment(e["id"]))
                current.spec = e
            elif kind == "block" and e.get("id") in exps:
                exps[e["id"]].blocks.append(e)
            elif kind == "exp_end" and e.get("id") in exps:
                exps[e["id"]].end = e
            elif kind == "rollback" and current is not None:
                current.rollbacks.append(e)
            elif kind == "rollback_applied":
                applied.append(e)
            else:
                other.append(e)
    return exps, applied, other


def pairs(blocks: list[dict], key: str) -> tuple[list[float], list[float], list[float]]:
    """Per-pair (treatment - control) differences of `key`, plus the per-pair
    control and treatment values. Partial or empty blocks void their pair."""
    by = {b["block"]: b for b in blocks}
    d, c_vals, t_vals = [], [], []
    for p in range(0, max(by) + 1 if by else 0, 2):
        a, b = by.get(p), by.get(p + 1)
        if not a or not b or a["partial"] or b["partial"]:
            continue
        if a["metric_n"] == 0 or b["metric_n"] == 0 or a["cycles"] == 0 or b["cycles"] == 0:
            continue
        c, t = (a, b) if a["arm"] == "C" else (b, a)
        d.append(t[key] - c[key])
        c_vals.append(c[key])
        t_vals.append(t[key])
    return d, c_vals, t_vals


def analyse(x: Experiment, higher_is_better: bool = False) -> dict:
    r: dict = {"id": x.id, "key": x.spec.get("key"), "control": x.spec.get("control"),
               "treatment": x.spec.get("treatment"), "blocks_reported": len(x.blocks),
               "control_name": x.spec.get("control_name", x.spec.get("control")),
               "treatment_name": x.spec.get("treatment_name", x.spec.get("treatment")),
               "state": (x.end or {}).get("state", "incomplete"),
               "trips": (x.end or {}).get("trips", 0)}
    d, c, t = pairs(x.blocks, "metric_mean")
    r["pairs"] = len(d)
    if len(d) >= 2:
        tstat, p = paired_t(d)
        r["metric"] = {"control_mean": mean(c), "treatment_mean": mean(t),
                       "delta": mean(d), "delta_pct": 100.0 * mean(d) / mean(c) if mean(c) else None,
                       "t": tstat, "p": p, "p_always_valid": msprt_pvalue(d)}
        if sd(d) == 0.0 and mean(d) != 0.0:
            r["metric"]["note"] = "every pair had the same difference: the t-test degenerates; p is a floor, not an estimate"
        r["effect"] = _effect(d, c, higher_is_better)
    dl, cl, tl = pairs(x.blocks, "p99_ns")
    if len(dl) >= 2:
        margin = NONINF_MARGIN * mean(cl)
        s = sd(dl)
        if s == 0.0:
            # identical differences (p99 is bucketed, so this happens): decided
            # exactly by mean - margin; the floor stands for "no sampling doubt"
            p_ni = P_FLOOR if mean(dl) < margin else 1.0
        else:
            p_ni = max(P_FLOOR, t_cdf((mean(dl) - margin) / (s / math.sqrt(len(dl))), len(dl) - 1))
        r["latency_p99"] = {"control_ns": mean(cl), "treatment_ns": mean(tl),
                            "margin_ns": margin, "p_noninferior": p_ni}
        if s == 0.0:
            r["latency_p99"]["note"] = "no variance across pairs: decided by the sign of mean(diff) - margin"
        if all(v > 0 for v in cl + tl):
            # per-pair log ratio: its t interval, exponentiated, bounds the
            # geometric-mean ratio of treatment to control p99
            lr = [math.log(b / a) for a, b in zip(cl, tl)]
            lo, hi = mean_ci(lr, ALPHA) if sd(lr) > 0 else (mean(lr), mean(lr))
            r.setdefault("effect", {})["p99_ratio"] = {"estimate": math.exp(mean(lr)),
                                                       "ci": [math.exp(lo), math.exp(hi)]}
    r["verdict"] = verdict(r, higher_is_better)
    return r


def _effect(d: list[float], c: list[float], higher_is_better: bool) -> dict:
    """Estimates for the metric difference; nothing here changes a verdict."""
    s, cm, n = sd(d), mean(c), len(d)
    e: dict = {"confidence": 1.0 - ALPHA, "pairs": n}
    if s == 0.0:
        e["delta_ci"] = [mean(d), mean(d)]
        e["note"] = "no variance across pairs: the interval is a point and power is undefined"
    else:
        e["delta_ci"] = list(mean_ci(d, ALPHA))
        e["sd_d"] = s
        e["d_z"] = mean(d) / s
        e["mde_80"] = mde(n, s, ALPHA)
    if cm:
        e["delta_pct_ci"] = sorted(100.0 * v / cm for v in e["delta_ci"])
        if "mde_80" in e:
            e["mde_80_pct"] = 100.0 * e["mde_80"] / abs(cm)
    return e


def plan(r: dict, effect_pct: float, power: float = 0.8) -> dict | None:
    """Pairs needed to detect a change of effect_pct % of this run's control
    mean, using this run's spread of pair differences as the pilot estimate."""
    m, e = r.get("metric"), r.get("effect") or {}
    if not m or not m.get("control_mean") or "sd_d" not in e:
        return None
    sd_d = e["sd_d"]
    effect = abs(m["control_mean"]) * effect_pct / 100.0
    n = pairs_needed(effect, sd_d, ALPHA, power)
    return {"effect_pct": effect_pct, "power": power, "alpha": ALPHA, "sd_of_pair_differences": sd_d,
            "pairs_needed": n, "blocks_needed": 2 * n if n else None,
            "pilot_pairs": e["pairs"], "note": "the variance is estimated from this run; with few pilot pairs "
            "it is uncertain, so treat the count as a lower bound"}


def verdict(r: dict, higher_is_better: bool) -> str:
    if r["trips"] or r["state"] == "aborted":
        return "REJECT_TREATMENT_GUARDRAIL" if r["trips"] else "ABORTED"
    m = r.get("metric")
    if not m:
        return "INSUFFICIENT_DATA"
    better = m["delta"] > 0 if higher_is_better else m["delta"] < 0
    if m["p"] < ALPHA and not better:
        return "KEEP_CONTROL"
    if m["p"] < ALPHA and better:
        lat = r.get("latency_p99")
        if lat and lat["p_noninferior"] < ALPHA:
            return "SHIP_TREATMENT"
        return "BETTER_BUT_LATENCY_UNPROVEN"
    return "INCONCLUSIVE"


def summarise(path: str, higher_is_better: bool = False, plan_effect: float | None = None,
              power: float = 0.8) -> dict:
    exps, applied, other = load(path)
    results = [analyse(x, higher_is_better) for x in exps.values()]
    if plan_effect is not None:
        for r in results:
            r["plan"] = plan(r, plan_effect, power)
    aa = [r for r in results if r["id"].startswith("aa") and "metric" in r]
    lat = sorted(a["latency_us"] for a in applied)
    out = {"experiments": results,
           "rollback_latency_us": {"n": len(lat), "max": lat[-1] if lat else None,
                                   "p50": lat[len(lat) // 2] if lat else None},
           "aa_calibration": {"n": len(aa),
                              "false_positives": sum(1 for r in aa if r["metric"]["p"] < ALPHA)},
           "drops": sum(e.get("lost", 0) for e in other if e.get("ev") == "drop"),
           "torn": sum(1 for e in other if e.get("ev") == "torn"),
           # per application: twigbench's microbenchmark deliberately floods its
           # own ring, which must not be read as the application losing data
           "by_app": _by_app(applied, other),
           "admission_rejections": [e for e in other if e.get("ev") == "admission" and not e.get("ok")]}
    return out


def _by_app(applied: list[dict], other: list[dict]) -> dict:
    out: dict = {}
    def slot(app):
        return out.setdefault(app or "?", {"windows_dropped": 0, "torn_reads": 0, "rollbacks": 0,
                                           "rollback_latency_us": []})
    for e in other:
        if e.get("ev") == "drop":
            slot(e.get("app"))["windows_dropped"] += e.get("lost", 0)
        elif e.get("ev") == "torn":
            slot(e.get("app"))["torn_reads"] += 1
    for a in applied:
        x = slot(a.get("app"))
        x["rollbacks"] += 1
        x["rollback_latency_us"].append(a["latency_us"])
    for x in out.values():
        lat = sorted(x.pop("rollback_latency_us"))
        x["rollback_latency_us"] = {"n": len(lat), "p50": lat[len(lat) // 2] if lat else None,
                                    "max": lat[-1] if lat else None}
    return out


def markdown(s: dict) -> str:
    lines = ["| experiment | flag | C→T | pairs | metric Δ% | p | p (always-valid) | p99 C→T (µs) | verdict |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in s["experiments"]:
        m, l = r.get("metric", {}), r.get("latency_p99", {})
        fmt = lambda v, f: (f % v) if isinstance(v, (int, float)) else "–"
        lines.append(f"| {r['id']} | {r['key']} | {r['control_name']}→{r['treatment_name']} | {r['pairs']} | "
                     f"{fmt(m.get('delta_pct'), '%+.1f')} | {fmt_p(m.get('p'))} | "
                     f"{fmt_p(m.get('p_always_valid'))} | "
                     f"{fmt(l.get('control_ns', 0) / 1000 if l else None, '%.1f')}→"
                     f"{fmt(l.get('treatment_ns', 0) / 1000 if l else None, '%.1f')} | **{r['verdict']}** |")
    est = [r for r in s["experiments"] if r.get("effect")]
    if est:
        f2 = lambda v: "–" if v is None else f"{v:+.1f}"
        lines += ["", f"| experiment | metric Δ% {100 * (1 - ALPHA):.0f} % CI | d_z | smallest Δ% detectable (80 % power) | "
                      "p99 ratio T/C (CI) | pairs needed |", "|---|---|---|---|---|---|"]
        for r in est:
            e, pl = r["effect"], r.get("plan")
            ci = e.get("delta_pct_ci")
            pr = e.get("p99_ratio")
            need = ("–" if not pl else f"{pl['pairs_needed']} for ±{pl['effect_pct']:g} %" if pl["pairs_needed"]
                    else "over 10^7")
            lines.append(f"| {r['id']} | {f2(ci[0]) + ' … ' + f2(ci[1]) if ci else '–'} | "
                         f"{'%.2f' % e['d_z'] if 'd_z' in e else '–'} | "
                         f"{'±%.1f' % e['mde_80_pct'] if 'mde_80_pct' in e else '–'} | "
                         f"{'%.3f (%.3f … %.3f)' % (pr['estimate'], *pr['ci']) if pr else '–'} | {need} |")
    rb, aa = s["rollback_latency_us"], s["aa_calibration"]
    lines += ["", f"- On-target rollback latency, all applications (first deadline miss → safe variant running): "
                  f"n={rb['n']}, p50={rb['p50']} µs, max={rb['max']} µs",
              f"- A/A calibration: {aa['false_positives']}/{aa['n']} false positives at α={ALPHA}"
              if aa["n"] else "- A/A calibration: no A/A experiments in this log",
              "", "| application | rollbacks | rollback latency p50 / max (µs) | windows dropped | torn reads |",
              "|---|---|---|---|---|"]
    for app, x in sorted(s.get("by_app", {}).items()):
        r = x["rollback_latency_us"]
        lines.append(f"| {app} | {x['rollbacks']} | {r['p50'] if r['n'] else '–'} / {r['max'] if r['n'] else '–'} | "
                     f"{x['windows_dropped']} | {x['torn_reads']} |")
    if "twigbench" in s.get("by_app", {}):
        lines.append("\n*twigbench* is the microbenchmark: it runs cycles back to back on purpose, so it "
                     "overflows its own telemetry ring, and its rollbacks are its 50 timed trials. "
                     "Application rows are the ones to judge.")
    return "\n".join(lines)


def follow(path: str, higher_is_better: bool, interval: float, once: bool = False) -> None:
    """Live view while experiments run. Uses the always-valid p-value, so
    watching continuously and stopping early does not inflate false
    positives; the fixed-horizon p is shown only for reference."""
    seen: dict[str, tuple] = {}
    last_size = -1
    while True:
        size = os.path.getsize(path) if os.path.exists(path) else -1
        if size != last_size:
            last_size = size
            if size > 0:
                for r in summarise(path, higher_is_better)["experiments"]:
                    m = r.get("metric", {})
                    key = (r["pairs"], r["state"], r["trips"])
                    if seen.get(r["id"]) == key:
                        continue
                    seen[r["id"]] = key
                    pav = m.get("p_always_valid")
                    hint = ""
                    if r["state"] == "incomplete" and pav is not None and pav < ALPHA:
                        hint = "  << decision reached: safe to stop early (twigctl abort)"
                    print(f"[{r['id']}] state={r['state']} pairs={r['pairs']} "
                          f"delta%={m.get('delta_pct', float('nan')):+.2f} "
                          f"p_av={fmt_p(pav)} "
                          f"trips={r['trips']} verdict={r['verdict']}{hint}", flush=True)
        if once:
            return
        time.sleep(interval)


def main(argv=None) -> int:
    global ALPHA, NONINF_MARGIN
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("events", help="events.jsonl written by twigd")
    ap.add_argument("--higher-is-better", action="store_true")
    ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--alpha", type=float, default=ALPHA, help="significance level (default 0.05)")
    ap.add_argument("--margin", type=float, default=NONINF_MARGIN,
                    help="p99 non-inferiority margin as a fraction of control (default 0.10)")
    ap.add_argument("--follow", action="store_true", help="live: re-analyse as the log grows")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--plan-effect", type=float, metavar="PCT",
                    help="pairs needed to detect a PCT %% change of the metric, from this run's variance")
    ap.add_argument("--power", type=float, default=0.8, help="power for --plan-effect (default 0.8)")
    a = ap.parse_args(argv)
    if not 0 < a.alpha < 1 or a.margin < 0:
        ap.error("need 0 < alpha < 1 and margin >= 0")
    if a.plan_effect is not None and (a.plan_effect <= 0 or not 0 < a.power < 1):
        ap.error("need --plan-effect > 0 and 0 < --power < 1")
    ALPHA, NONINF_MARGIN = a.alpha, a.margin
    if a.follow:
        try:
            follow(a.events, a.higher_is_better, a.interval)
        except KeyboardInterrupt:
            return 0
    s = summarise(a.events, a.higher_is_better, a.plan_effect, a.power)
    print(markdown(s) if a.markdown else json.dumps(s, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
