/* The PS5's clock without the kernel. clock_gettime and gettimeofday are system calls there, about 20 us each, and the
 * runtime, libc++, SDL and the Vulkan driver read the time many thousands of times a second; on a PC the same call never
 * leaves the process. The link sends both here (--wrap in tools/ps5_link.sh). The time stamp counter runs at a fixed rate on
 * every core; once a second one caller asks the kernel and the rate is bent a little to meet its clock again, so absolute
 * deadlines handed to the kernel stay right. The result never steps back, except when the date itself is set back. */
#include <stdatomic.h>
#include <stdint.h>
#include <sys/time.h>
#include <time.h>
#include <x86intrin.h>

int __real_clock_gettime(clockid_t id, struct timespec* ts);
uint64_t sceKernelGetTscFrequency(void);

struct clock_state {
   atomic_uint seq;      /* odd while being written */
   atomic_flag busy;
   _Atomic uint64_t tsc, ns, rate;   /* at tsc it was ns; rate = nanoseconds per tick, 32 fraction bits */
};
static struct clock_state s_mono = {.busy = ATOMIC_FLAG_INIT}, s_real = {.busy = ATOMIC_FLAG_INIT};
static _Atomic uint64_t s_freq;

static uint64_t ticks(void) { _mm_lfence(); return __rdtsc(); }

static int kernel_ns(clockid_t id, uint64_t* ns)
{
   struct timespec ts;
   if (__real_clock_gettime(id, &ts) != 0) return -1;
   *ns = (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
   return 0;
}

static uint64_t at(uint64_t ns, uint64_t rate, uint64_t dt) { return ns + (uint64_t)(((unsigned __int128)dt * rate) >> 32); }

static int renew(struct clock_state* c, clockid_t id, int first)
{
   const uint64_t freq = atomic_load_explicit(&s_freq, memory_order_relaxed);
   uint64_t real = 0, before = 0, after = 0, best = ~0ull, tsc = 0, t;
   /* The kernel's reading belongs to some moment during the call: keep the shortest of three calls. */
   for (int i = 0; i < 3; i++) {
      before = ticks();
      if (kernel_ns(id, &t) != 0) return -1;
      after = ticks();
      if (after - before < best) { best = after - before; real = t; tsc = before + best / 2; }
   }
   const uint64_t nominal = (uint64_t)(((unsigned __int128)1000000000ull << 32) / freq);
   uint64_t ns = real, rate = nominal;
   if (!first) {
      const uint64_t mine = at(atomic_load_explicit(&c->ns, memory_order_relaxed), atomic_load_explicit(&c->rate, memory_order_relaxed),
                               tsc - atomic_load_explicit(&c->tsc, memory_order_relaxed));
      const int64_t ahead = (int64_t)(mine - real);
      if (ahead > -2000000 && ahead < 2000000) {   /* drift: go on from our own time and make it up over the next second */
         ns = mine;
         rate = nominal - (uint64_t)(int64_t)((double)nominal * ((double)ahead / 1e9));
      } else if (ahead > 0 && c == &s_mono) ns = mine;
   }
   atomic_fetch_add_explicit(&c->seq, 1, memory_order_acq_rel);
   atomic_thread_fence(memory_order_release);
   atomic_store_explicit(&c->tsc, tsc, memory_order_relaxed);
   atomic_store_explicit(&c->ns, ns, memory_order_relaxed);
   atomic_store_explicit(&c->rate, rate, memory_order_relaxed);
   atomic_fetch_add_explicit(&c->seq, 1, memory_order_release);
   return 0;
}

static int read_clock(struct clock_state* c, clockid_t id, uint64_t* out)
{
   uint64_t freq = atomic_load_explicit(&s_freq, memory_order_relaxed);
   if (!freq) {
      freq = sceKernelGetTscFrequency();
      if (freq < 100000000ull) return -1;
      atomic_store_explicit(&s_freq, freq, memory_order_relaxed);
   }
   for (int tries = 0; tries < 64; tries++) {   /* bounded: a signal handler may have interrupted the writer */
      const unsigned seq = atomic_load_explicit(&c->seq, memory_order_acquire);
      if (seq & 1) { _mm_pause(); continue; }
      const uint64_t tsc = atomic_load_explicit(&c->tsc, memory_order_relaxed), ns = atomic_load_explicit(&c->ns, memory_order_relaxed),
                     rate = atomic_load_explicit(&c->rate, memory_order_relaxed);
      atomic_thread_fence(memory_order_acquire);
      if (atomic_load_explicit(&c->seq, memory_order_relaxed) != seq) continue;
      const uint64_t now = ticks();
      if (seq == 0 || now - tsc > freq) {
         /* now may lie just before tsc when another core renewed meanwhile: a huge difference, answered below */
         if (seq != 0 && (int64_t)(now - tsc) < 0) { *out = ns; return 0; }
         if (!atomic_flag_test_and_set_explicit(&c->busy, memory_order_acquire)) {
            const int bad = atomic_load_explicit(&c->seq, memory_order_relaxed) == seq ? renew(c, id, seq == 0) : 0;
            atomic_flag_clear_explicit(&c->busy, memory_order_release);
            if (bad) return -1;
            continue;
         }
         if (seq == 0) { _mm_pause(); continue; }
      }
      *out = at(ns, rate, now - tsc);
      return 0;
   }
   return -1;
}

int __wrap_clock_gettime(clockid_t id, struct timespec* ts)
{
   struct clock_state* c = NULL;
   if (id == CLOCK_MONOTONIC || id == CLOCK_MONOTONIC_PRECISE || id == CLOCK_MONOTONIC_FAST) c = &s_mono;
   else if (id == CLOCK_REALTIME || id == CLOCK_REALTIME_PRECISE || id == CLOCK_REALTIME_FAST) c = &s_real;
   uint64_t ns;
   if (!c || !ts || read_clock(c, c == &s_mono ? CLOCK_MONOTONIC : CLOCK_REALTIME, &ns) != 0) return __real_clock_gettime(id, ts);
   ts->tv_sec = (time_t)(ns / 1000000000ull);
   ts->tv_nsec = (long)(ns % 1000000000ull);
   return 0;
}

int __wrap_gettimeofday(struct timeval* tv, void* zone)
{
   struct timespec ts;
   (void)zone;
   if (!tv) return 0;
   if (__wrap_clock_gettime(CLOCK_REALTIME, &ts) != 0) return -1;
   tv->tv_sec = ts.tv_sec;
   tv->tv_usec = ts.tv_nsec / 1000;
   return 0;
}

/* For the log of test builds: how far this clock is from the kernel's, in nanoseconds (includes half a system call). */
long long fp_ps5_clock_error_ns(void)
{
   uint64_t a, k, b;
   if (read_clock(&s_mono, CLOCK_MONOTONIC, &a) || kernel_ns(CLOCK_MONOTONIC, &k) || read_clock(&s_mono, CLOCK_MONOTONIC, &b)) return -1;
   return (long long)(a + (b - a) / 2) - (long long)k;
}
