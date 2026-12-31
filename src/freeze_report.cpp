#include "freeze_report.h"
#include "../third_party/ps3recomp/runtime/ppu/ppu_context.h"
#include "../third_party/ps3recomp/runtime/syscalls/sys_cond.h"
#include "../third_party/ps3recomp/runtime/syscalls/sys_event.h"
#include "../third_party/ps3recomp/runtime/syscalls/sys_mutex.h"
#include "../third_party/ps3recomp/runtime/syscalls/sys_semaphore.h"
#include <cstdio>
#include <cstring>
#include <string>

extern "C" {
extern uint8_t* vm_base;
extern uint32_t g_sc_inflight[64], g_sc_count[64];
extern ppu_context* g_sc_ctx[64];
extern const char* g_hle_inflight[64];
int ppu_prof_snapshot(int index, unsigned* tid, unsigned* cia, const char** name);
void spu_workload_report(FILE* out);
}

namespace fp {
namespace {
constexpr unsigned kThreads = 64;

const char* syscall_name(uint32_t n) {
    switch (n) {
    case 43: return "thread yield";
    case 44: return "thread join";
    case 85: return "event flag wait";
    case 92: return "semaphore wait";
    case 97: return "lwmutex lock";
    case 102: return "mutex lock";
    case 107: return "cond wait";
    case 113: return "lwcond wait";
    case 122: return "rwlock read lock";
    case 125: return "rwlock write lock";
    case 130: return "event queue receive";
    case 141: return "sleep (usleep)";
    case 142: return "sleep";
    default: return nullptr;
    }
}

std::string thread_label(uint64_t tid) {
    unsigned id = 0, pc = 0; const char* name = nullptr;
    char text[96];
    const bool known = tid && tid <= kThreads && ppu_prof_snapshot(int(tid) - 1, &id, &pc, &name) && name;
    std::snprintf(text, sizeof text, "thread %u%s%.60s", unsigned(tid), known ? " " : "", known ? name : "");
    return text;
}
std::string object_name(const char (&name)[8]) { const std::string s(name, strnlen(name, 8)); return s.empty() ? s : " \"" + s + "\""; }

std::string mutex_detail(uint32_t id) {
    if (!id || id > SYS_MUTEX_MAX || !g_sys_mutexes[id - 1].active) return "no such mutex";
    const auto& m = g_sys_mutexes[id - 1];
    return "mutex" + object_name(m.name) + (m.lock_count > 0 ? " held by " + thread_label(m.owner_tid) : " free");
}

// What the object a thread waits on looks like now.
std::string wait_detail(uint32_t n, uint32_t id) {
    if (n == 102) return mutex_detail(id);
    if (n == 44) return "waits for " + thread_label(id) + " to end";
    if (n == 107 && id && id <= SYS_COND_MAX && g_sys_conds[id - 1].active) return "cond" + object_name(g_sys_conds[id - 1].name) + ", " + mutex_detail(g_sys_conds[id - 1].mutex_id);
    if (n == 92 && id && id <= SYS_SEMAPHORE_MAX && g_sys_semaphores[id - 1].active) {
        const auto& s = g_sys_semaphores[id - 1];
        return "semaphore" + object_name(s.name) + " value " + std::to_string(s.value) + ", " + std::to_string(s.waiters) + " waiting";
    }
    if (n == 130 && id && id <= SYS_EVENT_QUEUE_MAX && g_sys_event_queues[id - 1].active) {
        const auto& q = g_sys_event_queues[id - 1];
        char key[40]; std::snprintf(key, sizeof key, " key 0x%llX", static_cast<unsigned long long>(q.key));
        return "queue" + object_name(q.name) + key + ", " + std::to_string(q.count) + " events in it" + (q.cancelled ? ", cancelled" : "");
    }
    return {};
}

uint32_t guest_u32(uint32_t at) { uint32_t v; std::memcpy(&v, vm_base + at, 4); return __builtin_bswap32(v); }

// Return addresses up the guest stack. Only thread stacks (0xD0000000 up) are followed, so a bad pointer is never read.
std::string call_chain(uint32_t sp) {
    std::string out;
    for (int depth = 0; depth < 12 && sp >= 0xD0000000u && sp < 0xDFFFFF00u && !(sp & 7); ++depth) {
        const uint32_t up = guest_u32(sp + 4);   // 64-bit back chain; the caller's frame keeps the return address at +16
        if (up <= sp || up - sp > 0x100000u || up >= 0xDFFFFF00u) break;
        const uint32_t ret = guest_u32(up + 20);
        if (ret) { char a[16]; std::snprintf(a, sizeof a, " %08X", ret); out += a; }
        sp = up;
    }
    return out;
}
}  // namespace

std::vector<ThreadSample> freeze_sample() {
    std::vector<ThreadSample> out(kThreads);
    for (unsigned t = 0; t < kThreads; ++t) {
        ThreadSample& s = out[t];
        s.calls = g_sc_count[t]; s.syscall = g_sc_inflight[t]; s.library_call = g_hle_inflight[t];
        if (const ppu_context* c = g_sc_ctx[t]) { s.sp = uint32_t(c->gpr[1]); s.arg = uint32_t(c->gpr[3]); }
    }
    return out;
}

void freeze_report(const std::vector<ThreadSample>& before) {
    const std::vector<ThreadSample> now = freeze_sample();
    std::fprintf(stderr, "[freeze] what each guest thread is doing:\n");
    for (unsigned i = 0; i < kThreads; ++i) {
        unsigned tid = 0, pc = 0; const char* name = nullptr;
        if (!ppu_prof_snapshot(int(i), &tid, &pc, &name) || tid >= kThreads) continue;
        const ThreadSample& s = now[tid];
        const bool compare = before.size() == now.size();
        const bool same = compare && before[tid].calls == s.calls && before[tid].syscall == s.syscall && before[tid].library_call == s.library_call && before[tid].sp == s.sp;
        std::string doing;
        char text[160];
        if (s.syscall) {
            const char* known = syscall_name(s.syscall);
            if (known) std::snprintf(text, sizeof text, "%s 0x%X", known, s.arg); else std::snprintf(text, sizeof text, "syscall %u (0x%X)", s.syscall, s.arg);
            doing = text;
            const std::string detail = wait_detail(s.syscall, s.arg);
            if (!detail.empty()) doing += " [" + detail + "]";
        }
        if (s.library_call) { std::snprintf(text, sizeof text, "%s%.100s", doing.empty() ? "" : " inside ", s.library_call); doing += text; }
        if (doing.empty()) { std::snprintf(text, sizeof text, "running game code, last call from %08X", pc); doing = text; }
        std::fprintf(stderr, "[freeze] %s: %s%s\n", thread_label(tid).c_str(), doing.c_str(), !compare ? "" : same ? " -- STUCK, no change since the first check" : " -- still moving");
        const std::string chain = call_chain(s.sp);
        if (!chain.empty()) std::fprintf(stderr, "[freeze]     called from%s\n", chain.c_str());
    }
    spu_workload_report(stderr);
    std::fprintf(stderr, "[freeze] end of report\n");
    std::fflush(stderr);
}
}  // namespace fp
