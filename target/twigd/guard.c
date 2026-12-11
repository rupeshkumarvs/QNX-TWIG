/* Deterministic guardrail layers: see guard.h. Pure: no I/O, no globals. */
#include "guard.h"

#include <math.h>
#include <string.h>

int twig_guard_rate_params(twig_guard_cfg_t *c, double p0, double h)
{
    c->rate_up = c->rate_dn = c->rate_h = 0;
    if (!(p0 > 0 && p0 < 0.05 && h > 0 && h < 1000)) return p0 == 0 ? 0 : -1;
    double p1 = 10.0 * p0;
    c->rate_up = log(p1 / p0);
    c->rate_dn = log((1.0 - p1) / (1.0 - p0));
    c->rate_h = h;
    return 0;
}

void twig_guard_new_table_gen(twig_guard_t *g)
{
    g->warm_n = 0;
}

unsigned twig_guard_observe(twig_guard_t *g, const twig_guard_cfg_t *c,
                            uint32_t gen, uint32_t table_gen, uint32_t misses, uint32_t cycles)
{
    unsigned r = 0;
    if (gen != g->gen) {
        g->gen = gen;
        g->gen_misses = 0;
        memset(g->ring, 0, sizeof g->ring);
        g->head = g->sum = 0;
        g->cusum = 0;
    }
    if (c->rate_up > 0) {
        g->cusum += misses ? c->rate_up : c->rate_dn;
        if (g->cusum < 0) g->cusum = 0;
    }
    g->gen_misses += misses;
    g->sum += misses - g->ring[g->head];
    g->ring[g->head] = misses;
    g->head = (g->head + 1) % TWIG_GUARD_KEEP;
    /* Windows cut short by a flag change or a breach are not block maxima
     * of the same size: they do not count towards warm-up or the fit. */
    if (cycles < c->window_cycles) return r;
    r |= TWIG_GUARD_FULL;
    if (gen == table_gen && g->warm_n < UINT32_MAX && ++g->warm_n == c->tail_min) r |= TWIG_GUARD_WARM_END;
    return r;
}

uint32_t twig_guard_effective(const twig_guard_t *g, const twig_guard_cfg_t *c, int config_safe)
{
    uint32_t e = c->guard;
    if (g->warm_n < c->tail_min && !config_safe && c->warmup_guard < e) e = c->warmup_guard;
    return e;
}

twig_guard_mode_t twig_guard_decide(const twig_guard_t *g, const twig_guard_cfg_t *c,
                                    uint32_t published_guard, int breach, uint32_t misses, int config_safe)
{
    if (breach || (published_guard && misses >= published_guard))
        return published_guard < c->guard ? TWIG_GUARD_WARMUP : TWIG_GUARD_REACTIVE;
    if (g->sum >= c->miss_budget && !config_safe) return TWIG_GUARD_BUDGET;
    if (c->rate_up > 0 && g->cusum >= c->rate_h && !config_safe) return TWIG_GUARD_RATE;
    return TWIG_GUARD_NONE;
}

const char *twig_guard_mode_name(twig_guard_mode_t m)
{
    switch (m) {
    case TWIG_GUARD_REACTIVE: return "reactive";
    case TWIG_GUARD_WARMUP:   return "warmup";
    case TWIG_GUARD_BUDGET:   return "budget";
    case TWIG_GUARD_RATE:     return "rate";
    default:                  return "none";
    }
}
