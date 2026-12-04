#pragma once

// The game's side of the launcher's control port (tools/restreet_control.py, docs/design/online-lobby.md): a background thread keeps
// the connection named by RESTREET_LOBBY=PORT:SECRET, keeps the latest lobby state and sends the Online page's choices. Nothing here
// waits on the network from the caller's thread. No SDL in here (tests/lobby_link.cpp).

#include <atomic>
#include <cstdint>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace lobby {

struct Member {
    std::string name;
    int players = 1, rtt = -1;
    std::string ports;  // "2,3"
    bool me = false;
};

struct State {
    std::string role = "none";  // none, joining, host, member, online
    std::string status, code_internet, code_local;
    std::vector<Member> members;
    bool can_start = false;
};

// The lines between "state" and "end" of one block; unknown lines are skipped.
bool parse_block(const std::vector<std::string> &lines, State &out);

class Link {
public:
    ~Link() { stop(); }
    bool start_from_env();          // false when the game was not started by the launcher
    void stop();
    bool available() const { return started_; }
    bool connected() const { return connected_.load(); }
    State state() const;
    std::uint64_t version() const { return version_.load(); }  // goes up with every new state
    void send(const std::string &line);                        // fields separated by tabs, without the newline
    bool quit_requested(std::string &reason);                  // the launcher asks the game to end (to start it again)

private:
    void loop();
    int port_ = 0;
    std::string secret_;
    bool started_ = false;
    std::atomic<bool> quit_{false}, connected_{false};
    std::atomic<std::uint64_t> version_{0};
    mutable std::mutex m_;
    State state_;
    std::deque<std::string> outbox_;
    std::string quit_reason_;
    bool quit_asked_ = false;
    std::thread thread_;
};

}  // namespace lobby
