/* Background work so the frame loop never blocks: file scans, PNG/JPEG decoding, cover cache loads.
 * Two FIFO queues, each served by its own low-priority thread (started on first use):
 *   JQ_IO  - memory-stick reads/scans and small decodes (game icons, covers, ID3 tags)
 *   JQ_IMG - remote-browser JPEG frames (kept separate so a long scan never delays a frame)
 * Jobs run on the worker thread; they publish results through their own `volatile` done flags. */
#pragma once

#ifdef __PSP__
/* single core: volatile access + compiler barriers keep the payload writes before the flag write */
#define AT_GET(x) ({ __typeof__(x) at_v_ = (x); __asm__ __volatile__("" ::: "memory"); at_v_; })
#define AT_SET(x, v) do { __asm__ __volatile__("" ::: "memory"); (x) = (v); __asm__ __volatile__("" ::: "memory"); } while (0)
#else
#define AT_GET(x) __atomic_load_n(&(x), __ATOMIC_SEQ_CST)
#define AT_SET(x, v) __atomic_store_n(&(x), (v), __ATOMIC_SEQ_CST)
#endif

enum { JQ_IO, JQ_IMG, NJQ };
typedef void (*JobFn)(void *arg);
int job_post(int q, JobFn fn, void *arg);   /* 0 ok, -1 queue full / no thread */
int job_busy(int q);                        /* queued or running */
