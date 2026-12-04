#!/usr/bin/env python3
"""Check and time a native VU1 program against captured calls (engine/tests/vu1_replay.cpp).

  vu1_native.py CAPTURE_DIR KEY [--native FILE.cpp] [--repeat N]

CAPTURE_DIR holds call-*.bin and code.bin from a game run with PS2_VU1_DUMP=KEY:EVERY:COUNT:DIR. The program's generated code is made
from code.bin with vurecomp (the same generator the game uses), compiled with the harness and, when given, the native version (a
function native::vu1_KEY). The generated code is built twice: with the hand-written loop kernels it calls (ps2/vu_kernels.hpp), as
the game has it, and without them (PS2_VU_NO_KERNELS). Prints the check of each and their time per call. Nothing of the game goes into the repository: the capture
and the generated code stay in a work folder next to the capture.
"""
import argparse, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The flags the game compiles VU programs with (engine/runtime/src/live_build.cpp compile_flags, vu_live.cpp).
FLAGS = ["-std=c++20", "-O3", "-DNDEBUG", "-ffp-contract=off", "-mavx2", "-DPS2_VU_INT_CLAMP=1"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("capture"); ap.add_argument("key"); ap.add_argument("--native"); ap.add_argument("--repeat", type=int, default=50)
    ap.add_argument("--vurecomp", default=str(ROOT / "build/tools/vurecomp"))
    a = ap.parse_args(argv)
    cap, key = Path(a.capture).resolve(), a.key.upper()
    work = cap.parent / (cap.name + "-work"); rec, gen = work / "rec", work / "gen"
    shutil.rmtree(work, ignore_errors=True); rec.mkdir(parents=True); gen.mkdir()
    entry = next(cap.glob("call-*.bin")).read_bytes()[12:16]
    shutil.copy(cap / "code.bin", rec / f"{key}_{int.from_bytes(entry, 'little'):x}.bin")
    subprocess.run([a.vurecomp, str(rec), str(gen)], check=True, stdout=subprocess.DEVNULL)
    calls = sum(t.count("if constexpr (!kSticky) ps2::vuk::") for t in (f.read_text() for f in gen.glob("vu1_*.cpp")))
    print(f"loop kernels called by the generated code: {calls}")
    (work / "same.cpp").write_text('#include "ps2/vu_ops.hpp"\nnamespace gen { void vu1_%s(ps2::Vu0Regs &, std::uint8_t *); }\n'
                                   'namespace native { void vu1_%s(ps2::Vu0Regs &r, std::uint8_t *m) { gen::vu1_%s(r, m); } }\n' % (key, key, key))
    sources = [*map(str, sorted(p for p in gen.glob("vu1_*.cpp") if p.name != "vu1_table.cpp")), str(ROOT / "engine/tests/vu1_replay.cpp")]
    # The generated code as the game builds it (with the loop kernels of ps2/vu_kernels.hpp), the same without them, and a native
    # version when one is given; each checked on every call and timed.
    builds = [("kernels", [], str(work / "same.cpp")), ("no kernels", ["-DPS2_VU_NO_KERNELS=1"], str(work / "same.cpp"))]
    if a.native:
        builds.append(("native", [], a.native))
    ok = True
    for name, extra, native in builds:
        exe = work / ("vu1_replay_" + name.replace(" ", "_"))
        subprocess.run(["clang++", *FLAGS, *extra, f"-DVU1_KEY={key}", f"-I{ROOT / 'engine/runtime/include'}", *sources, native, "-o", str(exe)], check=True)
        r = subprocess.run([str(exe), str(cap), "native" if name == "native" else "generated", str(a.repeat)], capture_output=True, text=True)
        print(f"{name}: " + " / ".join(r.stdout.strip().split("\n"))); ok = ok and r.returncode == 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
