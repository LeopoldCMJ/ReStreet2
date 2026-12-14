#include <initializer_list>
#include "../runtime/src/gs/gpu/replacement.hpp"
#include <cstdio>

#define CHECK(expr) do { if (!(expr)) { std::fprintf(stderr, "failed at line %d: %s\n", __LINE__, #expr); return 1; } } while (0)

int main() {
    namespace rep = ps2::gs::gpu::replacement;
    std::uint32_t s[48]{};
    for (auto off : {0u, rep::begin - 1, rep::begin + rep::words, 0xFFFFFFFFu, rep::begin | (1u << 30), rep::begin | (1u << 31)}) {
        s[24] = off;
        CHECK(!rep::active(s));
    }
    for (unsigned shift = 0; shift <= 3; ++shift) {
        s[15] = 8u | (7u << 8);
        s[18] = 10u | (201u << 16);
        s[19] = 127u << 16;
        s[24] = (rep::begin + 13) | (shift << 28);
        s[41] = 63u;
        CHECK(rep::active(s));
        rep::prepare(s);
        CHECK(s[24] == rep::begin + 13 && s[41] == shift << 6);
        CHECK((s[15] & 255) == 8 + shift && (s[15] >> 8) == 7 + shift);
        CHECK((s[18] & 65535) == 10u << shift && (s[18] >> 16) == (202u << shift) - 1);
        CHECK(s[19] == ((128u << shift) - 1) << 16);
    }

    s[15] = 8u | (7u << 8);
    s[18] = 255u << 16;
    s[19] = 127u << 16;
    s[7] = (2u << 24) | (3u << 26);
    CHECK(rep::region_fits(s));
    s[19] |= 128u;
    CHECK(!rep::region_fits(s));
    s[7] = 0;
    CHECK(rep::region_fits(s));

    return 0;
}
