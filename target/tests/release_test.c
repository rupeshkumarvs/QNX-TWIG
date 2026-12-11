/*
 * release_test — end-to-end check of release timing (finding T15) against a
 * running twigd (name from $TWIG_NAME). Deterministic: it states the release
 * times itself instead of relying on preemption.
 *
 * One window of four cycles, period 10 ms, budget 2 ms, deadline 4 ms:
 *   1. released now                   -> on time
 *   2. released 9 ms ago              -> execution fits the budget, but the
 *                                        response (9 ms) passes the deadline:
 *                                        LATE, counted as a miss
 *   3. released 1 ms ago              -> on time
 *   4. twig_cycle_begin() (untimed)   -> judged on execution only
 * Expected window: cycles 4, timed 3, late 1, misses 1, rel_max >= 9 ms.
 * Also checks that twig_open() rejects a deadline outside [budget, period].
 */
#include <twig/twig.h>

#include <errno.h>
#include <stdio.h>

static const twig_decl_t FLAGS[] = {
    { .key = "rt_probe", .type = TWIG_BOOL, .def = 0 },
};

int main(void)
{
    twig_app_t bad = { .app = "release_test", .period_ns = 10000000, .budget_ns = 2000000,
                       .window_cycles = 4, .nflags = 1, .flags = FLAGS, .deadline_ns = 1000000 };
    if (twig_open(&bad) || errno != EINVAL) { fprintf(stderr, "deadline < budget accepted\n"); return 1; }
    bad.deadline_ns = 20000000;
    if (twig_open(&bad) || errno != EINVAL) { fprintf(stderr, "deadline > period accepted\n"); return 1; }

    twig_app_t app = bad;
    app.deadline_ns = 4000000;
    twig_t *t = twig_open(&app);
    if (!t) { perror("release_test: twig_open"); return 1; }
    uint64_t now = twig_now_ns();
    twig_cycle_begin_at(t, now);            twig_cycle_end(t);
    now = twig_now_ns();
    twig_cycle_begin_at(t, now - 9000000);  twig_cycle_end(t);
    now = twig_now_ns();
    twig_cycle_begin_at(t, now - 1000000);  twig_cycle_end(t);
    twig_cycle_begin(t);                    twig_cycle_end(t);   /* closes the window */
    twig_close(t);
    puts("{\"release_test\":\"sent\"}");
    return 0;
}
