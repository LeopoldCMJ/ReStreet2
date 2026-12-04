// Online play without the game: a host and clients on 127.0.0.1 exchange pad states for many frames, with lost, late and
// reordered packets, and every computer must get the same frames, each holding what its player pressed `delay` frames before.
// Also: a different digest stops every computer, and a computer that leaves ends the session for the others.
#include "ps2/netplay.hpp"

#include <cstdio>
#include <cstdlib>
#include <string>
#include <thread>
#include <vector>

using namespace ps2::net;

static int g_failures = 0;
#define CHECK(c) do { if (!(c)) { std::fprintf(stderr, "FAIL %s:%d %s\n", __FILE__, __LINE__, #c); ++g_failures; } } while (0)

static Pad pressed(int peer, std::uint64_t frame) {  // what player computer `peer` presses at `frame`
    Pad p;
    p.buttons = static_cast<std::uint16_t>((frame * 2654435761u) >> (peer * 3));
    p.axes[2] = static_cast<std::uint8_t>(frame + peer * 40);
    p.connected = true;
    return p;
}

struct Result { std::vector<Frame> frames; std::string why; bool ended = false; };

// like the game's: asks the session what it waits for while exchange() waits
static thread_local Session *t_session = nullptr;
static bool cancel_like_game() {
    (void)t_session->waiting_for();
    (void)t_session->rtt_ms();
    return false;
}

static void play(Config c, int frames, std::uint64_t first, Result &r, std::uint64_t bad_digest_at = 0) {
    Session s;
    t_session = &s;
    std::string why;
    if (!s.start(c, why)) { r.why = why; r.ended = true; return; }
    for (std::uint64_t f = first; f < first + static_cast<std::uint64_t>(frames); ++f) {
        std::vector<Pad> local;
        for (std::size_t i = 0; i < s.local_ports().size(); ++i) local.push_back(pressed(c.peer * 2 + static_cast<int>(i), f));
        Frame out;
        if (s.exchange(f, local, out, cancel_like_game, why) != Wait::ready) { r.ended = true; r.why = why; break; }
        r.frames.push_back(out);
        s.digest(f, f == bad_digest_at || (bad_digest_at && f > bad_digest_at) ? f * 7 : f * 3);
    }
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
        threads.emplace_back(play, c, frames, first, std::ref(results[static_cast<std::size_t>(p)]), 0);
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

int main() {
    same_match(2, {0, 1, -1, -1}, 3, 0, 0, 0, 47700);
    same_match(2, {0, 1, -1, -1}, 4, 20, 10, 20, 47701);    // late, reordered and lost packets
    same_match(3, {0, 1, 1, 2}, 3, 5, 5, 10, 47702);        // a computer with two players
    same_match(4, {0, 1, 2, 3}, 2, 0, 0, 5, 47703);
    {   // a client whose digest differs from frame 300: both stop
        Result host, client;
        std::thread h(play, config(0, 2, 47704, {0, 1, -1, -1}, 3), 900, 1, std::ref(host), 0);
        std::thread c(play, config(1, 2, 47704, {0, 1, -1, -1}, 3), 900, 1, std::ref(client), 300);
        h.join(); c.join();
        CHECK(host.ended && client.ended);
        CHECK(host.why.find("same match") != std::string::npos);
        CHECK(client.why.find("same match") != std::string::npos);
        std::printf("desync: host \"%s\" after %zu frames, client \"%s\"\n", host.why.c_str(), host.frames.size(), client.why.c_str());
    }
    {   // the client leaves after 200 frames
        Result host, client;
        std::thread h(play, config(0, 2, 47705, {0, 1, -1, -1}, 3), 900, 1, std::ref(host), 0);
        std::thread c(play, config(1, 2, 47705, {0, 1, -1, -1}, 3), 200, 1, std::ref(client), 0);
        h.join(); c.join();
        CHECK(host.ended && host.why.find("left") != std::string::npos);
        std::printf("leave: host \"%s\" after %zu frames\n", host.why.c_str(), host.frames.size());
    }
    if (g_failures) { std::printf("FAILED: %d\n", g_failures); return 1; }
    std::printf("all netplay tests passed\n");
    return 0;
}
