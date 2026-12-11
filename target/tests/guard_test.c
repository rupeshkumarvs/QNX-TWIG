/*
 * guard_test — the deterministic guardrail core (twigd/guard.c) on fixed
 * window sequences. Two parts:
 *   1. golden cases with known answers (exit 1 on any failure);
 *   2. seeded random sequences driven the way twigd drives the core, one
 *      JSON line per window with its inputs and every output, which
 *      host/tests/test_guard_c.py replays through host/twig/guard.py and
 *      compares field by field.
 * Portable C: runs on the host and, copied over, on a QNX target.
 */
#include "guard.h"

#include <stdio.h>
#include <string.h>

static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); fails++; } } while (0)

static twig_guard_cfg_t CFG = { .guard = 3, .warmup_guard = 1, .miss_budget = 3, .tail_min = 12,
                                .window_cycles = 20 };

static void golden(void)
{
    twig_guard_t g;
    memset(&g, 0, sizeof g);
    /* A new non-default config starts warm: the stricter guard applies. */
    CHECK(twig_guard_effective(&g, &CFG, 0) == 1);
    CHECK(twig_guard_effective(&g, &CFG, 1) == 3);              /* safe config: normal guard */
    CHECK(twig_guard_decide(&g, &CFG, 1, 1, 1, 0) == TWIG_GUARD_WARMUP);
    /* Twelve full windows at the table generation end the warm-up, once. */
    unsigned o = 0;
    for (int i = 0; i < 12; i++) o = twig_guard_observe(&g, &CFG, 5, 5, 0, 20);
    CHECK(o == (TWIG_GUARD_FULL | TWIG_GUARD_WARM_END) && g.warm_n == 12);
    CHECK(twig_guard_observe(&g, &CFG, 5, 5, 0, 20) == TWIG_GUARD_FULL);
    CHECK(twig_guard_effective(&g, &CFG, 0) == 3);
    /* Short windows count misses but not towards warm-up. */
    CHECK(twig_guard_observe(&g, &CFG, 5, 5, 1, 7) == 0 && g.warm_n == 13 && g.sum == 1);
    /* Reactive: 3 misses in one window at the normal guard. */
    CHECK(twig_guard_decide(&g, &CFG, 3, 0, 3, 0) == TWIG_GUARD_REACTIVE);
    CHECK(twig_guard_decide(&g, &CFG, 3, 0, 2, 0) == TWIG_GUARD_NONE);
    /* Budget: 3 misses spread over windows, never 3 in one. */
    twig_guard_observe(&g, &CFG, 5, 5, 1, 20);
    CHECK(twig_guard_decide(&g, &CFG, 3, 0, 1, 0) == TWIG_GUARD_NONE);
    twig_guard_observe(&g, &CFG, 5, 5, 1, 20);
    CHECK(g.sum == 3 && twig_guard_decide(&g, &CFG, 3, 0, 1, 0) == TWIG_GUARD_BUDGET);
    CHECK(twig_guard_decide(&g, &CFG, 3, 0, 1, 1) == TWIG_GUARD_NONE);   /* safe config: no budget */
    /* The budget slides: 64 clean windows later it has forgotten them. */
    for (unsigned i = 0; i < TWIG_GUARD_KEEP; i++) twig_guard_observe(&g, &CFG, 5, 5, 0, 20);
    CHECK(g.sum == 0 && g.gen_misses == 3);
    /* A new generation resets the budget and the miss count. */
    twig_guard_observe(&g, &CFG, 6, 6, 2, 20);
    CHECK(g.gen == 6 && g.sum == 2 && g.gen_misses == 2);
    /* A window of an older generation still resets (it is what twigd sees). */
    twig_guard_new_table_gen(&g);
    CHECK(g.warm_n == 0);
    CHECK(twig_guard_observe(&g, &CFG, 5, 7, 0, 20) == TWIG_GUARD_FULL && g.warm_n == 0 && g.gen == 5);
    CHECK(!strcmp(twig_guard_mode_name(TWIG_GUARD_BUDGET), "budget"));

    /* Rate layer: parameters, then sporadic misses that no fixed count sees. */
    twig_guard_cfg_t r = CFG;
    r.miss_budget = 1000;                       /* isolate the rate layer */
    CHECK(twig_guard_rate_params(&r, 0, 4.5) == 0 && r.rate_up == 0);           /* off */
    CHECK(twig_guard_rate_params(&r, 0.5, 4.5) == -1 && r.rate_up == 0);        /* out of domain */
    CHECK(twig_guard_rate_params(&r, 1e-3, 4.5) == 0);
    CHECK(r.rate_up > 2.30 && r.rate_up < 2.31 && r.rate_dn < -0.009 && r.rate_dn > -0.0091);
    memset(&g, 0, sizeof g);
    g.warm_n = 100;
    twig_guard_observe(&g, &r, 9, 9, 1, 20);                    /* one miss: 2.30 */
    CHECK(twig_guard_decide(&g, &r, 3, 0, 1, 0) == TWIG_GUARD_NONE);
    for (int i = 0; i < 100; i++) twig_guard_observe(&g, &r, 9, 9, 0, 20);   /* 100 clean: -0.9 */
    twig_guard_observe(&g, &r, 9, 9, 1, 20);                    /* second miss: ~3.7 */
    CHECK(twig_guard_decide(&g, &r, 3, 0, 1, 0) == TWIG_GUARD_NONE);
    for (int i = 0; i < 100; i++) twig_guard_observe(&g, &r, 9, 9, 0, 20);
    twig_guard_observe(&g, &r, 9, 9, 1, 20);                    /* third: ~5.1 >= 4.5 */
    CHECK(twig_guard_decide(&g, &r, 3, 0, 1, 0) == TWIG_GUARD_RATE);
    CHECK(twig_guard_decide(&g, &r, 3, 0, 1, 1) == TWIG_GUARD_NONE);            /* safe config */
    CHECK(!strcmp(twig_guard_mode_name(TWIG_GUARD_RATE), "rate"));
    for (int i = 0; i < 1000; i++) twig_guard_observe(&g, &r, 9, 9, 0, 20);
    CHECK(g.cusum == 0);                                        /* never below zero */
    twig_guard_observe(&g, &r, 9, 9, 1, 20);
    twig_guard_observe(&g, &r, 10, 10, 0, 20);                  /* new generation resets it */
    CHECK(g.cusum == 0);
}

static unsigned long long rng = 88172645463325252ull;
static unsigned rnd(unsigned n)
{
    rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17;
    return (unsigned)(rng % n);
}

/* Drive the core as twigd does: the client applies the guard published in
 * the table and closes a window early at that many misses (a breach). */
static void sequence(int id, twig_guard_cfg_t cfg, int steps)
{
    twig_guard_t g;
    memset(&g, 0, sizeof g);
    uint32_t tgen = 1, wgen = 1;
    int safe = 1;
    twig_guard_new_table_gen(&g);
    uint32_t pub = twig_guard_effective(&g, &cfg, safe);
    for (int s = 0; s < steps; s++) {
        if (rnd(10) == 0) {                         /* an operator change */
            tgen++;
            safe = rnd(3) == 0;
            twig_guard_new_table_gen(&g);
            pub = twig_guard_effective(&g, &cfg, safe);
        }
        if (wgen != tgen && rnd(4) != 0) wgen = tgen; /* the client picks it up */
        unsigned r = rnd(100);
        uint32_t misses = r < 88 ? 0 : r < 96 ? 1 : r < 98 ? 2 : 3 + rnd(3);
        uint32_t cycles = rnd(8) == 0 ? 1 + rnd(cfg.window_cycles - 1) : cfg.window_cycles;
        int breach = 0;
        if (pub && misses >= pub) { breach = 1; misses = pub; cycles = cycles > misses ? cycles : misses; }
        if (misses > cycles) misses = cycles;
        unsigned o = twig_guard_observe(&g, &cfg, wgen, tgen, misses, cycles);
        if (o & TWIG_GUARD_WARM_END) pub = twig_guard_effective(&g, &cfg, safe);
        twig_guard_mode_t m = twig_guard_decide(&g, &cfg, pub, breach, misses, safe);
        printf("{\"seq\":%d,\"step\":%d,\"cfg\":[%u,%u,%u,%u,%u],\"rate\":[%.17g,%.17g,%.17g],\"gen\":%u,\"table_gen\":%u,\"misses\":%u,"
               "\"cycles\":%u,\"breach\":%d,\"safe\":%d,\"pub\":%u,\"observe\":%u,\"mode\":\"%s\","
               "\"sum\":%u,\"warm_n\":%u,\"gen_misses\":%u,\"effective\":%u,\"cusum\":%.17g}\n",
               id, s, cfg.guard, cfg.warmup_guard, cfg.miss_budget, cfg.tail_min, cfg.window_cycles,
               cfg.rate_up, cfg.rate_dn, cfg.rate_h,
               wgen, tgen, misses, cycles, breach, safe, pub, o, twig_guard_mode_name(m),
               g.sum, g.warm_n, g.gen_misses, twig_guard_effective(&g, &cfg, safe), g.cusum);
        if (m != TWIG_GUARD_NONE) {                 /* rollback: a new, safe generation */
            tgen++;
            safe = 1;
            twig_guard_new_table_gen(&g);
            pub = twig_guard_effective(&g, &cfg, safe);
        }
    }
}

int main(void)
{
    golden();
    twig_guard_cfg_t cfgs[] = {
        CFG,
        { .guard = 2, .warmup_guard = 2, .miss_budget = 5, .tail_min = 4, .window_cycles = 10 },
        { .guard = 5, .warmup_guard = 1, .miss_budget = 1, .tail_min = 64, .window_cycles = 50 },
        { .guard = 10, .warmup_guard = 10, .miss_budget = 4, .tail_min = 4, .window_cycles = 20 },
        { .guard = 1, .warmup_guard = 3, .miss_budget = 100, .tail_min = 8, .window_cycles = 4 },
    };
    /* rate layer on for all but the first; allowed rates around the vectors' miss rate */
    const double p0[] = { 0, 1e-3, 3e-2, 1e-2, 2e-3 }, h[] = { 0, 4.5, 2.0, 3.0, 4.5 };
    for (int i = 0; i < 5; i++) {
        if (p0[i] > 0 && twig_guard_rate_params(&cfgs[i], p0[i], h[i]) != 0) { puts("FAIL rate params"); fails++; }
        sequence(i, cfgs[i], 600);
    }
    printf("{\"guard_test\":\"%s\",\"fails\":%d}\n", fails ? "FAIL" : "ok", fails);
    return fails ? 1 : 0;
}
