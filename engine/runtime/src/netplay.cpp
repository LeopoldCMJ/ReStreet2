// Online play: lockstep exchange of pad states over UDP (ps2/netplay.hpp, docs/online.md).
//
// Packets are small and sent every few milliseconds; each one repeats everything the other side has not confirmed yet (up to
// kMaxFrames frames), so a lost packet costs nothing but the next one's few milliseconds. Nothing is ever resent on its own.
#include "ps2/netplay.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <mutex>
#include <random>
#include <sstream>
#include <thread>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
using socklen_t = int;
using Socket = SOCKET;
constexpr Socket kNoSocket = INVALID_SOCKET;
static void close_socket(Socket s) { closesocket(s); }
#elif !defined(__EMSCRIPTEN__)
#include <netdb.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
using Socket = int;
constexpr Socket kNoSocket = -1;
static void close_socket(Socket s) { ::close(s); }
#endif

namespace ps2::net {

bool Pad::operator==(const Pad &o) const {
    return buttons == o.buttons && std::memcmp(axes, o.axes, 4) == 0 && l2 == o.l2 && r2 == o.r2 && connected == o.connected;
}

namespace {

constexpr std::uint32_t kMagic = 0x4E325352;  // "RS2N"
constexpr int kMaxFrames = 30;                // per packet: 30 frames of 4 ports = 1080 bytes, under any path's MTU
constexpr int kSendEveryMs = 4;
#if defined(MSG_DONTWAIT)
constexpr int kDontWait = MSG_DONTWAIT;
#else
constexpr int kDontWait = 0;  // Windows: FIONREAD says whether more is there
#endif
enum : std::uint8_t { kInput = 1, kFrames = 2 };
enum : std::uint8_t { kBye = 1, kDesync = 2 };

using Clock = std::chrono::steady_clock;
std::uint32_t now_ms() {
    static const Clock::time_point start = Clock::now();
    return static_cast<std::uint32_t>(std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start).count()) + 1;
}

struct Writer {
    std::vector<std::uint8_t> b;
    void u8(std::uint8_t v) { b.push_back(v); }
    void u16(std::uint16_t v) { u8(v & 0xFF); u8(v >> 8); }
    void u32(std::uint32_t v) { u16(v & 0xFFFF); u16(v >> 16); }
    void u64(std::uint64_t v) { u32(static_cast<std::uint32_t>(v)); u32(static_cast<std::uint32_t>(v >> 32)); }
    void pad(const Pad &p) {
        u16(p.buttons);
        for (std::uint8_t a : p.axes) u8(a);
        u8(p.l2); u8(p.r2); u8(p.connected ? 1 : 0);
    }
};

struct Reader {
    const std::uint8_t *p, *end;
    bool ok = true;
    bool need(std::size_t n) { if (static_cast<std::size_t>(end - p) < n) ok = false; return ok; }
    std::uint8_t u8() { return need(1) ? *p++ : 0; }
    std::uint16_t u16() { std::uint16_t lo = u8(); return static_cast<std::uint16_t>(lo | (u8() << 8)); }
    std::uint32_t u32() { std::uint32_t lo = u16(); return lo | (static_cast<std::uint32_t>(u16()) << 16); }
    std::uint64_t u64() { std::uint64_t lo = u32(); return lo | (static_cast<std::uint64_t>(u32()) << 32); }
    Pad pad() {
        Pad q;
        q.buttons = u16();
        for (std::uint8_t &a : q.axes) a = u8();
        q.l2 = u8(); q.r2 = u8(); q.connected = u8() != 0;
        return q;
    }
};

int env_int(const char *name, int fallback) {
    const char *v = std::getenv(name);
    return v && *v ? std::atoi(v) : fallback;
}

}  // namespace

bool Config::from_env(Config &c, std::string &why) {
    const char *role = std::getenv("PS2_NET_ROLE");
    if (!role || !*role) return false;
    c = Config{};
    c.host = std::strcmp(role, "host") == 0;
    if (!c.host && std::strcmp(role, "join") != 0) { why = "PS2_NET_ROLE must be host or join"; return false; }
    c.peer = env_int("PS2_NET_PEER", c.host ? 0 : 1);
    c.peers = env_int("PS2_NET_PEERS", 2);
    c.port = env_int("PS2_NET_PORT", 47652);
    c.delay = env_int("PS2_NET_DELAY", 3);
    c.token = static_cast<std::uint32_t>(std::strtoul(std::getenv("PS2_NET_TOKEN") ? std::getenv("PS2_NET_TOKEN") : "0", nullptr, 10));
    if (const char *a = std::getenv("PS2_NET_ADDRESS")) c.address = a;
    c.timeout_ms = env_int("PS2_NET_TIMEOUT_MS", c.timeout_ms);
    c.test_lag_ms = env_int("PS2_NET_TEST_LAG_MS", 0);
    c.test_jitter_ms = env_int("PS2_NET_TEST_JITTER_MS", 0);
    c.test_loss_percent = env_int("PS2_NET_TEST_LOSS", 0);
    // PS2_NET_OWNERS: the peer of each port, e.g. "0,1" or "0,1,1,2"; "-" for a port nobody plays
    c.owner.assign(kPorts, -1);
    const char *owners = std::getenv("PS2_NET_OWNERS");
    std::stringstream in(owners ? owners : "0,1");
    std::string item;
    for (int port = 0; port < kPorts && std::getline(in, item, ','); ++port) c.owner[port] = item == "-" || item.empty() ? -1 : std::atoi(item.c_str());
    if (c.peers < 2 || c.peers > kMaxPeers || c.peer < 0 || c.peer >= c.peers || (c.host != (c.peer == 0))) { why = "PS2_NET_PEER / PS2_NET_PEERS do not fit"; return false; }
    if (c.delay < 1 || c.delay > 30) { why = "PS2_NET_DELAY must be 1 to 30 frames"; return false; }
    if (!c.host && c.address.empty()) { why = "PS2_NET_ADDRESS (the host) is missing"; return false; }
    for (int p = 0; p < c.peers; ++p)
        if (std::find(c.owner.begin(), c.owner.end(), p) == c.owner.end()) { why = "PS2_NET_OWNERS gives no port to player computer " + std::to_string(p + 1); return false; }
    return true;
}

#ifdef __EMSCRIPTEN__
struct Session::Impl {};
bool Session::start(const Config &, std::string &why) { why = "online play is not part of the web build"; return false; }
void Session::stop() {}
Session::~Session() {}
Wait Session::exchange(std::uint64_t, const std::vector<Pad> &, Frame &, bool (*)(), std::string &why) { why = "no session"; return Wait::ended; }
void Session::digest(std::uint64_t, std::uint64_t) {}
std::string Session::waiting_for() const { return {}; }
int Session::rtt_ms() const { return -1; }
bool Session::ended(std::string &) const { return false; }
std::vector<int> Session::local_ports() const { return {}; }
#else

struct Session::Impl {
    Config cfg;
    Socket sock = kNoSocket;
    std::thread thread;
    std::atomic<bool> quit{false};
    mutable std::mutex m;
    std::condition_variable cv;
    std::vector<int> mine;  // ports of this peer

    // both
    std::uint64_t first_frame = 0;  // the first frame exchange() was asked for; frames before first_frame + delay are neutral
    bool started = false;
    std::map<std::uint64_t, Frame> frames;  // known frames (host: put together; client: received or neutral)
    bool is_ended = false;
    std::string end_why;
    std::uint64_t wait_frame = 0;
    std::uint32_t wait_since = 0;  // 0: not waiting
    int bye_left = 0;

    struct Peer {
        sockaddr_storage addr{};
        socklen_t addr_len = 0;
        bool known = false;
        std::uint32_t heard = 0;         // when the last packet came
        std::uint32_t their_send = 0;    // for the round trip
        std::uint32_t their_send_at = 0;
        int rtt = -1;
        // host: the client's pad states by frame, and what was confirmed
        std::map<std::uint64_t, std::vector<Pad>> inputs;
        std::uint64_t input_base = 0;    // first frame the client ever sent
        std::uint64_t input_ack = 0;     // all of [input_base, input_ack] are here
        std::uint64_t frames_ack = 0;    // the client has every frame up to this
        std::uint64_t digest_frame = 0, digest_value = 0;
    };
    Peer peers[kMaxPeers];

    // client
    std::map<std::uint64_t, std::vector<Pad>> sent;  // own pad states the host has not confirmed
    std::uint64_t frames_have = 0;                    // every frame up to this is here
    std::uint64_t latest_digest_frame = 0, latest_digest = 0;
    // host
    std::map<std::uint64_t, std::uint64_t> own_digests;
    std::uint64_t desync_frame = 0;

    // tests: packets held back
    struct Held { std::uint32_t due; int peer; std::vector<std::uint8_t> data; };
    std::deque<Held> held;
    std::mt19937 rng{12345};

    Pad neutral(int port) const {
        Pad p;
        p.connected = cfg.owner[port] >= 0;
        return p;
    }

    Frame neutral_frame() const {
        Frame f;
        for (int p = 0; p < kPorts; ++p) f[p] = neutral(p);
        return f;
    }

    void end(const std::string &why) {
        if (is_ended) return;
        is_ended = true;
        end_why = why;
        std::fprintf(stderr, "[net] the session ends: %s\n", why.c_str());
        cv.notify_all();
    }

    // host, under m: put together every frame whose pad states are all here
    void merge() {
        if (!started) return;
        for (;;) {
            const std::uint64_t f = frames.empty() ? first_frame : frames.rbegin()->first + 1;
            Frame out = neutral_frame();
            if (f >= first_frame + static_cast<std::uint64_t>(cfg.delay)) {
                for (int p = 0; p < cfg.peers; ++p) {
                    auto it = peers[p].inputs.find(f);
                    if (it == peers[p].inputs.end()) return;
                }
                for (int p = 0; p < cfg.peers; ++p) {
                    const std::vector<Pad> &in = peers[p].inputs[f];
                    std::size_t i = 0;
                    for (int port = 0; port < kPorts; ++port)
                        if (cfg.owner[port] == p && i < in.size()) {
                            out[port] = in[i++];
                            out[port].connected = true;
                        }
                }
                for (int p = 0; p < cfg.peers; ++p) peers[p].inputs.erase(f);
            }
            frames[f] = out;
            cv.notify_all();
        }
    }

    void send_raw(int peer, const std::vector<std::uint8_t> &data) {
        const Peer &to = peers[peer];
        if (!to.known) return;
        sendto(sock, reinterpret_cast<const char *>(data.data()), static_cast<int>(data.size()), 0, reinterpret_cast<const sockaddr *>(&to.addr), to.addr_len);
    }

    void send(int peer, std::vector<std::uint8_t> data) {
        if (cfg.test_loss_percent && static_cast<int>(rng() % 100) < cfg.test_loss_percent) return;
        if (cfg.test_lag_ms || cfg.test_jitter_ms) {
            const int jitter = cfg.test_jitter_ms ? static_cast<int>(rng() % static_cast<unsigned>(cfg.test_jitter_ms + 1)) : 0;
            held.push_back({now_ms() + static_cast<std::uint32_t>(cfg.test_lag_ms + jitter), peer, std::move(data)});
            return;
        }
        send_raw(peer, data);
    }

    void header(Writer &w, std::uint8_t type, std::uint8_t flags, const Peer &to) {
        w.u32(kMagic); w.u32(cfg.token); w.u8(type); w.u8(static_cast<std::uint8_t>(cfg.peer)); w.u8(flags); w.u8(0);
        const std::uint32_t t = now_ms();
        w.u32(t); w.u32(to.their_send); w.u16(static_cast<std::uint16_t>(to.their_send ? std::min<std::uint32_t>(t - to.their_send_at, 65535) : 0));
    }

    // under m
    void send_all() {
        const std::uint8_t flags = static_cast<std::uint8_t>((bye_left > 0 ? kBye : 0) | (desync_frame ? kDesync : 0));
        if (bye_left > 0) --bye_left;
        if (cfg.host) {
            for (int p = 1; p < cfg.peers; ++p) {
                Peer &c = peers[p];
                if (!c.known) continue;
                Writer w;
                header(w, kFrames, flags, c);
                w.u32(static_cast<std::uint32_t>(c.input_ack));
                auto it = frames.upper_bound(c.frames_ack);
                const std::uint32_t first = it == frames.end() ? 0 : static_cast<std::uint32_t>(it->first);
                std::vector<const Frame *> list;
                for (; it != frames.end() && list.size() < static_cast<std::size_t>(kMaxFrames); ++it) list.push_back(&it->second);
                w.u32(first); w.u8(static_cast<std::uint8_t>(list.size()));
                w.u32(static_cast<std::uint32_t>(desync_frame));
                for (const Frame *f : list)
                    for (const Pad &pad : *f) w.pad(pad);
                send(p, std::move(w.b));
            }
        } else {
            Peer &h = peers[0];
            Writer w;
            header(w, kInput, flags, h);
            w.u32(static_cast<std::uint32_t>(frames_have));
            const std::uint32_t first = sent.empty() ? 0 : static_cast<std::uint32_t>(sent.begin()->first);
            std::vector<const std::vector<Pad> *> list;
            for (auto it = sent.begin(); it != sent.end() && list.size() < static_cast<std::size_t>(kMaxFrames); ++it) list.push_back(&it->second);
            w.u32(first); w.u8(static_cast<std::uint8_t>(list.size())); w.u8(static_cast<std::uint8_t>(mine.size()));
            w.u32(static_cast<std::uint32_t>(latest_digest_frame)); w.u64(latest_digest);
            for (const auto *v : list)
                for (const Pad &pad : *v) w.pad(pad);
            send(0, std::move(w.b));
        }
    }

    // under m
    void receive(const std::uint8_t *data, std::size_t size, const sockaddr_storage &from, socklen_t from_len) {
        Reader r{data, data + size};
        if (r.u32() != kMagic || r.u32() != cfg.token) return;
        const std::uint8_t type = r.u8(), who = r.u8(), flags = r.u8();
        r.u8();
        const std::uint32_t their_send = r.u32(), echo = r.u32(), hold = r.u16();
        if (!r.ok || who >= cfg.peers || who == cfg.peer) return;
        if (cfg.host ? (type != kInput || who == 0) : (type != kFrames || who != 0)) return;
        Peer &p = peers[who];
        if (cfg.host) {  // the client's address may change (NAT); the host's is given
            std::memcpy(&p.addr, &from, from_len);
            p.addr_len = from_len;
            p.known = true;
        }
        const std::uint32_t t = now_ms();
        if (!p.heard) std::fprintf(stderr, "[net] player computer %d is here\n", who + 1);
        p.heard = t;
        p.their_send = their_send;
        p.their_send_at = t;
        if (echo && t - echo >= hold) p.rtt = static_cast<int>(t - echo - hold);
        if (cfg.host) {
            const std::uint64_t ack = r.u32();
            const std::uint64_t first = r.u32();
            const int count = r.u8(), seats = r.u8();
            const std::uint64_t dframe = r.u32(), dvalue = r.u64();
            if (!r.ok) return;
            p.frames_ack = std::max(p.frames_ack, ack);
            for (int i = 0; i < count; ++i) {
                std::vector<Pad> v(static_cast<std::size_t>(seats));
                for (Pad &pad : v) pad = r.pad();
                if (!r.ok) return;
                const std::uint64_t f = first + static_cast<std::uint64_t>(i);
                if (!p.input_base) {
                    p.input_base = first;
                    p.input_ack = first - 1;
                }
                if (f > p.input_ack && (frames.empty() || f > frames.rbegin()->first)) p.inputs.emplace(f, std::move(v));
            }
            while (p.input_base && (p.inputs.count(p.input_ack + 1) || (!frames.empty() && p.input_ack + 1 <= frames.rbegin()->first))) ++p.input_ack;
            if (dframe && dframe > p.digest_frame) {
                p.digest_frame = dframe;
                p.digest_value = dvalue;
            }
            check_digests();
            merge();
            if (flags & kBye) end("player computer " + std::to_string(who + 1) + " left");
        } else {
            const std::uint64_t input_ack = r.u32();
            const std::uint64_t first = r.u32();
            const int count = r.u8();
            const std::uint64_t desync = r.u32();
            if (!r.ok) return;
            sent.erase(sent.begin(), sent.upper_bound(input_ack));
            for (int i = 0; i < count; ++i) {
                Frame f;
                for (Pad &pad : f) pad = r.pad();
                if (!r.ok) return;
                if (first + static_cast<std::uint64_t>(i) > frames_have) frames.emplace(first + static_cast<std::uint64_t>(i), f);
            }
            while (frames.count(frames_have + 1)) ++frames_have;
            if (flags & kDesync) end("the computers no longer play the same match (from frame " + std::to_string(desync) + ")");
            if (flags & kBye) end("the host left");
            cv.notify_all();
        }
    }

    void check_digests() {
        for (int p = 1; p < cfg.peers; ++p) {
            Peer &c = peers[p];
            if (!c.digest_frame || desync_frame) continue;
            auto it = own_digests.find(c.digest_frame);
            if (it == own_digests.end()) continue;
            if (it->second != c.digest_value) {
                desync_frame = c.digest_frame;
                bye_left = 0;
                end("player computer " + std::to_string(p + 1) + " no longer plays the same match (frame " + std::to_string(desync_frame) + ")");
            }
        }
    }

    void loop() {
        std::vector<std::uint8_t> buffer(2048);
        std::uint32_t last_send = 0, last_log = now_ms();
        while (!quit.load()) {
            fd_set read_set;
            FD_ZERO(&read_set);
            FD_SET(sock, &read_set);
            timeval tv{0, 2000};
            const int ready = select(static_cast<int>(sock) + 1, &read_set, nullptr, nullptr, &tv);
            std::lock_guard<std::mutex> hold(m);
            if (ready > 0) {
                for (int n = 0; n < 64; ++n) {
                    sockaddr_storage from{};
                    socklen_t len = sizeof from;
#ifdef _WIN32
                    u_long pending = 0;
                    if (ioctlsocket(sock, FIONREAD, &pending) != 0 || !pending) { if (n) break; }
#endif
                    const auto got = recvfrom(sock, reinterpret_cast<char *>(buffer.data()), static_cast<int>(buffer.size()), n ? kDontWait : 0, reinterpret_cast<sockaddr *>(&from), &len);
                    if (got <= 0) break;
                    receive(buffer.data(), static_cast<std::size_t>(got), from, len);
                }
            }
            const std::uint32_t t = now_ms();
            while (!held.empty() && static_cast<std::int32_t>(t - held.front().due) >= 0) {
                send_raw(held.front().peer, held.front().data);
                held.pop_front();
            }
            if (t - last_send >= static_cast<std::uint32_t>(kSendEveryMs)) {
                last_send = t;
                send_all();
            }
            if (!is_ended)
                for (int p = 0; p < cfg.peers; ++p) {
                    if (p == cfg.peer || (cfg.host == false && p != 0)) continue;
                    const std::uint32_t limit = static_cast<std::uint32_t>(peers[p].heard ? cfg.timeout_ms : cfg.boot_timeout_ms);
                    const std::uint32_t since = peers[p].heard ? peers[p].heard : started_at;
                    if (t - since > limit) end(p == 0 ? "no answer from the host" : "no answer from player computer " + std::to_string(p + 1));
                }
            if (t - last_log > 10000) {
                last_log = t;
                std::fprintf(stderr, "[net] frame %llu, round trip %d ms\n", static_cast<unsigned long long>(frames.empty() ? 0 : frames.rbegin()->first), rtt_locked());
            }
        }
    }

    std::uint32_t started_at = 0;

    int rtt_locked() const {
        int worst = -1;
        for (int p = 0; p < cfg.peers; ++p)
            if (p != cfg.peer && (cfg.host || p == 0)) worst = std::max(worst, peers[p].rtt);
        return worst;
    }
};

bool Session::start(const Config &config, std::string &why) {
#ifdef _WIN32
    static const bool wsa = [] { WSADATA d; return WSAStartup(MAKEWORD(2, 2), &d) == 0; }();
    if (!wsa) { why = "WSAStartup failed"; return false; }
#endif
    auto *s = new Impl;
    s->cfg = config;
    for (int port = 0; port < kPorts; ++port)
        if (config.owner[static_cast<std::size_t>(port)] == config.peer) s->mine.push_back(port);
    addrinfo hints{}, *found = nullptr;
    hints.ai_socktype = SOCK_DGRAM;
    if (config.host) {
        s->sock = socket(AF_INET6, SOCK_DGRAM, 0);
        if (s->sock != kNoSocket) {
            int off = 0;
            setsockopt(s->sock, IPPROTO_IPV6, IPV6_V6ONLY, reinterpret_cast<const char *>(&off), sizeof off);
            sockaddr_in6 a{};
            a.sin6_family = AF_INET6;
            a.sin6_addr = in6addr_any;
            a.sin6_port = htons(static_cast<std::uint16_t>(config.port));
            if (bind(s->sock, reinterpret_cast<sockaddr *>(&a), sizeof a) != 0) { close_socket(s->sock); s->sock = kNoSocket; }
        }
        if (s->sock == kNoSocket) {  // no IPv6
            s->sock = socket(AF_INET, SOCK_DGRAM, 0);
            sockaddr_in a{};
            a.sin_family = AF_INET;
            a.sin_addr.s_addr = htonl(INADDR_ANY);
            a.sin_port = htons(static_cast<std::uint16_t>(config.port));
            if (s->sock == kNoSocket || bind(s->sock, reinterpret_cast<sockaddr *>(&a), sizeof a) != 0) {
                why = "cannot listen on UDP port " + std::to_string(config.port) + " (is another game using it?)";
                delete s;
                return false;
            }
        }
    } else {
        const std::string service = std::to_string(config.port);
        if (getaddrinfo(config.address.c_str(), service.c_str(), &hints, &found) != 0 || !found) {
            why = "cannot find the host " + config.address;
            delete s;
            return false;
        }
        s->sock = socket(found->ai_family, SOCK_DGRAM, 0);
        if (s->sock == kNoSocket) { freeaddrinfo(found); why = "cannot open a UDP socket"; delete s; return false; }
        std::memcpy(&s->peers[0].addr, found->ai_addr, found->ai_addrlen);
        s->peers[0].addr_len = static_cast<socklen_t>(found->ai_addrlen);
        s->peers[0].known = true;
        freeaddrinfo(found);
    }
    s->started_at = now_ms();
    std::fprintf(stderr, "[net] %s, player computer %d of %d, ports %s, delay %d frames\n", config.host ? ("hosting on UDP port " + std::to_string(config.port)).c_str() : ("joining " + config.address + ":" + std::to_string(config.port)).c_str(),
                 config.peer + 1, config.peers, [&] { std::string t; for (int p : s->mine) t += (t.empty() ? "" : ",") + std::to_string(p + 1); return t; }().c_str(), config.delay);
    impl_ = s;
    s->thread = std::thread([s] { s->loop(); });
    return true;
}

void Session::stop() {
    if (!impl_) return;
    {
        std::lock_guard<std::mutex> hold(impl_->m);
        impl_->bye_left = 8;  // also carries a difference the host found, which may have ended the session a moment ago
    }
    for (int i = 0; i < 20; ++i) {  // goodbye goes out with the next few packets
        {
            std::lock_guard<std::mutex> hold(impl_->m);
            if (impl_->bye_left == 0) break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
    impl_->quit = true;
    if (impl_->thread.joinable()) impl_->thread.join();
    close_socket(impl_->sock);
    delete impl_;
    impl_ = nullptr;
}

Session::~Session() { stop(); }

Wait Session::exchange(std::uint64_t frame, const std::vector<Pad> &local, Frame &out, bool (*cancel)(), std::string &why) {
    Impl &s = *impl_;
    std::unique_lock<std::mutex> hold(s.m);
    if (s.is_ended) { why = s.end_why; return Wait::ended; }
    if (!s.started) {
        s.started = true;
        s.first_frame = frame;
        if (!s.cfg.host) {  // the neutral frames need no host
            for (std::uint64_t f = frame; f < frame + static_cast<std::uint64_t>(s.cfg.delay); ++f) s.frames[f] = s.neutral_frame();
            s.frames_have = frame + static_cast<std::uint64_t>(s.cfg.delay) - 1;
            while (s.frames.count(s.frames_have + 1)) ++s.frames_have;
        }
    }
    std::vector<Pad> mine(s.mine.size());
    for (std::size_t i = 0; i < mine.size(); ++i) {
        if (i < local.size()) mine[i] = local[i];
        mine[i].connected = true;
    }
    const std::uint64_t target = frame + static_cast<std::uint64_t>(s.cfg.delay);
    if (s.cfg.host) {
        s.peers[0].inputs[target] = mine;
        s.merge();
    } else {
        s.sent[target] = mine;
    }
    s.wait_frame = frame;
    for (;;) {
        auto it = s.frames.find(frame);
        if (it != s.frames.end()) {
            out = it->second;
            // keep a few seconds of frames for clients that have not confirmed them
            std::uint64_t keep = frame > 600 ? frame - 600 : 0;
            if (s.cfg.host)
                for (int p = 1; p < s.cfg.peers; ++p) keep = std::min(keep, s.peers[p].frames_ack);
            s.frames.erase(s.frames.begin(), s.frames.lower_bound(keep));
            s.wait_since = 0;
            return Wait::ready;
        }
        if (s.is_ended) { why = s.end_why; s.wait_since = 0; return Wait::ended; }
        if (!s.wait_since) s.wait_since = now_ms();
        s.cv.wait_for(hold, std::chrono::milliseconds(10));
        if (!cancel) continue;
        hold.unlock();  // the game's cancel asks the session what it waits for (waiting_for locks too)
        const bool stop = cancel();
        hold.lock();
        if (stop) { why = "stopped"; s.wait_since = 0; return Wait::waiting; }
    }
}

void Session::digest(std::uint64_t frame, std::uint64_t value) {
    if (frame % kDigestEvery) return;
    Impl &s = *impl_;
    std::lock_guard<std::mutex> hold(s.m);
    if (s.cfg.host) {
        s.own_digests[frame] = value;
        while (s.own_digests.size() > 64) s.own_digests.erase(s.own_digests.begin());
        s.check_digests();
    } else {
        s.latest_digest_frame = frame;
        s.latest_digest = value;
    }
}

std::string Session::waiting_for() const {
    if (!impl_) return {};
    const Impl &s = *impl_;
    std::lock_guard<std::mutex> hold(s.m);
    if (!s.wait_since || now_ms() - s.wait_since < 300 || s.is_ended) return {};
    if (!s.cfg.host) return "Waiting for the host...";
    std::string who;
    for (int p = 1; p < s.cfg.peers; ++p) {
        auto it = s.peers[p].inputs.find(s.wait_frame);
        if (s.wait_frame >= s.first_frame + static_cast<std::uint64_t>(s.cfg.delay) && it == s.peers[p].inputs.end())
            who += (who.empty() ? "" : ", ") + std::to_string(p + 1);
    }
    return who.empty() ? std::string() : "Waiting for player computer " + who + "...";
}

int Session::rtt_ms() const {
    if (!impl_) return -1;
    std::lock_guard<std::mutex> hold(impl_->m);
    return impl_->rtt_locked();
}

bool Session::ended(std::string &why) const {
    if (!impl_) return false;
    std::lock_guard<std::mutex> hold(impl_->m);
    if (impl_->is_ended) why = impl_->end_why;
    return impl_->is_ended;
}

std::vector<int> Session::local_ports() const { return impl_ ? impl_->mine : std::vector<int>{}; }

#endif

}  // namespace ps2::net
