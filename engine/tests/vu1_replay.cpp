// Runs a VU1 program on captured calls (PS2_VU1_DUMP, vu_micro.cpp): its generated code or a native version, checked against the
// registers, data memory and kicked packets the game had, then timed with kicks only recorded (tools/vu1_native.py builds it).
// Usage: vu1_replay DIR [generated|native] [repeat]
#include "ps2/vu_ops.hpp"

#include <algorithm>
#include <chrono>
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

#ifndef VU1_KEY
#error define VU1_KEY (the program, e.g. C1245A2613AA7924)
#endif
#define VU1_CAT2(a, b) a##b
#define VU1_CAT(a, b) VU1_CAT2(a, b)
#define VU1_FN VU1_CAT(vu1_, VU1_KEY)
namespace gen { void VU1_FN(ps2::Vu0Regs &r, std::uint8_t *mem); }
namespace native { void VU1_FN(ps2::Vu0Regs &r, std::uint8_t *mem); }

struct Call {
    std::uint32_t entry, top, itop;
    ps2::Vu0Regs before, after;
    std::vector<std::uint8_t> mem_before, mem_after, kicks;
};

static const Call *g_call = nullptr;
static std::uint8_t *g_mem = nullptr;
static std::vector<std::uint8_t> *g_kicks = nullptr;
static bool g_escaped = false;

namespace ps2::vu {
std::uint32_t entry() { return g_call->entry; }
std::uint32_t top() { return g_call->top; }
void interpret(int, std::uint32_t) { g_escaped = true; }
void kick(int, std::uint32_t address) {
    if (!g_kicks) return;
    constexpr std::uint32_t qwords = 1024;
    std::uint32_t q = address & (qwords - 1), count = 0;
    while (count < qwords) {
        std::uint64_t lo;
        std::memcpy(&lo, g_mem + q * 16, 8);
        const std::uint32_t nloop = static_cast<std::uint32_t>(lo) & 0x7FFFu, flg = static_cast<std::uint32_t>(lo >> 58) & 3u;
        std::uint32_t nreg = static_cast<std::uint32_t>(lo >> 60) & 0xFu;
        if (!nreg) nreg = 16;
        const std::uint32_t body = flg == 0 ? nloop * nreg : flg == 1 ? (nloop * nreg + 1) / 2 : nloop;
        count += 1 + body;
        q = (q + 1 + body) & (qwords - 1);
        if ((lo >> 15) & 1u) break;
    }
    count = std::min(count, qwords);
    const std::uint32_t a = address & 1023u;
    g_kicks->insert(g_kicks->end(), reinterpret_cast<std::uint8_t *>(&address), reinterpret_cast<std::uint8_t *>(&address) + 4);
    g_kicks->insert(g_kicks->end(), reinterpret_cast<std::uint8_t *>(&count), reinterpret_cast<std::uint8_t *>(&count) + 4);
    for (std::uint32_t k = 0; k < count; ++k) g_kicks->insert(g_kicks->end(), g_mem + ((a + k) & 1023u) * 16, g_mem + ((a + k) & 1023u) * 16 + 16);
}
}  // namespace ps2::vu

// The registers without the padding at the end of the struct (it holds whatever was in memory).
static bool same_regs(const ps2::Vu0Regs &a, const ps2::Vu0Regs &b) {
    return std::memcmp(&a, &b, offsetof(ps2::Vu0Regs, tpc) + sizeof a.tpc) == 0;
}

static bool load(const std::filesystem::path &p, Call &c) {
    std::ifstream f(p, std::ios::binary);
    std::vector<std::uint8_t> b((std::istreambuf_iterator<char>(f)), {});
    if (b.size() < 28 || std::memcmp(b.data(), "VU1C", 4)) return false;
    std::uint32_t regs;
    std::memcpy(&c.entry, &b[12], 4); std::memcpy(&c.top, &b[16], 4); std::memcpy(&c.itop, &b[20], 4); std::memcpy(&regs, &b[24], 4);
    if (regs != sizeof(ps2::Vu0Regs)) { std::fprintf(stderr, "%s: registers are %u bytes, this build has %zu\n", p.c_str(), regs, sizeof(ps2::Vu0Regs)); return false; }
    std::size_t at = 28;
    std::memcpy(&c.before, &b[at], regs); at += regs;
    c.mem_before.assign(b.begin() + at, b.begin() + at + 16384); at += 16384;
    std::memcpy(&c.after, &b[at], regs); at += regs;
    c.mem_after.assign(b.begin() + at, b.begin() + at + 16384); at += 16384;
    c.kicks.assign(b.begin() + at, b.end());
    return true;
}

int main(int argc, char **argv) {
    if (argc < 2) { std::fprintf(stderr, "usage: harness DIR [generated|native] [repeat]\n"); return 2; }
    const bool use_native = argc > 2 && std::string(argv[2]) == "native";
    const int repeat = argc > 3 ? std::atoi(argv[3]) : 200;
    auto fn = use_native ? native::VU1_FN : gen::VU1_FN;
    std::vector<Call> calls;
    std::vector<std::filesystem::path> files;
    for (const auto &e : std::filesystem::directory_iterator(argv[1]))
        if (e.path().filename().string().rfind("call-", 0) == 0) files.push_back(e.path());
    std::sort(files.begin(), files.end());
    for (const auto &p : files) { Call c; if (load(p, c)) calls.push_back(std::move(c)); }
    int bad = 0;
    for (std::size_t i = 0; i < calls.size(); ++i) {
        const Call &c = calls[i];
        ps2::Vu0Regs r = c.before;
        std::vector<std::uint8_t> mem = c.mem_before, kicks;
        g_call = &c; g_mem = mem.data(); g_kicks = &kicks; g_escaped = false;
        fn(r, mem.data());
        const bool regs_ok = same_regs(r, c.after), mem_ok = mem == c.mem_after, kicks_ok = kicks == c.kicks;
        if (!regs_ok || !mem_ok || !kicks_ok || g_escaped) {
            if (++bad <= 10) {
                int word = -1;
                for (int k = 0; k < 16384 && word < 0; ++k) if (mem[k] != c.mem_after[k]) word = k;
                int vf = -1;
                for (int k = 0; k < 32 && vf < 0; ++k) if (std::memcmp(&r.vf[k], &c.after.vf[k], 16)) vf = k;
                if (!regs_ok) {
                    const auto f = [&](const char *name, std::uint32_t a, std::uint32_t b) { if (a != b) std::printf("  %s %08X want %08X\n", name, a, b); };
                    f("q", r.q, c.after.q); f("p", r.p, c.after.p); f("i", r.i, c.after.i); f("r", r.r, c.after.r); f("mac", r.mac, c.after.mac);
                    f("status", r.status, c.after.status); f("clip", r.clip, c.after.clip); f("tpc", r.tpc, c.after.tpc); f("cmsar0", r.cmsar0, c.after.cmsar0);
                    for (int k = 0; k < 16; ++k) if (r.vi[k] != c.after.vi[k]) std::printf("  vi%d %04X want %04X\n", k, r.vi[k], c.after.vi[k]);
                    if (std::memcmp(&r.acc, &c.after.acc, 16)) std::printf("  acc differs\n");
                }
                std::printf("%s: regs %s (first vf %d) mem %s (first byte %d) kicks %s (%zu vs %zu bytes)%s\n", files[i].filename().c_str(), regs_ok ? "ok" : "DIFF", vf,
                            mem_ok ? "ok" : "DIFF", word, kicks_ok ? "ok" : "DIFF", kicks.size(), c.kicks.size(), g_escaped ? " ESCAPED" : "");
            }
        }
    }
    std::printf("%s: %zu calls, %d differ\n", use_native ? "native" : "generated", calls.size(), bad);
    g_kicks = nullptr;  // timing: no kick work, as if the GS took the packets for free
    std::vector<std::uint8_t> mem(16384);
    const auto t0 = std::chrono::steady_clock::now();
    for (int k = 0; k < repeat; ++k)
        for (const Call &c : calls) {
            ps2::Vu0Regs r = c.before;
            std::memcpy(mem.data(), c.mem_before.data(), 16384);
            g_call = &c; g_mem = mem.data();
            fn(r, mem.data());
        }
    const double ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - t0).count() / (static_cast<double>(repeat) * calls.size());
    std::printf("%.0f ns per call (copying 16 KiB in included)\n", ns);
    return bad ? 1 : 0;
}
