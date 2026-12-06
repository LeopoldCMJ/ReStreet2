"""Windows: what the build needs that Windows lacks, downloaded once by ./restreet setup into paths.THIRD (engine/third_party, or
DATA/third_party when the launcher runs it).

  llvm-mingw   the clang++ that builds the game (and compiles game code while playing), UCRT, x86_64
  sdl2         SDL2 built for mingw (window, sound, controllers)
  wgpu-native  the GPU renderer, the windows-x86_64-gnu release (the same one engine/scripts/fetch_wgpu.sh pins)

Each archive is checked against the SHA-256 below (GitHub's digest of the release file) before it is unpacked. A file saved by hand into
paths.DOWNLOADS (<repo>/downloads/, or DATA/downloads) under its own name is used instead of downloading, as engine/scripts/fetch_lib.sh does. Python only: PowerShell has no sh.
cmake and ninja are not here: `py -m pip install --user cmake ninja`.
"""
import hashlib, shutil, sys, time, urllib.request, zipfile
from pathlib import Path

import paths

THIRD = paths.THIRD

# name: (url, sha256, folder in the archive that becomes engine/third_party/<name>, a file that says it is there)
PINS = {
    "llvm-mingw": ("https://github.com/mstorsjo/llvm-mingw/releases/download/20261202/llvm-mingw-20261202-ucrt-x86_64.zip",
                   "89853ceeae5863c9e69b13576d0da910b586aff5b250a3a4c2951cd71b497158", "llvm-mingw-20261202-ucrt-x86_64", "bin/clang++.exe"),
    "sdl2": ("https://github.com/libsdl-org/SDL/releases/download/release-2.32.10/SDL2-devel-2.32.10-mingw.zip",
             "f15cff5fca62ec9381a016ef1d42a95c638cd72d2f226ba5781c76fe43dbd1ac", "SDL2-2.32.10/x86_64-w64-mingw32", "lib/cmake/SDL2"),
    "wgpu-native": ("https://github.com/gfx-rs/wgpu-native/releases/download/v29.0.1.1/wgpu-windows-x86_64-gnu-release.zip",
                    "d471e3614733c1d4ddd61bfd19868356477d0d37bf531bf8c6cb64a7f579bd2a", "", "lib/libwgpu_native.a"),
}


def present(name):
    return ((paths.WGPU if name == "wgpu-native" else THIRD / name) / PINS[name][3]).exists()


def download(url, sha256, to):
    by_hand = paths.DOWNLOADS / url.rsplit("/", 1)[1]
    if by_hand.is_file() and hashlib.sha256(by_hand.read_bytes()).hexdigest() == sha256:
        print(f"using the file you saved by hand: {by_hand}", flush=True); shutil.copyfile(by_hand, to); return
    for attempt in range(5):  # GitHub's release servers time out now and then
        try:
            print(f"downloading {url}", flush=True)
            with urllib.request.urlopen(url, timeout=60) as r, open(to, "wb") as f: shutil.copyfileobj(r, f, 1 << 20)
            break
        except OSError as e:
            if attempt == 4:
                sys.exit(f"download failed: {url} ({e})\n  Save that file by hand into {paths.DOWNLOADS} and run this again.")
            time.sleep(5)
    got = hashlib.sha256(Path(to).read_bytes()).hexdigest()
    if got != sha256: Path(to).unlink(); sys.exit(f"{url}: wrong SHA-256 {got} (expected {sha256})")


def fetch(name):
    if present(name): return
    url, sha256, inner, _ = PINS[name]
    THIRD.mkdir(parents=True, exist_ok=True)
    work = THIRD / f".{name}.new"; shutil.rmtree(work, ignore_errors=True); work.mkdir()
    archive = work / "archive.zip"
    download(url, sha256, archive)
    with zipfile.ZipFile(archive) as z: z.extractall(work / "x")
    target = (paths.WGPU if name == "wgpu-native" else THIRD / name); shutil.rmtree(target, ignore_errors=True); target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(work / "x" / inner) if inner else str(work / "x"), str(target))
    shutil.rmtree(work)
    print(f"{name} in {target}", flush=True)


def fetch_all():
    for name in PINS: fetch(name)


if __name__ == "__main__":
    fetch_all()
