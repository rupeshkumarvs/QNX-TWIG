"""Python twin of target/twigd/guard.c: twigd's deterministic guardrail layers
(reactive, warm-up, sliding miss budget), same rules, same answers.

The C core is what runs on the target; this twin is what the host models and
studies use, and host/tests/test_guard_c.py replays the C test's window
sequences through it and compares every output, so the two cannot drift.
Stdlib only, no I/O.
"""
from __future__ import annotations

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


@dataclass
class Guard:
    gen: int = 0
    gen_misses: int = 0
    warm_n: int = 0
    ring: deque = field(default_factory=lambda: deque([0] * KEEP, maxlen=KEEP))

    @property
    def sum(self) -> int:
        return sum(self.ring)

    def new_table_gen(self) -> None:
        self.warm_n = 0

    def observe(self, cfg: Config, gen: int, table_gen: int, misses: int, cycles: int) -> int:
        if gen != self.gen:
            self.gen, self.gen_misses = gen, 0
            self.ring = deque([0] * KEEP, maxlen=KEEP)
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
        return "none"
