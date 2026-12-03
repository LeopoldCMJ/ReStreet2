#!/usr/bin/env bash
# Build the community APT<->XML converter (feliwir/aptconverter, GPL-3, from Jonathan Wilson's apt2xml)
# for Linux, outside this repository. 32-bit build is required: the tool rebases offsets into 32-bit pointers.
# Local changes: Windows shims; EA_PUSHLONG exported as <pushlong> (upstream writes <pushvalue>, which
# re-imports as one byte and truncates values > 255); EA_PUSHREGISTER exports its register number (upstream
# writes the opcode, 185, for every register).
set -euo pipefail
dest=${1:-$HOME/.cache/fs2-apt-tools}
rev=ab123bd
mkdir -p "$dest"
[[ -d $dest/aptconverter ]] || git clone -q https://github.com/feliwir/aptconverter "$dest/aptconverter"
git -C "$dest/aptconverter" checkout -q "$rev"
rm -rf "$dest/build"; mkdir -p "$dest/build"; cp -r "$dest/aptconverter" "$dest/build/src"; rm -rf "$dest/build/src/.git"
cat > "$dest/build/compat.h" <<'H'
#pragma once
#include <strings.h>
#include <cstring>
#include <cstdio>
#include <cstdint>
#define _stricmp strcasecmp
#define _strdup strdup
#define LOBYTE(w) ((uint8_t)((uint32_t)(w) & 0xff))
#define HIBYTE(w) ((uint8_t)(((uint32_t)(w) >> 8) & 0xff))
#define LOWORD(l) ((uint16_t)((uint32_t)(l) & 0xffff))
#define HIWORD(l) ((uint16_t)(((uint32_t)(l) >> 16) & 0xffff))
H
cd "$dest/build/src"
sed -i 's|#include <Windows.h>|#include "../compat.h"|' Aptfile.cpp Util.hpp
sed -i 's|system("pause");||' main.cpp
python3 - <<'P'
s = open("ActionHelper.cpp").read()
a = 'uint32_t val = *(uint32_t*)a;\n            auto node = doc.NewElement("pushvalue");'
assert s.count(a) == 1, "pushlong export site not found"
s = s.replace(a, a.replace('"pushvalue"', '"pushlong"'))
b = 'auto node = doc.NewElement("pushregister");\n            node->SetAttribute("val", action);'
assert s.count(b) == 1, "pushregister export site not found"
s = s.replace(b, b.replace('"val", action', '"val", val'))
open("ActionHelper.cpp", "w").write(s)
P
g++ -m32 -std=c++17 -O1 -w -fpermissive -DNO_DLL -include ../compat.h ./*.cpp -o ../aptconvert
echo "$dest/build/aptconvert"
