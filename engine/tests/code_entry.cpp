// The Online page's code entry (host/code_entry.hpp) without a window: typing, pasting, a controller's letters.
#include "../host/code_entry.hpp"

#include <cstdio>
#include <string>

static int g_failures = 0;
#define CHECK(c) do { if (!(c)) { std::fprintf(stderr, "FAIL %s:%d %s\n", __FILE__, __LINE__, #c); ++g_failures; } } while (0)

static void type_and_show() {
    CodeEntry e;
    CHECK(e.shown() == "____-____-____");
    for (char c : std::string("7q4mk2")) e.type(c);
    CHECK(e.shown() == "7Q4M-K2__-____");
    CHECK(!e.complete());
    for (char c : std::string("xa9b0c")) e.type(c);
    CHECK(e.complete());
    CHECK(e.letters == "7Q4MK2XA9B0C");
    e.type('Z');  // full: nothing more
    CHECK(e.letters == "7Q4MK2XA9B0C");
}

static void paste_keeps_code_letters() {
    CodeEntry e;
    e.paste("code: 7q4m k2xa-9boc!");
    CHECK(e.letters == "7Q4MK2XA9B0C");
    CodeEntry f;
    f.paste("il-ol-uu");  // I and L read as 1, O as 0; U is not a code letter
    CHECK(f.letters == "1101");
}

static void controller_letters_wrap() {
    CodeEntry e;
    e.up();  // an empty place starts at 0
    CHECK(e.letters == "0");
    e.down();
    CHECK(e.letters == "Z");
    e.up();
    CHECK(e.letters == "0");
    e.up();
    CHECK(e.letters == "1");
    e.right();
    CHECK(e.cursor == 1);
    e.up();
    CHECK(e.letters == "10");
    e.left(); e.left();
    CHECK(e.cursor == 0);
}

static void backspace_and_cursor() {
    CodeEntry e;
    e.paste("7Q4M");
    CHECK(e.cursor == 4);
    e.backspace();
    CHECK(e.letters == "7Q4" && e.cursor == 3);
    e.left();
    e.type('X');  // replaces the letter under the cursor
    CHECK(e.letters == "7QX" && e.cursor == 3);
    e.clear();
    CHECK(e.letters.empty() && e.cursor == 0);
}

int main() {
    type_and_show();
    paste_keeps_code_letters();
    controller_letters_wrap();
    backspace_and_cursor();
    if (g_failures) { std::printf("FAILED: %d\n", g_failures); return 1; }
    std::printf("code entry tests passed\n");
    return 0;
}
