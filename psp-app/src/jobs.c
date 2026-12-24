/* Two single-producer (UI thread) / single-consumer (worker) job rings. */
#include <string.h>
#include "ui.h"
#include "jobs.h"

#define RING 64
typedef struct { JobFn fn; void *arg; } Job;
static struct {
    Job ring[RING];
    volatile int head, tail, running, started;
} Q[NJQ];

static int worker(void *p) {
    int q = (int)(long)p;
    for (;;) {
        int t = AT_GET(Q[q].tail);
        if (t == AT_GET(Q[q].head)) { plat_sleep_ms(3); continue; }
        Job j = Q[q].ring[t % RING];
        AT_SET(Q[q].running, 1);
        AT_SET(Q[q].tail, t + 1);
        j.fn(j.arg);
        AT_SET(Q[q].running, 0);
    }
    return 0;
}

int job_post(int q, JobFn fn, void *arg) {
    if (q < 0 || q >= NJQ) return -1;
    if (!Q[q].started) {
        if (plat_thread(q == JQ_IO ? "ae_io" : "ae_img", worker, (void *)(long)q, 96, q == JQ_IO ? PRIO_WORKER : PRIO_DECODE) != 0) return -1;
        Q[q].started = 1;
    }
    int h = AT_GET(Q[q].head);
    if (h - AT_GET(Q[q].tail) >= RING) return -1;
    Q[q].ring[h % RING].fn = fn;
    Q[q].ring[h % RING].arg = arg;
    AT_SET(Q[q].head, h + 1);
    return 0;
}

int job_busy(int q) {
    if (q < 0 || q >= NJQ) return 0;
    return AT_GET(Q[q].head) != AT_GET(Q[q].tail) || AT_GET(Q[q].running);
}
