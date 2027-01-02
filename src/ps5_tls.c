/* A short way to thread-local variables on the PS5. A title has no native ones: the compiler calls __emutls_get_address for every
 * access, which asks the C library for the thread's table each time (4% of the game's processor time). The link sends the
 * calls here (--wrap in tools/ps5_link.sh): a table found through the thread pointer remembers the addresses; the original still
 * owns the storage and is asked the first time a thread touches a variable. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>

struct emutls_control { size_t size, align; _Atomic uintptr_t index; void* value; };   /* compiler-rt's layout */
void* __real___emutls_get_address(struct emutls_control* c);

enum { kVars = 256, kSlots = 1024 };
struct table { _Atomic uintptr_t thread; struct table* next; void* at[kVars]; };
/* Tables are reused, never freed: another thread may be looking at one that shares its slot. */
static _Atomic(struct table*) s_slot[kSlots];
static struct table* s_free;
static pthread_mutex_t s_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_once_t s_once = PTHREAD_ONCE_INIT;
static pthread_key_t s_key;
static atomic_int s_ready;
static struct table s_ending;   /* the thread's value while it runs its exit handlers: no table any more */

/* pthread_self(), read as the console's own library reads it. */
static inline uintptr_t self(void) { uintptr_t t; __asm__("movq %%fs:16, %0" : "=r"(t)); return t; }
static inline unsigned slot_of(uintptr_t t) { return (unsigned)(((t >> 4) * 0x9E3779B97F4A7C15ull) >> 54); }

static void thread_end(void* value)
{
   struct table* t = value;
   pthread_setspecific(s_key, &s_ending);   /* until the library drops it: later exit handlers use the original */
   if (t == &s_ending) return;
   atomic_store_explicit(&t->thread, 0, memory_order_relaxed);
   pthread_mutex_lock(&s_lock);
   t->next = s_free;
   s_free = t;
   pthread_mutex_unlock(&s_lock);
}
static void make_key(void) { if (pthread_key_create(&s_key, thread_end) == 0) atomic_store(&s_ready, 1); }

static __attribute__((noinline)) void* slow(struct emutls_control* c)
{
   void* p = __real___emutls_get_address(c);
   const uintptr_t index = atomic_load_explicit(&c->index, memory_order_relaxed);
   if (index >= kVars) return p;
   pthread_once(&s_once, make_key);
   if (!atomic_load(&s_ready)) return p;
   struct table* t = pthread_getspecific(s_key);
   if (t == &s_ending) return p;
   if (!t) {
      pthread_mutex_lock(&s_lock);
      t = s_free;
      if (t) s_free = t->next;
      pthread_mutex_unlock(&s_lock);
      if (!t) { t = malloc(sizeof *t); if (!t) return p; }
      for (int i = 0; i < kVars; i++) t->at[i] = NULL;
      if (pthread_setspecific(s_key, t) != 0) { t->thread = 0; pthread_mutex_lock(&s_lock); t->next = s_free; s_free = t; pthread_mutex_unlock(&s_lock); return p; }
      atomic_store_explicit(&t->thread, self(), memory_order_relaxed);
   }
   t->at[index] = p;
   atomic_store_explicit(&s_slot[slot_of(self())], t, memory_order_release);
   return p;
}

void* __wrap___emutls_get_address(struct emutls_control* c)
{
   const uintptr_t me = self();
   struct table* t = atomic_load_explicit(&s_slot[slot_of(me)], memory_order_acquire);
   const uintptr_t index = atomic_load_explicit(&c->index, memory_order_relaxed);
   /* A table with this thread's pointer is this thread's own: nobody else writes it. Index 0: not numbered yet, always empty. */
   if (__builtin_expect(t && atomic_load_explicit(&t->thread, memory_order_relaxed) == me && index < kVars, 1)) {
      void* p = t->at[index];
      if (__builtin_expect(p != NULL, 1)) return p;
   }
   return slow(c);
}
