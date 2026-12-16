#!/bin/sh
# Builds the Windows installer players download (run from Git Bash, which comes with Git for Windows).
#   1. resources: standalone Python with numpy, Pillow, cmake, ninja (fetch_python.sh), the pinned restreet release (stage_restreet.sh)
#   2. tauri build: an NSIS setup .exe that installs for the current user only (no administrator), with the resources beside
#      ReStreet.exe. The compiler, SDL2 and wgpu-native are downloaded by the launcher's setup (tools/toolchain.py).
# Result: launcher/dist/ReStreet_<version>_x64-setup.exe
#
#   sh scripts/make_windows.sh                    # everything; resources already present are kept (REFRESH=1 fetches again)
#   RESTREET_TAG=HEAD sh scripts/make_windows.sh  # bundle the current commit instead of restreet-tag.txt (testing)
#
# Needs: Rust (MSVC toolchain), Node, Git for Windows; WebView2 is part of Windows 10 and 11 (the installer fetches it if not).
set -eu

here="$(cd "$(dirname "$0")/.." && pwd)"
res="$here/resources"
case "$(uname -s)" in MINGW*|MSYS*) ;; *) echo "make_windows.sh: build on Windows (Git Bash)" >&2; exit 1 ;; esac
command -v cargo >/dev/null || { echo "Rust is needed: https://rustup.rs" >&2; exit 1; }

# 1. Resources
if [ "${REFRESH:-0}" = 1 ] || [ "$(cat "$res/python/.fetch-stamp" 2>/dev/null)" != "$(cksum < "$here/scripts/fetch_python.sh")" ]; then sh "$here/scripts/fetch_python.sh"; fi
sh "$here/scripts/stage_restreet.sh" ${RESTREET_TAG:+"$RESTREET_TAG"}

# 2. The installer
cd "$here"
if [ -x node_modules/.bin/tauri ]; then tauri="node_modules/.bin/tauri"
else npm install --no-audit --no-fund; tauri="node_modules/.bin/tauri"; fi
config='{"bundle":{"resources":{"../resources/python/":"python/","../resources/restreet/":"restreet/"}}}'
$tauri build --bundles nsis --config "$config"

mkdir -p "$here/dist"
for f in "$here"/src-tauri/target/release/bundle/nsis/*.exe; do
    [ -f "$f" ] || continue
    cp "$f" "$here/dist/"
    echo "$here/dist/$(basename "$f") ($(du -h "$f" | awk '{print $1}'))"
    sha256sum "$f" | awk '{print $1}'
done
