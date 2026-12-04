#pragma once

// The Online page's code entry: 12 letters and digits of a lobby code (tools/restreet_lobby.py, Crockford base32). Typed on a keyboard,
// pasted, or chosen with a controller (up and down change the letter under the cursor, left and right move). No SDL in here, so it is
// tested without a window (tests/code_entry.cpp).

#include <algorithm>
#include <string>

struct CodeEntry {
    static constexpr int kLetters = 12;
    static constexpr const char *kAlphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";

    std::string letters;  // the code's letters so far, upper case, without dashes
    int cursor = 0;       // the place the next letter goes to (letters.size() when appending)

    // the code letter c stands for, or 0 when it stands for none (case does not matter; O is 0, I and L are 1)
    static char normal(char c) {
        if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
        if (c == 'O') return '0';
        if (c == 'I' || c == 'L') return '1';
        for (const char *a = kAlphabet; *a; ++a)
            if (*a == c) return c;
        return 0;
    }

    void type(char c) {
        c = normal(c);
        if (!c) return;
        if (cursor < static_cast<int>(letters.size())) letters[static_cast<std::size_t>(cursor)] = c;
        else if (static_cast<int>(letters.size()) < kLetters) letters.push_back(c);
        else return;
        cursor = std::min(cursor + 1, kLetters);
    }

    void backspace() {
        if (cursor == 0) return;
        letters.erase(static_cast<std::size_t>(cursor - 1), 1);
        --cursor;
    }

    void clear() { letters.clear(); cursor = 0; }

    // A pasted text replaces the entry: its code letters, the last 12 when there are more ("code: 7Q4M-..." keeps the code).
    void paste(const std::string &text) {
        std::string found;
        for (char c : text)
            if (char n = normal(c)) found.push_back(n);
        if (static_cast<int>(found.size()) > kLetters) found = found.substr(found.size() - kLetters);
        letters = found;
        cursor = static_cast<int>(letters.size());
    }

    void up() { step(1); }
    void down() { step(-1); }
    void left() { cursor = std::max(cursor - 1, 0); }
    void right() { cursor = std::min({cursor + 1, static_cast<int>(letters.size()), kLetters - 1}); }

    bool complete() const { return static_cast<int>(letters.size()) == kLetters; }

    // "7Q4M-K2__-____"
    std::string shown() const {
        std::string out;
        for (int i = 0; i < kLetters; ++i) {
            if (i == 4 || i == 8) out.push_back('-');
            out.push_back(i < static_cast<int>(letters.size()) ? letters[static_cast<std::size_t>(i)] : '_');
        }
        return out;
    }

private:
    void step(int delta) {
        if (cursor >= kLetters) return;
        if (cursor == static_cast<int>(letters.size())) {  // an empty place starts at 0: up shows 0, down goes on to Z
            letters.push_back('0');
            if (delta > 0) return;
        }
        const std::string alphabet = kAlphabet;
        const int at = static_cast<int>(alphabet.find(letters[static_cast<std::size_t>(cursor)]));
        letters[static_cast<std::size_t>(cursor)] = alphabet[static_cast<std::size_t>((at + delta + 32) % 32)];
    }
};
