#include "lobby_link.hpp"

#include <chrono>
#include <cstdlib>
#include <cstring>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
using Socket = SOCKET;
constexpr Socket kNoSocket = INVALID_SOCKET;
static void close_socket(Socket s) { closesocket(s); }
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
using Socket = int;
constexpr Socket kNoSocket = -1;
static void close_socket(Socket s) { close(s); }
#endif

namespace lobby {
namespace {

std::vector<std::string> split_tabs(const std::string &s) {
    std::vector<std::string> out;
    std::size_t at = 0;
    for (;;) {
        const std::size_t tab = s.find('\t', at);
        out.push_back(s.substr(at, tab == std::string::npos ? std::string::npos : tab - at));
        if (tab == std::string::npos) return out;
        at = tab + 1;
    }
}

}  // namespace

bool parse_block(const std::vector<std::string> &lines, State &out) {
    State s;
    for (const std::string &line : lines) {
        const std::size_t space = line.find(' ');
        const std::string key = line.substr(0, space), value = space == std::string::npos ? "" : line.substr(space + 1);
        if (key == "role") s.role = value;
        else if (key == "status") s.status = value;
        else if (key == "code_internet") s.code_internet = value;
        else if (key == "code_local") s.code_local = value;
        else if (key == "can_start") s.can_start = value == "1";
        else if (key == "member") {
            const std::vector<std::string> f = split_tabs(value);
            if (f.size() != 5) continue;
            Member m;
            m.name = f[0];
            m.players = std::atoi(f[1].c_str());
            m.rtt = std::atoi(f[2].c_str());
            m.ports = f[3];
            m.me = f[4] == "1";
            s.members.push_back(m);
        }
    }
    out = s;
    return true;
}

bool Link::start_from_env() {
    const char *v = std::getenv("RESTREET_LOBBY");
    if (!v || !*v || started_) return started_;
    const std::string text = v;
    const std::size_t colon = text.find(':');
    if (colon == std::string::npos) return false;
    port_ = std::atoi(text.substr(0, colon).c_str());
    secret_ = text.substr(colon + 1);
    if (port_ <= 0 || port_ > 65535) return false;
#ifdef _WIN32
    static const bool wsa = [] { WSADATA d; return WSAStartup(MAKEWORD(2, 2), &d) == 0; }();
    if (!wsa) return false;
#endif
    started_ = true;
    thread_ = std::thread([this] { loop(); });
    return true;
}

void Link::stop() {
    quit_ = true;
    if (thread_.joinable()) thread_.join();
}

State Link::state() const {
    std::lock_guard<std::mutex> hold(m_);
    return state_;
}

void Link::send(const std::string &line) {
    std::lock_guard<std::mutex> hold(m_);
    outbox_.push_back(line);
}

bool Link::quit_requested(std::string &reason) {
    std::lock_guard<std::mutex> hold(m_);
    if (!quit_asked_) return false;
    reason = quit_reason_;
    return true;
}

void Link::loop() {
    while (!quit_) {
        Socket s = socket(AF_INET, SOCK_STREAM, 0);
        sockaddr_in a{};
        a.sin_family = AF_INET;
        a.sin_port = htons(static_cast<unsigned short>(port_));
        a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        if (s == kNoSocket || connect(s, reinterpret_cast<sockaddr *>(&a), sizeof a) != 0) {
            if (s != kNoSocket) close_socket(s);
            std::this_thread::sleep_for(std::chrono::milliseconds(500));  // the launcher may be starting; try again
            continue;
        }
        const std::string hello = "secret " + secret_ + "\n";
        ::send(s, hello.data(), static_cast<int>(hello.size()), 0);
        connected_ = true;
        std::string buffer;
        std::vector<std::string> block;
        bool in_block = false;
        while (!quit_) {
            {
                std::deque<std::string> out;
                {
                    std::lock_guard<std::mutex> hold(m_);
                    out.swap(outbox_);
                }
                for (const std::string &line : out) {
                    const std::string data = line + "\n";
                    ::send(s, data.data(), static_cast<int>(data.size()), 0);
                }
            }
            fd_set read_set;
            FD_ZERO(&read_set);
            FD_SET(s, &read_set);
            timeval tv{0, 20000};
            if (select(static_cast<int>(s) + 1, &read_set, nullptr, nullptr, &tv) <= 0) continue;
            char chunk[4096];
            const auto n = recv(s, chunk, sizeof chunk, 0);
            if (n <= 0) break;
            buffer.append(chunk, static_cast<std::size_t>(n));
            std::size_t nl;
            while ((nl = buffer.find('\n')) != std::string::npos) {
                std::string line = buffer.substr(0, nl);
                buffer.erase(0, nl + 1);
                if (!line.empty() && line.back() == '\r') line.pop_back();
                if (line == "state") { in_block = true; block.clear(); continue; }
                if (in_block && line == "end") {
                    State next;
                    parse_block(block, next);
                    {
                        std::lock_guard<std::mutex> hold(m_);
                        state_ = next;
                    }
                    ++version_;
                    in_block = false;
                    continue;
                }
                if (in_block) { block.push_back(line); continue; }
                if (line.rfind("quit", 0) == 0) {
                    std::lock_guard<std::mutex> hold(m_);
                    quit_asked_ = true;
                    quit_reason_ = line.size() > 5 ? line.substr(5) : "";
                }
            }
        }
        connected_ = false;
        close_socket(s);
    }
}

}  // namespace lobby
