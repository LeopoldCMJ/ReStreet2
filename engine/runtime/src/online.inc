// Online play in the game: the pad states of every frame come from the session (ps2/netplay.hpp, docs/online.md).
//
// Not a header of its own: system.cpp includes it once, inside namespace ps2, after quick_keys.inc (for notice, frame_digest, mix).
// latch_pads hands over what this computer's players hold (g_pad_in[0] is its first player, [1] its second...) and gets back the
// pad states of all four ports for this frame, the same on every computer.
namespace online {

net::Session *g_session = nullptr;

// The online game is over for this computer. With the launcher's lobby (window.cpp), the game says why and waits to be started again
// (the frame never ends, so no computer plays on alone); without it, it stops.
void end_online(const std::string &why) {
    quick::notice(4, "Online play ended: " + why);
    if (!g_options.on_online_end) {
        halt("online play ended: " + why);
        return;
    }
    g_options.on_online_end(why);
    while (!g_halted.load()) {
        if (g_options.keep_alive) g_options.keep_alive();  // one thread: the window's messages (and the launcher's quit) still come
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
}
bool g_tried = false;
bool g_first = true;
PadSample g_last[quick::kPlayers];
std::uint64_t g_chain = 0;
std::string g_shown;
std::int64_t g_shown_at = 0;

net::Pad to_net(const PadSample &s) {
    net::Pad p;
    p.buttons = s.buttons;
    std::memcpy(p.axes, s.axes, 4);
    p.l2 = s.l2;
    p.r2 = s.r2;
    p.connected = s.connected;
    return p;
}

PadSample from_net(const net::Pad &p) {
    PadSample s;
    s.buttons = p.buttons;
    std::memcpy(s.axes, p.axes, 4);
    s.l2 = p.l2;
    s.r2 = p.r2;
    s.connected = p.connected;
    return s;
}

net::Session *session() {
    if (g_tried) return g_session;
    g_tried = true;
    net::Config config;
    std::string why;
    if (!net::Config::from_env(config, why)) {
        if (!why.empty()) halt("online play: " + why);
        return nullptr;
    }
    auto *s = new net::Session;
    if (!s->start(config, why)) {
        delete s;
        end_online("cannot start: " + why);
        return nullptr;
    }
    g_session = s;
    return s;
}

std::atomic<int> g_status_delay{0}, g_status_rtt{-1};  // for ps2::online_status (the stats line)

// any thread: whether this run plays online (the session itself is opened by the emulation thread, at the first frame)
bool active() {
    static const bool on = std::getenv("PS2_NET_ROLE") && *std::getenv("PS2_NET_ROLE");
    return on;
}

// called about every 10 ms while the frame waits for another computer
bool waiting() {
    const std::string text = g_session->waiting_for();
    const std::int64_t t = quick::now_ms();
    if (!text.empty() && (text != g_shown || t - g_shown_at > 2000)) {
        quick::notice(0, text);
        g_shown_at = t;
    }
    if (text.empty() && !g_shown.empty()) quick::notice(0, "Playing online");
    g_shown = text;
    return g_halted.load();
}

void exchange(PadSample (&pads)[quick::kPlayers], unsigned &apply) {
    net::Session *s = session();
    if (!s) return;
    std::vector<net::Pad> local;
    for (std::size_t i = 0; i < s->local_ports().size() && i < static_cast<std::size_t>(quick::kPlayers); ++i) local.push_back(to_net(pads[i]));
    net::Frame frame;
    std::string why;
    const net::Wait w = s->exchange(g_frames, local, frame, waiting, why);
    if (w == net::Wait::ended) {
        end_online(why);
        return;
    }
    if (w != net::Wait::ready) return;  // the window was closed
    {  // the delay follows the network (net::Config::adaptive): say so when it changes
        static int shown_delay = 0;
        const int d = s->delay();
        g_status_delay.store(d);
        g_status_rtt.store(s->rtt_ms());
        if (shown_delay && d != shown_delay) {
            const int rtt = s->rtt_ms();
            quick::notice(0, "Network " + std::string(d > shown_delay ? "slower" : "faster") + ": input delay " + std::to_string(d) + " frames" + (rtt >= 0 ? " (" + std::to_string(rtt) + " ms)" : ""));
        }
        shown_delay = d;
    }
    apply = 0;
    for (int p = 0; p < quick::kPlayers; ++p) {
        pads[p] = from_net(frame[static_cast<std::size_t>(p)]);
        if (g_first || !(pads[p] == g_last[p])) apply |= 1u << p;
        g_last[p] = pads[p];
    }
    g_first = false;
}

// every frame after the pads: a chained digest of the game, compared by the host every net::kDigestEvery frames
void after_frame() {
    if (!g_session) return;
    g_chain = quick::mix(g_chain, quick::frame_digest());
    g_session->digest(g_frames, g_chain);
}

void finish() {
    if (!g_session) return;
    g_session->stop();
    delete g_session;
    g_session = nullptr;
}

}  // namespace online
