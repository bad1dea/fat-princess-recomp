#pragma once
#include <cstdint>
#include <vector>

namespace fp {
// What every guest thread is doing. Two samples some seconds apart tell a thread that is stuck in one call from one that
// is still going round a loop.
struct ThreadSample { uint32_t calls = 0, syscall = 0, sp = 0, arg = 0; const char* library_call = nullptr; };
std::vector<ThreadSample> freeze_sample();
// Writes the report to the log: for each guest thread the call it is in, the lock, queue or thread it waits for and who
// holds it, its guest call chain, then the SPU tasks. `before` is an earlier sample.
void freeze_report(const std::vector<ThreadSample>& before);
}
