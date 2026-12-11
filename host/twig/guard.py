"""Python twin of target/twigd/guard.c: twigd's deterministic guardrail layers
(reactive, warm-up, sliding miss budget, miss-rate CUSUM), same rules, same
answers.

The C core is what runs on the target; this twin is what the host models and
studies use, and host/tests/test_guard_c.py replays the C test's window
sequences through it and compares every output, so the two cannot drift.
Stdlib only, no I/O.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

KEEP = 64           # windows in the sliding budget (TWIG_GUARD_KEEP)
FULL = 1            # observe(): a full window, it feeds the tail fit
WARM_END = 2        # observe(): warm-up just ended, republish the guard
U32 = 2**32 - 1


@dataclass(frozen=True)
class Config:
    guard: int = 3
    warmup_guard: int = 1
    miss_budget: int = 3
    tail_min: int = 12
    window_cycles: int = 20
    rate_up: float = 0.0        # 0: rate layer off (see rate_params)
    rate_dn: float = 0.0
    rate_h: float = 0.0


def rate_params(cfg: Config, p0: float, h: float) -> Config | None:
    """cfg with the rate layer for an allowed per-window miss probability p0
    (p1 = 10 p0) and CUSUM threshold h; p0 = 0 turns it off; None when a
    value is outside its domain (as twig_guard_rate_params() returns -1)."""
    from dataclasses import replace
    if p0 == 0:
        return replace(cfg, rate_up=0.0, rate_dn=0.0, rate_h=0.0)
    if not (0 < p0 < 0.05 and 0 < h < 1000):
        return None
    p1 = 10.0 * p0
    return replace(cfg, rate_up=math.log(p1 / p0), rate_dn=math.log((1.0 - p1) / (1.0 - p0)), rate_h=h)


@dataclass
class Guard:
    gen: int = 0
    gen_misses: int = 0
    warm_n: int = 0
    ring: deque = field(default_factory=lambda: deque([0] * KEEP, maxlen=KEEP))
    cusum: float = 0.0

    @property
    def sum(self) -> int:
        return sum(self.ring)

    def new_table_gen(self) -> None:
        self.warm_n = 0

    def observe(self, cfg: Config, gen: int, table_gen: int, misses: int, cycles: int) -> int:
        if gen != self.gen:
            self.gen, self.gen_misses = gen, 0
            self.ring = deque([0] * KEEP, maxlen=KEEP)
            self.cusum = 0.0
        if cfg.rate_up > 0:
            self.cusum = max(0.0, self.cusum + (cfg.rate_up if misses else cfg.rate_dn))
        self.gen_misses = (self.gen_misses + misses) & U32
        self.ring.append(misses)
        if cycles < cfg.window_cycles:
            return 0
        r = FULL
        if gen == table_gen and self.warm_n < U32:
            self.warm_n += 1
            if self.warm_n == cfg.tail_min:
                r |= WARM_END
        return r

    def effective(self, cfg: Config, config_safe: bool) -> int:
        warm = self.warm_n < cfg.tail_min and not config_safe
        return min(cfg.guard, cfg.warmup_guard) if warm else cfg.guard

    def decide(self, cfg: Config, published_guard: int, breach: bool, misses: int, config_safe: bool) -> str:
        if breach or (published_guard and misses >= published_guard):
            return "warmup" if published_guard < cfg.guard else "reactive"
        if self.sum >= cfg.miss_budget and not config_safe:
            return "budget"
        if cfg.rate_up > 0 and self.cusum >= cfg.rate_h and not config_safe:
            return "rate"
        return "none"
