/* Fuzz harness for twigd's message dispatcher (Linux simulation build only).
 *
 * Everything a local process can make twigd do arrives through dispatch() in
 * twigd.c: a message (REGISTER or a command) or a pulse (telemetry window,
 * breach, disconnect, timer tick). This file compiles twigd.c itself, with the
 * few kernel calls it answers to redirected here, and turns each input into a
 * sequence of such messages and pulses, plus the telemetry windows a
 * registered client writes into its own shared-memory ring.
 *
 * After every step it checks what the rest of the system relies on:
 *   - every message is answered exactly once, and no pulse is answered;
 *   - every flag value in the shared table is inside its declared schema;
 *   - every name in the table is NUL-terminated inside its field;
 *   - every reply string is NUL-terminated inside its field;
 *   - the table's seqlock is even (no writer stopped half-way);
 *   - the client list in the table matches twigd's own.
 * Bytes a handler must not read (past the message the client sent) are
 * poisoned, so AddressSanitizer reports an over-read as a crash.
 *
 *   make -C target PLATFORM=linux-sim fuzz          # libFuzzer, needs clang
 *   make -C target PLATFORM=linux-sim fuzz-replay   # the committed corpus, any compiler
 *
 * Provenance: this exercises twigd's logic in the linux-sim build. The QNX
 * kernel calls it redirects (MsgReply, ConnectClientInfo, timers) are not
 * the real ones, so it is no evidence about QNX itself. */

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define main                  twigd_main
#define ConnectClientInfo     fz_ConnectClientInfo
#define ConnectDetach         fz_ConnectDetach
#define MsgReply              fz_MsgReply
#define MsgError              fz_MsgError
#define qnxsim_timer_settime  fz_timer_settime
#define twig_now_ns           fz_now_ns
#include "../twigd/twigd.c"
#undef main

#if defined(__has_feature)
#  if __has_feature(address_sanitizer)
#    define FZ_ASAN 1
#  endif
#endif
#if defined(__SANITIZE_ADDRESS__)
#  define FZ_ASAN 1
#endif
#ifdef FZ_ASAN
/* The stable ASan interface, declared here so no compiler-rt headers are needed. */
void __asan_poison_memory_region(void const volatile *addr, size_t size);
void __asan_unpoison_memory_region(void const volatile *addr, size_t size);
#  define POISON(p, n)   __asan_poison_memory_region((p), (n))
#  define UNPOISON(p, n) __asan_unpoison_memory_region((p), (n))
#else
#  define POISON(p, n)   ((void)(p), (void)(n))
#  define UNPOISON(p, n) ((void)(p), (void)(n))
#endif

/* ------------------------------------------------- redirected kernel ---- */

static uint64_t fz_clock;
static long     fz_euid, fz_egid;
static int      fz_sender_gone;
static int      fz_answers;
static twig_table_t *fz_tab;

static void fz_fail(const char *why)
{
    fprintf(stderr, "fuzz_twigd: invariant broken: %s\n", why);
    abort();
}

uint64_t fz_now_ns(void) { return fz_clock; }

int fz_timer_settime(timer_t id, int flags, const struct itimerspec *v, struct itimerspec *o)
{
    (void)id; (void)flags; (void)v; (void)o;
    return 0;
}

int fz_ConnectDetach(int coid) { (void)coid; return 0; }

int fz_ConnectClientInfo(int scoid, struct _client_info *info, int ngroups)
{
    (void)scoid; (void)ngroups;
    if (fz_sender_gone) { errno = ESRCH; return -1; }
    memset(info, 0, sizeof *info);
    info->cred.euid = (uid_t)fz_euid;
    info->cred.egid = (gid_t)fz_egid;
    return 0;
}

static void terminated(const char *s, size_t n, const char *what)
{
    if (!memchr(s, 0, n)) fz_fail(what);
}

int fz_MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes)
{
    (void)rcvid; (void)status;
    fz_answers++;
    if (bytes == sizeof(twig_reply_cmd_t)) {
        const twig_reply_cmd_t *r = msg;
        terminated(r->reason, sizeof r->reason, "command reply reason not terminated");
        terminated(r->exp_id, sizeof r->exp_id, "command reply exp_id not terminated");
        terminated(r->ledger_head, sizeof r->ledger_head, "command reply ledger_head not terminated");
    } else if (bytes == sizeof(twig_reply_register_t)) {
        const twig_reply_register_t *r = msg;
        terminated(r->reason, sizeof r->reason, "register reply reason not terminated");
    } else if (bytes != 0) {
        fz_fail("reply of an unexpected size");
    }
    return 0;
}

int fz_MsgError(rcvid_t rcvid, int err)
{
    (void)rcvid; (void)err;
    fz_answers++;
    return 0;
}

/* ------------------------------------------------------- input reader ---- */

typedef struct { const uint8_t *p; size_t n; } rd_t;

static uint8_t u8(rd_t *r)
{
    if (!r->n) return 0;
    r->n--;
    return *r->p++;
}
static uint16_t u16(rd_t *r) { uint16_t lo = u8(r); return (uint16_t)(lo | (uint16_t)(u8(r) << 8)); }
static uint32_t u32(rd_t *r) { uint32_t lo = u16(r); return lo | ((uint32_t)u16(r) << 16); }
static uint64_t u64(rd_t *r) { uint64_t lo = u32(r); return lo | ((uint64_t)u32(r) << 32); }

static void raw(rd_t *r, void *dst, size_t k)
{
    size_t m = k < r->n ? k : r->n;
    memcpy(dst, r->p, m);
    memset((char *)dst + m, 0, k - m);
    r->p += m;
    r->n -= m;
}

/* Mostly names twigd accepts, sometimes a field filled to the brim with no
 * terminator, sometimes raw bytes: the boundaries are where bugs live. */
static void name(rd_t *r, char *dst, size_t cap)
{
    static const char *const known[] = {
        "app", "loop", "mode", "gain", "filter", "exp1", "exp2", "ema",
        "kalman", "pid", "mpc", "guard_misses", "tick_ms", "tail_risk_ppm",
        "tail_min_windows", "tail_k_milli", "warmup_guard", "miss_budget",
    };
    uint8_t sel = u8(r);
    memset(dst, 0, cap);
    if (sel < 200) snprintf(dst, cap, "%s", known[sel % (sizeof known / sizeof *known)]);
    else if (sel < 228) memset(dst, 'a' + (sel - 200) % 26, cap);
    else raw(r, dst, cap);
}

static int64_t value(rd_t *r)
{
    uint8_t s = u8(r);
    return s < 240 ? (int64_t)(s % 8) - 2 : (int64_t)u64(r);
}

/* ------------------------------------------------------------ delivery ---- */

static void check_invariants(void)
{
    const twig_table_t *t = S.tab;
    if (atomic_load_explicit(&t->seq, memory_order_relaxed) & 1u) fz_fail("table seqlock left odd");
    if (t->nflags > TWIG_MAX_FLAGS) fz_fail("nflags out of range");
    for (uint32_t i = 0; i < t->nflags; i++) {
        const twig_flag_t *f = &t->flags[i];
        terminated(f->decl.key, sizeof f->decl.key, "flag key not terminated in the table");
        if (f->decl.type == TWIG_ENUM)
            for (int v = 0; v < f->decl.nvariants && v < TWIG_MAX_VARIANTS; v++)
                terminated(f->decl.variants[v], TWIG_VNAME_MAX, "enum variant name not terminated in the table");
        if (!twig_value_valid(&f->decl, f->value)) fz_fail("flag value outside its declared schema");
    }
    for (int c = 0; c < TWIG_MAX_CLIENTS; c++) {
        if (!S.cl[c].active != !t->clients[c].active) fz_fail("client list in the table out of step");
        if (t->clients[c].active) terminated(t->clients[c].app, sizeof t->clients[c].app, "app name not terminated in the table");
    }
    if (S.exp.state == TWIG_EXP_RUNNING && (S.exp.flag < 0 || (uint32_t)S.exp.flag >= t->nflags))
        fz_fail("experiment running on no flag");
}

/* A message exactly as long as the client sent it: the rest of the receive
 * buffer is poisoned, so reading past the message is a reported bug. */
static void send_msg(rd_t *r, const void *msg, size_t len)
{
    uint8_t who = u8(r);
    fz_euid = who % 3 == 0 ? 0 : who % 3 == 1 ? 1000 : 65534;
    fz_egid = (who & 4) ? 100 : 65534;
    fz_sender_gone = who >= 250;
    if (u8(r) >= 250) len = u16(r) % (len + 1);       /* short message */

    struct _msg_info info;
    memset(&info, 0, sizeof info);
    info.pid = 1000 + (who & 7);
    info.scoid = 1 + u8(r) % 12;
    info.priority = 10;
    info.msglen = (ssize_t)len;

    twig_rxmsg_t *buf = malloc(sizeof *buf);
    if (!buf) abort();
    memset(buf, 0, sizeof *buf);
    memcpy(buf, msg, len);
    POISON((char *)buf + len, sizeof *buf - len);
    fz_answers = 0;
    dispatch(1 + (rcvid_t)(who & 63), buf, &info, fz_clock);
    UNPOISON((char *)buf + len, sizeof *buf - len);
    free(buf);
    if (fz_answers != 1) fz_fail("message not answered exactly once");
}

static void pulse(int code, int value_, int scoid)
{
    twig_rxmsg_t *buf = malloc(sizeof *buf);
    if (!buf) abort();
    memset(buf, 0, sizeof *buf);
    buf->pulse.code = (int8_t)code;
    buf->pulse.value.sival_int = value_;
    buf->pulse.scoid = scoid;
    POISON((char *)buf + sizeof buf->pulse, sizeof *buf - sizeof buf->pulse);
    struct _msg_info info;
    memset(&info, 0, sizeof info);
    fz_answers = 0;
    dispatch(0, buf, &info, fz_clock);
    UNPOISON((char *)buf + sizeof buf->pulse, sizeof *buf - sizeof buf->pulse);
    free(buf);
    if (fz_answers != 0) fz_fail("a pulse was answered");
}

/* ----------------------------------------------------------------- ops ---- */

static void op_raw_message(rd_t *r)
{
    uint8_t m[sizeof(twig_rxmsg_t)];
    size_t len = u16(r) % (sizeof m + 1);
    raw(r, m, len);
    send_msg(r, m, len);
}

static void op_register(rd_t *r)
{
    twig_msg_register_t m;
    memset(&m, 0, sizeof m);
    m.hdr.type = TWIG_MSG_REGISTER;
    m.proto = u8(r) < 250 ? TWIG_PROTO : u32(r);
    name(r, m.app, sizeof m.app);
    m.period_ns = 1000000ull * (1 + u8(r) % 20);
    m.budget_ns = m.period_ns / (1 + u8(r) % 4);
    m.window_cycles = 1 + u8(r) % 64;
    if (u8(r) >= 250) { m.period_ns = u64(r); m.budget_ns = u64(r); m.window_cycles = u32(r); }
    m.nflags = u8(r) % (TWIG_MAX_APP_FLAGS + 2);
    for (uint32_t i = 0; i < TWIG_MAX_APP_FLAGS; i++) {
        twig_decl_t *d = &m.decl[i];
        name(r, d->key, sizeof d->key);
        d->type = 1 + u8(r) % 4;                        /* 4 is not a type */
        d->nvariants = u8(r) % 6;
        d->min = value(r);
        d->max = (int64_t)((uint64_t)d->min + u8(r) % 8);   /* wraps: min > max is a case too */
        d->def = value(r);
        for (int v = 0; v < TWIG_MAX_VARIANTS; v++) name(r, d->variants[v], sizeof d->variants[v]);
    }
    send_msg(r, &m, sizeof m);
}

static void op_command(rd_t *r)
{
    static const uint16_t types[] = {
        TWIG_MSG_SET, TWIG_MSG_VALIDATE, TWIG_MSG_START, TWIG_MSG_ABORT,
        TWIG_MSG_CLEAR, TWIG_MSG_STATUS, TWIG_MSG_CONFIG,
    };
    twig_msg_cmd_t m;
    memset(&m, 0, sizeof m);
    uint8_t t = u8(r);
    m.hdr.type = t < 250 ? types[t % 7] : u16(r);
    name(r, m.key, sizeof m.key);
    m.value = value(r);
    name(r, m.spec.id, sizeof m.spec.id);
    name(r, m.spec.key, sizeof m.spec.key);
    m.spec.control = value(r);
    m.spec.treatment = value(r);
    m.spec.block_ms = 10u * u8(r);
    m.spec.blocks = u8(r) % 24;
    m.spec.washout_cycles = u8(r) % 8;
    m.spec.guard_misses = u8(r) % 8;
    m.spec.seed = u64(r);
    uint8_t fill = u8(r);                                /* spec.id to the end, no NUL */
    if (fill >= 240) memset(m.spec.id, 'a' + fill % 26, sizeof m - offsetof(twig_msg_cmd_t, spec.id));
    send_msg(r, &m, sizeof m);
}

/* A registered client publishes telemetry windows (well-formed, torn or
 * garbage: a client may corrupt its own ring) and then pulses twigd. */
static void op_windows(rd_t *r)
{
    int slot = u8(r) % TWIG_MAX_CLIENTS;
    client_t *c = &S.cl[slot];
    if (!c->active) return;
    twig_slot_t *sl = c->sl;
    uint32_t head = atomic_load_explicit(&sl->head, memory_order_relaxed);
    int k = 1 + u8(r) % (TWIG_RING + 4);
    for (int i = 0; i < k; i++) {
        uint32_t id = head + (uint32_t)i;
        twig_window_t *w = &sl->ring[id % TWIG_RING];
        uint8_t mode = u8(r);
        memset(w, 0, sizeof *w);
        if (mode >= 248) {
            raw(r, (char *)w + sizeof w->seq, sizeof *w - sizeof w->seq);
        } else {
            w->id = id;
            w->gen = mode % 4 == 3 ? u32(r) : S.tab->gen;
            w->cycles = c->window_cycles;
            w->misses = mode % 5 == 0 ? u8(r) % (w->cycles + 1) : 0;
            w->since_change = u16(r);
            w->t_start_ns = fz_clock;
            w->t_end_ns = fz_clock + c->period_ns * w->cycles;
            w->max_ns = c->budget_ns * u8(r) / 128u;
            w->sum_ns = w->max_ns * w->cycles / 2;
            w->first_miss_ns = w->misses ? w->t_start_ns + 1 : 0;
            w->metric_n = mode % 7 == 0 ? 0 : w->cycles;
            w->metric_sum = (double)(int8_t)u8(r) * w->metric_n;
            w->metric_sumsq = w->metric_sum * w->metric_sum;
            w->breach = (mode & 0x10) ? 1u : 0u;
            w->hist[u8(r) % TWIG_HIST_BUCKETS] = w->cycles;
        }
        atomic_store_explicit(&w->seq, mode % 31 == 30 ? 1u : 2u, memory_order_release);
    }
    uint32_t nh = head + (uint32_t)k;
    if (u8(r) >= 250) nh = u32(r);                       /* forged head */
    atomic_store_explicit(&sl->head, nh, memory_order_release);
    uint8_t how = u8(r);
    pulse(how & 1 ? TWIG_PULSE_BREACH : TWIG_PULSE_WINDOW,
          how >= 250 ? (int)u32(r) : slot,                /* forged slot */
          how >= 240 && how < 250 ? c->scoid + 1 : c->scoid);
}

static void op_tick(rd_t *r)
{
    fz_clock += (1 + (uint64_t)u16(r)) * 1000000ull;
    pulse(TWIG_PULSE_TICK, 0, 0);
}

static void op_disconnect(rd_t *r)
{
    int slot = u8(r) % TWIG_MAX_CLIENTS;
    pulse(_PULSE_CODE_DISCONNECT, 0, S.cl[slot].active ? S.cl[slot].scoid : u8(r));
}

static void op_raw_pulse(rd_t *r)
{
    int code = (int8_t)u8(r);
    int v = (int)u32(r);
    pulse(code, v, u8(r));
}

/* ------------------------------------------------------------- driver ---- */

static void reset(void)
{
    for (int i = 0; i < TWIG_MAX_CLIENTS; i++)
        if (S.cl[i].active) {
            char shm[64];
            munmap(S.cl[i].sl, sizeof(twig_slot_t));
            snprintf(shm, sizeof shm, "/%s.s%d", S.name, i);
            shm_unlink(shm);
        }
    const char *nm = S.name;
    FILE *evf = S.ev;
    memset(&S, 0, sizeof S);
    S.name = nm;
    S.ev = evf;
    S.tab = fz_tab;
    S.default_guard = 5;
    S.tail_risk_ppm = 1000;
    S.tail_min = 12;
    S.tail_k_milli = 1000;
    S.warmup_guard = 1;
    S.miss_budget = 3;
    S.ctl_gid = 100;
    S.tick_ns = 10000000ull;
    S.cps = 1000000000ull;
    memset(S.tab, 0, sizeof *S.tab);
    S.tab->proto = TWIG_PROTO;
    S.tab->guard_misses = S.default_guard;
    S.tab->magic = TWIG_TABLE_MAGIC;
    S.tab->tick_us = 10000;
    memset(ev_prev, '0', 64);
    ev_prev[64] = 0;
    ev_seq = 0;
    fz_clock = 1000000000ull;
}

int LLVMFuzzerInitialize(int *argc, char ***argv);
int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size);

int LLVMFuzzerInitialize(int *argc, char ***argv)
{
    (void)argc; (void)argv;
    static char nm[32];
    snprintf(nm, sizeof nm, "fz%d", (int)getpid());
    S.name = nm;
    /* FUZZ_TWIGD_LEDGER=1 prints twigd's ledger to stderr, to see what an input did. */
    S.ev = getenv("FUZZ_TWIGD_LEDGER") ? stderr : fopen("/dev/null", "w");
    fz_tab = calloc(1, sizeof *fz_tab);
    if (!S.ev || !fz_tab) abort();
    return 0;
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    rd_t r = { data, size };
    reset();
    for (int steps = 0; r.n && steps < 256; steps++) {
        switch (u8(&r) % 8) {
        case 0: op_register(&r); break;
        case 1: op_command(&r); break;
        case 2: op_command(&r); break;
        case 3: op_windows(&r); break;
        case 4: op_tick(&r); break;
        case 5: op_disconnect(&r); break;
        case 6: op_raw_message(&r); break;
        default: op_raw_pulse(&r); break;
        }
        check_invariants();
    }
    return 0;
}
