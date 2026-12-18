#!/bin/sh
# A standalone Python for the app.
# python-build-standalone, "install_only" flavour for this system, checked against the release's SHA256SUMS,
# then numpy, Pillow, cmake and ninja installed into it. Result: launcher/resources/python
#   macOS (Apple Silicon), Linux (x86-64, ARM64): bin/python3, bin/cmake, bin/ninja
#   Windows (x86-64, run from Git Bash): python.exe; cmake.exe in Lib/site-packages/cmake/data/bin, ninja.exe in Scripts/
#
#   sh scripts/fetch_python.sh            # pinned version below
#   sh scripts/fetch_python.sh --if-changed   # only when this script, the version or the system differ from the last fetch
#   PBS_DATE=... PY_VERSION=... sh scripts/fetch_python.sh
set -eu

PBS_DATE="${PBS_DATE:-20241016}"
PY_VERSION="${PY_VERSION:-3.12.7}"
case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) TRIPLE="aarch64-apple-darwin" ;;
    Linux-x86_64) TRIPLE="x86_64-unknown-linux-gnu" ;;
    Linux-aarch64) TRIPLE="aarch64-unknown-linux-gnu" ;;
    MINGW*-x86_64|MSYS*-x86_64) TRIPLE="x86_64-pc-windows-msvc" ;;
    *) echo "fetch_python.sh: no Python for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac
TRIPLE="${PY_TRIPLE:-$TRIPLE}"
NAME="cpython-${PY_VERSION}+${PBS_DATE}-${TRIPLE}-install_only.tar.gz"
BASE="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_DATE}"

here="$(cd "$(dirname "$0")/.." && pwd)"
out="$here/resources/python"
# Written into the finished folder last: --if-changed fetches again when this script (a package added, say), the version
# or the system differs, and after a fetch that stopped halfway.
stamp="$(cksum < "$0") $NAME"
if [ "${1:-}" = --if-changed ] && [ "$(cat "$out/.fetch-stamp" 2>/dev/null)" = "$stamp" ]; then
    echo "Python $PY_VERSION ($PBS_DATE) for $TRIPLE: already fetched"
    exit 0
fi
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
echo "Python $PY_VERSION ($PBS_DATE) for $TRIPLE"
curl -fL --retry 3 -o "$work/$NAME" "$BASE/$(printf %s "$NAME" | sed 's/+/%2B/')"
if [ -n "${PY_SHA256:-}" ]; then
    want="$PY_SHA256"
else
    curl -fsL --retry 3 -o "$work/SHA256SUMS" "$BASE/SHA256SUMS" || { echo "no SHA256SUMS in that release: pass PY_SHA256=<sha256>" >&2; exit 1; }
    want="$(awk -v n="$NAME" '$2 == n || $2 == "*"n { print $1 }' "$work/SHA256SUMS")"
fi
if command -v sha256sum >/dev/null; then got="$(sha256sum "$work/$NAME" | awk '{print $1}')"; else got="$(shasum -a 256 "$work/$NAME" | awk '{print $1}')"; fi
[ -n "$want" ] && [ "$want" = "$got" ] || { echo "SHA-256 mismatch for $NAME: expected '$want', got $got" >&2; exit 1; }

rm -rf "$out"
mkdir -p "$work/x" "$(dirname "$out")"
tar -xzf "$work/$NAME" -C "$work/x"
mv "$work/x/python" "$out"
case "$TRIPLE" in *windows*) py="$out/python.exe" ;; *) py="$out/bin/python3" ;; esac

# What the restreet command needs from Python (README: numpy, Pillow) and the build tools it calls (cmake, ninja).
# certifi: the certificates for downloads on a computer whose OpenSSL has none (minimal Linux; this Python on macOS)
"$py" -m pip install --no-cache-dir --disable-pip-version-check --no-warn-script-location --only-binary=:all: \
    numpy==2.5.5 pillow==13.0.0 cmake==4.5.1 ninja==1.13.2 certifi==2026.11.20 cryptography==51.0.1 cffi==2.1.1 pycparser==3.12

case "$TRIPLE" in *windows*)
    # pip's Scripts/*.exe name this machine's python.exe: the launcher puts the wheels' own cmake.exe and ninja.exe on PATH instead
    rm -rf "$out/Lib/test" "$out/Lib/idlelib" "$out/Lib/tkinter" "$out/tcl" 2>/dev/null || true
    "$py" -c "import numpy, PIL, sys, cryptography; print('python', sys.version.split()[0], 'numpy', numpy.__version__, 'Pillow', PIL.__version__)"
    "$out/Lib/site-packages/cmake/data/bin/cmake.exe" --version | head -n 1
    # ninja's wheel puts the real ninja.exe in Scripts/ (newer) or ninja/data/bin (older); the launcher has both on PATH
    for n in "$out/Lib/site-packages/ninja/data/bin/ninja.exe" "$out/Scripts/ninja.exe"; do [ -f "$n" ] && { "$n" --version; break; }; done
    printf '%s\n' "$stamp" > "$out/.fetch-stamp"
    du -sh "$out"
    exit 0 ;;
esac

# Console scripts (bin/cmake, bin/ninja, bin/pip...) were written with this machine's absolute path to python3.
# Make them find the python3 next to them wherever the app is, with the usual sh/python polyglot first lines.
for f in "$out"/bin/*; do
    [ -f "$f" ] && [ ! -L "$f" ] || continue
    [ "$(head -c 2 "$f" 2>/dev/null || true)" = "#!" ] || continue
    if head -n 2 "$f" | tail -n 1 | grep -q "^'''exec'"; then
        skip=4      # already pip's sh/python form (used for long paths), with an absolute path in it
    elif head -n 1 "$f" | grep -q "python"; then
        skip=2
    else
        continue
    fi
    tmp="$f.new"
    {
        echo '#!/bin/sh'
        echo "'''exec' \"\$(dirname -- \"\$0\")/python3\" \"\$0\" \"\$@\""
        echo "' '''"
        tail -n +"$skip" "$f"
    } > "$tmp"
    chmod 755 "$tmp"
    mv "$tmp" "$f"
done

# Smaller bundle: the test suite and IDLE/Tk are never used.
rm -rf "$out"/lib/python3.*/test "$out"/lib/python3.*/idlelib "$out"/lib/python3.*/tkinter "$out"/lib/tcl* "$out"/lib/tk* "$out"/lib/itcl* 2>/dev/null || true
find "$out" -name '__pycache__' -path '*/test*' -prune -exec rm -rf {} + 2>/dev/null || true

"$py" -c "import numpy, PIL, sys, cryptography; print('python', sys.version.split()[0], 'numpy', numpy.__version__, 'Pillow', PIL.__version__)"
"$out/bin/cmake" --version | head -n 1
"$out/bin/ninja" --version
du -sh "$out"
printf '%s\n' "$stamp" > "$out/.fetch-stamp"
