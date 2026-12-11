/*
 * msg_fuzz — a hostile client for twigd (name from $TWIG_NAME). Sends
 * seeded random messages of every type twigd accepts, of random length and
 * content (often a valid header with garbage behind it, sometimes a valid
 * REGISTER or command with one field corrupted), then checks that twigd
 * still answers STATUS. Run against an ASan/UBSan build in CI. Any message
 * may be refused; none may crash, hang or corrupt twigd.
 *
 * usage: msg_fuzz [rounds] [seed]
 */
#include <twig/twig.h>

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>

static unsigned long long rng;
static unsigned rnd(unsigned n)
{
    rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17;
    return (unsigned)(rng % n);
}

static void garble(void *p, size_t n, unsigned flips)
{
    unsigned char *b = p;
    for (unsigned i = 0; i < flips && n; i++) b[rnd((unsigned)n)] = (unsigned char)rnd(256);
}

static const int64_t EDGE[] = { 0, 1, -1, INT64_MAX, INT64_MIN, 2, 3, 100000, 1000000 };

int main(int argc, char **argv)
{
    unsigned rounds = argc > 1 ? (unsigned)strtoul(argv[1], NULL, 10) : 2000;
    rng = argc > 2 ? strtoull(argv[2], NULL, 10) | 1u : 88172645463325252ull;
    int coid = twig_connect(NULL);
    if (coid == -1) { perror("msg_fuzz: connect"); return 1; }
    static union { twig_msg_register_t reg; twig_msg_cmd_t cmd; unsigned char raw[sizeof(twig_msg_register_t) + 64]; } m;
    static unsigned char rep[sizeof(twig_reply_register_t) + sizeof(twig_reply_cmd_t)];
    unsigned answered = 0, refused = 0;
    for (unsigned r = 0; r < rounds; r++) {
        memset(&m, 0, sizeof m);
        unsigned kind = rnd(4);
        size_t len;
        if (kind == 0) {                                   /* raw garbage */
            len = rnd(sizeof m.raw);
            garble(m.raw, sizeof m.raw, 64);
        } else if (kind == 1) {                            /* a REGISTER, one field corrupted */
            m.reg.hdr.type = TWIG_MSG_REGISTER;
            m.reg.proto = TWIG_PROTO;
            snprintf(m.reg.app, sizeof m.reg.app, "fz%u", rnd(5));
            m.reg.period_ns = 1000000; m.reg.budget_ns = 500000; m.reg.window_cycles = 10;
            m.reg.nflags = 1 + rnd(TWIG_MAX_APP_FLAGS);
            for (unsigned i = 0; i < m.reg.nflags && i < TWIG_MAX_APP_FLAGS; i++) {
                snprintf(m.reg.decl[i].key, TWIG_KEY_MAX, "k%u", rnd(12));
                m.reg.decl[i].type = 1 + (int32_t)rnd(3);
                m.reg.decl[i].nvariants = (int32_t)rnd(TWIG_MAX_VARIANTS + 2);
                m.reg.decl[i].min = EDGE[rnd(9)]; m.reg.decl[i].max = EDGE[rnd(9)]; m.reg.decl[i].def = EDGE[rnd(9)];
            }
            garble(&m.reg, sizeof m.reg, rnd(4));
            len = rnd(4) ? sizeof m.reg : rnd(sizeof m.reg + 64);
        } else {                                           /* a command, fields from edge values */
            m.cmd.hdr.type = (uint16_t)(TWIG_MSG_SET + rnd(7));
            snprintf(m.cmd.key, sizeof m.cmd.key, "%s", rnd(2) ? "guard_misses" : "k1");
            m.cmd.value = EDGE[rnd(9)];
            snprintf(m.cmd.spec.id, sizeof m.cmd.spec.id, "e%u", rnd(3));
            snprintf(m.cmd.spec.key, sizeof m.cmd.spec.key, "k%u", rnd(12));
            m.cmd.spec.control = EDGE[rnd(9)]; m.cmd.spec.treatment = EDGE[rnd(9)];
            m.cmd.spec.block_ms = (uint32_t)EDGE[rnd(9)]; m.cmd.spec.blocks = (uint32_t)EDGE[rnd(9)];
            m.cmd.spec.washout_cycles = (uint32_t)EDGE[rnd(9)]; m.cmd.spec.guard_misses = (uint32_t)EDGE[rnd(9)];
            if (kind == 3) garble(&m.cmd, sizeof m.cmd, 1 + rnd(8));
            len = rnd(5) ? sizeof m.cmd : rnd(sizeof m.cmd + 64);
        }
        if (MsgSend(coid, &m, len, rep, sizeof rep) == -1) {
            if (errno == EBADF || errno == ESRCH || errno == ECONNREFUSED || errno == EPIPE) {
                printf("{\"msg_fuzz\":\"FAIL\",\"round\":%u,\"errno\":%d}\n", r, errno);
                return 1;
            }
            refused++;
        } else {
            answered++;
        }
    }
    twig_msg_cmd_t st;
    twig_reply_cmd_t sr;
    memset(&st, 0, sizeof st);
    st.hdr.type = TWIG_MSG_STATUS;
    int ok = twig_command(coid, &st, &sr) == 0;
    printf("{\"msg_fuzz\":\"%s\",\"rounds\":%u,\"answered\":%u,\"refused\":%u}\n", ok ? "ok" : "FAIL",
           rounds, answered, refused);
    return ok ? 0 : 1;
}
