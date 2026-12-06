#!/bin/sh
# SDL2 for the app bundle: the official SDL2.framework from the SDL release .dmg (headers, CMake config and the
# universal library). The game is compiled on the player's Mac, so it needs the headers and CMake config as well as the
# library; the launcher points the restreet command at it (SDL2_DIR, CMAKE_FRAMEWORK_PATH, DYLD_FRAMEWORK_PATH).
# Result: launcher/resources/sdl2/SDL2.framework (and resources/sdl2/cmake/SDL2Config.cmake if the framework has none).
#
#   sh scripts/fetch_sdl2.sh                    # pinned version below
#   SDL_VERSION=2.30.9 SDL_SHA256=<sha256> sh scripts/fetch_sdl2.sh
set -eu

SDL_VERSION="${SDL_VERSION:-2.30.9}"
URL="https://github.com/libsdl-org/SDL/releases/download/release-${SDL_VERSION}/SDL2-${SDL_VERSION}.dmg"

here="$(cd "$(dirname "$0")/.." && pwd)"
out="$here/resources/sdl2"
work="$(mktemp -d)"
mnt="$work/mnt"
cleanup() { hdiutil detach -quiet "$mnt" 2>/dev/null || true; rm -rf "$work"; }
trap cleanup EXIT

[ "$(uname -s)" = Darwin ] || { echo "fetch_sdl2.sh: run this on a Mac" >&2; exit 1; }

echo "SDL2 $SDL_VERSION"
curl -fL --retry 3 -o "$work/SDL2.dmg" "$URL"
got="$(shasum -a 256 "$work/SDL2.dmg" | awk '{print $1}')"
SDL_SHA256="${SDL_SHA256:-$( [ "$SDL_VERSION" = 2.30.9 ] && echo e8f69d97dcab8faf41654d915ee1451d38a155e31c20945e974643d8d776ca9b )}"
if [ -n "$SDL_SHA256" ]; then
    [ "$SDL_SHA256" = "$got" ] || { echo "SHA-256 mismatch: expected $SDL_SHA256, got $got" >&2; exit 1; }
else
    echo "SHA-256 $got (pin it with SDL_SHA256=... once checked against the release's .sig)"
fi

mkdir -p "$mnt"
hdiutil attach -quiet -nobrowse -readonly -mountpoint "$mnt" "$work/SDL2.dmg"
fw=""
for c in "$mnt/SDL2.framework" "$mnt"/SDL2.xcframework/macos-*/SDL2.framework; do
    [ -d "$c" ] && { fw="$c"; break; }
done
[ -n "$fw" ] || { echo "no SDL2.framework in the .dmg:" >&2; ls "$mnt" >&2; exit 1; }

rm -rf "$out"
mkdir -p "$out"
ditto "$fw" "$out/SDL2.framework"

lib="$out/SDL2.framework/SDL2"
[ -e "$lib" ] || lib="$out/SDL2.framework/Versions/A/SDL2"
lipo -archs "$lib" | grep -q arm64 || { echo "the SDL2 library has no arm64 slice" >&2; exit 1; }

# CMake config: the framework has one in Resources/CMake (SDL 2.26 and later). If not, a small one that gives
# find_package(SDL2) the SDL2::SDL2 target with <SDL.h> on the include path.
if ! ls "$out"/SDL2.framework/Resources/CMake/*onfig.cmake >/dev/null 2>&1 && ! ls "$out"/SDL2.framework/Versions/A/Resources/CMake/*onfig.cmake >/dev/null 2>&1; then
    mkdir -p "$out/cmake"
    cat > "$out/cmake/SDL2Config.cmake" <<'CMAKE'
# Written by launcher/scripts/fetch_sdl2.sh: SDL2::SDL2 from the SDL2.framework next to this folder.
get_filename_component(_sdl2_fw "${CMAKE_CURRENT_LIST_DIR}/../SDL2.framework" ABSOLUTE)
set(SDL2_FOUND TRUE)
set(SDL2_INCLUDE_DIRS "${_sdl2_fw}/Headers")
set(SDL2_LIBRARIES "${_sdl2_fw}")
if(NOT TARGET SDL2::SDL2)
  add_library(SDL2::SDL2 SHARED IMPORTED)
  set_target_properties(SDL2::SDL2 PROPERTIES
    IMPORTED_LOCATION "${_sdl2_fw}/SDL2"
    INTERFACE_INCLUDE_DIRECTORIES "${_sdl2_fw}/Headers"
    FRAMEWORK TRUE)
endif()
CMAKE
fi

# The library alone too, for anything that wants a plain dylib (DYLD_LIBRARY_PATH=resources/sdl2/lib).
mkdir -p "$out/lib"
ln -sf "../SDL2.framework/SDL2" "$out/lib/libSDL2.dylib"

echo "SDL2 $SDL_VERSION -> $out"
lipo -info "$lib"
