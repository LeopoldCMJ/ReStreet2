// Checks of the eight-lane helpers of the hand-written VU1 loop kernels (ps2/vu_kernels.hpp) against the four-lane helpers of the
// generated code (ps2/vu_ops.hpp) they stand for, lane by lane, with the processor's "denormals are zero" bit set as inside a compiled
// program. No game data. A kernel computes each value with these helpers in the generated code's order, so equal helpers give equal
// bits; the whole kernels are checked on captured calls by tools/vu1_native.py.
//
// Inputs: a pool of edge values (zeros, denormals, the smallest and largest normals, exponent 255, integers around 2^24 and 2^31,
// one, halves) in every pair, and random bit patterns. Operands of the arithmetic go through vclamp first, as every operand of the
// generated code does (a shadow, a result, Q).
//
// Build and run: c++ -std=c++20 -O2 -mavx2 -DPS2_VU_INT_CLAMP=1 -Iruntime/include tests/test_vu_kernels.cpp -o t && ./t
// (or: ninja ps2vukernelstest). Without AVX2 the kernels do nothing and the test says so.
#include "ps2/vu_kernels.hpp"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <random>
#include <vector>

using namespace ps2;
using namespace ps2::vuops;

#if defined(__AVX2__) && PS2_VU_DAZ && !defined(PS2_VU_NO_KERNELS)
using namespace ps2::vuk;

namespace {

int g_bad = 0;
long g_checked = 0;

void report(const char *what, std::uint32_t a, std::uint32_t b, std::uint32_t want, std::uint32_t got) {
    if (++g_bad <= 20) std::printf("DIFF %s: a=%08X b=%08X want %08X got %08X\n", what, a, b, want, got);
}

// Eight lanes from one 4-lane function applied twice.
template <class F4>
v8u twice(F4 f, const std::uint32_t *a, const std::uint32_t *b) {
    v4u a0, a1, b0, b1;
    std::memcpy(&a0, a, 16);
    std::memcpy(&a1, a + 4, 16);
    std::memcpy(&b0, b, 16);
    std::memcpy(&b1, b + 4, 16);
    const v4u r0 = f(a0, b0), r1 = f(a1, b1);
    return v8u{r0[0], r0[1], r0[2], r0[3], r1[0], r1[1], r1[2], r1[3]};
}

template <class F4, class F8>
void check(const char *what, const std::uint32_t *a, const std::uint32_t *b, F4 f4, F8 f8) {
    v8u va, vb;
    std::memcpy(&va, a, 32);
    std::memcpy(&vb, b, 32);
    const v8u want = twice(f4, a, b), got = f8(va, vb);
    for (int i = 0; i < 8; ++i)
        if (want[i] != got[i]) report(what, a[i], b[i], want[i], got[i]);
    ++g_checked;
}

// a rotation of the lanes, so the limit of the clip test is not the y of the same lane
v8u vector_rotate(v8u v) { return __builtin_shufflevector(v, v, 1, 2, 3, 4, 5, 6, 7, 0); }

v4u c4(v4u x) { return vclamp(x); }
v8u c8(v8u x) { return clamp8(x); }

void run_batch(const std::uint32_t *a, const std::uint32_t *b) {
    check("shadow", a, b, [](v4u x, v4u) { return vopaque(vclamp(x)); }, [](v8u x, v8u) { return sh8(x); });
    check("mul", a, b, [](v4u x, v4u y) { return vmuld(c4(x), c4(y)); }, [](v8u x, v8u y) { return mul8(c8(x), c8(y)); });
    check("add", a, b, [](v4u x, v4u y) { return vaddd(c4(x), c4(y)); }, [](v8u x, v8u y) { return add8(c8(x), c8(y)); });
    check("madd", a, b, [](v4u x, v4u y) { return vmaddd(c4(y), c4(x), c4(y ^ 0x80000000u)); },
          [](v8u x, v8u y) { return madd8(c8(y), c8(x), c8(y ^ 0x80000000u)); });
    check("flush", a, b, [](v4u x, v4u) { return vflush_mul_value(c4(x), v4u{~0u, ~0u, ~0u, ~0u}); }, [](v8u x, v8u) { return flush8(c8(x)); });
    for (int f : {0, 4, 12, 15}) {
        check("ftoi", a, b, [f](v4u x, v4u) { return vftoi(x, f); }, [f](v8u x, v8u) { return ftoi8(x, f); });
        check("itof", a, b, [f](v4u x, v4u) { return vitof(x, f); }, [f](v8u x, v8u) { return itof8(x, f); });
    }
    check("max", a, b, [](v4u x, v4u y) { return vmax(x, y); }, [](v8u x, v8u y) { return max8(x, y); });
    check("min", a, b, [](v4u x, v4u y) { return vmin(x, y); }, [](v8u x, v8u y) { return min8(x, y); });
    // CLIP of (a0, a1, a2) against b3, lane by lane: the four-lane helper on one vector at a time
    {
        v8u x, y, z, w;
        std::memcpy(&x, a, 32);
        std::memcpy(&y, b, 32);
        z = x ^ y;
        w = vector_rotate(y);
        const v8u got = clip8(x, y, z, w);
        for (int i = 0; i < 8; ++i) {
            Vu0Regs r{};
            Reg128 s{};
            s.w[0] = x[i];
            s.w[1] = y[i];
            s.w[2] = z[i];
            s.w[3] = w[i];
            const std::uint32_t want = vclip_value(r, s, w[i]);
            if (want != got[i]) report("clip", x[i], w[i], want, got[i]);
        }
        ++g_checked;
    }
    // fp::div(a, b) for a with exponent 1 .. 254 and b a result of vclamp_result (no exponent 255)
    {
        v8u bb;
        std::memcpy(&bb, b, 32);
        bb = c8(bb);
        for (int i = 0; i < 8; ++i) {
            const std::uint32_t num = a[i];
            if (fp::exponent(num) == 0 || fp::exponent(num) == 255) continue;
            v8u inv;
            const v8u got = div8(num, bb, inv);
            for (int j = 0; j < 8; ++j) {
                const fp::Result want = fp::div(num, bb[j]);
                if (want.value != got[j] || (want.invalid ? ~0u : 0u) != inv[j]) report("div", num, bb[j], want.value, got[j]);
            }
        }
        ++g_checked;
    }
}

}  // namespace

int main() {
    const unsigned csr = _mm_getcsr();
    _mm_setcsr(csr | kMxcsrDaz);
    std::vector<std::uint32_t> pool = {0x00000000u, 0x80000000u, 0x00000001u, 0x807FFFFFu, 0x00400000u, 0x00800000u, 0x80800000u, 0x00800001u,
                                       0x3F800000u, 0xBF800000u, 0x3F000000u, 0x40000000u, 0x7F7FFFFFu, 0xFF7FFFFFu, 0x7F800000u, 0xFF800000u,
                                       0x7FFFFFFFu, 0xFFFFFFFFu, 0x7FC00000u, 0x4B800000u, 0x4B7FFFFFu, 0x4F000000u, 0xCF000000u, 0x4EFFFFFFu,
                                       0x01000000u, 0x00FFFFFFu, 0x01000001u, 0xFF000000u, 0x80000001u, 0x7F000000u, 0x00FFFFFEu, 0x4B000001u,
                                       0x3A800000u, 0x45800000u, 0x7E800000u, 0x01800000u, 0x00000400u, 0x81000000u, 0x4A800000u, 0xC0400000u};
    // every pair of the pool, eight at a time
    std::vector<std::uint32_t> as, bs;
    for (std::uint32_t x : pool)
        for (std::uint32_t y : pool) {
            as.push_back(x);
            bs.push_back(y);
        }
    std::mt19937 rng(20261204);
    for (int i = 0; i < 400000; ++i) {
        as.push_back(rng());
        bs.push_back(rng());
        // values around one, the common case, and near-equal pairs
        const std::uint32_t near = 0x3F000000u + (rng() & 0x01FFFFFFu);
        as.push_back(near ^ (rng() & 0x80000000u));
        bs.push_back(near + (rng() & 15u));
    }
    while (as.size() % 8) {
        as.push_back(0);
        bs.push_back(0);
    }
    for (std::size_t i = 0; i < as.size(); i += 8) run_batch(&as[i], &bs[i]);
    _mm_setcsr(csr);
    std::printf("%s: %ld checks of eight lanes, %d differ\n", g_bad ? "FAIL" : "PASS", g_checked, g_bad);
    return g_bad ? 1 : 0;
}

#else
int main() {
    std::printf("SKIP: the loop kernels are not built here (no AVX2, no DAZ path, or PS2_VU_NO_KERNELS)\n");
    return 0;
}
#endif
