#pragma once
#include <algorithm>

// Even presents for the 30 FPS lock. The game finishes a frame a few milliseconds earlier or later each time, most of all
// on a PC with few cores, and with vsync such a frame can miss a refresh while its neighbour catches an extra one. This
// keeps a beat of one period: an early frame waits for its beat, a late one moves the beat. The beat creeps earlier by
// creep_ms per frame, so the wait stays only as long as the recent unevenness needs, and never exceeds max_hold_ms.
struct SteadyPace {
    static constexpr double max_hold_ms = 8.0, creep_ms = 0.02;
    double due = -1.0;
    void reset() { due = -1.0; }
    // ready_ms: when the frame is ready, on any steady clock. Returns when to show it (>= ready_ms).
    double next(double ready_ms, double period_ms) {
        const double beat = due + period_ms - creep_ms;
        // first frame, a stall, or frames coming much faster than the period (a loading screen): start a new beat
        if (due < 0.0 || ready_ms > beat + period_ms || ready_ms < beat - period_ms * 0.5) return due = ready_ms;
        return due = std::min(std::max(beat, ready_ms), ready_ms + max_hold_ms);
    }
};
