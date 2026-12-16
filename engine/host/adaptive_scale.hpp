#pragma once
#include <algorithm>
#include <cstdint>

// One decision every two seconds of play. A single stall (loading a new texture,
// for example) shouldn't lower resolution. Keep the lower scale until the next
// match so rebuilding the scale-dependent targets can't cause repeated hitches.
struct AdaptiveScale {
    unsigned ceiling = 0, current = 0, frames = 0, late = 0;
    double elapsed = 0;

    unsigned sample(unsigned requested, bool playing, double ms, unsigned hz) {
        if (!playing || requested != ceiling) {
            *this = {requested, requested};
            return current;
        }
        if (current <= 2 || ms <= 0) return current;
        const double budget = 1000.0 / hz;
        elapsed += std::min(ms, budget * 2);
        late += ms > budget * 1.2;
        if (++frames >= 2 * hz) {
            if (elapsed > budget * frames * (late >= frames / 10 ? 1.03 : 1.06)) --current;
            elapsed = 0;
            frames = late = 0;
        }
        return current;
    }
};
