// The game's side of the launcher's control port (host/lobby_link.hpp): reading state blocks, and a link to a pretend launcher.
#include "../host/lobby_link.hpp"

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <string>
#include <thread>

static int g_failures = 0;
#define CHECK(c) do { if (!(c)) { std::fprintf(stderr, "FAIL %s:%d %s\n", __FILE__, __LINE__, #c); ++g_failures; } } while (0)

static void parses_state_block() {
    lobby::State s;
    CHECK(lobby::parse_block({"role host", "status Waiting for players: share a code", "code_internet ", "code_local R2M0-255T-4JTG",
                              "member Host\t1\t-1\t1\t1", "member Computer 2\t2\t31\t2,3\t0", "can_start 1"}, s));
    CHECK(s.role == "host");
    CHECK(s.status == "Waiting for players: share a code");
    CHECK(s.code_internet.empty() && s.code_local == "R2M0-255T-4JTG");
    CHECK(s.members.size() == 2);
    CHECK(s.members[1].name == "Computer 2" && s.members[1].players == 2 && s.members[1].rtt == 31 && s.members[1].ports == "2,3" && !s.members[1].me);
    CHECK(s.members[0].me);
    CHECK(s.can_start);
}

static void ignores_unknown_lines() {
    lobby::State s;
    CHECK(lobby::parse_block({"role member", "colour red", "member broken"}, s));
    CHECK(s.role == "member" && s.members.empty());
}

static bool wait_for(const std::function<bool()> &f) {
    for (int i = 0; i < 300; ++i) {
        if (f()) return true;
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    return false;
}

static void talks_to_a_launcher() {
    const int srv = socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in a{};
    a.sin_family = AF_INET;
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    CHECK(bind(srv, reinterpret_cast<sockaddr *>(&a), sizeof a) == 0 && listen(srv, 1) == 0);
    socklen_t len = sizeof a;
    getsockname(srv, reinterpret_cast<sockaddr *>(&a), &len);
    const std::string env = std::to_string(ntohs(a.sin_port)) + ":s3cret";
    setenv("RESTREET_LOBBY", env.c_str(), 1);
    std::string got;
    std::thread launcher([&] {
        const int c = accept(srv, nullptr, nullptr);
        const std::string out = "state\nrole host\nstatus hi\nmember Host\t1\t-1\t1\t1\ncan_start 0\nend\nquit restart\n";
        send(c, out.data(), out.size(), 0);
        char buf[256];
        for (int i = 0; i < 50 && got.find("start\n") == std::string::npos; ++i) {
            const auto n = recv(c, buf, sizeof buf, 0);
            if (n <= 0) break;
            got.append(buf, static_cast<std::size_t>(n));
        }
        close(c);
    });
    lobby::Link link;
    CHECK(link.start_from_env());
    CHECK(wait_for([&] { return link.state().role == "host"; }));
    CHECK(link.version() > 0);
    std::string reason;
    CHECK(wait_for([&] { return link.quit_requested(reason); }));
    CHECK(reason == "restart");
    link.send("start");
    launcher.join();
    CHECK(got.rfind("secret s3cret\n", 0) == 0);
    CHECK(got.find("start\n") != std::string::npos);
    close(srv);
    link.stop();
}

int main() {
    parses_state_block();
    ignores_unknown_lines();
    talks_to_a_launcher();
    if (g_failures) { std::printf("FAILED: %d\n", g_failures); return 1; }
    std::printf("lobby link tests passed\n");
    return 0;
}
