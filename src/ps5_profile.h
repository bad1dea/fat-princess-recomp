// PS5 measurements for test builds (FP_DEBUG_MENU), asked for in env.txt; included by ps5_launch.cpp.
//   FP_LOG_FILE=path   the log in a file instead of klog, with processor time and wake-ups every 5 s ([cpu], [cpu-thread])
//   FP_PROF=path       samples of the running code, 1000 per second of processor time, from FP_PROF_AT (s after start, 90)
//                      for FP_PROF_SECONDS (25); path.maps names the threads and holds the load address
//   FP_FLIPS=1         for how many screen refreshes each picture was shown, totals every 10 s ([flips])
#pragma once
#include <algorithm>
#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdint>
#include <mutex>
#include <pthread.h>
#include <pthread_np.h>
#include <sys/types.h>
#include <sys/resource.h>
#include <sys/sysctl.h>
#include <sys/time.h>
#include <sys/ucontext.h>
#include <sys/user.h>
#include <thread>
#include <vector>

extern "C" int pthread_getname_np(pthread_t, char*, size_t);   // exported by the console, not in the SDK header

extern "C" char __executable_start;
extern "C" long long fp_ps5_clock_error_ns(void);
extern "C" int fp_ps5_video_handle;
extern "C" int fp_ps5_flip_off_us(void);
extern "C" int sceVideoOutGetFlipStatus(int handle, uint64_t status[16]);

namespace ps5_profile {
struct Sample { uint32_t tid, us; uint64_t pc, caller; };
constexpr size_t kMax = 1u << 19;
inline Sample* samples;
inline std::atomic<size_t> count{0};
struct Name { std::atomic<uint32_t> tid; char name[32]; };
inline Name names[256];

inline void handler(int, siginfo_t*, void* uc) {
    const int saved = errno;
    const size_t i = count.fetch_add(1, std::memory_order_relaxed);
    if (i < kMax) {
        const uint32_t tid = uint32_t(pthread_getthreadid_np());
        for (auto& n : names) {
            uint32_t have = n.tid.load(std::memory_order_acquire);
            if (have == tid) break;
            if (have == 0 && n.tid.compare_exchange_strong(have, tid)) { pthread_getname_np(pthread_self(), n.name, sizeof n.name); break; }
        }
        const auto& m = static_cast<ucontext_t*>(uc)->uc_mcontext;
        timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
        // The first return address inside the program: who called the system library that was interrupted.
        const uint64_t sp = uint64_t(m.mc_rsp), low = (uint64_t)(uintptr_t)&__executable_start, high = low + (110ull << 20);   // the code is about 108 MB
        uint64_t caller = *reinterpret_cast<const uint64_t*>(sp), fp = uint64_t(m.mc_rbp);
        for (int d = 0; d < 8 && (caller < low || caller >= high); ++d) {
            if (fp < sp || fp - sp > (1u << 20) || (fp & 7)) break;
            const uint64_t* frame = reinterpret_cast<const uint64_t*>(fp);
            caller = frame[1];
            if (frame[0] <= fp) break;
            fp = frame[0];
        }
        samples[i] = {tid, uint32_t(ts.tv_sec * 1000000ull + ts.tv_nsec / 1000), uint64_t(m.mc_rip), caller};
    }
    errno = saved;
}

inline long number(const char* key, long fallback) { const char* e = std::getenv(key); return e && *e ? std::atol(e) : fallback; }

inline void profile(std::string path) {
    sleep(unsigned(number("FP_PROF_AT", 90)));
    samples = static_cast<Sample*>(calloc(kMax, sizeof(Sample)));
    if (!samples) return;
    struct sigaction sa{};
    sa.sa_sigaction = handler;
    sa.sa_flags = SA_SIGINFO | SA_RESTART;
    sigemptyset(&sa.sa_mask);
    if (sigaction(SIGPROF, &sa, nullptr) != 0) { std::fprintf(stderr, "[prof] sigaction: %s\n", strerror(errno)); return; }
    itimerval on{{0, 1000}, {0, 1000}}, off{};
    if (setitimer(ITIMER_PROF, &on, nullptr) != 0) { std::fprintf(stderr, "[prof] setitimer: %s\n", strerror(errno)); return; }
    std::fprintf(stderr, "[prof] sampling\n");
    sleep(unsigned(number("FP_PROF_SECONDS", 25)));
    setitimer(ITIMER_PROF, &off, nullptr);
    usleep(20000);
    const size_t n = std::min(count.load(), kMax);
    if (FILE* f = std::fopen(path.c_str(), "wb")) { std::fwrite(samples, sizeof(Sample), n, f); std::fclose(f); }
    if (FILE* f = std::fopen((path + ".maps").c_str(), "w")) {
        std::fprintf(f, "anchor fp_desktop_prepare %llx\n", (unsigned long long)(uintptr_t)&fp_desktop_prepare);
        for (auto& t : names) if (const uint32_t id = t.tid.load()) std::fprintf(f, "thread %u %s\n", id, t.name);
        std::fclose(f);
    }
    std::fprintf(stderr, "[prof] %zu samples written\n", n);
}

// Per thread from the kernel's process list; false when the console refuses it or the layout is not the one expected.
inline bool threads() {
    int mib[4] = {CTL_KERN, KERN_PROC, KERN_PROC_PID | KERN_PROC_INC_THREAD, int(getpid())};
    size_t size = 0;
    if (sysctl(mib, 4, nullptr, &size, nullptr, 0) != 0) { std::fprintf(stderr, "[cpu-thread] sysctl: %s\n", strerror(errno)); return false; }
    size += size / 4 + 4096;
    std::vector<char> b(size);
    if (sysctl(mib, 4, b.data(), &size, nullptr, 0) != 0) { std::fprintf(stderr, "[cpu-thread] sysctl: %s\n", strerror(errno)); return false; }
    const int step = size >= sizeof(int) ? *reinterpret_cast<int*>(b.data()) : 0;
    if (step != int(sizeof(kinfo_proc))) { std::fprintf(stderr, "[cpu-thread] record size %d, expected %zu\n", step, sizeof(kinfo_proc)); return false; }
    for (size_t at = 0; at + step <= size; at += step) {
        const auto* k = reinterpret_cast<const kinfo_proc*>(b.data() + at);
        std::fprintf(stderr, "[cpu-thread] tid=%d us=%llu waits=%ld preempts=%ld name=%s\n", int(k->ki_tid), (unsigned long long)k->ki_runtime,
                     long(k->ki_rusage.ru_nvcsw), long(k->ki_rusage.ru_nivcsw), k->ki_tdname);
    }
    return true;
}

// Writing a line to /data can take long, and every thread that logs would wait behind it: lines go through a pipe into memory,
// and only the thread below touches the file.
inline std::mutex log_lock;
inline std::string log_text;
inline void read_log(int fd) {
    char b[8192];
    for (ssize_t n; (n = read(fd, b, sizeof b)) != 0;) {
        if (n < 0) { if (errno == EINTR) continue; return; }
        std::lock_guard<std::mutex> hold(log_lock);
        log_text.append(b, size_t(n));
    }
}
inline void write_log(FILE* f) {
    std::string now;
    { std::lock_guard<std::mutex> hold(log_lock); now.swap(log_text); }
    std::fwrite(now.data(), 1, now.size(), f);
    std::fflush(f);
}

inline void usage(FILE* file) {
    bool each = true;
    for (unsigned n = 1;; ++n) {
        sleep(5);
        write_log(file);
        rusage u;
        if (getrusage(RUSAGE_SELF, &u) != 0) { std::fprintf(stderr, "[cpu] %s\n", strerror(errno)); return; }
        std::fprintf(stderr, "[cpu] seconds=%.3f user=%.3f waits=%ld preempts=%ld clock_error_ns=%lld\n",
                     double(u.ru_utime.tv_sec + u.ru_stime.tv_sec) + double(u.ru_utime.tv_usec + u.ru_stime.tv_usec) / 1e6,
                     double(u.ru_utime.tv_sec) + double(u.ru_utime.tv_usec) / 1e6, long(u.ru_nvcsw), long(u.ru_nivcsw), fp_ps5_clock_error_ns());
        if (each && n % 4 == 0) each = threads();
    }
}

// A 30 FPS picture belongs on the screen for two refreshes: 1 or 3 is a visible hitch.
inline void flips() {
    uint64_t status[16], last = 0, n[6] = {};
    auto shown = std::chrono::steady_clock::now(), report = shown;
    for (;;) {
        usleep(2000);
        const auto now = std::chrono::steady_clock::now();
        if (fp_ps5_video_handle < 0 || sceVideoOutGetFlipStatus(fp_ps5_video_handle, status) != 0) continue;
        if (status[3] != last) {
            const double ms = std::chrono::duration<double, std::milli>(now - shown).count();
            ++n[std::min(5, int(ms * 59.94 / 1000. + .5))];
            last = status[3], shown = now;
        }
        if (now - report > std::chrono::seconds(10)) {
            std::fprintf(stderr, "[flips] refreshes per picture: 1: %llu  2: %llu  3: %llu  4: %llu  more: %llu, off %d us\n", (unsigned long long)n[1],
                         (unsigned long long)n[2], (unsigned long long)n[3], (unsigned long long)n[4], (unsigned long long)n[5], fp_ps5_flip_off_us());
            std::fill(n, n + 6, 0), report = now;
        }
    }
}

inline void start() {
    if (std::getenv("FP_FLIPS")) std::thread(flips).detach();
    if (const char* path = std::getenv("FP_LOG_FILE")) {
        // A title may not dup2 (EPERM): the streams move, not the descriptors, as ps5_klog_capture_stderr does.
        int ends[2];
        FILE* file = std::fopen(path, "w");
        FILE* f = file && pipe(ends) == 0 ? fdopen(ends[1], "w") : nullptr;
        if (f) {
            setvbuf(f, nullptr, _IOLBF, 1 << 14);
            stderr = f;
            stdout = f;
            std::thread(read_log, ends[0]).detach();
            std::thread(usage, file).detach();
        }
    }
    if (const char* path = std::getenv("FP_PROF"); path && *path) std::thread(profile, std::string(path)).detach();
}
}  // namespace ps5_profile
