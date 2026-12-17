// Online play without the game: a host and clients on 127.0.0.1 exchange pad states for many frames, with lost, late and
// reordered packets, and every computer must get the same frames, each holding what its player pressed `delay` frames before.
// Also: a different digest stops every computer, and a computer that leaves ends the session for the others.
#include "ps2/netplay.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <thread>
#include <vector>

using namespace ps2::net;

static std::atomic<int> g_failures{0};
#define CHECK(c) do { if (!(c)) { std::fprintf(stderr, "FAIL %s:%d %s\n", __FILE__, __LINE__, #c); ++g_failures; } } while (0)

static Pad pressed(int peer, std::uint64_t frame) {  // what player computer `peer` presses at `frame`
    Pad p;
    p.buttons = static_cast<std::uint16_t>((frame * 2654435761u) >> (peer * 3));
    p.axes[2] = static_cast<std::uint8_t>(frame + peer * 40);
    p.connected = true;
    return p;
}

struct Result { std::vector<Frame> frames; std::string why; bool ended = false; Stats stats; };

// like the game's: asks the session what it waits for while exchange() waits
static thread_local Session *t_session = nullptr;
static thread_local std::chrono::steady_clock::time_point t_deadline;
static bool cancel_like_game() {
    (void)t_session->waiting_for();
    (void)t_session->rtt_ms();
    return std::chrono::steady_clock::now() > t_deadline;  // a test never hangs: a minute at most
}

static void play(Config c, int frames, std::uint64_t first, Result &r, std::uint64_t bad_digest_at = 0, bool paced = false) {
    Session s;
    t_session = &s;
    t_deadline = std::chrono::steady_clock::now() + std::chrono::seconds(60);
    std::string why;
    if (!s.start(c, why)) { r.why = why; r.ended = true; return; }
    const auto t0 = std::chrono::steady_clock::now();
    for (std::uint64_t f = first; f < first + static_cast<std::uint64_t>(frames); ++f) {
        if (paced) std::this_thread::sleep_until(t0 + std::chrono::microseconds(16667 * (f - first)));  // a game at 60 frames a second
        std::vector<Pad> local;
        for (std::size_t i = 0; i < s.local_ports().size(); ++i) local.push_back(pressed(c.peer * 2 + static_cast<int>(i), f));
        Frame out;
        if (s.exchange(f, local, out, cancel_like_game, why) != Wait::ready) { r.ended = true; r.why = why; break; }
        r.frames.push_back(out);
        s.digest(f, f == bad_digest_at || (bad_digest_at && f > bad_digest_at) ? f * 7 : f * 3);
    }
    r.stats = s.stats();
    if (paced) std::this_thread::sleep_for(std::chrono::milliseconds(500));  // a game goes on: the other computer gets the last frames
    s.stop();
}

static Config config(int peer, int peers, int port, std::vector<int> owner, int delay) {
    Config c;
    c.host = peer == 0;
    c.peer = peer;
    c.peers = peers;
    c.address = "127.0.0.1";
    c.port = port;
    c.delay = delay;
    c.token = 77;
    c.owner = owner;
    c.timeout_ms = 3000;
    c.boot_timeout_ms = 5000;
    return c;
}

static void same_match(int peers, std::vector<int> owner, int delay, int lag, int jitter, int loss, int port) {
    const int frames = 600;
    const std::uint64_t first = 5;
    std::vector<Result> results(static_cast<std::size_t>(peers));
    std::vector<std::thread> threads;
    for (int p = 0; p < peers; ++p) {
        Config c = config(p, peers, port, owner, delay);
        c.test_lag_ms = lag; c.test_jitter_ms = jitter; c.test_loss_percent = loss;
        threads.emplace_back(play, c, frames, first, std::ref(results[static_cast<std::size_t>(p)]), 0, false);
    }
    for (auto &t : threads) t.join();
    for (int p = 0; p < peers; ++p) {
        CHECK(!results[static_cast<std::size_t>(p)].ended);
        if (results[static_cast<std::size_t>(p)].ended) std::fprintf(stderr, "  peer %d: %s\n", p, results[static_cast<std::size_t>(p)].why.c_str());
        CHECK(results[static_cast<std::size_t>(p)].frames.size() == static_cast<std::size_t>(frames));
    }
    if (g_failures) return;
    for (int i = 0; i < frames; ++i) {
        const std::uint64_t f = first + static_cast<std::uint64_t>(i);
        for (int p = 1; p < peers; ++p) CHECK(results[static_cast<std::size_t>(p)].frames[static_cast<std::size_t>(i)] == results[0].frames[static_cast<std::size_t>(i)]);
        std::vector<int> seen(static_cast<std::size_t>(peers), 0);
        for (int port = 0; port < kPorts; ++port) {
            const Pad &got = results[0].frames[static_cast<std::size_t>(i)][static_cast<std::size_t>(port)];
            const int who = owner[static_cast<std::size_t>(port)];
            if (who < 0) { CHECK(!got.connected); continue; }
            const int seat = seen[static_cast<std::size_t>(who)]++;
            Pad want;
            want.connected = true;
            if (f >= first + static_cast<std::uint64_t>(delay)) want = pressed(who * 2 + seat, f - static_cast<std::uint64_t>(delay));
            CHECK(got == want);
        }
        if (g_failures) { std::fprintf(stderr, "  first wrong frame %llu\n", static_cast<unsigned long long>(f)); return; }
    }
    std::printf("ok: %d computers, delay %d, lag %d+%d ms, loss %d%%: %d frames equal\n", peers, delay, lag, jitter, loss, frames);
}

// Two computers on a named network, both at 60 frames a second, for 10 s: the same frames, and how long the game waited.
struct ProfileRun { std::string name; int delay = 0; Config net; Result host, client; };

static void profile_match(ProfileRun &run, int port) {
    const std::vector<int> owner = {0, 1, -1, -1};
    Config h = config(0, 2, port, owner, 3), c = config(1, 2, port, owner, 3);
    CHECK(h.apply_test_profile(run.name) && c.apply_test_profile(run.name));
    run.net = h;
    // the delay the meeting would choose (tools/restreet_online.py choose_delay) from the slowest of its pings
    const double rtt = 2.0 * (h.test_lag_ms + h.test_jitter_ms);
    run.delay = std::clamp(static_cast<int>(std::ceil((rtt + 10) / (1000.0 / 60))) + 1, 2, 12);
    h.delay = c.delay = run.delay;
    std::thread a(play, h, 600, 1, std::ref(run.host), 0, true);
    std::thread b(play, c, 600, 1, std::ref(run.client), 0, true);
    a.join(); b.join();
}

static void profiles(const std::string &only = "") {
    std::vector<ProfileRun> runs;
    for (const std::string &name : Config::test_profiles())
        if (only.empty() || only == name) runs.push_back({name});
    std::vector<std::thread> threads;
    for (std::size_t i = 0; i < runs.size(); ++i) threads.emplace_back(profile_match, std::ref(runs[i]), 47720 + static_cast<int>(i));
    for (auto &t : threads) t.join();
    std::printf("%-9s %5s %6s %6s %5s  %9s %9s  %7s %7s\n", "network", "delay", "lag", "loss", "kbps", "host kb/s", "join kb/s", "waited", "longest");
    for (const ProfileRun &r : runs) {
        CHECK(!r.host.ended && !r.client.ended);
        CHECK(r.host.frames.size() == 600 && r.client.frames.size() == 600);
        CHECK(r.host.frames == r.client.frames);
        const double secs = 10.0;
        const double host_kbps = r.host.stats.bytes_sent * 8 / 1000.0 / secs, join_kbps = r.client.stats.bytes_sent * 8 / 1000.0 / secs;
        const double waited = std::max(r.host.stats.wait_ms_total, r.client.stats.wait_ms_total) / (secs * 1000);
        std::printf("%-9s %5d %3d+%-2d %3d%%x%d %5d  %9.1f %9.1f  %6.1f%% %5.0f ms  %s\n", r.name.c_str(), r.delay, r.net.test_lag_ms, r.net.test_jitter_ms,
                    r.net.test_loss_percent, r.net.test_loss_burst, r.net.test_kbps, host_kbps, join_kbps, waited * 100,
                    std::max(r.host.stats.wait_ms_max, r.client.stats.wait_ms_max), r.host.ended ? r.host.why.c_str() : r.client.why.c_str());
        // the game must not send more than the link takes, and must play smoothly on everything but the worst networks
        if (r.net.test_kbps) CHECK(host_kbps < r.net.test_kbps * 0.8 && join_kbps < r.net.test_kbps * 0.8);
        // good networks: smooth; busy wifi and phones: a hitch now and then; the worst: slow but the same match. A machine that cannot
        // run all the matches at once in real time (a shared CI runner: PS2_NETPLAY_NO_TIMING=1) only prints how long they waited.
        static const bool timing = !std::getenv("PS2_NETPLAY_NO_TIMING");
        if (!timing) continue;
        if (r.name == "lan" || r.name == "wifi" || r.name == "far" || r.name == "slow") CHECK(waited < 0.02);
        // bad-wifi waits 4-11% on CI runners (random loss bursts against the scheduler): a bound with room, not the median
        if (r.name == "bad-wifi" || r.name == "mobile") CHECK(waited < 0.15);
    }
}

// The delay follows the round trip (Config::adaptive): from a start that is too short (up) or too long (down). Every computer gets the same
// frames, and the input of each port goes forward in time: a frame repeats the one before (a longer delay left it without input) or skips
// some (a shorter delay dropped them), never back. Prints where the delay ended and how long the game waited.
static void adaptive_match(const char *profile, int start_delay, int frames, int port, int want_low, int want_high) {
    const std::vector<int> owner = {0, 1, -1, -1};
    Config h = config(0, 2, port, owner, start_delay), c = config(1, 2, port, owner, start_delay);
    CHECK(h.apply_test_profile(profile) && c.apply_test_profile(profile));
    h.adaptive = c.adaptive = true;
    h.adapt_down_ms = c.adapt_down_ms = 1000;
    Result host, client;
    std::thread a(play, h, frames, 1, std::ref(host), 0, true);
    std::thread b(play, c, frames, 1, std::ref(client), 0, true);
    a.join(); b.join();
    CHECK(!host.ended && !client.ended);
    CHECK(host.frames.size() == static_cast<std::size_t>(frames) && client.frames.size() == static_cast<std::size_t>(frames));
    CHECK(host.frames == client.frames);
    for (int p = 0; p < 2; ++p) {
        int backwards = 0;
        for (std::size_t i = 1; i < host.frames.size(); ++i) {
            const Pad &x = host.frames[i - 1][static_cast<std::size_t>(p)], &y = host.frames[i][static_cast<std::size_t>(p)];
            if (!x.connected || !y.connected || x.buttons == 0 && x.axes[2] == 0x80) continue;
            const int step = (y.axes[2] - x.axes[2]) & 0xFF;  // pressed(): axes[2] is the frame it was pressed at (mod 256)
            if (step >= 128) ++backwards;
        }
        CHECK(backwards == 0);
    }
    const Stats hs = host.stats, cs = client.stats;
    std::printf("adaptive %-8s start %2d -> %2d frames (%d changes), waited host %.1f%% client %.1f%%, longest %.0f ms\n", profile, start_delay, hs.delay,
                hs.delay_changes, hs.wait_ms_total / (frames * 16.67) * 100, cs.wait_ms_total / (frames * 16.67) * 100, std::max(hs.wait_ms_max, cs.wait_ms_max));
    CHECK(hs.delay >= want_low && hs.delay <= want_high);
    CHECK(cs.delay == hs.delay);
}

int main(int argc, char **argv) {
    if (argc > 1 && std::string(argv[1]) == "--profiles") {
        profiles(argc > 2 ? argv[2] : "");
        if (g_failures) { std::printf("FAILED: %d\n", g_failures.load()); return 1; }
        std::printf("all network profiles passed\n");
        return 0;
    }
    same_match(2, {0, 1, -1, -1}, 3, 0, 0, 0, 47700);
    same_match(2, {0, 1, -1, -1}, 4, 20, 10, 20, 47701);    // late, reordered and lost packets
    same_match(3, {0, 1, 1, 2}, 3, 5, 5, 10, 47702);        // a computer with two players
    same_match(4, {0, 1, 2, 3}, 2, 0, 0, 5, 47703);
    {   // a client whose digest differs from frame 300: both stop
        Result host, client;
        std::thread h(play, config(0, 2, 47704, {0, 1, -1, -1}, 3), 900, 1, std::ref(host), 0, false);
        std::thread c(play, config(1, 2, 47704, {0, 1, -1, -1}, 3), 900, 1, std::ref(client), 300, false);
        h.join(); c.join();
        CHECK(host.ended && client.ended);
        CHECK(host.why.find("same match") != std::string::npos);
        CHECK(client.why.find("same match") != std::string::npos);
        std::printf("desync: host \"%s\" after %zu frames, client \"%s\"\n", host.why.c_str(), host.frames.size(), client.why.c_str());
    }
    {   // the client leaves after 200 frames
        Result host, client;
        std::thread h(play, config(0, 2, 47705, {0, 1, -1, -1}, 3), 900, 1, std::ref(host), 0, false);
        std::thread c(play, config(1, 2, 47705, {0, 1, -1, -1}, 3), 200, 1, std::ref(client), 0, false);
        h.join(); c.join();
        CHECK(host.ended && host.why.find("left") != std::string::npos);
        std::printf("leave: host \"%s\" after %zu frames\n", host.why.c_str(), host.frames.size());
    }
    adaptive_match("far", 2, 900, 47730, 9, 15);  // 150-170 ms: up from 2
    adaptive_match("lan", 10, 900, 47731, 1, 7);   // a few ms: down from 10, a frame a second here
    if (!(argc > 1 && std::string(argv[1]) == "--quick")) profiles();
    if (g_failures) { std::printf("FAILED: %d\n", g_failures.load()); return 1; }
    std::printf("all netplay tests passed\n");
    return 0;
}
