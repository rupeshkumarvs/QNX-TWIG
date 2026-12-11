/*
 * The deterministic guardrail layers of twigd as one pure module: no I/O,
 * no globals, no clocks. twigd keeps one twig_guard_t per client and calls
 *
 *   twig_guard_observe()   for every telemetry window (bookkeeping),
 *   ... the predictive layer (EVT fit) may act in between ...
 *   twig_guard_decide()    to choose the deterministic layer, if any.
 *
 * The same rules are implemented independently in host/twig/guard.py, and
 * host/tests/test_guard_c.py runs both on the same window sequences
 * (target/tests/guard_test.c), so the model the statistics are computed
 * with cannot drift from the code that runs on the target.
 *
 * Layers (twigd.c header has the full design):
 *   reactive : a window with >= guard misses (or closed early by a breach)
 *   warm-up  : the same, with the stricter warmup_guard, while a non-default
 *              configuration has fewer than tail_min full windows behind it
 *   budget   : >= miss_budget misses within the last TWIG_GUARD_KEEP windows
 *              of the current generation, while the configuration is not safe
 *   rate     : a one-sided Bernoulli CUSUM on "this window had a miss",
 *              allowed rate p0 against p1 = 10 p0, alarm at h: it catches a
 *              configuration whose misses are sporadic (a heavy tail) but too
 *              frequent, which no fixed count over 64 windows can see. Reset
 *              with the budget; only while the configuration is not safe.
 */
#ifndef TWIG_GUARD_H
#define TWIG_GUARD_H

#include <stdint.h>

#define TWIG_GUARD_KEEP 64u                 /* windows in the sliding budget */

typedef enum {
    TWIG_GUARD_NONE = 0,
    TWIG_GUARD_REACTIVE,
    TWIG_GUARD_WARMUP,
    TWIG_GUARD_BUDGET,
    TWIG_GUARD_RATE
} twig_guard_mode_t;

typedef struct {
    uint32_t guard;                         /* table guard (misses/window)   */
    uint32_t warmup_guard;
    uint32_t miss_budget;
    uint32_t tail_min;                      /* full windows that end warm-up */
    uint32_t window_cycles;                 /* a "full" window's length      */
    double   rate_up, rate_dn, rate_h;      /* CUSUM steps and threshold;
                                               rate_up == 0: layer off
                                               (twig_guard_rate_params)     */
} twig_guard_cfg_t;

typedef struct {
    uint32_t gen;                           /* generation the ring describes */
    uint32_t gen_misses;                    /* misses since that generation  */
    uint32_t warm_n;                        /* full windows at the table gen */
    uint32_t ring[TWIG_GUARD_KEEP];
    uint32_t head, sum;
    double   cusum;                         /* rate layer statistic, >= 0    */
} twig_guard_t;

/* Results of twig_guard_observe(), as bits. */
#define TWIG_GUARD_FULL     1u              /* full window: feed the tail fit */
#define TWIG_GUARD_WARM_END 2u              /* warm-up just ended: republish  */

/* Rate layer from an allowed per-window miss probability p0 (0 < p0 < 1;
 * 0 turns the layer off) and threshold h: p1 = 10 p0 (capped below 1),
 * up = ln(p1/p0) per window with a miss, dn = ln((1-p1)/(1-p0)) per clean
 * window. Returns -1 (layer off) on a value outside its domain. */
int twig_guard_rate_params(twig_guard_cfg_t *c, double p0, double h);

/* A new table generation was applied (any client's flags changed). */
void twig_guard_new_table_gen(twig_guard_t *g);

/* Account one valid window: gen it ran, the table gen now, its misses and
 * cycles. Resets the sliding budget when the window's generation changes. */
unsigned twig_guard_observe(twig_guard_t *g, const twig_guard_cfg_t *c,
                            uint32_t gen, uint32_t table_gen, uint32_t misses, uint32_t cycles);

/* The guard a client must apply inside its windows (published in the table). */
uint32_t twig_guard_effective(const twig_guard_t *g, const twig_guard_cfg_t *c, int config_safe);

/* Which deterministic layer trips for this window. published_guard is the
 * guard the client was told (it closes a window early at that count). */
twig_guard_mode_t twig_guard_decide(const twig_guard_t *g, const twig_guard_cfg_t *c,
                                    uint32_t published_guard, int breach, uint32_t misses, int config_safe);

const char *twig_guard_mode_name(twig_guard_mode_t m);

#endif
