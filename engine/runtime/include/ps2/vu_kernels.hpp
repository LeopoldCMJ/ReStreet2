// Hand-written native kernels for the hottest loops of the game's VU1 programs. The generator
// (recomp/vurecomp_gen.cpp, kLoopKernels) calls one at the head of its loop when the program is the one it was written for;
// the kernel runs most of the loop and hands the rest back, so the program's own code finishes it and leaves it as always.
// Built with PS2_VU_NO_KERNELS (PS2_VU_KERNELS=0 for the live libraries), every kernel does nothing.
//
// skin_loop: the vertex loop of the EAGL skinning program (VU1 key C1245A2613AA7924, at entry + 0x558 and entry + 0xC68,
// two copies writing to qwords 490 and 843). Called at the loop head. It runs all iterations but the last,
// eight at a time (AVX2, one iteration per lane): the loop is software-pipelined, iteration k only reads what iteration k-1
// computed or loaded and nothing loops back, so the iterations are independent once their inputs are loaded. Every value
// goes through the same float operations, lane by lane, as the generated code's helpers (vmuld, vmaddd, vitof, vftoi,
// vmax, vmin, vclamp, the clip test, fp::div), so the bits are the same. The memory stores are done in the original order,
// and every register, shadow and flag-pipeline field is left as the generated code has it at the start of the last
// iteration, which the generated code then runs itself.
// It does nothing (returns false) when the loop is too short or too long, when any store could reach a qword the loop reads,
// or without AVX2: then the generated loop runs as before.
#pragma once
#include "ps2/vu_ops.hpp"
#if defined(__AVX2__)
#include <immintrin.h>
#endif

namespace ps2::vuk {

using namespace ps2::vuops;

struct SkinLocals {
    v4u &n1, &n2, &n3, &n4, &n5, &n6, &n7, &n8, &n9, &n10, &n11, &n14, &n15, &n16, &n17, &n21, &nacc;
    const v4u &n12, &n13, &n18, &n19, &n20, &n22, &n23, &n24, &n25, &n26, &n27, &n28, &n29;
    std::uint16_t &i1, &i4, &i5, &i9, &i10, &i11;
    std::uint16_t i13;
};

#if defined(__AVX2__) && PS2_VU_DAZ && !defined(PS2_VU_NO_KERNELS)

inline constexpr unsigned kSkinMax = 64;  // iterations run here at most

PS2_VU_INLINE const std::uint8_t *skin_at(const std::uint8_t *mem, std::uint32_t index) { return mem + (index & 1023u) * 16u; }
PS2_VU_INLINE std::uint8_t *skin_at_w(std::uint8_t *mem, std::uint32_t index) { return mem + (index & 1023u) * 16u; }
PS2_VU_INLINE v4u skin_ld(const std::uint8_t *mem, std::uint32_t index) { return vload_ptr(skin_at(mem, index)); }
PS2_VU_INLINE v4u skin_sh(v4u raw) { return vopaque(vclamp(raw)); }  // vshadow of a register holding `raw`

inline constexpr v4u kXYZ = v4u{0xFFFFFFFFu, 0xFFFFFFFFu, 0xFFFFFFFFu, 0u};
inline constexpr v4u kXY = v4u{0xFFFFFFFFu, 0xFFFFFFFFu, 0u, 0u};

// ---- eight lanes, each the helper of vu_ops.hpp on one lane ----
typedef std::uint32_t v8u __attribute__((vector_size(32)));
typedef std::int32_t v8i __attribute__((vector_size(32)));
typedef float v8f __attribute__((vector_size(32)));
PS2_VU_INLINE v8u s8(std::uint32_t x) { return v8u{x, x, x, x, x, x, x, x}; }
PS2_VU_INLINE v8u op8(v8u x) {
    __m256i t = (__m256i)x;
    __asm__("" : "+x"(t));
    return (v8u)t;
}
PS2_VU_INLINE v8u clamp8(v8u x) {  // vclamp
    return (v8u)_mm256_min_epi32(_mm256_min_epu32((__m256i)x, _mm256_set1_epi32(static_cast<int>(0xFF7FFFFFu))), _mm256_set1_epi32(0x7F7FFFFF));
}
PS2_VU_INLINE v8u cres8(v8f x) {  // vclamp_result
#if defined(PS2_VU_INT_CLAMP)
    return clamp8((v8u)x);
#else
    return (v8u)_mm256_max_ps(_mm256_min_ps((__m256)x, _mm256_castsi256_ps(_mm256_set1_epi32(0x7F7FFFFF))), _mm256_castsi256_ps(_mm256_set1_epi32(static_cast<int>(0xFF7FFFFFu))));
#endif
}
PS2_VU_INLINE v8u sh8(v8u raw) { return op8(clamp8(raw)); }                                    // vshadow, vqd
PS2_VU_INLINE v8u mul8(v8u a, v8u b) { return op8(cres8((v8f)a * (v8f)b)); }                   // vmuld
PS2_VU_INLINE v8u add8(v8u a, v8u b) { return op8(cres8((v8f)a + (v8f)b)); }                   // vaddd
PS2_VU_INLINE v8u madd8(v8u acc, v8u a, v8u b) { return add8(acc, cres8((v8f)a * (v8f)b)); }   // vmaddd
PS2_VU_INLINE v8u flush8(v8u x) { return (v8u)((v8f)x * (v8f)op8(s8(0x3F800000u))); }        // vflush_mul_value, every lane
PS2_VU_INLINE v8u fix8(v8u x) {                                                                // vfix
    const __m256i xi = (__m256i)x;
    const __m256i clamped = _mm256_min_epu32(_mm256_and_si256(xi, _mm256_set1_epi32(0x7FFFFFFF)), _mm256_set1_epi32(0x7F7FFFFF));
    const __m256i normal = _mm256_cmpgt_epi32(clamped, _mm256_set1_epi32(0x007FFFFF));
    return (v8u)_mm256_or_si256(_mm256_and_si256(xi, _mm256_set1_epi32(static_cast<int>(0x80000000u))), _mm256_and_si256(clamped, normal));
}
PS2_VU_INLINE v8u ftoi8(v8u x, int fraction) {  // vftoi
    const __m256 f = _mm256_mul_ps((__m256)fix8(x), _mm256_set1_ps(static_cast<float>(1u << fraction)));
    const __m256i t = _mm256_cvttps_epi32(f);
    const __m256 big = _mm256_cmp_ps(f, _mm256_set1_ps(2147483648.0f), _CMP_GE_OQ);
    return (v8u)_mm256_xor_si256(t, _mm256_castps_si256(big));
}
PS2_VU_INLINE v8u itof8(v8u x, int fraction) {  // vitof
    const v8i v = (v8i)x;
    v8f f = __builtin_convertvector(v, v8f);
    if (__builtin_reduce_or((v8i)(x + 0x01000000u > 0x02000000u))) {
        const v8i big = f >= 2147483648.0f;
        const v8i back = __builtin_convertvector((v8f)((v8i)f & ~big), v8i);
        const v8i over = big | ((v >= 0) & (back > v)) | ((v < 0) & (back < v));
        f = (v8f)((v8i)f + over);
    }
    return (v8u)(f * (1.0f / static_cast<float>(1u << fraction)));
}
PS2_VU_INLINE v8i key8(v8u x) {
    const v8i m = (v8i)(x & 0x7FFFFFFFu);
    const v8i negative = (v8i)((x & 0x80000000u) != 0u);
    return (m & ~negative) | (-m & negative);
}
PS2_VU_INLINE v8u max8(v8u a, v8u b) { const v8u ge = (v8u)(key8(a) >= key8(b)); return (a & ge) | (b & ~ge); }
PS2_VU_INLINE v8u min8(v8u a, v8u b) { const v8u le = (v8u)(key8(a) <= key8(b)); return (a & le) | (b & ~le); }
// The clip bits of (x, y, z) against |w| (vclip_value without the history).
PS2_VU_INLINE v8u clip8(v8u x, v8u y, v8u z, v8u w) {
    const v8u lim = (v8u)((v8i)((w & 0x7F800000u) != 0u)) & (w & 0x7FFFFFFFu);
    v8u f = s8(0);
    const v8u c[3] = {x, y, z};
    for (int i = 0; i < 3; ++i) {
        const v8u mag = c[i] & 0x7FFFFFFFu & (v8u)((v8i)((c[i] & 0x7F800000u) != 0u));
        const v8u above = (v8u)((v8i)mag > (v8i)lim);
        const v8u neg = (v8u)((v8i)c[i] < 0);
        f |= (above & ~neg & s8(1u << (i * 2))) | (above & neg & s8(2u << (i * 2)));
    }
    return f;
}
// Eight qwords (one per lane) to four vectors (x, y, z, w), and back.
PS2_VU_INLINE void tin(const void *const *p, v8u &x, v8u &y, v8u &z, v8u &w) {
    auto ld = [&](int a, int b) { return _mm256_setr_m128(_mm_loadu_ps((const float *)p[a]), _mm_loadu_ps((const float *)p[b])); };
    const __m256 r0 = ld(0, 4), r1 = ld(1, 5), r2 = ld(2, 6), r3 = ld(3, 7);
    const __m256 t0 = _mm256_unpacklo_ps(r0, r1), t1 = _mm256_unpacklo_ps(r2, r3), t2 = _mm256_unpackhi_ps(r0, r1), t3 = _mm256_unpackhi_ps(r2, r3);
    x = (v8u)_mm256_shuffle_ps(t0, t1, 0x44);
    y = (v8u)_mm256_shuffle_ps(t0, t1, 0xEE);
    z = (v8u)_mm256_shuffle_ps(t2, t3, 0x44);
    w = (v8u)_mm256_shuffle_ps(t2, t3, 0xEE);
}
PS2_VU_INLINE void tquad(__m256 r0, __m256 r1, __m256 r2, __m256 r3, v8u *o) {
    const __m256 t0 = _mm256_unpacklo_ps(r0, r1), t1 = _mm256_unpacklo_ps(r2, r3), t2 = _mm256_unpackhi_ps(r0, r1), t3 = _mm256_unpackhi_ps(r2, r3);
    o[0] = (v8u)_mm256_shuffle_ps(t0, t1, 0x44);
    o[1] = (v8u)_mm256_shuffle_ps(t0, t1, 0xEE);
    o[2] = (v8u)_mm256_shuffle_ps(t2, t3, 0x44);
    o[3] = (v8u)_mm256_shuffle_ps(t2, t3, 0xEE);
}
// Eight consecutive qwords.
PS2_VU_INLINE void tin8(const std::uint8_t *p, v8u *o) {
    auto ld = [&](int a) { return _mm256_setr_m128(_mm_loadu_ps((const float *)(p + 16 * a)), _mm_loadu_ps((const float *)(p + 16 * (a + 4)))); };
    tquad(ld(0), ld(1), ld(2), ld(3), o);
}
// One qword at p[lane] + off per lane.
PS2_VU_INLINE void tinp(const std::uint8_t *const *p, int off, v8u *o) {
    auto ld = [&](int a) { return _mm256_setr_m128(_mm_loadu_ps((const float *)(p[a] + off)), _mm_loadu_ps((const float *)(p[a + 4] + off))); };
    tquad(ld(0), ld(1), ld(2), ld(3), o);
}
// fp::div(a, b) on eight b, for an a with an exponent of 1 .. 254: the quotient of the two exact doubles, cut to a float
// (from_double, pack); a b with exponent 0 is a zero: sign | 0x7FFFFFFF and invalid. No b has exponent 255 here (results
// of vclamp_result).
PS2_VU_INLINE v8u div8(std::uint32_t a, v8u b, v8u &invalid) {
    const __m256d ad = _mm256_set1_pd(fp::to_double(a));
    auto conv = [](__m256d q) -> __m128i {
        const __m256i bits = _mm256_castpd_si256(q);
        const __m256i e2 = _mm256_sub_epi64(_mm256_and_si256(_mm256_srli_epi64(bits, 52), _mm256_set1_epi64x(0x7FF)), _mm256_set1_epi64x(1023 - 127));
        const __m256i sg = _mm256_and_si256(_mm256_srli_epi64(bits, 32), _mm256_set1_epi64x(0x80000000));
        const __m256i mm = _mm256_and_si256(_mm256_srli_epi64(bits, 29), _mm256_set1_epi64x(0x7FFFFF));
        __m256i v = _mm256_or_si256(sg, _mm256_or_si256(_mm256_slli_epi64(e2, 23), mm));
        v = _mm256_blendv_epi8(v, _mm256_or_si256(sg, _mm256_set1_epi64x(0x7FFFFFFF)), _mm256_cmpgt_epi64(e2, _mm256_set1_epi64x(255)));
        v = _mm256_blendv_epi8(v, sg, _mm256_cmpgt_epi64(_mm256_set1_epi64x(1), e2));
        return _mm256_castsi256_si128(_mm256_permutevar8x32_epi32(v, _mm256_setr_epi32(0, 2, 4, 6, 0, 2, 4, 6)));
    };
    const __m128i lo = conv(_mm256_div_pd(ad, _mm256_cvtps_pd(_mm256_castps256_ps128((__m256)b))));
    const __m128i hi = conv(_mm256_div_pd(ad, _mm256_cvtps_pd(_mm256_extractf128_ps((__m256)b, 1))));
    v8u q = (v8u)_mm256_setr_m128i(lo, hi);
    const v8u zero = (v8u)((v8i)((b & 0x7F800000u) == 0u));
    q = (q & ~zero) | ((((s8(a) ^ b) & 0x80000000u) | 0x7FFFFFFFu) & zero);
    invalid = zero;
    return q;
}
PS2_VU_INLINE v8u set_lane0(v8u v, std::uint32_t x) { v[0] = x; return v; }
PS2_VU_INLINE void tout(v4u *out, v8u x, v8u y, v8u z, v8u w) {
    const __m256 t0 = _mm256_unpacklo_ps((__m256)x, (__m256)y), t1 = _mm256_unpackhi_ps((__m256)x, (__m256)y);
    const __m256 t2 = _mm256_unpacklo_ps((__m256)z, (__m256)w), t3 = _mm256_unpackhi_ps((__m256)z, (__m256)w);
    const __m256 r[4] = {_mm256_shuffle_ps(t0, t2, 0x44), _mm256_shuffle_ps(t0, t2, 0xEE), _mm256_shuffle_ps(t1, t3, 0x44), _mm256_shuffle_ps(t1, t3, 0xEE)};
    for (int i = 0; i < 4; ++i) {
        _mm_storeu_ps((float *)&out[i], _mm256_castps256_ps128(r[i]));
        _mm_storeu_ps((float *)&out[i + 4], _mm256_extractf128_ps(r[i], 1));
    }
}
PS2_VU_INLINE v8u lane(const v4u &v, int i) { return s8(v[i]); }

// Returns true when it ran iterations; the caller then enters the loop body for the last one.
static __attribute__((noinline)) bool skin_loop(Vu0Regs &r, std::uint8_t *mem, FlagPipeV &fl, std::uint32_t base, SkinLocals L) {
    const std::uint32_t s = L.i4;
    const unsigned n = ((static_cast<unsigned>(L.i13) - s - 1u) & 0xFFFFu) + 1u;  // iterations of the do-while
    if (n < 3 || n > kSkinMax + 1) return false;
    const unsigned m = n - 1;  // iterations run here

    // What the loop reads, as four ranges of qwords (VU1 memory wraps at 1024): positions s.., st and slots s + 55..,
    // normals s + 112.., and the bone rows (the hull of i9 + 39 .. i9 + 45). The guard: no store may reach a qword the loop
    // reads, except the w of s + k + 110, read as a normal two iterations before (iteration k reads the normal s + k + 112).
    auto over = [](std::uint32_t a, std::uint32_t alen, std::uint32_t b, std::uint32_t blen) -> bool {
        return ((a - b) & 1023u) < blen || ((b - a) & 1023u) < alen;
    };
    if (m > 55) return false;  // s + k + 110 would meet the st of a later iteration
    std::uint16_t i9v[kSkinMax], i10v[kSkinMax], i11v[kSkinMax];
    std::uint32_t bmin = 1023, bmax = 0;
    for (unsigned k = 0; k < m; ++k) {
        std::memcpy(&i9v[k], skin_at(mem, s + k) + 12, 2);
        const std::uint32_t q = (i9v[k] + 39u) & 1023u;
        bmin = q < bmin ? q : bmin;
        bmax = q > bmax ? q : bmax;
    }
    const std::uint32_t blen = bmax - bmin + 7u;
    if (over(s + 110u, m, s, m) || over(s + 110u, m, bmin, blen)) return false;
    std::uint32_t omin = 1023, omax = 0;
    for (unsigned k = 0; k < m; ++k) {
        // i10/i11 of iteration k: the z and w of vf6 at its start (the entry vf6, then the qword loaded at s + k - 1 + 55).
        std::uint32_t z, w;
        if (k == 0) {
            z = r.vf[6].w[2];
            w = r.vf[6].w[3];
        } else {
            std::memcpy(&z, skin_at(mem, s + k - 1u + 55u) + 8, 4);
            std::memcpy(&w, skin_at(mem, s + k - 1u + 55u) + 12, 4);
        }
        i10v[k] = static_cast<std::uint16_t>(z);
        i11v[k] = static_cast<std::uint16_t>(w);
        const std::uint32_t a = (i10v[k] + base) & 1023u, c = (i11v[k] + base) & 1023u;
        omin = a < omin ? a : omin;
        omax = a > omax ? a : omax;
        omin = c < omin ? c : omin;
        omax = c > omax ? c : omax;
    }
    // The vertex stores (qwords i10/i11 + base .. + 2) as one hull of qwords, against the reads.
    const std::uint32_t olen = omax - omin + 3u;
    if (olen > 512u || over(omin, olen, s, m) || over(omin, olen, s + 55u, m) || over(omin, olen, s + 112u, m) ||
        over(omin, olen, bmin, blen)) {
        return false;
    }

    // Stage 1, eight iterations at a time: what iteration k computes from what iteration k - 1 loaded (the entry registers
    // for k = 0). Iteration k + 1 stores three of its results, worked out here: s3 (vf3 through FTOI4), s5 (vf5 through MINI and
    // MAX with I) and s8 (vf8 with xyz flushed); the registers left for the last iteration are lane e of the last block.
    const unsigned e = m - 1;
    const v4u r8 = vload(r.vf[8]);
    const v4u r3 = vload(r.vf[3]);
    const v4u r5 = vload(r.vf[5]);
    alignas(32) v4u st3[kSkinMax + 8], st5[kSkinMax + 8], st8[kSkinMax + 8];
    st8[0] = vflush_mul_value(r8, kXYZ);
    st3[0] = vftoi(r3, 4);
    st5[0] = vmax(vmin(vflush_mul_value(r5, v4u{~0u, ~0u, ~0u, ~0u}), vsplat(1258291455u)), vsplat(1258291200u));
    alignas(32) std::uint32_t last[7][4][8];  // E, P, Q, U, V, O, L of the last block
    v4u oE, oP, oQ, oU, oV, oO, oL;
    alignas(32) std::uint32_t clipf[kSkinMax], qv[kSkinMax];
    alignas(32) std::uint32_t inval[kSkinMax];
    const v4u accM = (v4u)((v4f)L.n13 + (v4f)v4u{0u, 0u, 0u, 0x3F800000u});
    const v4u accI0 = vmuld(L.n22, L.n23);
    const v4u accR = vmuld(L.n25, L.n22);
    const std::uint32_t one = r.vf[0].w[3];
    const bool fast_div = fp::exponent(one) != 0 && fp::exponent(one) != 255;
    const v4u r7 = vload(r.vf[7]);
    // The inputs of the eight lanes of a block: positions, normals and st are runs of qwords (s + k - 1, s + k + 111,
    // s + k + 55), the bone of a lane is seven qwords from i9 + 39 (rows 39 .. 45: n14, n15, n16, n17, n9, n10, n11). Lane 0
    // of the first block takes the entry registers instead. None of these may wrap around the end of memory here.
    const unsigned m8 = (m + 7u) & ~7u;
    auto run_ok = [](std::uint32_t start, std::uint32_t len) { return (start & 1023u) + len <= 1024u; };
    if (!run_ok(s - 1u, m8) || !run_ok(s + 111u, m8) || !run_ok(s + 55u, m8) || bmax + 7u > 1024u) {
        return false;
    }
    alignas(16) v4u entb[7] = {L.n14, L.n15, L.n16, L.n17, L.n9, L.n10, L.n11};
    for (unsigned k0 = 0; k0 < m; k0 += 8) {
        v8u n1[4], n4[4], v6[4], bn[7][4];
        tin8(skin_at(mem, s + k0 - 1u), n1);
        tin8(skin_at(mem, s + k0 + 111u), n4);
        tin8(skin_at(mem, s + k0 + 55u), v6);
        if (k0 == 0) {
            for (int c = 0; c < 4; ++c) {
                n1[c] = set_lane0(n1[c], L.n1[c]);
                n4[c] = set_lane0(n4[c], L.n4[c]);
            }
        }
        const std::uint8_t *bp[8];
        for (unsigned j = 0; j < 8; ++j) {
            const unsigned k = k0 + j;
            bp[j] = (k == 0 || k >= m) ? reinterpret_cast<const std::uint8_t *>(entb) : mem + ((i9v[k - 1] + 39u) & 1023u) * 16u;
        }
        bool same = true;
        for (unsigned j = 1; j < 8; ++j) same &= bp[j] == bp[0];
        if (same) {
            for (int b = 0; b < 7; ++b) {
                const v4u row = skin_sh(vload_ptr(bp[0] + 16 * b));
                for (int c = 0; c < 4; ++c) bn[b][c] = s8(row[c]);
            }
        } else {
            for (int b = 0; b < 7; ++b) {
                tinp(bp, 16 * b, bn[b]);
                for (int c = 0; c < 4; ++c) bn[b][c] = sh8(bn[b][c]);
            }
        }
        for (int c = 0; c < 4; ++c) {
            n1[c] = sh8(n1[c]);
            n4[c] = sh8(n4[c]);
        }
        v8u (&n14)[4] = bn[0], (&n15)[4] = bn[1], (&n16)[4] = bn[2], (&n17)[4] = bn[3], (&n9)[4] = bn[4], (&n10)[4] = bn[5], (&n11)[4] = bn[6];
        // 3488-3498: the normal through the bone (xyz only).
        v8u nrm[3];
        for (int c = 0; c < 3; ++c) nrm[c] = madd8(madd8(mul8(n9[c], n4[0]), n10[c], n4[1]), n11[c], n4[2]);
        // 34A0-34B8: the position through the bone (the add of n17 * 1.0 is the add of n17: the one changes nothing a DAZ add reads).
        v8u pos[4];
        for (int c = 0; c < 4; ++c) pos[c] = add8(madd8(madd8(mul8(n14[c], n1[0]), n15[c], n1[1]), n16[c], n1[2]), (v8u)((v8f)n17[c] * (v8f)s8(0x3F800000u)));
        // 34C0-34D0: the light directions.
        v8u c2[4];
        for (int c = 0; c < 4; ++c) c2[c] = madd8(madd8(mul8(lane(L.n18, c), nrm[0]), lane(L.n19, c), nrm[1]), lane(L.n20, c), nrm[2]);
        // 34D8: clip and Q.
        _mm256_store_si256((__m256i *)&clipf[k0], (__m256i)clip8(pos[0], pos[1], pos[2], pos[3]));
        if (fast_div) {
            v8u inv;
            _mm256_store_si256((__m256i *)&qv[k0], (__m256i)div8(one, pos[3], inv));
            _mm256_store_si256((__m256i *)&inval[k0], (__m256i)inv);
        } else {
            alignas(32) std::uint32_t pw[8];
            _mm256_store_si256((__m256i *)pw, (__m256i)pos[3]);
            for (unsigned j = 0; j < 8; ++j) {
                const fp::Result qd = fp::div(one, pw[j]);
                qv[k0 + j] = qd.value;
                inval[k0 + j] = qd.invalid ? ~0u : 0u;
            }
        }
        const v8u q = sh8((v8u)_mm256_load_si256((const __m256i *)&qv[k0]));
        // 34E0: vf2.xyz.
        v8u ev[4];
        for (int c = 0; c < 3; ++c) ev[c] = mul8(pos[c], lane(L.n12, c));
        ev[3] = lane(L.n2, 3);
        // 34F0, 3500, 3510, 3538, 3540: the light amounts.
        v8u o[4], n21[4];
        for (int c = 0; c < 4; ++c) {
            const v8u g = itof8(flush8(c2[c]), 0);
            const v8u i2 = madd8(lane(accI0, c), sh8(g), lane(L.n24, c));
            o[c] = max8(ftoi8(i2, 0), s8(0));
            n21[c] = sh8(o[c]);
        }
        // 3528: vf7.xy from the st of vf6 (loaded at 34B0 this iteration); 3548, 3550.
        v8u l[4], pp[4], qq[4];
        l[0] = itof8(v6[0], 12);
        l[1] = itof8(v6[1], 12);
        l[2] = lane(r7, 2);
        l[3] = lane(r7, 3);
        for (int c = 0; c < 4; ++c) pp[c] = madd8(lane(accM, c), ev[c], q);
        for (int c = 0; c < 3; ++c) qq[c] = mul8(sh8(l[c]), q);
        qq[3] = s8(0);
        // 3558-3578: the lit color.
        v8u u[4], v[4];
        for (int c = 0; c < 4; ++c) {
            u[c] = madd8(madd8(madd8(lane(accR, c), lane(L.n26, c), n21[0]), lane(L.n27, c), n21[1]), lane(L.n28, c), n21[2]);
            v[c] = madd8(u[c], lane(L.n29, c), n21[3]);
        }
        {
            v8u t3[4], t5[4], t8[4];
            for (int c = 0; c < 4; ++c) {
                t3[c] = ftoi8(pp[c], 4);
                t5[c] = max8(min8(flush8(v[c]), s8(1258291455u)), s8(1258291200u));
            }
            for (int c = 0; c < 3; ++c) t8[c] = flush8(qq[c]);
            t8[3] = lane(r8, 3);
            tout(&st3[k0 + 1], t3[0], t3[1], t3[2], t3[3]);
            tout(&st5[k0 + 1], t5[0], t5[1], t5[2], t5[3]);
            tout(&st8[k0 + 1], t8[0], t8[1], t8[2], t8[3]);
        }
        if (k0 + 8 >= m) {
            const v8u *src[7] = {ev, pp, qq, u, v, o, l};
            for (int x = 0; x < 7; ++x)
                for (int c = 0; c < 4; ++c) _mm256_store_si256((__m256i *)last[x][c], (__m256i)src[x][c]);
            const unsigned j = e - k0;
            v4u *dst[7] = {&oE, &oP, &oQ, &oU, &oV, &oO, &oL};
            for (int x = 0; x < 7; ++x) *dst[x] = v4u{last[x][0][j], last[x][1][j], last[x][2][j], last[x][3][j]};
        }
    }

    // The stores, in the original order.
    std::uint16_t i1 = L.i1;
    const std::uint32_t w8 = r8[3];
    for (unsigned k = 0; k < m; ++k) {
        const std::uint32_t i5 = static_cast<std::uint16_t>(i1 + 32767u);
        std::uint8_t *const a = mem + ((i10v[k] + base) & 1023u) * 16u, *const c = mem + ((i11v[k] + base) & 1023u) * 16u;
        std::memcpy(const_cast<std::uint8_t *>(skin_at(mem, s + k + 110u)) + 12, &w8, 4);
        std::memcpy(a, &st8[k], 16);
        std::memcpy(c, &st8[k], 16);
        std::memcpy(skin_at_w(mem, i10v[k] + base + 2u), &st3[k], 12);
        std::memcpy(skin_at_w(mem, i11v[k] + base + 2u), &st3[k], 12);
        std::memcpy(skin_at_w(mem, i10v[k] + base + 1u), &st5[k], 16);
        std::memcpy(skin_at_w(mem, i11v[k] + base + 1u), &st5[k], 16);
        std::memcpy(skin_at_w(mem, i10v[k] + base + 2u) + 12, &i5, 4);
        std::memcpy(skin_at_w(mem, i11v[k] + base + 2u) + 12, &i5, 4);
        i1 = (clipf[k] & 63u) ? 1u : 0u;
    }

    // The state at the start of iteration m (the last one, which the generated code runs).
    std::uint32_t clip = r.clip;
    for (unsigned k = 0; k < m; ++k) {
        clip = ((clip << 6) | clipf[k]) & 0xFFFFFFu;
        fl.set_clip(clip, fl.t + 34u * k + 11u);
    }
    r.clip = clip;
    fl.t += 34u * m;
    r.q = qv[e];
    fl.q_value = qv[e];
    fl.q_pending = false;
    fl.q_ready = fl.t - 34u + 11u + 7u;
    r.status = (r.status & ~0x30u) | (inval[e] ? 0x20u : 0u);
    fl.fv[0] = oV;
    fl.fn = 1;
    r.i = 1258291200u;

    const std::uint32_t b = i9v[e];
    vstore(r.vf[1], skin_ld(mem, s + e));
    L.n1 = skin_sh(vload(r.vf[1]));
    vstore(r.vf[2], vsel(vload(r.vf[2]), oE, kXYZ));
    L.n2 = vsel(L.n2, oE, kXYZ);
    vstore(r.vf[3], oP);
    L.n3 = oP;
    vstore(r.vf[4], skin_ld(mem, s + m + 111u));
    L.n4 = skin_sh(vload(r.vf[4]));
    vstore(r.vf[5], oV);
    L.n5 = oV;
    vstore(r.vf[6], skin_ld(mem, s + e + 55u));
    L.n6 = skin_sh(vload(r.vf[6]));
    vstore(r.vf[7], vsel(r7, oL, kXY));
    L.n7 = skin_sh(vload(r.vf[7]));
    vstore(r.vf[8], vsel(st8[e], oQ, kXYZ));
    L.n8 = vsel(L.n8, oQ, kXYZ);
    static constexpr std::uint8_t kRows[7][2] = {{9, 43}, {10, 44}, {11, 45}, {14, 39}, {15, 40}, {16, 41}, {17, 42}};
    v4u *sh[7] = {&L.n9, &L.n10, &L.n11, &L.n14, &L.n15, &L.n16, &L.n17};
    for (int j = 0; j < 7; ++j) {
        vstore(r.vf[kRows[j][0]], skin_ld(mem, b + kRows[j][1]));
        *sh[j] = skin_sh(vload(r.vf[kRows[j][0]]));
    }
    vstore(r.vf[21], oO);
    L.n21 = skin_sh(oO);
    vstore(r.acc, oU);
    L.nacc = oU;
    L.i5 = static_cast<std::uint16_t>(((clipf[e - 1] & 63u) ? 1u : 0u) + 32767u);  // e >= 1
    L.i1 = static_cast<std::uint16_t>((clipf[e] & 63u) ? 1u : 0u);
    L.i4 = static_cast<std::uint16_t>(s + m);
    L.i9 = static_cast<std::uint16_t>(b);
    L.i10 = i10v[e];
    L.i11 = i11v[e];
    return true;
}

#else
static inline bool skin_loop(Vu0Regs &, std::uint8_t *, FlagPipeV &, std::uint32_t, SkinLocals) { return false; }
#endif

}  // namespace ps2::vuk
