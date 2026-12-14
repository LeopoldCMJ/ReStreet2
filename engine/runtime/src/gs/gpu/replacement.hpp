#pragma once
#include <cstdint>

namespace ps2::gs::gpu::replacement {
// The decoded buffer starts with kept and transient copies. Only replacements have offsets
// in the last section. Bits 28..29 give log2(enlargement), bits 30..31 mark card pictures.
constexpr std::uint32_t begin = 12u << 20;
constexpr std::uint32_t words = 28u << 20;
constexpr std::uint32_t mask = (1u << 28) - 1;

inline bool active(const std::uint32_t *s) {
    const auto dec = s[24];
    return !(dec >> 30) && (dec & mask) >= begin && (dec & mask) < begin + words;
}

// All taps, including region repeat and clamp, must stay inside the decoded copy.
inline bool region_fits(const std::uint32_t *s) {
    for (unsigned axis = 0; axis < 2; ++axis) {
        const auto mode = (s[7] >> (24 + 2 * axis)) & 3u;
        const auto size = 1u << ((s[15] >> (8 * axis)) & 15u);
        const auto region = s[18 + axis];
        if (mode >= 2 && ((region & 1023u) >= size || (region >> 16) >= size)) return false;
    }
    return true;
}

// Change only the card's private copy. Its ordinary decoded-texture path already samples
// normalized STQ with the size in word 15. Fixed UVs need the same factor in the vertex shader.
inline void prepare(std::uint32_t *s) {
    const auto shift = s[24] >> 28;
    s[24] &= mask;
    s[41] = shift << 6;
    if (!shift) return;
    s[15] += shift * 0x101u;
    for (int i = 18; i <= 19; ++i) {
        const auto lo = (s[i] & 1023u) << shift;
        const auto hi = (((s[i] >> 16) + 1u) << shift) - 1u;
        s[i] = lo | (hi << 16);
    }
}
}  // namespace ps2::gs::gpu::replacement
